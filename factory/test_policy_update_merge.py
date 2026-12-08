"""The PR policy's `update` and `merge` actions (RM-007). `update` brings a BEHIND same-repo PR of a trusted author up
to its base with `gh pr update-branch`, once per head commit, and never touches a job's branch or a fork. `merge` runs
`job merge <job-id>` for a factory PR whose job is in merging, and only when unattended_merge is the JSON true (RM-002);
otherwise, and for a held or needs-human job, it writes a refused pr-policy row and runs nothing.

Run from anywhere: python factory/test_policy_update_merge.py
Uses stand-ins for gh and for factory/bin/job; needs no git, Docker, network or model.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="factory-policy-update-merge-test-"))
BIN = TMP / "factory" / "bin"  # a copy of the engine whose job is a recorder of its argv
shutil.copytree(SRC / "bin", BIN)
shutil.copy(SRC / "VERSION", BIN.parent / "VERSION")
HOME = TMP / "factory-home"
JOBS = HOME / "work" / "demo" / "jobs"
STATE = TMP / "gh.json"
STUB = TMP / "gh_stub.py"
CALLS = TMP / "job-calls.jsonl"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

(BIN / "job").write_text(f'''import json, sys
from pathlib import Path
with open({str(CALLS)!r}, "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
rec = Path({str(JOBS)!r}) / sys.argv[2] / "job.json"
job = json.loads(rec.read_text())
stage = "needs-human" if job.get("escalate") else "merged"  # job merge's fail() escalates and still exits 0
rec.write_text(json.dumps({{**job, "stage": stage}}))
print("escalated to needs-human" if job.get("escalate") else "merged")
''')
STUB.write_text('''import json, sys
state = json.load(open(sys.argv[1]))
args = sys.argv[2:]
if args[:2] == ["pr", "list"]:
    print(json.dumps(state["prs"]))
elif args[:2] == ["api", "user"]:
    print("operator")
elif args[:2] == ["pr", "update-branch"]:
    state.setdefault("updates", []).append(int(args[2]))
    json.dump(state, open(sys.argv[1], "w"))
else:
    sys.exit(1)
''')


def pr(n, branch, author="operator", fork=False, behind=True, head="a" * 40):
    return {"number": n, "headRefName": branch, "headRefOid": head, "isDraft": False, "isCrossRepository": fork,
            "labels": [], "author": {"login": author}, "statusCheckRollup": [],
            "mergeStateStatus": "BEHIND" if behind else "CLEAN"}


def job(job_id, **fields):
    (JOBS / job_id).mkdir(parents=True, exist_ok=True)
    (JOBS / job_id / "job.json").write_text(json.dumps({"id": job_id, "branch": f"factory/{job_id}", **fields}))


def policy(config, prs, fresh=True, central=None, env=None):
    if fresh:
        shutil.rmtree(HOME, ignore_errors=True)
        CALLS.unlink(missing_ok=True)
    project = HOME / "projects" / "demo"
    project.mkdir(parents=True, exist_ok=True)
    (project / "config.json").write_text(json.dumps(config))
    (HOME / "config.json").write_text(json.dumps(central or {}))
    (HOME / "work" / "demo" / "repo").mkdir(parents=True, exist_ok=True)
    JOBS.mkdir(parents=True, exist_ok=True)
    state = json.loads(STATE.read_text()) if not fresh and STATE.exists() else {}
    STATE.write_text(json.dumps({**state, "prs": prs}))
    gh = f'"{Path(sys.executable).as_posix()}" "{STUB.as_posix()}" "{STATE.as_posix()}"'
    res = subprocess.run([sys.executable, str(BIN / "policy")], capture_output=True, text=True,
                         env={**os.environ, "FACTORY_HOME": str(HOME), "FACTORY_PROJECT": "demo", "FACTORY_GH": gh, **(env or {})})
    return res


def events():
    f = JOBS / "events.jsonl"
    return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []


def job_calls():
    return [json.loads(line) for line in CALLS.read_text().splitlines()] if CALLS.exists() else []


UPDATE = {"pr": {"rules": [{"then": "update", "why": "keep it current"}]}}
MERGE = {"pr": {"rules": [{"if": {"factory": True}, "then": "merge", "why": "it passed"}]}}


def test_update_and_merge_validate_like_the_other_actions():
    for then in ("update", "merge"):
        assert proc.pr_rules_problem({"rules": [{"then": then, "why": "x"}]}) is None, then
        assert proc.pr_rules_problem({"rules": [{"then": then, "why": " "}]}) == "pr rule 1: why: give it a reason"
        assert proc.pr_rules_problem({"rules": [{"then": then, "why": "x", "label": "y"}]}) == "pr rule 1: label: unknown key"
    assert proc.pr_rules_problem({"rules": [{"then": "deploy", "why": "x"}]}) == "pr rule 1: then: unknown action deploy"
    res = policy({"pr": {"rules": [{"then": "update"}]}}, [])
    assert res.returncode == 2 and "pr rule 1: why: give it a reason" in res.stdout, res.stdout + res.stderr


def test_update_brings_a_behind_trusted_pr_up_once_per_head():
    prs = [pr(1, "feature/one"), pr(2, "feature/two", behind=False)]
    res = policy(UPDATE, prs)
    assert res.returncode == 0, res.stdout + res.stderr
    assert json.loads(STATE.read_text())["updates"] == [1], res.stdout
    assert json.loads((JOBS / "policy-updates.json").read_text()) == {"1": "a" * 40}
    assert [(e["pr"], e["action"], e["outcome"]) for e in events()] == [(1, "update", "done")], events()
    res = policy(UPDATE, prs, fresh=False)  # same head: not again
    assert json.loads(STATE.read_text())["updates"] == [1], res.stdout
    assert "updated once on this commit" in res.stdout and len(events()) == 1, res.stdout
    policy(UPDATE, [pr(1, "feature/one", head="b" * 40)], fresh=False)  # a new head may be updated again
    assert json.loads(STATE.read_text())["updates"] == [1, 1]
    policy(UPDATE, [], fresh=False)  # a closed PR is pruned
    assert not (JOBS / "policy-updates.json").exists()


def test_update_refuses_a_job_branch_a_fork_and_an_untrusted_author():
    policy(UPDATE, [])
    job("j1", stage="build")
    res = policy(UPDATE, [pr(1, "factory/j1"), pr(2, "feature/two", fork=True), pr(3, "feature/three", author="x")],
                 fresh=False)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "updates" not in json.loads(STATE.read_text()), res.stdout
    whys = {e["pr"]: (e["action"], e["outcome"], e["why"]) for e in events()}
    assert whys[1] == ("update", "refused", "the engine syncs a job's branch itself (job merge, job merge-main)"), whys
    assert whys[2] == ("update", "refused", "not a same-repo PR"), whys
    assert whys[3][:2] == ("update", "refused") and "trusted_logins" in whys[3][2], whys


def test_update_refuses_any_factory_branch_even_with_an_unreadable_job():
    policy(UPDATE, [])
    (JOBS / "j1").mkdir(parents=True)
    (JOBS / "j1" / "job.json").write_text("{not json")
    res = policy(UPDATE, [pr(1, "factory/j1"), pr(2, "factory/revert-j0")], fresh=False)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "updates" not in json.loads(STATE.read_text()), res.stdout
    rows = {e["pr"]: (e["outcome"], e["why"]) for e in events()}
    assert all(o == "refused" and "engine syncs" in w for o, w in rows.values()) and sorted(rows) == [1, 2], rows


def test_merge_is_refused_unless_unattended_merge_is_json_true():
    for value in ("missing", False, "true", 1):
        config = {**MERGE} if value == "missing" else {**MERGE, "unattended_merge": value}
        policy({}, [])
        job("j1", stage="merging")
        res = policy(config, [pr(1, "factory/j1")], fresh=False)
        assert res.returncode == 0, res.stdout + res.stderr
        assert job_calls() == [], (value, job_calls())
        [row] = events()
        assert (row["action"], row["outcome"]) == ("merge", "refused") and "unattended_merge" in row["why"], (value, row)
    policy({}, [])  # a merge block whose mode is not unattended also refuses
    job("j1", stage="merging")
    policy({**MERGE, "unattended_merge": True, "merge": {"mode": "supervised"}}, [pr(1, "factory/j1")], fresh=False)
    assert job_calls() == [] and events()[0]["outcome"] == "refused" and "unattended_merge" in events()[0]["why"]


def test_merge_is_refused_for_a_needs_human_or_held_job_and_a_non_factory_pr():
    config = {"pr": {"rules": [{"then": "merge", "why": "it passed"}]}, "unattended_merge": True}
    policy({}, [])
    job("j1", stage="needs-human")
    job("j2", stage="merging", held=True)
    res = policy(config, [pr(1, "factory/j1"), pr(2, "factory/j2"), pr(3, "feature/three"),
                          pr(4, "factory/j2", fork=True)], fresh=False)
    assert res.returncode == 0, res.stdout + res.stderr
    assert job_calls() == [], job_calls()
    rows = {e["pr"]: e for e in events()}
    assert sorted(rows) == [1, 2, 3, 4] and all(e["outcome"] == "refused" for e in rows.values()), rows
    assert "needs-human" in rows[1]["why"] and "held" in rows[2]["why"], rows
    assert "not a factory PR" in rows[3]["why"] and "not a factory PR" in rows[4]["why"], rows


def test_merge_runs_job_merge_once_when_unattended_and_merging():
    policy({}, [])
    job("j1", stage="merging")
    res = policy({**MERGE, "unattended_merge": True}, [pr(1, "factory/j1")], fresh=False)
    assert res.returncode == 0, res.stdout + res.stderr
    assert job_calls() == [["merge", "j1"]], job_calls()
    [row] = events()
    assert (row["type"], row["action"], row["outcome"]) == ("pr-policy", "merge", "done"), row
    assert not (JOBS / "claims" / "j1.json").exists(), "the claim is released after job merge"


def test_merge_that_exits_0_without_merging_is_failed():
    policy({}, [])
    job("j1", stage="merging", escalate=True)
    res = policy({**MERGE, "unattended_merge": True}, [pr(1, "factory/j1")], fresh=False)
    assert res.returncode == 0, res.stdout + res.stderr
    assert job_calls() == [["merge", "j1"]], job_calls()
    [row] = events()
    assert (row["action"], row["outcome"]) == ("merge", "failed") and "needs-human" in row["why"], row


def test_merge_is_refused_outside_the_schedule_on_docker_and_when_claimed():
    on = {**MERGE, "unattended_merge": True}
    window = {"windows": [{"start_day": "sat", "start": "22:00", "end_day": "sun", "end": "05:00"}]}
    cases = [({**on, "schedule": window}, None, {"FACTORY_NOW": "mon 12:00"}, "run windows"),
             (on, {"runner": "docker"}, None, "docker"),
             (on, None, None, "claimed by run-1-abc")]
    for config, central, env, why in cases:
        policy({}, [])
        job("j1", stage="merging")
        if why.startswith("claimed"):
            (JOBS / "claims").mkdir(parents=True)
            (JOBS / "claims" / "j1.json").write_text(json.dumps(
                {"job": "j1", "owner": "run-1-abc", "at": 0, "expires_at": 4e9}))
        res = policy(config, [pr(1, "factory/j1")], fresh=False, central=central, env=env)
        assert res.returncode == 0, res.stdout + res.stderr
        assert job_calls() == [], (why, job_calls())
        [row] = events()
        assert (row["action"], row["outcome"]) == ("merge", "refused") and why in row["why"], (why, row)
    policy({}, [])  # inside the window it merges
    job("j1", stage="merging")
    policy({**on, "schedule": window}, [pr(1, "factory/j1")], fresh=False, env={"FACTORY_NOW": "sat 23:00"})
    assert job_calls() == [["merge", "j1"]] and events()[0]["outcome"] == "done", events()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
