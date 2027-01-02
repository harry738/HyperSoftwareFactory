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
             ({**ok, "stage_budget_usd": "1"}, "stage_budget_usd: give it as a positive number"),
             ({**ok, "quota_5h_pct": 0.5}, "quota_5h_pct: give it as a percentage from 1 to 100")]
    for project, problem in cases:
        found = proc.run_limits_problem(central, project)
        assert found and found.startswith(problem), (project, found)
    assert proc.run_limits_problem({"daily_budget_usd": -1}, {}) == "central daily_budget_usd: give it as a positive number"
    assert proc.run_limits_problem({"quota_7d_pct": 101}, {}) == "central quota_7d_pct: give it as a percentage from 1 to 100"
    # The one check onboarding and every run make covers both the container and the run limits.
    write(HOME / "config.json", {"containers": {"cpus": 1}, "stage_timeout_minutes": 30})
    assert "containers.cpus" in proc.containers_problem(HOME, {"containers": {"cpus": 2}, "stage_timeout_minutes": 30})
    assert "stage_timeout_minutes: 60 is above" in proc.containers_problem(HOME, {"stage_timeout_minutes": 60})
    assert proc.containers_problem(HOME, {"stage_timeout_minutes": 20}) is None


def test_a_run_records_each_policy_change_once_and_refuses_a_looser_project():
    write(HOME / "config.json", {"runner": "local", "stage_budget_usd": 3})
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
    central = {"stage_budget_usd": 5}
    write(HOME / "config.json", central)
    conf_data = {**json.loads((BIN.parent / "config.json").read_text(encoding="utf-8")), "repo": "x"}
    conf = HOME / "projects" / "eps" / "config.json"
    write(conf, conf_data)
    LOG.unlink(missing_ok=True)
    jobs = HOME / "work" / "eps" / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    code = ("import os, runpy, sys; sys.path.insert(0, os.path.dirname(sys.argv[1])); "
            "g = runpy.run_path(sys.argv[1], run_name='job_under_test'); "
            "g['log_event']({'id': '001-x', 'stage': 'build', 'round': 1, 'started': None}, 'spec')")
    # Even if FACTORY_POLICY in the environment is stale (e.g. config changed mid-run), job stamps the
    # policy id of the central and project config snapshot it actually loaded and decided with.
    env = {**os.environ, "FACTORY_PROJECT": "eps", "FACTORY_POLICY": "aaaaaaaaaaaa.bbbbbbbbbbbb", "FACTORY_GH": FAIL}
    subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(BIN / "job")], env=env, check=True)
    expected = f"{proc.policy_hash(central)[:12]}.{proc.policy_hash(conf_data)[:12]}"
    row = json.loads((jobs / "events.jsonl").read_text().splitlines()[-1])
    assert row["policy_id"] == expected and row["to"] == "build", (row, expected)
    # run sets it for every usage row from its single startup snapshot.
    assert 'POLICY = os.environ["FACTORY_POLICY"] = proc.record_policy(' in (BIN / "run").read_text(encoding="utf-8")
    assert '"policy_id": POLICY' in (BIN / "run").read_text(encoding="utf-8")


def test_central_job_budget_ceiling_constrains_existing_jobs():
    write(HOME / "config.json", {"job_budget_usd": 3})
    conf = {**json.loads((BIN.parent / "config.json").read_text(encoding="utf-8")), "repo": "x", "job_budget_usd": 3}
    write(HOME / "projects" / "zeta" / "config.json", conf)
    job_dir = HOME / "work" / "zeta" / "jobs" / "001-existing"
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "usage.jsonl").write_text(json.dumps({"agent": "intake", "cost_usd": 4.0}) + "\n", encoding="utf-8")
    code = ("import json, os, runpy, sys; sys.path.insert(0, os.path.dirname(sys.argv[1])); "
            "g = runpy.run_path(sys.argv[1], run_name='run_under_test'); "
            "print(json.dumps({"
            "  'higher': g['over_budget']({'id': '001-existing', 'budget_usd': 15}, 'builder'),"
            "  'none': g['over_budget']({'id': '001-existing', 'budget_usd': None}, 'builder'),"
            "  'lower': g['over_budget']({'id': '001-existing', 'budget_usd': 2}, 'builder'),"
            "}))")
    env = {**os.environ, "FACTORY_PROJECT": "zeta", "FACTORY_GH": FAIL, "FACTORY_CLAUDE": FAIL}
    res = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(BIN / "run")], env=env, capture_output=True, text=True, check=True)
    out = json.loads(res.stdout)
    assert out["higher"] and "spent $4.00 of its $3.00 budget" in out["higher"], out
    assert out["none"] and "spent $4.00 of its $3.00 budget" in out["none"], out
    assert out["lower"] and "spent $4.00 of its $2.00 budget" in out["lower"], out
    # With no central job_budget_usd cap, an existing job's stored $15 budget still permits $4 spent.
    write(HOME / "config.json", {})
    res2 = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(BIN / "run")], env=env, capture_output=True, text=True, check=True)
    out2 = json.loads(res2.stdout)
    assert out2["higher"] is None and out2["none"] is None, out2


