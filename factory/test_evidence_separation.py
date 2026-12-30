"""Lab, family, session and the separation result in the signed evidence bundle (RM-089, design slice 8c): run stamps
SESSION: under COMMIT: in each review file, proc.separation_result() is the one copy of the required check, and
write_evidence() adds lab, family and session to each review entry and, under shadow or required, one separation entry.
No council entry is written. The bundles verify, and a changed separation entry or review family does not.

Run from anywhere: python factory/test_evidence_separation.py
Loads factory/bin/run and factory/bin/job as modules under a temporary FACTORY_HOME, with two stand-in labs
(claude/anthropic, altlab/otherco) patched into job.CENTRAL. Uses the real ssh-keygen and git; prints a skip line and
exits 0 when ssh-keygen is not installed. No Docker, network or model.
"""

import contextlib
import copy
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import evidence  # noqa: E402
import proc  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-evidence-separation-test-"))
# The scripts need a central home. Override any real one: the tests must not read or write it.
HOME = TMP / "home"
(HOME / "projects" / "demo").mkdir(parents=True)
(HOME / "projects" / "demo" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="demo")
os.environ.pop("FACTORY_RUNNER", None)


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


run = load_script("run")
job = load_script("job")
run.JOBS = job.JOBS = TMP / "jobs"
job.change = lambda j: contextlib.nullcontext(j["worktree"])  # test_clean_copy.py has the clean copy

CLAUDE = {"family": "anthropic", "models": {m: "anthropic" for m in ("opus", "sonnet")}, "roles": "*"}
ALTLAB = {"family": "otherco", "models": {"alt-u": "unverified", "alt-1": "otherco"}, "ladder": ["alt-1"],
          "roles": ["holdout", "reviewer-code", "reviewer-redteam"], "projects": ["demo"], "credential": "static",
          "max_stages_5h": 20, "max_stages_7d": 200, "max_stages_per_job": 20}
SHA = "c" * 40


def row(agent, rnd, session, family, ok=True, lab="altlab"):
    return {"stage": agent, "agent": agent, "round": rnd, "ok": ok, "session": session, "lab": lab, "family": family,
            "cost_usd": 0.1}


# ---- The SESSION: stamp (run) ----------------------------------------------------------------------------------


def stamp_job(name, usage):
    j = {"id": name}
    (run.JOBS / name).mkdir(parents=True)
    (run.JOBS / name / "usage.jsonl").write_text("".join(json.dumps(u) + "\n" for u in usage))
    return j


def test_the_stamp_names_the_reviewers_latest_ok_session_this_round_and_a_rerun_replaces_it():
    usage = [row("reviewer-code", 2, "s-old", "otherco"), row("reviewer-code", 2, "s-new", "otherco"),
             row("reviewer-code", 2, "s-failed", "otherco", ok=False), row("reviewer-code", 1, "s-round-1", "otherco"),
             row("reviewer-redteam", 2, "s-redteam", "otherco")]
    j = stamp_job("stamp", usage)
    path = run.JOBS / "stamp" / "review-code.md"
    body = "Some finding.\nCOMMIT: written by the reviewer\n\n## Acceptance\n- AC-1: PASS\n"
    path.write_text("VERDICT: PASS\n" + body)
    run.stamp_review(j, path, "code", 2, SHA)
    assert path.read_text() == f"VERDICT: PASS\nCOMMIT: {SHA}\nSESSION: s-new\n" + body, path.read_text()
    with open(run.JOBS / "stamp" / "usage.jsonl", "a") as f:
        f.write(json.dumps(row("reviewer-code", 2, "s-rerun", "otherco")) + "\n")
    run.stamp_review(j, path, "code", 2, "d" * 40)
    text = path.read_text()
    assert text == "VERDICT: PASS\nCOMMIT: " + "d" * 40 + "\nSESSION: s-rerun\n" + body, text
    assert text.count("SESSION:") == 1
    # No ok row this round: no SESSION: line, and the one that was there is gone.
    run.stamp_review(j, path, "code", 3, SHA)
    assert path.read_text() == f"VERDICT: PASS\nCOMMIT: {SHA}\n" + body, path.read_text()


