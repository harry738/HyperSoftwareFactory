"""RM-111 slice 2 (#388): with config.json `property_ledger` on, always_stop stops a job whose property ledger is stale,
unproven, failing, missing an AC id or unreadable, so approve -> merging and `job merge` refuse it.

Run from anywhere: python factory/test_property_gate.py
No model calls, no network: a temporary FACTORY_HOME, a temporary git repo, and FACTORY_GH pointed at a stand-in.
"""

import contextlib
import importlib.machinery
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import ledger  # noqa: E402
import proc  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-property-gate-"))
(TMP / "gh.py").write_text("import json\nprint(json.dumps({'labels': [], 'isDraft': False}))\n")
os.environ["FACTORY_GH"] = shlex.join([Path(sys.executable).as_posix(), (TMP / "gh.py").as_posix()])
HOME = TMP / "home"
(HOME / "projects" / "test").mkdir(parents=True)
(HOME / "projects" / "test" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="test")

_spec = importlib.util.spec_from_loader("job_mod", importlib.machinery.SourceFileLoader("job_mod", str(BIN / "job")))
job_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(job_mod)
job_mod.REPO.mkdir(parents=True, exist_ok=True)  # run() and gh run there
job_mod.JOBS = TMP / "jobs"
job_mod.JOBS.mkdir()
job_mod.LABELS = {"human_merge": "human-merge", "needs_human": "needs-human"}
job_mod.BASE = "main"
job_mod.DOCKER = False
job_mod.change = lambda job: contextlib.nullcontext(job["worktree"])  # test_clean_copy.py has the clean copy

SPEC = "## Acceptance criteria\n1. AC-1: one\n2. AC-2: two\n"


def git(repo, *args):
    res = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


def make_repo(name):
    repo = TMP / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "user.name", "t")
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("A = 1\n")
    (repo / "src" / "b.py").write_text("B = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-qb", "factory/job")
    (repo / "src" / "a.py").write_text("A = 2\n")
    git(repo, "commit", "-qam", "change")
    return repo


def make_job(name, spec=SPEC, config_on=True):
    job_mod.CONFIG = {"unattended_merge": True, "sensitive_paths": [], "risk_tiers": {}}
    if config_on:
        job_mod.CONFIG["property_ledger"] = True
    repo = make_repo(name)
    d = job_mod.JOBS / name
    d.mkdir()
    if spec is not None:
        (d / "spec.md").write_text(spec, encoding="utf-8")
    (d / "decision.md").write_text("APPROVE\n\n## Why\nok\n", encoding="utf-8")
    job = {"id": name, "issue": 388, "title": "t", "stage": "approve", "round": 1, "round_limit": 3, "pr": 7,
           "branch": "factory/job", "worktree": str(repo), "intake": None, "gate": "PASS",
           "agents": {"reviewers": {"code": "haiku"}}, "reviews": {"code": "PASS"}, "always_stop": []}
    job_mod.save(job)
    return job, d, repo


def prove(d, repo, id, ac, covers=("src/a.py",)):
    """A property that failed once (revert) and passes at HEAD: fresh."""
    ledger.add(d, repo, "HEAD", id, "python -c pass", list(covers), list(covers), ac=ac)
    ledger.result(d, id, "HEAD", "fail", repo=repo, mode="revert", against="HEAD~1")
    ledger.result(d, id, "HEAD", "pass", repo=repo)


def refused_merging(job):
    job["always_stop"] = job_mod.always_stop(job)
    try:
        job_mod.advance(dict(job), "merging")
    except job_mod.Refused as e:
        assert "always-stop" in str(e), e
        return job["always_stop"]
    raise AssertionError(f"approve -> merging was allowed with {job['always_stop']}")


def ledger_reason(stops):
    found = [s for s in stops if s.startswith("property ledger: ")]
    assert len(found) == 1, stops
    return found[0]


def test_property_ledger_on_follows_holdouts():
    for v, on in ((None, False), (False, False), (True, True), (0, True), ("", True), ("off", True), ({}, True)):
        assert proc.property_ledger_on({} if v is None else {"property_ledger": v}) is on, v
    assert proc.property_ledger_on({"property_ledger": None}) is False
    assert "property_ledger" not in json.loads((ROOT / "factory" / "config.json").read_text(encoding="utf-8"))


def test_key_off_changes_nothing():
    job, d, repo = make_job("off", config_on=False)
    ledger.add(d, repo, "HEAD", "AC-1", "python -c pass", ["src/a.py"], ["src/a.py"], ac="AC-1")  # unproven
    assert job_mod.always_stop(job) == []
    (d / "properties.jsonl").unlink()
    (d / "properties.jsonl").mkdir()  # unreadable: still nothing with the key off
    assert job_mod.always_stop(job) == []


def test_stale_property_stops():
    job, d, repo = make_job("stale")
    prove(d, repo, "AC-1", "AC-1")
    prove(d, repo, "AC-2", "AC-2", covers=("src/b.py",))
    assert job_mod.always_stop(job) == []
    (repo / "src" / "a.py").write_text("A = 3\n")
    git(repo, "commit", "-qam", "after the pass")
    assert ledger_reason(refused_merging(job)) == "property ledger: AC-1 stale"


