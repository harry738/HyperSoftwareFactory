"""Risk tiers (RM-013): config.json `risk_tiers` is checked by proc.risk_tiers_problem, and a branch that changes
a tier 1 path fails the gate as a protected path does, and a tier 2 path is an always-stop (a person merges).
An invalid block fails the gate and the merge closed.

Run from anywhere: python factory/test_risk_tiers.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc


def test_risk_tiers_problem():
    ok = proc.risk_tiers_problem
    assert ok(None) is None, "a missing block is valid: no tier 1 paths"
    assert ok({}) is None and ok({"1": [], "2": [], "3": []}) is None
    assert ok({"1": ["src/billing/*"], "3": ["docs/*"]}) is None
    assert ok([]) == "risk_tiers: give it as an object"
    assert ok({"4": []}) == "risk_tiers: 4: use the tiers 1, 2 and 3"
    assert ok({"1": "src/*"}) == "risk_tiers: 1: give it as a list of path patterns"
    assert ok({"1": ["src/*", 3]}) == "risk_tiers: 1: give it as a list of path patterns"
    assert ok({"2": [""]}) == "risk_tiers: 2: give it as a list of path patterns"


def test_the_readiness_row_says_whether_paths_are_mapped_to_tiers():
    import setup
    row = setup.tiers_row
    for config in ({}, {"risk_tiers": {"1": [], "2": [], "3": []}}):
        r = row(config)
        assert r["id"] == "risk-tiers" and r["ok"] is False and "map paths to tiers" in r["fix"], r
    r = row({"risk_tiers": {"1": ["src/billing/*"], "3": ["docs/*", "*.md"]}})
    assert r == {"id": "risk-tiers", "ok": True, "what": "risk tiers (patterns per tier 1: 1, 2: 0, 3: 2)", "fix": ""}, r
    for tiers, problem in (({"1": "src/*"}, "risk_tiers: 1: give it as a list of path patterns"),
                           ({"1": None}, "risk_tiers: 1: give it as a list of path patterns"),
                           ({"1": 5}, "risk_tiers: 1: give it as a list of path patterns"),
                           (["src/*"], "risk_tiers: give it as an object"), ("x", "risk_tiers: give it as an object")):
        r = row({"risk_tiers": tiers})  # an invalid shape is reported, not a crash
        assert r == {"id": "risk-tiers", "ok": False, "what": "risk tiers", "fix": problem}, (tiers, r)
    template = json.loads((BIN.parent / "config.json").read_text(encoding="utf-8"))
    assert template["risk_tiers"] == {"1": [], "2": [], "3": []}, "onboarding writes the empty tiers to fill in"


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res


def gate_on(tmp, changed, tiers):
    """Run the gate on a branch that adds `changed`, with `tiers` as config.json risk_tiers. (exit code, checks.md)."""
    home, bare, clone = tmp / "home", tmp / "origin.git", tmp / "clone"
    conf, jobs = home / "projects" / "demo", home / "work" / "demo" / "jobs"
    (jobs / "j1" / "round-1").mkdir(parents=True)
    conf.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True, stdout=subprocess.PIPE)
    (clone / "README.md").write_text("hello\n")
    git(clone, "add", "README.md")
    git(clone, "commit", "-q", "-m", "init")
    git(clone, "push", "-q", "origin", "HEAD:main")
    git(clone, "checkout", "-q", "-b", "job")
    target = clone / changed
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x\n")
    git(clone, "add", changed)
    git(clone, "commit", "-q", "-m", "change")
    config = {"base_branch": "main", "protected_paths": ["AGENTS.md"]}
    if tiers is not None:
        config["risk_tiers"] = tiers
    (conf / "config.json").write_text(json.dumps(config))
    (conf / "checks.sh").write_text("exit 0\n", newline="\n")
    (jobs / "j1" / "job.json").write_text(json.dumps({"id": "j1", "worktree": str(clone), "round": 1, "branch": "job"}))
    env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8"}
    res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True)
    checks = jobs / "j1" / "round-1" / "checks.md"
    return res.returncode, checks.read_text() if checks.exists() else res.stdout + res.stderr


def test_a_tier_1_path_fails_the_gate_as_a_protected_path_does():
    tiers = {"1": ["src/billing/*"], "2": ["src/*"], "3": ["docs/*"]}
    with tempfile.TemporaryDirectory(prefix="tiers-") as d:
        code, checks = gate_on(Path(d), "src/billing/charge.py", tiers)
    assert code == 1 and checks.startswith("GATE: FAIL"), checks
    assert "A src/billing/charge.py" in checks.split("## Protected paths", 1)[1], checks
    for path in ("src/app.py", "docs/a.md"):  # tiers 2 and 3 pass the gate
        with tempfile.TemporaryDirectory(prefix="tiers-") as d:
            code, checks = gate_on(Path(d), path, tiers)
        assert code == 0 and checks.startswith("GATE: PASS"), checks
    with tempfile.TemporaryDirectory(prefix="tiers-") as d:  # without the key, the protected paths alone
        code, checks = gate_on(Path(d), "src/billing/charge.py", None)
    assert code == 0 and checks.startswith("GATE: PASS"), checks


def test_a_tier_1_path_git_would_quote_still_fails_the_gate():
    """git quotes a path with a quote or non-ASCII byte unless -z: `".github/x\\303\\251.yml"` matched no pattern."""
    for path in ("src/billing/café.py", "src/billing/a b.py"):
        with tempfile.TemporaryDirectory(prefix="tiers-") as d:
            code, checks = gate_on(Path(d), path, {"1": ["src/billing/*"]})
        assert code == 1 and "A src/billing/" in checks.split("## Protected paths", 1)[1], checks


def test_an_invalid_risk_tiers_block_fails_the_gate_closed():
    with tempfile.TemporaryDirectory(prefix="tiers-") as d:
        code, out = gate_on(Path(d), "src/app.py", {"1": "src/*"})
    assert code == 2 and "risk_tiers: 1: give it as a list of path patterns" in out, out


def load_job(tmp):
    """factory/bin/job imported as a module, against a home that holds the template config.json."""
    import importlib.machinery
    import importlib.util
    conf = tmp / "projects" / "demo"
    conf.mkdir(parents=True)
    (conf / "config.json").write_text((BIN.parent / "config.json").read_text(encoding="utf-8"), encoding="utf-8")
    os.environ.update(FACTORY_HOME=str(tmp), FACTORY_PROJECT="demo")
    proc.setup = lambda: None  # no Windows UTF-8 re-exec of this test script
    loader = importlib.machinery.SourceFileLoader("job", str(BIN / "job"))
    job = importlib.util.module_from_spec(importlib.util.spec_from_loader("job", loader))
    loader.exec_module(job)
    return job


def test_a_tier_2_path_is_an_always_stop():
    with tempfile.TemporaryDirectory(prefix="tiers-") as d:
        job = load_job(Path(d))
        job.gh_json = lambda *a: {"labels": []}
        job.changed_files = lambda j: ["src/app.py", "docs/a.md"]
        stop = lambda tiers: (job.CONFIG.__setitem__("risk_tiers", tiers), job.always_stop({"issue": 640}))[1]
        assert stop({"1": [], "2": ["src/*"], "3": ["docs/*"]}) == ["it changes risk tier 2 paths: src/app.py"]
        assert stop({"1": [], "2": [], "3": ["docs/*", "src/*"]}) == [], "tier 3 changes nothing"
        assert stop(None) == []
        assert stop({"2": "src/*"}) == ["config.json risk_tiers: 2: give it as a list of path patterns"]


def test_a_file_renamed_out_of_a_tier_2_path_is_an_always_stop():
    """changed_files lists both paths of a rename, as the gate's protected_changes checks both."""
    with tempfile.TemporaryDirectory(prefix="tiers-") as d:
        tmp = Path(d)
        job = load_job(tmp / "home")
        bare, clone = tmp / "origin.git", tmp / "clone"
        subprocess.run(["git", "init", "-q", "--bare", "-b", job.BASE, str(bare)], check=True)
        subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True, stdout=subprocess.PIPE)
        (clone / "billing").mkdir()
        (clone / "billing" / "charge.py").write_text("".join(f"line {i}\n" for i in range(20)))
        git(clone, "add", ".")
        git(clone, "commit", "-q", "-m", "init")
        git(clone, "push", "-q", "origin", f"HEAD:{job.BASE}")
        git(clone, "checkout", "-q", "-b", "job")
        (clone / "util").mkdir()
        git(clone, "mv", "billing/charge.py", "util/charge.py")
        with open(clone / "util" / "charge.py", "a") as f:
            f.write("edited\n")
        git(clone, "commit", "-q", "-am", "move")
        job.gh_json = lambda *a: {"labels": []}
        job.CONFIG["risk_tiers"] = {"1": [], "2": ["billing/*"], "3": []}
        assert job.always_stop({"issue": 640, "worktree": str(clone)}) == [
            "it changes risk tier 2 paths: billing/charge.py"]
        # A path with a space comes back whole: split() made "release" and "settings.json" of it.
        (clone / "release settings.json").write_text("{}\n")
        git(clone, "add", ".")
        git(clone, "commit", "-q", "-m", "space")
        job.CONFIG["risk_tiers"] = {"1": [], "2": ["release settings.json"], "3": []}
        assert job.always_stop({"issue": 640, "worktree": str(clone)}) == [
            "it changes risk tier 2 paths: release settings.json"]


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