def test_a_session_line_the_reviewer_wrote_under_the_verdict_never_survives():
    j = stamp_job("forged", [])
    path = run.JOBS / "forged" / "review-code.md"
    path.write_text("VERDICT: PASS\nSESSION: x\nCOMMIT: y\nbody\n")
    run.stamp_review(j, path, "code", 1, SHA)
    assert path.read_text() == f"VERDICT: PASS\nCOMMIT: {SHA}\nbody\n", path.read_text()
    assert run.round_session(j, "reviewer-code", 1) is None
    for forged in ("VERDICT: PASS\nSESSION: x", "VERDICT: PASS\nCOMMIT: y\nSESSION: x", "VERDICT: PASS\nSESSION: x\nCOMMIT: y"):
        path.write_text(forged)  # the last line has no newline
        run.stamp_review(j, path, "code", 1, SHA)
        assert path.read_text() == f"VERDICT: PASS\nCOMMIT: {SHA}\n", (forged, path.read_text())


# ---- proc.separation_result ------------------------------------------------------------------------------------


def test_separation_result_passes_another_family_and_refuses_the_builders_unverified_or_unknown():
    assert proc.separation_result("required", "anthropic", [("code reviewer", "otherco")])[0] == "pass"
    for family in ("anthropic", "unverified", None):
        result, reason = proc.separation_result("required", "anthropic",
                                                [("holdout", "otherco"), ("code reviewer", family)])
        assert result == "refuse" and "code reviewer" in reason and str(family) in reason, (family, reason)
    assert proc.separation_result("shadow", "anthropic", [("code reviewer", "anthropic")])[0] == "pass"
    assert proc.separation_result("off", "anthropic", [("code reviewer", None)])[0] == "pass"


def test_separate_uses_separation_result_and_keeps_its_error_text():
    central = {"separation": "required", "labs": {"claude": CLAUDE, "altlab": ALTLAB}}
    saved, proc.LAB_ADAPTERS = proc.LAB_ADAPTERS, {"claude", "altlab"}
    try:
        agents = {"version": 2, "builder": "opus", "reviewers": {"code": "sonnet"}, "holdout": "altlab:alt-1"}
        try:
            proc.separate(agents, "low", central, {}, "demo", True)
            raise AssertionError("a same-family code reviewer must be refused")
        except ValueError as e:
            assert str(e) == ("separation required: the code reviewer sonnet is anthropic, not a family other than "
                              "the builder's anthropic"), e
        try:
            proc.separate({**agents, "reviewers": {"code": "altlab:alt-1"}, "holdout": "altlab:alt-u"}, "low", central,
                          {}, "demo", True)
            raise AssertionError("an unverified holdout must be refused")
        except ValueError as e:
            assert str(e) == ("separation required: the holdout altlab:alt-u is unverified, not a family other than "
                              "the builder's anthropic"), e
    finally:
        proc.LAB_ADAPTERS = saved


# ---- write_evidence() ------------------------------------------------------------------------------------------


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout


CROSS = [row("holdout", 1, "h1", "otherco"), row("builder", 2, "b1", "anthropic", lab="claude"),
         row("reviewer-code", 2, "c1", "otherco"), row("reviewer-redteam", 2, "r1", "otherco"),
         row("reviewer-code", 1, "c0", "anthropic", lab="claude")]
STAMPS = {"code": "c1", "redteam": "r1"}


def write_evidence(name, separation="shadow", labs=True, holdouts=True, usage=CROSS, stamps=STAMPS, agents=True,
                   council=False, builder="opus"):
    """write_evidence() on a stand-in job in round 2 with code and redteam reviews; the home and the bundle."""
    d = job.JOBS / name
    (d / "round-2").mkdir(parents=True)
    clone = TMP / "clones" / name
    clone.mkdir(parents=True)
    git(clone, "init", "-q")
    git(clone, "commit", "-q", "--allow-empty", "-m", "change")
    (d / "usage.jsonl").write_text("".join(json.dumps(u) + "\n" for u in usage))
    for r in ("code", "redteam"):
        stamp = f"SESSION: {stamps[r]}\n" if stamps.get(r) else ""
        (d / "round-2" / f"review-{r}.md").write_text(f"VERDICT: PASS\nCOMMIT: {SHA}\n{stamp}\nChecked it.\n")
    if council:
        (d / "council" / "round-2").mkdir(parents=True)
        (d / "council" / "round-2" / "record.json").write_text('{"verdict": "PASS"}\n')
        (d / "council" / "usage.jsonl").write_text(json.dumps(row("council-a", 2, "k1", "otherco")) + "\n")
    j = {"id": name, "issue": 7, "branch": "job", "pr": None, "round": 2, "worktree": str(clone),
         "reviews": {"code": "PASS", "redteam": "PASS"}}
    if agents:
        j["agents"] = {"version": 2, "builder": builder, "reviewers": {"code": "altlab:alt-1",
                                                                       "redteam": "altlab:alt-1"},
                       "holdout": "altlab:alt-1"}
    saved = (job.CENTRAL, copy.deepcopy(job.CONFIG))
    job.CENTRAL = {**job.CENTRAL, "separation": separation, **({"labs": {"claude": CLAUDE, "altlab": ALTLAB}}
                                                                 if labs else {})}
    job.CONFIG["holdouts"] = holdouts
    try:
        digest, why = job.write_evidence(j)
    finally:
        job.CENTRAL, job.CONFIG = saved
    if not digest:
        return None, why
    return HOME, json.loads((d / evidence.BUNDLE).read_text(encoding="utf-8"))


