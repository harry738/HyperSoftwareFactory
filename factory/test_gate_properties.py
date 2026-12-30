"""RM-111 slice 5a (#395): `job` writes property rows from spec.md's `## Properties` block on spec -> build, the gate
runs each property at the head and revert-proves it in local mode, checks.md gets a PROPERTIES line and the evidence
bundle a properties entry. Advisory: the verdict and exit code never change.

Run from anywhere: python factory/test_gate_properties.py
No model calls, no network: a temporary FACTORY_HOME, temporary git repos, a gh stand-in, and in docker mode a
sitecustomize stand-in for proc.run_command (as factory/test_mutation_docker.py), so no Docker either.
"""

import contextlib
import importlib.machinery
import importlib.util
import json
import os
import re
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
from testgit import run_git  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-gate-properties-"))
(TMP / "gh.py").write_text("import json\nprint(json.dumps({'labels': [], 'isDraft': False}))\n")
os.environ["FACTORY_GH"] = shlex.join([Path(sys.executable).as_posix(), (TMP / "gh.py").as_posix()])
JOB_HOME = TMP / "job-home"
(JOB_HOME / "projects" / "test").mkdir(parents=True)
(JOB_HOME / "projects" / "test" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
os.environ.update(FACTORY_HOME=str(JOB_HOME), FACTORY_PROJECT="test")
os.environ.pop("FACTORY_RUNNER", None)

_spec = importlib.util.spec_from_loader("job_mod", importlib.machinery.SourceFileLoader("job_mod", str(BIN / "job")))
job_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(job_mod)
job_mod.REPO.mkdir(parents=True, exist_ok=True)
job_mod.JOBS = TMP / "jobs"
job_mod.JOBS.mkdir()
job_mod.BASE = "main"
job_mod.DOCKER = False
job_mod.change = lambda job: contextlib.nullcontext(job["worktree"])  # test_clean_copy.py has the clean copy

SPEC = "## Acceptance criteria\n1. AC-1: one\n2. AC-2: two\n"
CHECK = "tests/check.sh"  # a test-after-code check: sees x = 2 in src/app.py
PROVEN = {"id": "AC-1", "ac": "AC-1", "check": f"bash {CHECK}", "covers": ["src/app.py", CHECK], "tests": [CHECK]}


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


def make_repo(path, bare, deleted=None):
    """origin/main with src/app.py at x = 1; the branch `job` sets x = 2 and adds tests/check.sh (and removes
    `deleted`, a file at the merge-base, when given)."""
    run_git(["git", "init", "-q", "--bare", "-b", "main", str(bare)])
    run_git(["git", "clone", "-q", str(bare), str(path)])
    (path / "src").mkdir()
    (path / "src" / "app.py").write_text("x = 1\n", newline="\n")
    if deleted:
        (path / deleted).write_text("old\n", newline="\n")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "base")
    git(path, "push", "-q", "origin", "HEAD:main")
    git(path, "checkout", "-q", "-b", "job")
    (path / "src" / "app.py").write_text("x = 2\n", newline="\n")
    (path / "tests").mkdir()
    (path / CHECK).write_text("grep -q 'x = 2' src/app.py\n", newline="\n")
    if deleted:
        (path / deleted).unlink()
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "change")
    return git(path, "merge-base", "origin/main", "HEAD")


# ---- job: property rows from the spec ---------------------------------------------------------------------------


def spec_job(name, props):
    repo = TMP / name
    base = make_repo(repo, TMP / f"{name}.git")
    d = job_mod.JOBS / name
    d.mkdir()
    job = {"id": name, "issue": 395, "title": "t", "stage": "spec", "round": 0, "branch": "job", "worktree": str(repo)}
    write_spec(d, props)
    return job, d, repo, base


def write_spec(d, props):
    block = "" if props is None else "\n## Properties\n\n```json\n" + json.dumps(props, indent=2) + "\n```\n"
    (d / "spec.md").write_text(SPEC + block, encoding="utf-8")


def property_rows(d):
    return [r for r in ledger.rows(d) if r["type"] == "property"]


