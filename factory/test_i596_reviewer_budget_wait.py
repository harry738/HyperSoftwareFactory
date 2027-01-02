"""Issue #596 (RM-004): a parallel reviewer refused for the job's budget while the job's own reservations are open
waits for them instead of stopping the job; the security reviewer reserves first; a budget stop in review names
every reviewer that did not run.

Run from anywhere: python factory/test_i596_reviewer_budget_wait.py
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "bin"))
import test_run as e2e  # noqa: E402

# The model process: it takes a moment, so the reviewers hold their reservations at once, and costs $1.
STAND_IN = r'''import json, sys, time
time.sleep(1)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done", "total_cost_usd": 1.0,
                  "session_id": "s-596"}))
'''
run = None
REFUSED, SAVED, STOPS = [], [], []  # (agent, why) of every budget_room try; the job's holds at each save; stop() calls
CAPS = {}  # reservation id -> (job, dollars): every cost cap an attempt got


def load():
    """factory/bin/run as a module, on the demo project, with the $1 stand-in and its budget calls recorded."""
    global run
    os.environ.update(FACTORY_HOME=str(e2e.HOME), FACTORY_PROJECT="demo")
    loader = importlib.machinery.SourceFileLoader("run", str(HERE / "bin" / "run"))
    run = importlib.util.module_from_spec(importlib.util.spec_from_loader("run", loader))
    loader.exec_module(run)
    (e2e.TMP / "claude596.py").write_text(STAND_IN, encoding="utf-8")
    run.CLAUDE = [sys.executable, str(e2e.TMP / "claude596.py")]
    run.RESERVE_WAIT = 0.2
    room, save = run.budget_room, run.save

    def budget_room(j, agent, held):
        why, usd = room(j, agent, held)
        REFUSED.append((j["id"], agent, why, time.monotonic()))
        return why, usd

    def recorded_save(held):
        SAVED.append({k: round(sum(r["usd"] for r in held.values() if r["job"] == k), 2) for k in {r["job"] for r in held.values()}})
        CAPS.update({k: (r["job"], r["usd"]) for k, r in held.items()})
        save(held)
    run.budget_room, run.save = budget_room, recorded_save
    run.stop = lambda j, why: STOPS.append((j["id"], why)) or False  # a synthetic job: no job state to write


def a_job(job_id, budget, spent, reviewers=("code", "ux", "ui", "security")):
    d = run.JOBS / job_id
    d.mkdir(parents=True, exist_ok=True)
    row = {"agent": "builder", "round": 1, "ok": True, "cost_usd": spent, "day": "2000-01-01"}
    (d / "usage.jsonl").write_text(json.dumps(row) + "\n" if spent else "")
    return {"id": job_id, "issue": 596, "round": 1, "branch": f"factory/{job_id}", "worktree": str(e2e.TMP / "none"),
            "budget_usd": budget, "agents": {"reviewers": {r: "opus" for r in reviewers}}}


def holds():
    return json.loads(run.RESERVATIONS.read_text()) if run.RESERVATIONS.exists() else {}


def hold(j, usd, age=0):
    held = holds()
    held[f"h-{j['id']}-{len(held)}"] = {"job": j["id"], "agent": "reviewer-x", "usd": usd, "at": time.time() - age, "lab": "claude"}
    run.RESERVATIONS.write_text(json.dumps(held), encoding="utf-8")


def reviewers_of(j, delay=None):
    """review()'s own pool, with the real run_agent for each reviewer; `delay` starts that reviewer late."""
    def one(r, **turn):
        if r == delay:
            time.sleep(1)
        return run.run_agent(j, f"reviewer-{r}", "Review round 1.", model="opus", tools=["Read"], allow=["Read"], **turn)
    return run.run_reviewers(j, list(j["agents"]["reviewers"]), one, together=True)


