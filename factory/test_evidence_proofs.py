"""Holdout and mutation results in the signed evidence bundle (RM-091, slice 5): the gate writes a HOLDOUTS header
line, write_evidence() adds a holdouts and a mutation entry and lists them in the gate entry's `required`, and verify
fails a bundle that leaves a required entry out, binds it to another commit or names an unknown kind. Bundles without
`required` verify as before.

Run from anywhere: python factory/test_evidence_proofs.py
Uses the real ssh-keygen in a temporary home; prints a skip line and exits 0 when it is not installed.
Needs git. No Docker, network or model.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-evidence-proofs-test-"))
sys.path.insert(0, str(BIN))
import evidence  # noqa: E402
from testgit import run_git  # noqa: E402

A, B = "a" * 40, "b" * 40


def bundle(entries, name):
    """Write and sign entries in a fresh folder of one home; the bundle as read back."""
    folder = TMP / "bundles" / name
    folder.mkdir(parents=True)
    evidence.write(TMP / "home", folder, entries)
    return json.loads((folder / evidence.BUNDLE).read_text(encoding="utf-8"))


def entries(required=("holdouts", "mutation"), holdouts_commit=A, mutation=True):
    gate = {"kind": "gate", "round": 1, "result": "PASS", "commit": A}
    if required is not None:
        gate["required"] = list(required)
    out = [{"kind": "commit", "round": 1, "commit": A}, gate,
           {"kind": "criteria", "map": {"AC-1": {"criterion": "it works", "reviews": {}}}},
           {"kind": "acceptance", "verdicts": {"AC-1": "PASS"}, "problems": ""},
           {"kind": "holdouts", "round": 1, "commit": holdouts_commit, "result": "PASS", "log_sha256": None}]
    if mutation:
        out.append({"kind": "mutation", "round": 1, "commit": A, "result": "85.0 (minimum 80)", "score": 85.0,
                    "min_score": 80, "lines_sha256": None})
    return out


def test_verify_checks_the_required_entries_are_present_and_bound():
    assert evidence.verify(TMP / "home", bundle(entries(), "both")) is None
    problem = evidence.verify(TMP / "home", bundle(entries(mutation=False), "no-mutation"))  # removed and re-signed
    assert problem and "mutation" in problem, problem
    problem = evidence.verify(TMP / "home", bundle(entries(holdouts_commit=B), "other-commit"))
    assert problem and "holdouts" in problem and B in problem, problem
    problem = evidence.verify(TMP / "home", bundle(entries(required=["holdouts", "scan"]), "unknown"))
    assert problem and "'scan'" in problem, problem
    problem = evidence.verify(TMP / "home", bundle([*entries(), entries()[-1]], "twice"))
    assert problem and "mutation" in problem and "2" in problem, problem
    for bad in ("holdouts", {"holdouts": 1}):
        e = entries()
        e[1]["required"] = bad
        problem = evidence.verify(TMP / "home", bundle(e, f"not-a-list-{type(bad).__name__}"))
        assert problem and "not a list" in problem, problem


def test_a_bundle_without_required_or_without_a_gate_verifies_as_before():
    assert evidence.verify(TMP / "home", bundle(entries(required=None, mutation=False), "old")) is None
    old = [e for e in entries(mutation=False) if e["kind"] not in ("gate", "holdouts")]
    assert evidence.verify(TMP / "home", bundle(old, "no-gate")) is None
    assert evidence.verify(TMP / "home", bundle(entries(required=[], mutation=False), "none-required")) is None


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout


WRITE = r"""
import contextlib, importlib.machinery, importlib.util, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).parent))
spec = importlib.util.spec_from_loader("job", importlib.machinery.SourceFileLoader("job", sys.argv[1]))
job = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job)
job.change = lambda j: contextlib.nullcontext(j["worktree"])  # test_clean_copy.py has the clean copy
digest, sha = job.write_evidence(json.loads((job.JOBS / "001-demo" / "job.json").read_text()))
assert digest, sha
"""


def write_evidence(name, config, checks_md, log=None):
    """Run job's write_evidence() on a stand-in job folder; the bundle it wrote and the checkout's commit."""
    home, clone = TMP / name / "home", TMP / name / "clone"
    conf, d = home / "projects" / "demo", home / "work" / "demo" / "jobs" / "001-demo"
    (d / "round-1").mkdir(parents=True)
    conf.mkdir(parents=True)
    (conf / "config.json").write_text(json.dumps({**json.loads((BIN.parent / "config.json").read_text()), **config}))
    clone.mkdir()
    git(clone, "init", "-q")
    git(clone, "commit", "-q", "--allow-empty", "-m", "change")
    sha = git(clone, "rev-parse", "HEAD").strip()
    if checks_md is not None:
        (d / "round-1" / "checks.md").write_text(checks_md.replace("{sha}", sha))
    if log is not None:
        (d / "holdouts").mkdir()
        (d / "holdouts" / "round-1-holdouts.log").write_bytes(log)
    (d / "usage.jsonl").write_text(json.dumps({"stage": "build", "cost_usd": 0.1}) + "\n")
    (d / "job.json").write_text(json.dumps({"id": "001-demo", "issue": 7, "branch": "job", "pr": None, "round": 1,
                                            "worktree": str(clone), "reviews": {}}))
    env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8"}
    env.pop("FACTORY_RUNNER", None)
    res = subprocess.run([sys.executable, "-X", "utf8", "-c", WRITE, str(BIN / "job")], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    return home, json.loads((d / evidence.BUNDLE).read_text(encoding="utf-8")), sha


def test_write_evidence_adds_the_proof_entries_in_order_and_lists_them_as_required():
    checks = ("GATE: PASS\nCOMMIT: {sha}\nCHECKS_SHA256: " + "c" * 64 + "\nHOLDOUTS: FAIL (exit 1)\n"
              "MUTATION: 85.5 (minimum 80, command exit 0)\nMUTATION_LINES: 3 lines in 1 files\n"
              "MUTATION_LINES_SHA256: " + "d" * 64 + "\n\n## Summary\n- HOLDOUTS: PASS\n")
    config = {"holdouts": True, "mutation": {"command": ["x"], "min_score": 80}}
    home, b, sha = write_evidence("both", config, checks, log=b"AC-1 held\n")
    kinds = [e["kind"] for e in b["entries"]]
    assert kinds.index("acceptance") + 1 == kinds.index("holdouts") and kinds.index("holdouts") + 1 == kinds.index(
        "mutation") and kinds.index("mutation") + 1 == kinds.index("usage"), kinds
    by = {e["kind"]: {k: v for k, v in e.items() if k != "prev"} for e in b["entries"]}
    assert by["gate"]["required"] == ["holdouts", "mutation"], by["gate"]
    assert by["holdouts"] == {"kind": "holdouts", "round": 1, "commit": sha, "result": "FAIL (exit 1)",
                              "log_sha256": hashlib.sha256(b"AC-1 held\n").hexdigest()}, by["holdouts"]
    assert by["mutation"] == {"kind": "mutation", "round": 1, "commit": sha,
                              "result": "85.5 (minimum 80, command exit 0)", "score": 85.5, "min_score": 80,
                              "lines_sha256": "d" * 64}, by["mutation"]
    assert evidence.verify(home, b) is None, "it checks presence and binding, not pass or fail"
    # No HOLDOUTS line, no log, a mutation that did not run: null values, still required.
    home, b, sha = write_evidence("nulls", config, "GATE: FAIL\nCOMMIT: {sha}\nMUTATION: not run (minimum 80)\n\n")
    by = {e["kind"]: e for e in b["entries"]}
    assert (by["holdouts"]["result"], by["holdouts"]["log_sha256"]) == (None, None), by["holdouts"]
    assert (by["mutation"]["score"], by["mutation"]["lines_sha256"]) == (None, None), by["mutation"]
    assert by["gate"]["required"] == ["holdouts", "mutation"]
    # Both off: no proof entries and an empty required list.
    home, b, sha = write_evidence("off", {}, "GATE: PASS\nCOMMIT: {sha}\n\n")
    assert [e["kind"] for e in b["entries"] if e["kind"] in ("holdouts", "mutation")] == []
    assert next(e for e in b["entries"] if e["kind"] == "gate")["required"] == []
    assert evidence.verify(home, b) is None
    assert b["entries"][0]["base"] is None, "no origin/main here: the bundle is still written, and names no base"


def test_before_the_gate_runs_the_bundle_requires_no_proofs_and_verifies():
    # The build->gate hand-over writes the bundle before this round's checks.md exists: the gate has claimed nothing.
    config = {"holdouts": True, "mutation": {"command": ["x"], "min_score": 80}}
    home, b, sha = write_evidence("pre-gate", config, None)
    assert [e["kind"] for e in b["entries"] if e["kind"] in ("holdouts", "mutation")] == []
    gate_entry = next(e for e in b["entries"] if e["kind"] == "gate")
    assert (gate_entry["required"], gate_entry["result"], gate_entry["commit"]) == ([], None, None), gate_entry
    assert evidence.verify(home, b) is None


def gate(name, holdouts, script):
    """The local-mode gate on a one-commit branch; its checks.md."""
    tmp = TMP / name
    home, bare, clone = tmp / "home", tmp / "origin.git", tmp / "clone"
    conf, jobs = home / "projects" / "demo", home / "work" / "demo" / "jobs"
    (jobs / "j1" / "round-1").mkdir(parents=True)
    conf.mkdir(parents=True)
    run_git(["git", "init", "-q", "--bare", "-b", "main", str(bare)])
    run_git(["git", "clone", "-q", str(bare), str(clone)])
    (clone / "app.txt").write_text("feature\n")
    git(clone, "add", "app.txt")
    git(clone, "commit", "-q", "-m", "init")
    git(clone, "push", "-q", "origin", "HEAD:main")
    git(clone, "checkout", "-q", "-b", "job")
    config = {"base_branch": "main", "repo": bare.as_posix(), "protected_paths": ["AGENTS.md"]}
    if holdouts is not None:
        config["holdouts"] = holdouts
    (conf / "config.json").write_text(json.dumps(config))
    (conf / "checks.sh").write_text("exit 0\n", newline="\n")
    (jobs / "j1" / "holdouts.sh").write_text(script, newline="\n")
    (jobs / "j1" / "job.json").write_text(json.dumps({"id": "j1", "worktree": str(clone), "round": 1, "branch": "job"}))
    env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8"}
    env.pop("FACTORY_RUNNER", None)
    subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True)
    return (jobs / "j1" / "round-1" / "checks.md").read_text()


def test_the_gate_writes_the_holdouts_header_line_after_checks_sha256():
    lines = gate("gate-fail", True, "echo AC-2 broken\nexit 1\n").split("\n\n", 1)[0].splitlines()
    assert lines[0] == "GATE: FAIL" and lines[2].startswith("CHECKS_SHA256: ") and lines[3] == "HOLDOUTS: FAIL (exit 1)", lines
    lines = gate("gate-pass", True, "exit 0\n").split("\n\n", 1)[0].splitlines()
    assert lines[0] == "GATE: PASS" and lines[3] == "HOLDOUTS: PASS", lines
    assert "HOLDOUTS" not in gate("gate-off", None, "exit 1\n"), "holdouts off: no line"


def test_write_evidence_copies_the_ci_override_into_the_gate_entry():  # #472
    record = {"commit": "{sha}", "files": ["tests/test_b.py"], "runs": ["111"], "checks": ["test (ubuntu-latest)"]}
    checks = "GATE: PASS\nCOMMIT: {sha}\nLOCAL_FAIL_OVERRIDDEN_BY_CI: " + json.dumps(record) + "\n\n"
    home, b, sha = write_evidence("ci-override", {}, checks)
    gate = next(e for e in b["entries"] if e["kind"] == "gate")
    assert gate["local_fail_overridden_by_ci"] == {**record, "commit": sha}, gate
    assert evidence.verify(home, b) is None


if __name__ == "__main__":
    if not shutil.which("ssh-keygen"):
        print("skip: ssh-keygen is not installed; test_evidence_proofs needs it")
        sys.exit(0)
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print("ok", name, flush=True)
        print("all passed")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