def test_spec_rows_are_written_at_the_merge_base_and_only_a_changed_check_adds_one():
    other = {"id": "p2", "ac": None, "check": "true", "covers": [CHECK], "tests": [CHECK]}
    job, d, repo, base = spec_job("spec-rows", [PROVEN, other])
    job_mod.advance(job, "build")
    rows = property_rows(d)
    assert [r["id"] for r in rows] == ["AC-1", "p2"] and all(r["commit"] == base for r in rows), rows
    assert rows[0]["coverage_sha256"] == ledger.coverage_hash(repo, base, PROVEN["covers"])
    job["stage"] = "spec"  # back to spec, then the same block again: nothing is re-added
    job_mod.advance(job, "build")
    assert len(property_rows(d)) == 2
    write_spec(d, [PROVEN, {**other, "check": "exit 0"}])
    job["stage"] = "spec"
    job_mod.advance(job, "build")
    rows = property_rows(d)
    assert [r["id"] for r in rows] == ["AC-1", "p2", "p2"] and rows[-1]["check"] == "exit 0", rows


def test_no_block_writes_no_rows():
    job, d, _, _ = spec_job("no-block", None)
    job_mod.advance(job, "build")
    assert not (d / ledger.FILE).exists()


def test_an_invalid_block_refuses_the_move_and_writes_no_row():
    for name, props in (("empty-tests", [PROVEN, {**PROVEN, "id": "p2", "tests": []}]),
                        ("dotdot", [PROVEN, {**PROVEN, "id": "p2", "covers": ["../x.py", CHECK]}]),
                        ("no-key", [PROVEN, {k: v for k, v in PROVEN.items() if k != "ac"}])):
        job, d, _, _ = spec_job(name, props)
        try:
            job_mod.advance(job, "build")
        except job_mod.Refused as e:
            assert "## Properties" in str(e), e
        else:
            raise AssertionError(f"{name}: the move was allowed")
        assert job["stage"] == "spec" and property_rows(d) == [], name
    job, d, _, _ = spec_job("bad-json", None)
    (d / "spec.md").write_text(SPEC + "\n## Properties\n\n```json\n[{\"id\": \n```\n", encoding="utf-8")
    try:
        job_mod.advance(job, "build")
        raise AssertionError("invalid JSON was allowed")
    except job_mod.Refused:
        assert property_rows(d) == []


def test_the_ledger_stays_out_of_a_stage_inputs():
    assert {"properties.jsonl", "properties.lock"} <= proc.ENGINE_RECORDS
    folder = TMP / "work" / "demo" / "jobs" / "j-in"
    folder.mkdir(parents=True)
    for name in ("spec.md", "properties.jsonl", "properties.lock"):
        (folder / name).write_text("x")
    inputs, _ = proc.stage_folders(folder, "reviewer-code")
    assert sorted(p.name for p in inputs.iterdir()) == ["spec.md"]
    outputs = re.search(r"^OUTPUTS = \{.*?\}", (BIN / "run").read_text(encoding="utf-8"), re.M | re.S)
    assert outputs and "properties" not in outputs[0]  # collect() copies back only OUTPUTS names and review files


def test_the_evidence_entry_comes_after_acceptance_and_proofs_and_before_usage():
    job, d, repo, base = spec_job("evidence", [PROVEN])
    job_mod.advance(job, "build")
    rd = d / "round-1"
    (rd / "checks.md").write_text(f"GATE: PASS\nCOMMIT: {git(repo, 'rev-parse', 'HEAD')}\nCHECKS_SHA256: abc\n\n")
    (d / "usage.jsonl").write_text(json.dumps({"agent": "builder", "round": 1}) + "\n")
    job.update(issue=395, pr=None, reviews={})
    seen = []
    real = job_mod.evidence.write
    job_mod.evidence.write = lambda home, folder, entries: seen.append(entries) or "digest"
    try:
        digest, sha = job_mod.write_evidence(job)
        kinds = [e["kind"] for e in seen[0]]
        assert kinds.index("acceptance") < kinds.index("properties") < kinds.index("usage"), kinds
        entry = seen[0][kinds.index("properties")]
        assert entry["commit"] == sha and [e["id"] for e in entry["entries"]] == ["AC-1"], entry
        assert entry["entries"] == ledger.status(d, repo, sha, "abc")
        with open(d / ledger.FILE, "a", encoding="utf-8") as f:
            f.write("not json\n")
        seen.clear()  # an unparsable line: null, never the partial view ledger.status would give
        job_mod.write_evidence(job)
        assert [e for e in seen[0] if e["kind"] == "properties"][0]["entries"] is None
        (d / ledger.FILE).unlink()
        (d / ledger.FILE).mkdir()  # unreadable: entries null, the bundle still written
        seen.clear()
        assert job_mod.write_evidence(job)[0] == "digest"
        assert [e for e in seen[0] if e["kind"] == "properties"][0]["entries"] is None
        (d / ledger.FILE).rmdir()
        seen.clear()
        job_mod.write_evidence(job)
        assert "properties" not in [e["kind"] for e in seen[0]]  # no ledger, no entry
    finally:
        job_mod.evidence.write = real


