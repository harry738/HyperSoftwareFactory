"""`pr.max_open` (RM-015): factory/bin/capacity holds new jobs while a project has its open-PR limit.

Run from anywhere: python factory/test_max_open.py
Needs no network or gh: FACTORY_GH is a stand-in that prints prs.json, or fails when it is missing.
"""

import json
import os
import shlex
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="factory-max-open-test-"))
JOBS, PRS = TMP / "jobs", TMP / "prs.json"
(TMP / "gh.py").write_text("import sys, pathlib\np = pathlib.Path(sys.argv[0]).with_name('prs.json')\n"
                           "sys.exit('gh: no network') if not p.exists() else print(p.read_text())\n")
os.environ["FACTORY_GH"] = shlex.join([Path(sys.executable).as_posix(), (TMP / "gh.py").as_posix()])
sys.path.insert(0, str(ROOT / "factory" / "bin"))
import capacity  # noqa: E402

for n in (1, 2):
    (JOBS / f"job{n}").mkdir(parents=True)
    (JOBS / f"job{n}" / "job.json").write_text(json.dumps({"branch": f"factory/job{n}"}))
CAP = {"pr": {"max_open": 2}}


def prs(*branches, fork=False):
    PRS.write_text(json.dumps([{"number": k, "headRefName": b, "isCrossRepository": fork}
                               for k, b in enumerate(branches, 1)]))


def events():
    f = JOBS / "events.jsonl"
    return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []


def test_under_the_limit_a_job_starts():
    prs("factory/job1")
    assert capacity.may_start(CAP, TMP, JOBS) == (True, "")
    assert capacity.held(CAP, TMP, JOBS, "7") is None and not events()


def test_at_the_limit_none_starts_and_the_event_is_logged():
    prs("factory/job1", "factory/job2")
    why = capacity.held(CAP, TMP, JOBS, "7")
    assert why == "run: 2 open factory PRs, pr.max_open is 2: no new job", why
    row = events()[-1]
    assert row["type"] == "pr-max-open" and row["issue"] == 7 and row["why"] == why and row["hsf"], row


def test_non_job_branches_are_not_counted():
    prs("factory/job1", "feature/by-hand", "factory/unknown")
    assert capacity.may_start(CAP, TMP, JOBS)[0]
    prs("factory/job1", "factory/job2", fork=True)  # a fork can name its branch like a job's
    assert capacity.may_start(CAP, TMP, JOBS)[0]


def test_a_gh_failure_starts_none():
    PRS.unlink(missing_ok=True)
    ok, why = capacity.may_start(CAP, TMP, JOBS)
    assert not ok and "could not list open PRs: gh: no network" in why and why.endswith("no new job"), why


def test_no_key_means_unchanged_behaviour():
    PRS.unlink(missing_ok=True)  # gh would fail: it is never called
    for config in ({}, {"pr": {"rules": []}}, {"pr": None}):
        assert capacity.may_start(config, TMP, JOBS) == (True, "")


def test_run_asks_before_each_new_job():
    run = (ROOT / "factory" / "bin" / "run").read_text()
    take = run[run.index("def take("):run.index("def work(")]  # every new job, paired or not, goes through take()
    ask = take.index('full[0] = full[0] or capacity.held(CONFIG, REPO, JOBS, issue)')
    assert ask < take.index('job("create", issue)'), "the limit is checked before the job is created"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
