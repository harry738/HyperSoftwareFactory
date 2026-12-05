"""RM-108 controls: config.json's schema_version (a newer, unknown or non-integer one is refused by onboard and
every run, a missing one is read as 1 and reported by `factory check`), the sha256 of the agent definition on each
stage run's usage row, and the sha256 of checks.sh in the gate's checks.md.

Run from anywhere: python factory/test_version_controls.py
Needs git and bash. Uses stand-ins for gh and claude; needs no Docker, network or model.
"""

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-controls-test-"))
HOME = TMP / "factory-home"
FAIL = f"{Path(sys.executable).as_posix()} -c \"import sys; sys.exit(1)\""  # gh and claude: nothing works, nothing runs
os.environ["FACTORY_HOME"] = str(HOME)
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

TEMPLATE = json.loads((BIN.parent / "config.json").read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def run(*args, project=None, check=False):
    env = {**os.environ, "FACTORY_GH": FAIL, "FACTORY_CLAUDE": FAIL, **({"FACTORY_PROJECT": project} if project else {})}
    return subprocess.run([sys.executable, "-X", "utf8", *args], capture_output=True, text=True, env=env, check=check)


def test_schema_version_one_or_missing_is_read_and_anything_else_is_refused():
    assert TEMPLATE["schema_version"] == proc.CONFIG_SCHEMA == 1  # new homes carry it
    assert proc.schema_problem({}) is None and proc.schema_problem({"schema_version": 1}) is None
    for bad in (2, 0, -1, "1", 1.0, True, None, [1]):
        found = proc.schema_problem({"schema_version": bad})
        assert found and found.startswith("schema_version: "), (bad, found)
    assert "2 is not a schema this engine reads" in proc.schema_problem({"schema_version": 2})
    assert proc.schema_problem({"schema_version": 2}, "central ").startswith("central schema_version: ")
    # The one check onboarding and every run make covers both files.
    write(HOME / "config.json", {"schema_version": 2})
    assert proc.containers_problem(HOME, {"schema_version": 1}).startswith("central schema_version: 2 ")
    write(HOME / "config.json", {"schema_version": 1})
    assert proc.containers_problem(HOME, {"schema_version": "1"}).startswith("schema_version: give it")
    assert proc.containers_problem(HOME, {"schema_version": 1}) is None
    write(HOME / "config.json", {})
    assert proc.containers_problem(HOME, {}) is None  # homes from before the key


def test_a_run_refuses_a_newer_schema_before_any_job_moves():
    write(HOME / "config.json", {"schema_version": 1})
    write(HOME / "projects" / "alpha" / "config.json", {"base_branch": "main", "schema_version": 2})
    res = run(str(BIN / "run"), project="alpha")
    out = res.stdout + res.stderr
    assert res.returncode != 0 and "schema_version: 2 is not a schema this engine reads" in out, out
    assert "this run does not start" in out and "checkout:" not in out, out
    write(HOME / "config.json", {"schema_version": 3})
    write(HOME / "projects" / "alpha" / "config.json", {"base_branch": "main", "schema_version": 1})
    res = run(str(BIN / "run"), project="alpha")
    assert res.returncode != 0 and "central schema_version: 3" in res.stdout + res.stderr, res.stdout + res.stderr


def test_factory_check_reports_a_missing_or_refused_schema_version():
    (HOME / "work" / "beta" / "repo").mkdir(parents=True, exist_ok=True)
    conf = HOME / "projects" / "beta" / "config.json"
    conf.parent.mkdir(parents=True, exist_ok=True)
    (conf.parent / "checks.sh").write_text("exit 0\n", encoding="utf-8")

    def row():
        res = run(str(BIN / "factory"), "check", "beta", "--json", check=True)
        return next(r for r in json.loads(res.stdout) if r["id"] == "schema-version")

    write(HOME / "config.json", {})
    write(conf, {k: v for k, v in TEMPLATE.items() if k != "schema_version"})
    r = row()
    assert not r["ok"] and r["fix"].startswith("project config.json and central config.json has no schema_version, "
                                               "so it is read as 1"), r
    write(HOME / "config.json", {"schema_version": 1})
    r = row()
    assert not r["ok"] and r["fix"].startswith("project config.json has no schema_version"), r
    write(conf, TEMPLATE)
    assert row() == {"id": "schema-version", "ok": True, "what": "config.json schema_version 1", "fix": "",
                     "change": ""}
    write(HOME / "config.json", {"schema_version": 2})
    r = row()
    assert not r["ok"] and r["fix"].startswith("central schema_version: 2 is not"), r
    (HOME / "config.json").unlink()  # no central file: nothing to report for it
    assert row()["ok"]


def test_the_agent_definition_sha256_is_what_the_stage_runs_with():
    source = (BIN / "run").read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "agent_definition")
    agents = TMP / "agents"
    agents.mkdir(exist_ok=True)
    raw = b"---\nname: builder\nmodel: sonnet\ntools: Read, Bash\n---\r\nBuild it.\n"
    (agents / "builder.md").write_bytes(raw)
    scope = {"AGENTS": agents, "re": re, "hashlib": hashlib}
    exec(compile(ast.Module([fn], []), "run", "exec"), scope)
    found = scope["agent_definition"]("builder")
    assert found == {"prompt": "Build it.", "model": "sonnet", "tools": ["Read", "Bash"],
                     "sha256": hashlib.sha256(raw).hexdigest()}, found
    # and every stage run's usage row records it
    assert '"policy_id": POLICY, "run": RUN, "agent_sha256": definition["sha256"]}' in source


def test_the_gate_records_the_sha256_of_checks_sh():
    write(HOME / "config.json", {})
    conf = HOME / "projects" / "gamma"
    write(conf / "config.json", {**TEMPLATE, "protected_paths": []})
    (conf / "checks.sh").write_bytes(b"echo checked\nexit 0\n")
    tree = TMP / "gamma-tree"
    tree.mkdir()
    for cmd in (["init", "-q", "-b", "job"], ["-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q",
                                              "--allow-empty", "-m", "x"], ["update-ref", "refs/remotes/origin/main", "HEAD"]):
        subprocess.run(["git", "-C", str(tree), *cmd], check=True, capture_output=True)
    job = HOME / "work" / "gamma" / "jobs" / "001-x"
    (job / "round-1").mkdir(parents=True)
    write(job / "job.json", {"id": "001-x", "round": 1, "worktree": str(tree), "branch": "job"})
    res = run(str(BIN / "gate"), "001-x", project="gamma")
    assert res.returncode == 0, res.stdout + res.stderr
    checks = (job / "round-1" / "checks.md").read_text()
    want = hashlib.sha256(b"echo checked\nexit 0\n").hexdigest()
    assert checks.startswith("GATE: PASS\nCOMMIT: ") and f"\nCHECKS_SHA256: {want}\n\n" in checks, checks
    assert proc.file_sha256(conf / "checks.sh") == want and proc.file_sha256(TMP / "none") is None


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