# ---- gate: local head runs, revert proof, PROPERTIES line -------------------------------------------------------


def gate_case(name, props, runner=None, checks="exit 0\n", spec=SPEC, hook=None, deleted=None):
    """Run the gate on the job branch with `props` added at the merge-base. (exit code, checks.md, job dir, repo)."""
    tmp = TMP / "gate" / name
    home = tmp / "home"
    conf, work = home / "projects" / "demo", home / "work" / "demo"
    jobs = work / "jobs"
    d = jobs / "j1"
    (d / "round-1").mkdir(parents=True)
    conf.mkdir(parents=True)
    repo = work / "repo" if runner == "docker" else tmp / "clone"
    base = make_repo(repo, tmp / "origin.git", deleted)
    (conf / "config.json").write_text(json.dumps({"base_branch": "main", "repo": (tmp / "origin.git").as_posix(),
                                                "protected_paths": ["AGENTS.md"]}))
    (conf / "checks.sh").write_text(checks, newline="\n")
    if runner:
        (home / "config.json").write_text(json.dumps({"runner": runner}))
    (d / "spec.md").write_text(spec, encoding="utf-8")
    (d / "job.json").write_text(json.dumps({"id": "j1", "worktree": str(repo), "round": 1, "branch": "job"}))
    for p in props:
        ledger.add(d, repo, base, p["id"], p["check"], p["covers"], p["tests"], ac=p["ac"])
    env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8"}
    env.pop("FACTORY_RUNNER", None)
    if hook:
        env["PYTHONPATH"] = str(hook)
    res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True)
    md = d / "round-1" / "checks.md"
    return res.returncode, md.read_text() if md.exists() else res.stdout + res.stderr, d, repo, base


def results(d):
    return [(r["id"], r["mode"], r["result"]) for r in ledger.rows(d) if r["type"] == "result"]


def test_a_test_after_code_property_is_revert_proven_and_fresh():
    code, md, d, repo, base = gate_case("fresh", [PROVEN])
    assert code == 0 and md.startswith("GATE: PASS"), md
    assert results(d) == [("AC-1", "revert", "fail"), ("AC-1", "head", "pass")], results(d)
    rev = [r for r in ledger.rows(d) if r["type"] == "result"][0]
    assert rev["against"] == base and rev["commit"] == git(repo, "rev-parse", "HEAD")
    assert "\nPROPERTIES: 1 fresh, 1 missing (AC-2)\n" in md, md
    lines = md.split("\n\n", 1)[0].splitlines()
    assert lines[2].startswith("CHECKS_SHA256: ") and lines[3].startswith("PROPERTIES: "), lines
    assert git(repo, "status", "--porcelain") == "", "the revert was undone"
    assert [e["state"] for e in ledger.status(d, repo, "HEAD")] == ["fresh"]


def test_a_check_that_cannot_see_the_change_stays_unproven():
    blind = {**PROVEN, "check": "test -f src/app.py"}
    code, md, d, repo, _ = gate_case("blind", [blind])
    assert code == 0 and results(d) == [("AC-1", "head", "pass")], results(d)
    assert "the revert run passed too" in md and "\nPROPERTIES: 1 unproven (AC-1), 1 missing (AC-2)\n" in md, md
    assert git(repo, "status", "--porcelain") == ""


def test_a_dirty_tree_records_no_result():
    code, md, d, _, _ = gate_case("dirty", [PROVEN], checks="touch stray.txt\n")
    assert code == 0 and results(d) == [], results(d)
    assert "no result recorded" in md and "stray.txt" in md, md


def test_an_absent_code_path_records_an_invalid_fail_and_no_revert_run():
    absent = {**PROVEN, "covers": ["src/gone.py", *PROVEN["covers"]]}
    code, md, d, _, _ = gate_case("absent", [absent])
    assert code == 0 and results(d) == [("AC-1", "invalid", "fail")], results(d)
    assert "src/gone.py" in md and "PROPERTIES: 1 unproven (AC-1), 1 missing (AC-2)" in md, md