def test_unproven_property_stops():
    job, d, repo = make_job("unproven")
    prove(d, repo, "AC-1", "AC-1")
    ledger.add(d, repo, "HEAD", "AC-2", "python -c pass", ["src/b.py"], ["src/b.py"], ac="AC-2")
    ledger.result(d, "AC-2", "HEAD", "pass", repo=repo)
    assert ledger_reason(refused_merging(job)) == "property ledger: AC-2 unproven (never failed)"


def test_failing_property_stops():
    job, d, repo = make_job("failing")
    prove(d, repo, "AC-1", "AC-1")
    prove(d, repo, "AC-2", "AC-2", covers=("src/b.py",))
    ledger.result(d, "AC-2", "HEAD", "fail", repo=repo)
    assert ledger_reason(refused_merging(job)) == "property ledger: AC-2 failing"


def test_missing_ac_id_stops():
    job, d, repo = make_job("missing")
    prove(d, repo, "AC-1", "AC-1")
    assert ledger_reason(refused_merging(job)) == "property ledger: AC-2 missing"


def test_no_ledger_lists_every_ac_as_missing():
    job, d, repo = make_job("noledger")
    assert ledger_reason(refused_merging(job)) == "property ledger: AC-1 missing, AC-2 missing"


def test_no_ac_ids_and_no_ledger_gives_no_reason():
    job, d, repo = make_job("noac", spec="## Acceptance criteria\n(none)\n")
    assert job_mod.always_stop(job) == []


def test_unreadable_ledger_stops():
    job, d, repo = make_job("unreadable")
    (d / "properties.jsonl").mkdir()  # a folder where the file should be: reading it raises
    assert ledger_reason(refused_merging(job)).startswith("property ledger: unreadable (")


def test_missing_spec_stops():
    job, d, repo = make_job("nospec", spec=None)
    reason = ledger_reason(refused_merging(job))
    assert reason.startswith("property ledger: unreadable ("), reason
    assert TMP.name not in reason and "spec.md" in reason, reason  # the path is cut down, even in repr form


def test_non_string_ac_stops():
    job, d, repo = make_job("listac")
    prove(d, repo, "AC-1", "AC-1")
    prove(d, repo, "AC-2", "AC-2", covers=("src/b.py",))
    row = dict(ledger.rows(d)[0], ac=["AC-9"])  # ledger.add refuses it; a hand-written row need not
    with open(d / "properties.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    assert ledger_reason(refused_merging(job)).startswith("property ledger: unreadable (TypeError: ")


def test_re_added_property_uses_its_latest_ac():
    job, d, repo = make_job("readded")
    prove(d, repo, "p1", "AC-1")
    prove(d, repo, "p2", "AC-2", covers=("src/b.py",))
    prove(d, repo, "p1", "AC-2")  # p1 now proves AC-2: AC-1 has no property left
    assert ledger_reason(refused_merging(job)) == "property ledger: AC-1 missing"


def test_truncated_ledger_line_stops():
    job, d, repo = make_job("truncated")
    prove(d, repo, "AC-1", "AC-1")
    prove(d, repo, "AC-2", "AC-2", covers=("src/b.py",))
    assert job_mod.always_stop(job) == []
    with open(d / "properties.jsonl", "a", encoding="utf-8") as f:
        f.write('{"type":"result","id":"AC-1","result":"fa')  # a writer that died mid-row
    assert ledger_reason(refused_merging(job)).startswith("property ledger: unreadable (ValueError: 1 unparsable")


def test_status_that_raises_stops():
    job, d, repo = make_job("raises")
    prove(d, repo, "AC-1", "AC-1")
    prove(d, repo, "AC-2", "AC-2", covers=("src/b.py",))
    real = job_mod.ledger.status
    job_mod.ledger.status = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        assert ledger_reason(refused_merging(job)) == "property ledger: unreadable (RuntimeError: boom)"
    finally:
        job_mod.ledger.status = real


def test_fresh_ledger_covering_every_ac_gives_no_reason():
    job, d, repo = make_job("fresh")
    prove(d, repo, "p-one", "AC-1")
    prove(d, repo, "AC-2", "AC-2", covers=("src/b.py",))
    assert job_mod.always_stop(job) == []
    job["always_stop"] = []
    job_mod.CONFIG["evidence_gate"] = True  # unattended merge needs the gate on and the docker runner
    job_mod.CENTRAL = {**job_mod.CENTRAL, "runner": "docker"}
    assert job_mod.advance(dict(job), "merging")["stage"] == "merging"


def test_job_merge_refuses_and_logs_the_reason():
    job, d, repo = make_job("merge")
    prove(d, repo, "AC-1", "AC-1")
    job_mod.pr_state = lambda j: "OPEN"
    job_mod.hand_to_human = lambda j: None
    job_mod.cost_usd = lambda j: 0.0
    job_mod.merge_alone(job)
    saved = json.loads((d / "job.json").read_text(encoding="utf-8"))
    assert saved["stage"] == "needs-human", saved
    assert saved["always_stop"] == ["property ledger: AC-2 missing"], saved
    rows = [json.loads(l) for l in (job_mod.JOBS / "events.jsonl").read_text().splitlines()]
    last = [r for r in rows if r["job"] == "merge"][-1]
    assert last["to"] == "needs-human" and last["always_stop"] == ["property ledger: AC-2 missing"], last


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name, flush=True)
    print("all passed")