def test_four_parallel_reviewers_fit_a_15_dollar_budget_by_waiting():
    run.STAGE_BUDGET, run.DAILY_BUDGET, run.CENTRAL_JOB_BUDGET = 5, None, None
    j = a_job("596-wait", 15, 2)
    del SAVED[:], STOPS[:]
    assert reviewers_of(j) is True and not STOPS, STOPS
    rows = [json.loads(line) for line in (run.JOBS / j["id"] / "usage.jsonl").read_text().splitlines()][1:]
    assert sorted(r["agent"] for r in rows) == ["reviewer-code", "reviewer-security", "reviewer-ui", "reviewer-ux"], rows
    assert all(r["cost_usd"] == 1.0 for r in rows), rows
    assert any(a.startswith("reviewer-") and why for i, a, why, _ in REFUSED if i == j["id"]), "no reviewer waited"
    assert max(s.get(j["id"], 0) for s in SAVED) <= 13, SAVED  # $15 less the $2 spent, never more
    assert not [r for r in holds().values() if r["job"] == j["id"]], holds()


def all_finish(j):
    """The dollars each reviewer of the job started with, once all of them ran and nothing stopped the job."""
    del STOPS[:]
    assert reviewers_of(j) is True and not STOPS, STOPS
    caps = [usd for job, usd in CAPS.values() if job == j["id"]]
    assert len(caps) == len(j["agents"]["reviewers"]), caps
    return caps


def test_no_parallel_reviewer_starts_on_the_cents_the_others_leave():
    """Two reviewers held $10 of a $15 budget with $4.99 spent: a third got the last $0.01 as its cap, which stopped
    the job. The same with $0.50 of the day left, and with a stage budget under the minimum."""
    run.STAGE_BUDGET, run.DAILY_BUDGET, run.CENTRAL_JOB_BUDGET = 5, None, None
    caps = all_finish(a_job("596-cents", 15, 4.99))
    assert min(caps) >= 1, caps
    run.DAILY_BUDGET = run.spent_today() + 10.5
    caps = all_finish(a_job("596-day", 100, 0, ("code", "ux", "security")))
    assert min(caps) >= 1, caps
    run.STAGE_BUDGET, run.DAILY_BUDGET = 0.5, None
    assert all_finish(a_job("596-small-stage", 100, 0)) == [0.5] * 4


def test_the_last_cents_are_used_once_no_other_reviewer_holds_any():
    run.STAGE_BUDGET, run.DAILY_BUDGET, run.CENTRAL_JOB_BUDGET = 5, None, None
    j = a_job("596-last", 15, 14.5)
    rid, usd = run.reserve(j, "reviewer-code", wait=True)
    assert rid and usd == 0.5, (rid, usd)
    run.release(rid)
    j = a_job("596-other-stage", 15, 9.2)
    hold(j, 5)  # a stage that does not wait still starts on what is left
    rid, usd = run.reserve(j, "approver")
    assert rid and usd == 0.8, (rid, usd)
    run.release(rid)


def test_security_reserves_before_every_other_reviewer():
    run.STAGE_BUDGET, run.DAILY_BUDGET, run.CENTRAL_JOB_BUDGET = 5, None, None
    j = a_job("596-first", 100, 0)
    del REFUSED[:]
    assert reviewers_of(j, delay="security") is True  # its thread starts a second after the others
    tries = [a for i, a, _, _ in REFUSED if i == j["id"]]
    assert tries[0] == "reviewer-security" and len(set(tries)) == 4, tries


def test_a_hold_past_its_life_keeps_no_reviewer_waiting():
    run.STAGE_BUDGET, run.DAILY_BUDGET, run.CENTRAL_JOB_BUDGET = 5, None, None
    j = a_job("596-stale", 5, 5)
    hold(j, 5, age=run.RESERVATION_LIFE + 60)
    start = time.monotonic()
    rid, why = run.reserve(j, "reviewer-code", wait=True)
    assert rid is None and why.startswith("The job has spent $5.00 of its $5.00 budget"), why
    hold(j, 5, age=run.RESERVATION_LIFE - 2)  # counts now, and ages out while the reviewer waits
    rid, why = run.reserve(j, "reviewer-code", wait=True)
    assert rid is None and "holds" not in why and time.monotonic() - start < 30, (why, time.monotonic() - start)


def test_a_lost_claim_ends_the_wait_without_a_stop():
    run.STAGE_BUDGET, run.DAILY_BUDGET, run.CENTRAL_JOB_BUDGET = 5, None, None
    j = a_job("596-lost", 5, 0)
    hold(j, 5)
    run.LOST[j["id"]] = threading.Event()
    run.LOST[j["id"]].set()
    try:
        assert run.reserve(j, "reviewer-code", wait=True) == (None, None)
    finally:
        run.LOST.pop(j["id"])