def test_a_covered_file_the_job_deleted_is_revert_proven_and_put_back():
    gone = {**PROVEN, "check": "test ! -e src/old.py", "covers": ["src/old.py", CHECK]}
    code, md, d, repo, _ = gate_case("deleted", [gone], deleted="src/old.py")
    assert code == 0 and md.startswith("GATE: PASS"), md
    assert results(d) == [("AC-1", "revert", "fail"), ("AC-1", "head", "pass")], results(d)
    assert git(repo, "status", "--porcelain") == "", "the revert was undone"


def test_a_malformed_property_row_leaves_the_verdict_alone():
    code, md, d, _, _ = gate_case("malformed", [PROVEN])
    row = {k: v for k, v in property_rows(d)[0].items() if k != "tests"}
    with open(d / ledger.FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps({**row, "id": "AC-2", "ac": "AC-2"}) + "\n")
    env = {**os.environ, "FACTORY_HOME": str(d.parents[3]), "FACTORY_PROJECT": "demo"}
    env.pop("FACTORY_RUNNER", None)
    res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True)
    md = (d / "round-1" / "checks.md").read_text()
    assert res.returncode == 0 and md.startswith("GATE: PASS") and "Properties: not run: KeyError" in md, md


def test_a_failing_property_leaves_the_verdict_alone():
    failing = {**PROVEN, "check": "exit 3"}
    proven_ac2 = {**PROVEN, "id": "AC-2", "ac": "AC-2"}
    code, md, d, _, _ = gate_case("failing", [failing, proven_ac2])
    assert code == 0 and md.startswith("GATE: PASS"), md
    assert results(d) == [("AC-1", "head", "fail"), ("AC-2", "revert", "fail"), ("AC-2", "head", "pass")], results(d)
    # a head fail counts for must-fail-once: AC-1 is failing, not unproven
    assert "\nPROPERTIES: 1 fresh, 1 failing (AC-1)\n" in md, md


def test_failed_checks_run_no_property_and_no_ledger_no_line():
    code, md, d, _, _ = gate_case("checks-fail", [PROVEN], checks="exit 1\n")
    assert code == 1 and results(d) == [] and "Properties: not run" in md, md
    assert "PROPERTIES: 1 unproven (AC-1), 1 missing (AC-2)" in md, md
    code, md, d, _, _ = gate_case("none", [])
    assert code == 0 and "PROPERTIES" not in md and "ropert" not in md, md


def test_an_unreadable_ledger_is_named():
    code, md, d, _, _ = gate_case("unreadable", [PROVEN], spec="")
    assert code == 0 and "\nPROPERTIES: unreadable (" not in md  # an empty spec has no AC ids: readable
    with open(d / ledger.FILE, "a", encoding="utf-8") as f:
        f.write("not json\n")
    env = {**os.environ, "FACTORY_HOME": str(d.parents[3]), "FACTORY_PROJECT": "demo"}
    env.pop("FACTORY_RUNNER", None)
    res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True)
    md = (d / "round-1" / "checks.md").read_text()
    assert res.returncode == 0 and "\nPROPERTIES: unreadable (ValueError: 1 unparsable line(s)" in md, md


def test_docker_mode_runs_properties_in_checks_containers():  # slice 5b: test_gate_properties_docker.py
    hook, records = TMP / "hook", TMP / "records"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(r'''
import importlib.util, json, os, subprocess, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("proc", %r)
proc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proc)
def run_command(role, job_id, cmd, cwd, env=None, stage=None, values=None, **kwargs):
    folder = Path(%r)
    folder.mkdir(exist_ok=True)
    (folder / ("%%020d.json" %% time.time_ns())).write_text(json.dumps({"role": role, "name": Path(cmd[-1]).name}))
    return subprocess.Popen([proc.bash(), Path(cmd[-1]).as_posix()], cwd=cwd, env=env, **kwargs)
proc.run_command = run_command
sys.modules["proc"] = proc
''' % ((BIN / "proc.py").as_posix(), records.as_posix()))
    code, md, d, _, _ = gate_case("docker", [PROVEN], runner="docker", hook=hook)
    assert code == 0 and md.startswith("GATE: PASS"), md
    names = [json.loads(p.read_text())["name"] for p in sorted(records.glob("*.json"))]
    assert names == ["checks.sh", "property.sh", "property.sh"], names
    assert results(d) == [("AC-1", "revert", "fail"), ("AC-1", "head", "pass")] and "slice 5b" not in md, md
    assert "\nPROPERTIES: 1 fresh, 1 missing (AC-2)\n" in md, md


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
