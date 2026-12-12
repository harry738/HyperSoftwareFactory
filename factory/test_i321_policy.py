"""RM-060 slice 2 (#321): a resumed review round reads the same policy.md state its finished verdicts did,
and an unreadable regular policy.md stops review and fails the factory check policy-md row.

Run from anywhere: python factory/test_i321_policy.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res


def setup_repo(tmp):
    home, bare, clone = tmp / "home", tmp / "origin.git", tmp / "clone"
    conf = home / "projects" / "demo"
    jobs = home / "work" / "demo" / "jobs" / "001-job"
    repo = home / "work" / "demo" / "repo"
    conf.mkdir(parents=True)
    (jobs / "round-1").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True, stdout=subprocess.PIPE)
    (clone / "README.md").write_text("hello\n", encoding="utf-8")
    git(clone, "add", "README.md")
    git(clone, "commit", "-q", "-m", "init")
    git(clone, "push", "-q", "origin", "HEAD:main")
    git(clone, "checkout", "-q", "-b", "job")
    (clone / "app.txt").write_text("feature\n", encoding="utf-8")
    git(clone, "add", "app.txt")
    git(clone, "commit", "-q", "-m", "change")
    commit = git(clone, "rev-parse", "HEAD").stdout.strip()
    subprocess.run(["git", "clone", "-q", str(bare), str(repo)], check=True, stdout=subprocess.PIPE)
    (conf / "config.json").write_text(json.dumps({
        "base_branch": "main",
        "protected_paths": ["AGENTS.md"],
        "ports": {"base": 3000, "step": 10},
    }), encoding="utf-8")
    (conf / "checks.sh").write_text("exit 0\n", newline="\n", encoding="utf-8")
    (jobs / "spec.md").write_text("AC-1\n", encoding="utf-8")
    (jobs / "round-1" / "checks.md").write_text(f"GATE: PASS\nCOMMIT: {commit}\n", encoding="utf-8")
    (jobs / "job.json").write_text(json.dumps({
        "id": "001-job", "issue": 1, "round": 1, "stage": "review",
        "worktree": str(clone), "branch": "job",
        "agents": {"reviewers": {"code": "m", "ux": "m"}},
        "reviews": {"code": "APPROVE", "ux": "APPROVE"},
    }), encoding="utf-8")
    env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8"}
    for k in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"):
        env.pop(k, None)
    return home, conf, jobs, clone, commit, env


def run_py(code, env, *args):
    res = subprocess.run([sys.executable, "-X", "utf8", "-c", code, *args], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    return res


def test_resumed_round_keeps_no_policy_or_drops_finished_verdicts_when_policy_appears():
    code = r"""
import importlib.machinery, importlib.util, json, sys
from pathlib import Path

run_path = Path(sys.argv[1])
sys.path.insert(0, str(run_path.parent))
spec = importlib.util.spec_from_loader("run", importlib.machinery.SourceFileLoader("run", str(run_path)))
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)

run.merge_main = lambda j: False
run.job = lambda *a, **k: (True, "ok")
run.advance = lambda *a, **k: True
run.mcp_event = lambda *a, **k: None
run.stop = lambda j, why: False
j = run.load("001-job")
rd = run.JOBS / "001-job" / "round-1"
conf = run.LAYOUT["config"].parent

# Attempt 1: no policy.md -> code finishes, ux fails; policy-none is recorded
calls = []
def attempt1(job_obj, agent, message, **kw):
    calls.append((agent, kw.get("policy")))
    if agent == "reviewer-code":
        (rd / "review-code.md").write_text("VERDICT: APPROVE\n", encoding="utf-8")
        return True
    return False

run.run_agent = attempt1
assert run.review(j) is False
assert (rd / "policy-none").is_file()
assert (rd / "review-code.md").is_file()
assert calls == [("reviewer-code", None), ("reviewer-ux", None)], calls

# Resume with no policy change -> code is NOT rerun, only ux runs
calls.clear()
def attempt2_no_policy(job_obj, agent, message, **kw):
    calls.append((agent, kw.get("policy")))
    (rd / f"review-{agent.removeprefix('reviewer-')}.md").write_text("VERDICT: APPROVE\n", encoding="utf-8")
    return True

run.run_agent = attempt2_no_policy
assert run.review(j) is True
assert calls == [("reviewer-ux", None)], calls

# Reset ux to simulate a failed attempt, then add policy.md before resume -> finished verdict is dropped and both rerun
(rd / "review-ux.md").unlink()
(conf / "policy.md").write_text("1. Check tests.\n", encoding="utf-8")
calls.clear()
assert run.review(j) is True
assert sorted(c[0] for c in calls) == ["reviewer-code", "reviewer-ux"], calls
assert all(c[1] is not None for c in calls), calls
assert not (rd / "policy-none").exists()
assert (rd / "policy.md").is_file()
"""
    with tempfile.TemporaryDirectory(prefix="i321-policy-") as d:
        _, _, _, _, _, env = setup_repo(Path(d))
        run_py(code, env, str(BIN / "run"))


def test_unreadable_policy_stops_review_and_fails_factory_check_row():
    code_review = r"""
import importlib.machinery, importlib.util, sys
from pathlib import Path

run_path = Path(sys.argv[1])
sys.path.insert(0, str(run_path.parent))
spec = importlib.util.spec_from_loader("run", importlib.machinery.SourceFileLoader("run", str(run_path)))
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)

run.merge_main = lambda j: False
run.job = lambda *a, **k: (True, "ok")
stopped = []
run.stop = lambda j, why: stopped.append(why) or False
run.proc.round_policy = lambda conf, rd: (_ for _ in ()).throw(PermissionError("permission denied"))
j = run.load("001-job")
assert run.review(j) is False
assert stopped and "policy.md:" in stopped[0], stopped
"""
    code_check = r"""
import importlib.machinery, importlib.util, io, json, sys
from contextlib import redirect_stdout
from pathlib import Path

fac_path = Path(sys.argv[1])
sys.path.insert(0, str(fac_path.parent))
spec = importlib.util.spec_from_loader("factory_cli", importlib.machinery.SourceFileLoader("factory_cli", str(fac_path)))
fac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fac)

fac.proc.project_policy = lambda conf: (_ for _ in ()).throw(PermissionError("permission denied"))
buf = io.StringIO()
with redirect_stdout(buf):
    fac.check("demo", as_json=True)
rows = json.loads(buf.getvalue())
row = next(r for r in rows if r["id"] == "policy-md")
assert row["ok"] is False and "permission denied" in row["fix"], row
"""
    with tempfile.TemporaryDirectory(prefix="i321-perm-") as d:
        _, conf, _, _, _, env = setup_repo(Path(d))
        (conf / "policy.md").write_text("1. Check tests.\n", encoding="utf-8")
        run_py(code_review, env, str(BIN / "run"))
        run_py(code_check, env, str(BIN / "factory"))


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
