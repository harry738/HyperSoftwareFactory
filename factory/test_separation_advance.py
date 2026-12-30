"""RM-089 design slice 8b-1: route_reviewers() keeps route's separation rules at the risk floor. A risk raise or a
sensitive path adds a missing reviewer (picked with proc.pick_ref() when there is a labs block), raises an existing
one only within its own lab's ladder, never moves one to another lab, and stops the job (needs-human, before the
round, risk or reviewers change) when a new reviewer has no allowed ref.

Run from the repo root: python factory/test_separation_advance.py
Loads factory/bin/job as a module under a temp FACTORY_HOME, with two stand-in labs (claude/anthropic,
altlab/otherco) patched into job.CENTRAL and proc.LAB_ADAPTERS, git and the hand-off stubbed. No model, no network,
no GitHub.
"""

import contextlib
import copy
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

proc.setup()
TMP = Path(tempfile.mkdtemp(prefix="factory-test-"))
# The scripts need a central home. Override any real one: the tests must not read or write it.
HOME = Path(tempfile.mkdtemp(prefix="factory-home-"))
(HOME / "projects" / "test").mkdir(parents=True)
(HOME / "projects" / "test" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="test")


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


job = load_script("job")
job.JOBS = TMP  # job folders go here, not in the home's work/test/jobs
job.change = lambda j: contextlib.nullcontext(j["worktree"])  # test_clean_copy.py has the clean copy

CLAUDE = {"family": "anthropic", "models": {m: "anthropic" for m in ("fable", "opus", "sonnet", "haiku")},
          "roles": "*"}
ALTLAB = {"family": "otherco", "models": {"alt-u": "unverified", "alt-1": "otherco"}, "ladder": ["alt-1"],
          "roles": ["holdout", "reviewer-code", "reviewer-redteam", "reviewer-security"], "projects": ["test"],
          "credential": "static", "max_stages_5h": 20, "max_stages_7d": 200, "max_stages_per_job": 20}
NO_SECURITY = {**ALTLAB, "roles": ["holdout", "reviewer-code", "reviewer-redteam"]}
ROUTING = {"low": {"code": "altlab:alt-1"}, "medium": {"code": "sonnet"}, "high": {"code": "sonnet"}}
SENSITIVE = {"code": "sonnet", "security": "opus"}
HEAD = "abc123"


class Setup:
    """job.CENTRAL, job.CONFIG, proc.LAB_ADAPTERS, job.run and job.hand_to_human patched for one test, restored after.
    changed: the paths the branch changes, as `git diff` gives them."""

    def __init__(self, changed, separation="required", altlab=ALTLAB, labs=True):
        self.changed, self.separation, self.altlab, self.labs = changed, separation, altlab, labs
        self.handed = 0

    def __enter__(self):
        self.saved = (job.CENTRAL, copy.deepcopy(job.CONFIG), proc.LAB_ADAPTERS, job.run, job.hand_to_human)
        central = {**job.CENTRAL, "runner": "docker", "separation": self.separation}
        if self.labs:
            central["labs"] = {"claude": CLAUDE, "altlab": self.altlab}
        job.CENTRAL = central
        job.CONFIG.update(routing=ROUTING, sensitive_reviewers=SENSITIVE, sensitive_paths=["src/lib/payments.ts"],
                          risk_paths={"low": ["*.md"], "high": []})
        proc.LAB_ADAPTERS = {"claude", "altlab"}

        def fake_run(cmd, cwd=None, check=True):
            out = {"rev-parse": HEAD + "\n", "diff": "\0".join(self.changed) + "\0"}.get(cmd[1], "")
            return subprocess.CompletedProcess(cmd, 0, out, "")

        def fake_hand(j):
            self.handed += 1

        job.run, job.hand_to_human = fake_run, fake_hand
        return self

    def __exit__(self, *exc):
        job.CENTRAL, config, proc.LAB_ADAPTERS, job.run, job.hand_to_human = self.saved
        job.CONFIG.clear()
        job.CONFIG.update(config)


def new_job(job_id, reviewers, stage="gate", risk="low"):
    """A saved job in `stage` round 1, built by sonnet, whose round-1 gate passed HEAD."""
    d = TMP / job_id
    (d / "round-1").mkdir(parents=True)
    (d / "round-1" / "checks.md").write_text(f"GATE: PASS\nCOMMIT: {HEAD}\n\n## Summary\n- ok\n")
    j = {"id": job_id, "issue": 8, "stage": stage, "round": 1, "round_limit": 3, "pr": 1, "worktree": str(TMP),
         "intake": {"risk": risk}, "gate": "PASS", "reviewed_head": None,
         "agents": {"version": 2, "builder": "sonnet", "reviewers": dict(reviewers)}, "reviews": {}}
    job.save(j)
    return json.loads((d / "job.json").read_text())


def test_risk_raise_keeps_cross_family_code():  # AC-7
    for sep in ("off", "shadow", "required"):
        with Setup(["src/app.py"], sep):  # not a low path: the floor is medium
            j = job.advance(new_job(f"007-raise-{sep}", {"code": "altlab:alt-1"}), "review")
        assert j["risk"] == "medium", (sep, j["risk"])
        assert j["agents"]["reviewers"] == {"code": "altlab:alt-1"}, (sep, j["agents"])
        assert j["reviews"] == {"code": "pending"}, (sep, j["reviews"])