def kinds(b):
    return [e["kind"] for e in b["entries"]]


def by_reviewer(b):
    return {e["reviewer"]: {k: v for k, v in e.items() if k != "prev"} for e in b["entries"] if e["kind"] == "review"}


def separation(b):
    found = [{k: v for k, v in e.items() if k != "prev"} for e in b["entries"] if e["kind"] == "separation"]
    assert len(found) == 1, kinds(b)
    return found[0]


def test_review_entries_carry_lab_family_and_session_in_every_mode():
    for sep in ("off", "shadow", "required"):
        home, b = write_evidence(f"fields-{sep}", separation=sep)
        reviews = by_reviewer(b)
        assert reviews["code"] == {"kind": "review", "reviewer": "code", "verdict": "PASS", "commit": SHA,
                                   "lab": "altlab", "family": "otherco", "session": "c1"}, reviews
        assert reviews["redteam"]["session"] == "r1" and reviews["redteam"]["family"] == "otherco", reviews
        assert "council" not in kinds(b)
        assert evidence.verify(home, b) is None
    assert "separation" not in kinds(write_evidence("off-none", separation="off")[1])
    assert "separation" not in kinds(write_evidence("no-labs", separation="shadow", labs=False)[1])
    # No stamp, and a stamp that matches no row: lab and family null.
    _, b = write_evidence("unmatched", separation="off", stamps={"code": "nope"})
    reviews = by_reviewer(b)
    assert (reviews["code"]["lab"], reviews["code"]["family"], reviews["code"]["session"]) == (None, None, "nope")
    assert (reviews["redteam"]["lab"], reviews["redteam"]["family"], reviews["redteam"]["session"]) == (None, None, None)


def test_review_stops_when_the_gate_record_names_no_commit():  # a damaged checks.md used to start the reviewers
    d = run.JOBS / "no-commit" / "round-1"
    d.mkdir(parents=True)
    (d / "checks.md").write_text(f"GATE: PASS\nGATE: PASS\nCOMMIT: {SHA}\n")
    calls, real = [], (run.merge_main, run.job)
    run.merge_main, run.job = (lambda j: False), (lambda *a, stdin=None: calls.append((a, stdin)) or (0, "stopped"))
    try:
        assert run.review({"id": "no-commit", "round": 1, "agents": {"reviewers": {"code": "opus"}}}) is False
    finally:
        run.merge_main, run.job = real
    assert [c[0] for c in calls] == [("serve", "no-commit"), ("stop", "no-commit")], calls
    assert "names no commit" in calls[-1][1], calls


def test_a_review_entry_names_the_commit_on_line_2_not_a_later_key():
    _, b = write_evidence("later-key", separation="off", stamps={"code": f"c1\ncommit: {'d' * 40}", "redteam": "r1"})
    reviews = by_reviewer(b)
    assert (reviews["code"]["commit"], reviews["code"]["session"]) == (SHA, "c1"), reviews["code"]
    assert reviews["redteam"]["commit"] == SHA, reviews["redteam"]