def test_null_timeout_is_refused_by_central_limit_check_after_recording_policy():
    write(HOME / "config.json", {"stage_timeout_minutes": 30})
    write(HOME / "projects" / "eta" / "config.json", {"base_branch": "main", "stage_timeout_minutes": None})
    LOG.unlink(missing_ok=True)
    env = {**os.environ, "FACTORY_PROJECT": "eta", "FACTORY_GH": FAIL, "FACTORY_CLAUDE": FAIL}
    res = subprocess.run([sys.executable, "-X", "utf8", str(BIN / "run")], env=env, capture_output=True, text=True)
    out = res.stdout + res.stderr
    assert res.returncode != 0 and "stage_timeout_minutes: give it as a positive number" in out, out
    assert "TypeError" not in out, out
    assert len(rows()) == 2 and rows()[1]["after"]["stage_timeout_minutes"] is None, rows()


def test_record_policy_uses_passed_snapshots_and_rollback_is_serialised():
    import threading
    write(HOME / "config.json", {"stage_budget_usd": 1})
    proj = HOME / "projects" / "theta" / "config.json"
    write(proj, {"stage_budget_usd": 1})
    LOG.unlink(missing_ok=True)
    # Passed snapshots are hashed and recorded directly without re-reading disk.
    snap_c, snap_p = {"stage_budget_usd": 9}, {"stage_budget_usd": 4}
    pid = proc.record_policy(HOME, "theta", snap_c, snap_p)
    assert pid == f"{proc.policy_hash(snap_c)[:12]}.{proc.policy_hash(snap_p)[:12]}", pid
    assert rows()[0]["after"] == snap_c and rows()[1]["after"] == snap_p, rows()
    # Two concurrent rollbacks serialise cleanly: neither raises and the file matches the final row.
    write(proj, {"stage_budget_usd": 2})
    proc.record_policy(HOME, "theta")  # rev 3: project at 2
    write(proj, {"stage_budget_usd": 3})
    proc.record_policy(HOME, "theta")  # rev 4: project at 3
    errors = []
    def go(rev):
        try:
            proc.rollback_policy(HOME, rev)
        except Exception as e:
            errors.append(e)
    threads = [threading.Thread(target=go, args=(2,)), threading.Thread(target=go, args=(3,))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    final = [r for r in rows() if r["file"] == "projects/theta/config.json"]
    assert json.loads(proj.read_text(encoding="utf-8")) == final[-1]["after"], final[-2:]


def test_a_run_profile_is_validated_naming_the_bad_setting():
    ok = {"schedule": {"windows": [{"start_day": "fri", "start": "22:00", "end_day": "mon", "end": "05:00"}]},
          "tests": {"profile": "full", "flaky": "rerun-once-record-both"},
          "pr": {"rules": [], "draft": True, "one_job_one_pr": True, "max_open": 3},
          "merge": {"mode": "supervised", "ceiling": "LOW", "daily_cap": 0}}
    assert proc.profile_problem(ok) is None and proc.pr_rules_problem(ok["pr"]) is None
    assert proc.profile_problem({}) is None  # every block is optional
    window = ok["schedule"]["windows"][0]
    cases = [({"schedule": []}, "schedule: give it as an object"),
             ({"schedule": {"every": 5}}, "schedule.every: unknown setting"),
             ({"schedule": {"windows": {}}}, "schedule.windows: give them as a list"),
             ({"schedule": {"windows": [{**window, "start_day": "friday"}]}}, "schedule.windows[0].start_day: use one of mon"),
             ({"schedule": {"windows": [{**window, "end": "24:00"}]}}, "schedule.windows[0].end: give it as HH:MM"),
             ({"schedule": {"windows": [{**window, "tz": "UTC"}]}}, "schedule.windows[0]: give it as an object with exactly"),
             ({"schedule": {"windows": [{**window, "end_day": "fri", "end": "22:00"}]}}, "schedule.windows[0]: it starts when it ends"),
             ({"tests": {"profile": "quick"}}, 'tests.profile: use "full"'),
             ({"tests": {"flaky": "ignore"}}, "tests.flaky: use"),
             ({"tests": {"skip": True}}, "tests.skip: unknown setting"),
             ({"merge": None}, "merge: give it as an object"),
             ({"merge": {"mode": "full_auto"}}, "merge.mode: full_auto is not built yet"),
             ({"merge": {"mode": "auto"}}, 'merge.mode: use "supervised" or "unattended"'),
             ({"merge": {"mode": None}}, "merge.mode: use"),
             ({"merge": {"ceiling": "low"}}, "merge.ceiling: use"),
             ({"merge": {"daily_cap": -1}}, "merge.daily_cap: give it as a whole number from 0 to 100"),
             ({"merge": {"daily_cap": True}}, "merge.daily_cap: give it as a whole number"),
             ({"merge": {"daily_cap": 1.5}}, "merge.daily_cap: give it as a whole number"),
             ({"merge": {"unattended": True}}, "merge.unattended: unknown setting"),
             ({"tests": {"profile": ["full"]}}, 'tests.profile: use "full"'),  # a list or object is named, not a crash
             ({"merge": {"mode": {}}}, "merge.mode: use"),
             ({"merge": {"ceiling": []}}, "merge.ceiling: use")]
    for project, problem in cases:
        found = proc.profile_problem(project)
        assert found and found.startswith(problem), (project, found)
    for pr, problem in [({"draft": False}, "pr.draft: use true"), ({"one_job_one_pr": 1}, "pr.one_job_one_pr: use true"),
                        ({"max_open": 0}, "pr.max_open: give it as a whole number from 1 to 100"),
                        ({"max_open": "3"}, "pr.max_open: give it"), ({"max_opn": 3}, "pr: unknown key max_opn"),
                        ({"draft": [True]}, "pr.draft: use true"), ({"one_job_one_pr": {}}, "pr.one_job_one_pr: use true")]:
        found = proc.pr_rules_problem(pr)
        assert found and found.startswith(problem), (pr, found)
    # Onboarding and every run make the one check that covers the container and run limits, and the profile.
    write(HOME / "config.json", {})
    assert proc.containers_problem(HOME, {"merge": {"mode": "full_auto"}}).startswith("merge.mode: full_auto")
    assert proc.containers_problem(HOME, ok) is None


def test_a_merge_profile_only_tightens_unattended_merge():
    on, docker = {"unattended_merge": True, "evidence_gate": True}, {"runner": "docker"}
    assert proc.unattended_merge(on, docker) is True  # no profile: as before
    for config in [{}, {"unattended_merge": "true"}, {"unattended_merge": False, "merge": {"mode": "unattended"}},
                   {**on, "merge": {}},  # a merge block's mode defaults to supervised
                   {**on, "merge": {"mode": "supervised"}},
                   {**on, "merge": {"mode": "full_auto"}},
                   {**on, "merge": None}, {**on, "merge": "unattended"},
                   {**on, "merge": {"mode": "unattended", "ceiling": "BOGUS"}}]:  # invalid: a person merges
        assert proc.unattended_merge(config, docker) is False, config
    assert proc.unattended_merge({**on, "merge": {"mode": "unattended"}}, docker) is True


def test_unattended_merge_needs_the_docker_runner_and_the_evidence_gate():
    """Only runner docker with the evidence gate on may merge unattended; a missing or None runner is local."""
    on = {"unattended_merge": True, "merge": {"mode": "unattended"}}
    for central in ({"runner": "local"}, {"runner": "docker"}, {}, {"runner": None}, None):
        for gate in (True, False, None):
            config = {**on, "evidence_gate": gate} if gate is not None else on
            want = central == {"runner": "docker"} and gate is True
            assert proc.unattended_merge(config, central) is want, (central, gate)
            why = proc.merge_problem(config, central)
            assert (why is None) == want and (want or "runner" in why or "evidence gate" in why), (central, gate, why)
    assert "runner" in proc.merge_problem({**on, "evidence_gate": True}, {"runner": "local"})
    assert "evidence gate" in proc.merge_problem({**on, "evidence_gate": False}, {"runner": "docker"})


def test_a_run_refuses_an_invalid_run_profile_naming_the_setting():
    write(HOME / "config.json", {})
    write(HOME / "projects" / "iota" / "config.json", {"base_branch": "main", "schedule": {"windows": [{"start": "9"}]}})
    env = {**os.environ, "FACTORY_PROJECT": "iota", "FACTORY_GH": FAIL, "FACTORY_CLAUDE": FAIL}
    res = subprocess.run([sys.executable, "-X", "utf8", str(BIN / "run")], env=env, capture_output=True, text=True)
    out = res.stdout + res.stderr
    assert res.returncode != 0 and "schedule.windows[0]: give it as an object with exactly" in out, out
    assert "this run does not start" in out and "checkout:" not in out, out


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
