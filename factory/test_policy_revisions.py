"""Policy revisions and the tighten-only run limits: every run records a change to $FACTORY_HOME/config.json or the
project's config.json as a new row of $FACTORY_HOME/policy-revisions.jsonl, `factory config rollback` writes an old
revision back as a new row, a project looser than a central budget, time or turn limit is refused naming the setting,
and a job's rows carry the policy id it ran under.

Run from anywhere: python factory/test_policy_revisions.py
Needs git. Uses stand-ins for gh and claude; needs no Docker, network or model.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-policy-test-"))
HOME = TMP / "factory-home"
FAIL = f"{Path(sys.executable).as_posix()} -c \"import sys; sys.exit(1)\""  # gh and claude: nothing works, nothing runs
os.environ["FACTORY_HOME"] = str(HOME)
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

LOG = HOME / proc.POLICY_REVISIONS


def write(path, data, indent=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=indent), encoding="utf-8")


def rows():
    return proc.policy_revisions(HOME)


def factory(*args):
    res = subprocess.run([sys.executable, str(BIN / "factory"), *args], capture_output=True, text=True,
                         env={**os.environ, "FACTORY_GH": FAIL, "FACTORY_CLAUDE": FAIL})
    return res.returncode, res.stdout + res.stderr


def test_a_project_looser_than_a_central_run_limit_is_refused_naming_the_setting():
    central = {"stage_budget_usd": 3, "stage_max_turns": 100, "quota_5h_pct": 40}
    ok = {"stage_budget_usd": 2.5, "stage_max_turns": 100, "quota_5h_pct": 10, "job_budget_usd": 999}
    assert proc.run_limits_problem(central, ok) is None  # at or below, and job_budget_usd is the project's own choice
    assert proc.run_limits_problem({}, {"stage_budget_usd": 1000}) is None  # the centre caps nothing it leaves out
    cases = [({**ok, "stage_budget_usd": 5}, "stage_budget_usd: 5 is above the central limit of 3"),
             ({**ok, "stage_max_turns": 101}, "stage_max_turns: 101 is above"),
             ({**ok, "quota_5h_pct": 41}, "quota_5h_pct: 41 is above"),
             ({k: v for k, v in ok.items() if k != "stage_max_turns"}, "stage_max_turns: not set"),
             ({**ok, "stage_budget_usd": None}, "stage_budget_usd: give it as a positive number"),
             ({**ok, "stage_budget_usd": True}, "stage_budget_usd: give it as a positive number"),
             ({**ok, "stage_budget_usd": 0}, "stage_budget_usd: give it as a positive number"),
             ({**ok, "stage_budget_usd": "1"}, "stage_budget_usd: give it as a positive number")]
    for project, problem in cases:
        found = proc.run_limits_problem(central, project)
        assert found and found.startswith(problem), (project, found)
    assert proc.run_limits_problem({"daily_budget_usd": -1}, {}) == "central daily_budget_usd: give it as a positive number"
    # The one check onboarding and every run make covers both the container and the run limits.
    write(HOME / "config.json", {"containers": {"cpus": 1}, "stage_timeout_minutes": 30})
    assert "containers.cpus" in proc.containers_problem(HOME, {"containers": {"cpus": 2}, "stage_timeout_minutes": 30})
    assert "stage_timeout_minutes: 60 is above" in proc.containers_problem(HOME, {"stage_timeout_minutes": 60})
    assert proc.containers_problem(HOME, {"stage_timeout_minutes": 20}) is None


def test_a_run_records_each_policy_change_once_and_refuses_a_looser_project():
    write(HOME / "config.json", {"stage_budget_usd": 3})
    write(HOME / "projects" / "gamma" / "config.json", {"base_branch": "main", "stage_budget_usd": 5})
    LOG.unlink(missing_ok=True)
    env = {**os.environ, "FACTORY_PROJECT": "gamma", "FACTORY_GH": FAIL, "FACTORY_CLAUDE": FAIL}
    res = subprocess.run([sys.executable, str(BIN / "run")], capture_output=True, text=True, env=env)
    out = res.stdout + res.stderr
    assert res.returncode != 0 and "stage_budget_usd: 5 is above the central limit of 3" in out, out
    assert "checkout:" not in out, "nothing may run before the check"
    first = rows()  # the refused policy is still on record
    assert [(r["rev"], r["file"], r["before"]) for r in first] == [
        (1, "config.json", None), (2, "projects/gamma/config.json", None)], first
    assert first[1]["after"] == {"base_branch": "main", "stage_budget_usd": 5}
    assert first[1]["hash"] == proc.policy_hash(first[1]["after"]) and first[1]["changed"] == ["base_branch", "stage_budget_usd"]
    # The same policy again, even reformatted with its keys reordered, adds no row and keeps its id.
    policy = proc.record_policy(HOME, "gamma")
    write(HOME / "projects" / "gamma" / "config.json", {"stage_budget_usd": 5, "base_branch": "main"}, indent=4)
    assert proc.record_policy(HOME, "gamma") == policy == f"{first[0]['hash'][:12]}.{first[1]['hash'][:12]}"
    assert rows() == first
    # The operator tightens the project: one new row, with the content before and after and the keys that changed.
    write(HOME / "projects" / "gamma" / "config.json", {"base_branch": "main", "stage_budget_usd": 2, "concurrency": 1})
    res = subprocess.run([sys.executable, str(BIN / "run")], capture_output=True, text=True, env=env)
    assert "stage_budget_usd" not in res.stdout + res.stderr, res.stdout + res.stderr
    now = rows()
    assert now[:2] == first and len(now) == 3, now
    assert now[2]["rev"] == 3 and now[2]["before"] == first[1]["after"]
    assert now[2]["changed"] == ["concurrency", "stage_budget_usd"], now[2]


def test_rollback_writes_an_old_revision_back_as_a_new_one_and_keeps_history():
    write(HOME / "config.json", {})
    project = HOME / "projects" / "delta" / "config.json"
    write(project, {"stage_budget_usd": 5})
    LOG.unlink(missing_ok=True)
    proc.record_policy(HOME, "delta")  # rev 1 central, rev 2 the project at 5
    write(project, {"stage_budget_usd": 1})
    proc.record_policy(HOME, "delta")  # rev 3: at 1
    write(project, {"stage_budget_usd": 2})  # a hand edit no run has seen yet
    before = rows()
    code, out = factory("config", "rollback", "2")
    assert code == 0 and "revision 2 again" in out, out
    assert json.loads(project.read_text(encoding="utf-8")) == {"stage_budget_usd": 5}
    now = rows()
    assert now[:3] == before, "history is never rewritten"
    assert [(r["rev"], r["after"], r.get("rollback")) for r in now[3:]] == [
        (4, {"stage_budget_usd": 2}, None), (5, {"stage_budget_usd": 5}, 2)], now[3:]  # the hand edit first
    assert now[4]["before"] == {"stage_budget_usd": 2} and now[4]["hash"] == now[1]["hash"]
    code, out = factory("config", "history")
    assert code == 0 and len(out.splitlines()) == 5 and "(rollback to 2)" in out.splitlines()[-1], out
    code, out = factory("config", "rollback", "99")
    assert code != 0 and "no policy revision 99" in out and len(rows()) == 5, out
    code, out = factory("config", "rollback", "x")
    assert code != 0 and len(rows()) == 5, out
    # A row naming any other file, here outside the home, is refused and nothing is written.
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**now[4], "rev": 6, "file": "../x"}) + "\n")
    code, out = factory("config", "rollback", "6")
    assert code != 0 and "'../x', not config.json" in out and len(rows()) == 6 and not (HOME.parent / "x").exists(), out


def test_a_jobs_events_carry_the_policy_id_it_ran_under():
    conf = HOME / "projects" / "eps" / "config.json"
    write(conf, {**json.loads((BIN.parent / "config.json").read_text(encoding="utf-8")), "repo": "x"})
    jobs = HOME / "work" / "eps" / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    code = ("import os, runpy, sys; sys.path.insert(0, os.path.dirname(sys.argv[1])); "
            "g = runpy.run_path(sys.argv[1], run_name='job_under_test'); "
            "g['log_event']({'id': '001-x', 'stage': 'build', 'round': 1, 'started': None}, 'spec')")
    env = {**os.environ, "FACTORY_PROJECT": "eps", "FACTORY_POLICY": "aaaaaaaaaaaa.bbbbbbbbbbbb", "FACTORY_GH": FAIL}
    subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(BIN / "job")], env=env, check=True)
    row = json.loads((jobs / "events.jsonl").read_text().splitlines()[-1])
    assert row["policy_id"] == "aaaaaaaaaaaa.bbbbbbbbbbbb" and row["to"] == "build", row
    # run sets it for every job command; test_run.py reads it back from a real usage.jsonl row.
    assert 'POLICY = os.environ["FACTORY_POLICY"] = proc.record_policy(' in (BIN / "run").read_text(encoding="utf-8")


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