def test_reserve_and_other_stages_still_refuse_at_once():
    run.STAGE_BUDGET, run.DAILY_BUDGET, run.CENTRAL_JOB_BUDGET = 5, None, None
    j = a_job("596-once", 5, 0)
    hold(j, 5)
    start = time.monotonic()
    rid, why = run.reserve(j, "reviewer-code")
    assert rid is None and why == "The job has spent $0.00 and holds $5.00 for stages running now of its $5.00 budget, before the reviewer-code stage.", why
    del STOPS[:]
    for agent in ("intake", "spec-writer", "holdout", "builder", "approver", "council-seat"):
        assert run.run_agent(j, agent, "") is False
    assert [w for _, w in STOPS] == [f"The job has spent $0.00 and holds $5.00 for stages running now of its $5.00 budget, before the {a} stage."
                                     for a in ("intake", "spec-writer", "holdout", "builder", "approver", "council-seat")], STOPS
    assert time.monotonic() - start < 10


def test_a_quota_reading_over_the_threshold_while_waiting_starts_no_model_call():
    run.STAGE_BUDGET, run.DAILY_BUDGET, run.CENTRAL_JOB_BUDGET = 5, None, None
    j = a_job("596-quota", 5, 0)
    hold(j, 5)
    started, watch, out, quota = [], run.watch, [], run.QUOTA_FILE
    run.QUOTA_FILE = e2e.TMP / "quota596.json"
    run.watch = lambda job_id, *a, **k: started.append(job_id) or watch(job_id, *a, **k)
    del STOPS[:]

    def waiting():
        try:
            out.append(run.run_agent(j, "reviewer-code", "Review round 1.", model="opus", tools=["Read"], allow=["Read"],
                                     refused={}))
        except run.Halt as e:
            out.append(e)
    t = threading.Thread(target=waiting)
    try:
        t.start()
        time.sleep(1)  # it is waiting for the job's own hold
        reset = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
        run.QUOTA_FILE.write_text(json.dumps({"5h": {"utilization": 0.99, "reset_at": reset}}), encoding="utf-8")
        run.RESERVATIONS.write_text(json.dumps({k: r for k, r in holds().items() if r["job"] != j["id"]}))  # it settles
        t.join(30)
    finally:
        run.watch = watch
        run.QUOTA_FILE.unlink(missing_ok=True)
        run.QUOTA_FILE = quota
    assert len(out) == 1 and isinstance(out[0], run.Halt) and "5h window" in str(out[0]), out
    assert j["id"] not in started and not STOPS, (started, STOPS)  # no model call, and the job stays in review
    assert not [r for r in holds().values() if r["job"] == j["id"]], holds()


def test_a_review_with_no_room_stops_once_naming_every_reviewer():
    """End to end: the job's budget is spent when review starts and nothing is held."""
    e2e.config(job_budget_usd=SPENT_BEFORE_REVIEW)
    e2e.label(59)
    res = e2e.factory("run", "demo", FAKE_TOUCH="package.json")  # code and security review it
    assert res.returncode == 0, res.stdout + res.stderr
    j = e2e.job_for_issue(59)
    assert j["stage"] == "needs-human" and j["stopped_in"] == "review", j
    decision = (e2e.JOBS / j["id"] / "decision.md").read_text()
    want = "Review incomplete: reviewer-code, reviewer-security did not run. The job has spent"
    assert want in decision, decision
    prs = [p for p in e2e.gh_state()["prs"] if p["head"] == j["branch"]]
    assert want in prs[-1]["comments"][-1]["body"], prs[-1]["comments"][-1]
    assert not [c for c in e2e.calls() if c["agent"].startswith("reviewer") and "Issue: #59." in " ".join(c["args"])]


SPENT_BEFORE_REVIEW = 0.03  # intake, spec-writer and builder at the stand-in's $0.01 each


if __name__ == "__main__":
    e2e.set_up()
    e2e.test_onboard_registers_clones_and_reports()
    res = e2e.factory("run", "demo")  # issue 1, labelled by set_up, out of the way first
    assert res.returncode == 0, res.stdout + res.stderr
    load()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