def test_sensitive_path_keeps_cross_family_code():  # AC-8
    for sep in ("off", "shadow", "required"):
        with Setup(["README.md", "src/lib/payments.ts"], sep):
            j = job.advance(new_job(f"008-sensitive-{sep}", {"code": "altlab:alt-1"}), "review")
        got = j["agents"]["reviewers"]
        assert got["code"] == "altlab:alt-1", (sep, got)
        assert proc.ref_family(got["code"], {"claude": CLAUDE, "altlab": ALTLAB}) != "anthropic", (sep, got)
        assert "security" in got, (sep, got)
        assert j["reviews"] == {"code": "pending", "security": "pending"}, (sep, j["reviews"])


def test_same_lab_upgrade_not_downgrade():  # AC-9
    with Setup(["src/lib/payments.ts"], "off"):
        up = job.advance(new_job("009-up", {"code": "haiku", "security": "opus"}), "review")
        down = job.advance(new_job("009-down", {"code": "opus", "security": "opus"}), "review")
    assert up["agents"]["reviewers"]["code"] == "sonnet", up["agents"]
    assert down["agents"]["reviewers"]["code"] == "opus", down["agents"]


def test_no_labs_block_is_todays_upgrade():  # no labs block: a new reviewer is the wanted ref as written
    with Setup(["src/lib/payments.ts"], "off", labs=False):
        j = job.advance(new_job("009-nolabs", {"code": "haiku"}), "review")
    assert j["agents"]["reviewers"] == {"code": "sonnet", "security": "opus"}, j["agents"]


def test_new_reviewer_gets_pick_ref():  # AC-10
    with Setup(["src/lib/payments.ts"], "required"):
        j = job.advance(new_job("010-pick", {"code": "altlab:alt-1"}), "review")
        want = proc.pick_ref("reviewer-security", "anthropic", job.CENTRAL, job.CONFIG, "test", prefer="opus")
    assert j["agents"]["reviewers"]["security"] == want != "opus", (want, j["agents"])


def stopped(job_id, before, stage, handed):
    """The saved job is needs-human, stopped in `stage`, handed off once, with nothing else about it changed."""
    d = TMP / job_id
    saved = json.loads((d / "job.json").read_text())
    assert saved["stage"] == "needs-human" and saved["stopped_in"] == stage, saved
    for key in ("round", "round_limit", "gate", "risk", "agents", "reviews", "reviewed_head"):
        assert saved.get(key) == before.get(key), (key, saved.get(key), before.get(key))
    decision = (d / "decision.md").read_text()
    assert decision.startswith("ESCALATE") and "reviewer-security" in decision, decision
    assert handed == 1, handed
    assert not (d / "round-2").exists()


def test_no_allowed_ref_stops_from_gate():  # AC-11
    with Setup(["src/lib/payments.ts"], "required", NO_SECURITY) as s:
        before = new_job("011-stop", {"code": "altlab:alt-1"})
        try:
            job.advance(copy.deepcopy(before), "review")
        except job.Refused as e:
            assert "reviewer-security" in str(e), e
        else:
            raise AssertionError("advance did not refuse")
    stopped("011-stop", before, "gate", s.handed)


def test_no_allowed_ref_stops_from_merging():  # AC-12
    with Setup(["src/lib/payments.ts"], "required", NO_SECURITY) as s:
        before = new_job("012-merging", {"code": "altlab:alt-1"}, stage="merging")
        (TMP / "012-merging" / "round-1" / "merge-checks.md").write_text(f"GATE: PASS\nCOMMIT: {HEAD}\n")
        try:
            job.advance({**copy.deepcopy(before), "why": "the head moved"}, "review")
        except job.Refused as e:
            assert "reviewer-security" in str(e), e
        else:
            raise AssertionError("advance did not refuse")
    stopped("012-merging", before, "merging", s.handed)


def test_builder_lab_gone_stops_cleanly():  # #498: a builder ref in no effective lab stops, never a traceback
    with Setup(["src/app.py"], "required") as s:
        before = new_job("013-lost-lab", {"code": "altlab:alt-1"})
        before["agents"]["builder"] = "gonelab:x"
        job.save(before)
        try:
            job.advance(copy.deepcopy(before), "review")
        except job.Refused as e:
            assert "gonelab:x" in str(e), e
        else:
            raise AssertionError("advance did not refuse")
    saved = json.loads((TMP / "013-lost-lab" / "job.json").read_text())
    assert saved["stage"] == "needs-human" and saved["stopped_in"] == "gate", saved
    assert saved["agents"] == before["agents"] and saved["round"] == 1, saved
    assert "gonelab:x" in (TMP / "013-lost-lab" / "decision.md").read_text() and s.handed == 1


def test_merging_to_review_still_opens_a_round():  # the reorder keeps merging → review as it was
    with Setup(["src/lib/payments.ts"], "required"):
        before = new_job("012-moved", {"code": "altlab:alt-1"}, stage="merging")
        (TMP / "012-moved" / "round-1" / "merge-checks.md").write_text(f"GATE: PASS\nCOMMIT: {HEAD}\n")
        j = job.advance({**before, "why": "the head moved"}, "review")
    assert j["round"] == 2 and j["gate"] == "PASS" and j["reviewed_head"] is None, j
    assert j["reviews"] == {"code": "pending", "security": "pending"}, j["reviews"]
    assert (TMP / "012-moved" / "round-2" / "checks.md").read_text().startswith("GATE: PASS")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