def test_shadow_and_required_add_one_separation_entry_after_the_reviews():
    for sep in ("shadow", "required"):
        home, b = write_evidence(f"sep-{sep}", separation=sep)
        k = kinds(b)
        assert k.index("separation") == max(i for i, x in enumerate(k) if x == "review") + 1, k
        assert k.index("separation") + 1 == k.index("criteria"), k
        assert separation(b) == {
            "kind": "separation", "round": 2, "mode": sep, "builder": {"ref": "opus", "family": "anthropic"},
            "reviewers": [{"reviewer": "code", "families": ["otherco"], "session": "c1"},
                          {"reviewer": "redteam", "families": ["otherco"], "session": "r1"}],
            "holdout": {"ref": "altlab:alt-1", "families": ["otherco"]},
            "result": "pass", "reason": separation(b)["reason"]}, separation(b)
        assert evidence.verify(home, b) is None
    assert "holdout" not in separation(write_evidence("holdouts-off", holdouts=False)[1])


def test_a_builder_family_unverified_or_missing_family_row_refuses():
    for name, family in (("builder", "anthropic"), ("unverified", "unverified"), ("missing", None)):
        usage = [*CROSS, row("reviewer-code", 2, "c2", family)]
        entry = separation(write_evidence(f"refuse-{name}", usage=usage)[1])
        assert entry["result"] == "refuse" and "code reviewer" in entry["reason"], entry
        assert entry["reviewers"][0]["families"] == ["otherco", family], entry
    # A row without a family key (an older job) counts as unknown.
    bare = {"agent": "reviewer-redteam", "round": 2, "ok": True, "session": "r1", "cost_usd": 0.1}
    entry = separation(write_evidence("refuse-no-key", usage=[c for c in CROSS if c["session"] != "r1"] + [bare])[1])
    assert entry["result"] == "refuse" and "redteam reviewer" in entry["reason"], entry
    # No redteam rows, a stamp that matches none of the code reviewer's rows, no holdout rows: each refuses.
    for name, usage, stamps in (("no-redteam", [c for c in CROSS if c["agent"] != "reviewer-redteam"], STAMPS),
                                ("stale-stamp", CROSS, {"code": "c0", "redteam": "r1"}),
                                ("no-holdout", [c for c in CROSS if c["agent"] != "holdout"], STAMPS)):
        entry = separation(write_evidence(name, separation="required", usage=usage, stamps=stamps)[1])
        assert entry["result"] == "refuse", (name, entry)


def test_old_usage_rows_and_a_job_without_agents_still_write():
    home, b = write_evidence("old-rows", usage=[{"stage": "build", "cost_usd": 0.1}], agents=False)
    entry = separation(b)
    assert entry["builder"] == {"ref": None, "family": "anthropic"} and entry["result"] == "refuse", entry
    assert by_reviewer(b)["code"]["family"] is None
    assert evidence.verify(home, b) is None
    # A builder ref whose lab the labs block no longer has (#506): the bundle is written with the builder's family
    # None, and the separation entry refuses even though every reviewer is another family.
    home, b = write_evidence("lost-lab", builder="gonelab:x", separation="required")
    entry = separation(b)
    assert entry["builder"] == {"ref": "gonelab:x", "family": None} and entry["result"] == "refuse", entry
    assert evidence.verify(home, b) is None


def test_a_review_entry_ignores_a_matching_session_from_another_round():  # #506
    _, b = write_evidence("other-round", separation="off", stamps={"code": "c0", "redteam": "r1"})
    code = by_reviewer(b)["code"]
    assert (code["lab"], code["family"], code["session"]) == (None, None, "c0"), code


def test_no_council_entry_even_with_a_council_folder():
    for sep in ("off", "shadow", "required"):
        _, b = write_evidence(f"council-{sep}", separation=sep, council=True)
        assert "council" not in kinds(b), kinds(b)


def test_a_changed_separation_entry_or_review_family_fails_verify():
    home, b = write_evidence("tamper", separation="required")
    assert evidence.verify(home, b) is None
    bad = copy.deepcopy(b)
    next(e for e in bad["entries"] if e["kind"] == "separation")["result"] = "refuse"
    assert evidence.verify(home, bad), "a changed separation entry must not verify"
    bad = copy.deepcopy(b)
    next(e for e in bad["entries"] if e["kind"] == "review")["family"] = "anthropic"
    assert evidence.verify(home, bad), "a changed review family must not verify"


if __name__ == "__main__":
    if not shutil.which("ssh-keygen"):
        print("skip: ssh-keygen is not installed")
        sys.exit(0)
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
