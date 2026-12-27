"""The roadmap autopilot's gate and step (RM-024, slice 2; reference/design/rm024-autopilot.md 4.1 and 4.7): each check
refuses by name in runs.jsonl and passes once its cause is gone, the budget and quota predicates never raise, and a
second run finds the lock held.

Run from anywhere: python factory/test_autopilot_gate.py
Needs Python only: no network, no GitHub access and no model calls.
"""

import json
import os
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from test_autopilot import BIN, CENTRAL, DRY, ON, ZERO, configure, factory_home, files, lines, load, put, said

NONCE = "ab" * 8


def stamp(**ago):
    return (datetime.now(timezone.utc) - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def today():
    return stamp()[:10]


def sync_row(nonce=NONCE, **fields):
    return {"time": stamp(), "origin": "run", "outcome": "ok", "mismatches": dict(ZERO), "reason": None, "run": nonce,
            **fields}


def clean_sync(conf, *more):
    put(conf / "roadmap.runs.jsonl", sync_row(), *more)


def gate_row(conf):
    """The last gate row of runs.jsonl."""
    return [r for r in lines(conf / "autopilot" / "runs.jsonl") if r["step"] == "gate"][-1]


def step(ap, sync=0, nonce=NONCE, policy=0):
    out, code = said(ap.step, sync, nonce, policy)
    assert code == 0, out  # whatever the autopilot does, `factory run` goes on
    return out


def test_off_does_nothing_at_all():
    for project in ({}, {"autopilot": {}}, {"autopilot": {"mode": "off"}}, {"autopilot": {"mode": "off", "typo": 1}}):
        with factory_home(project) as conf:
            clean_sync(conf)
            before = files(conf.parents[2])
            assert step(load()) == "" and files(conf.parents[2]) == before, project


def test_a_dry_run_passes_and_its_row_carries_the_run_the_mode_and_the_policy():
    with factory_home() as conf:
        clean_sync(conf)
        step(load())
        row = gate_row(conf)
        assert (row["outcome"], row["mode"], row["run"], row["policy_id"], row["stages"], row["reason"]) == (
            "ok", "dry-run", NONCE, "c0.p0", 0, None), row
        assert row["hsf"] and row["time"].endswith("Z"), row


def test_each_check_refuses_by_name_and_passes_once_its_cause_is_gone():
    def broken_config(conf):
        configure(conf, {**DRY, "autopilot": {"mode": "dry-run", "max_queued": 99}})
        return lambda: configure(conf)

    def not_allowed(conf):
        configure(conf, DRY, {"runner": "docker"})
        return lambda: configure(conf)

    def local_runner(conf):
        configure(conf, DRY, {"runner": "local", "autopilot": {"allowed": True}})
        return lambda: configure(conf)

    def file_there(name, text=""):
        def make(conf):
            path = conf / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            return path.unlink
        return make

    def spent(path, usd):
        def make(conf):
            put(conf / path, {"day": today(), "cost_usd": usd})
            return (conf / path).unlink
        return make

    def held(conf):
        path = conf.parents[1] / "work" / "demo" / "jobs" / "reservations.json"
        path.write_text(json.dumps({"r1": {"job": "001-x", "agent": "builder", "usd": 50, "at": datetime.now().timestamp()}}))
        return path.unlink

    def quota(conf):
        path = Path(os.environ["QUOTA_FILE"])
        path.write_text(json.dumps({"5h": {"utilization": 0.95, "reset_at": stamp(hours=-2)}}))
        return path.unlink

    work = "../../work/demo/"
    for name, cause in (("config", broken_config), ("config", not_allowed), ("config", local_runner),
                        ("stop-file", file_there(work + "stop")), ("stopped", file_there("autopilot/stopped.json", "{}")),
                        ("stopped", file_there("autopilot/stopped.json", "not json")),
                        ("budget", spent("autopilot/usage.jsonl", 10)), ("budget", spent(work + "jobs/001-x/usage.jsonl", 50)),
                        ("budget", held), ("quota", quota)):
        with factory_home() as conf:
            clean_sync(conf)
            (conf.parents[1] / "work" / "demo" / "jobs" / "001-x").mkdir()
            undo = cause(conf)
            out = step(load())
            row = gate_row(conf)
            assert (row["outcome"], row["check"]) == ("refused", name) and row["reason"], (name, row)
            assert f"refused: {name}" in out, out
            undo()
            step(load())
            assert gate_row(conf)["outcome"] == "ok", (name, gate_row(conf))


def test_the_policy_check_must_have_passed():
    with factory_home() as conf:
        clean_sync(conf)
        ap = load()
        for code in (2, 1, None):
            step(ap, policy=code)
            assert gate_row(conf)["check"] == "policy", code
        step(ap)
        assert gate_row(conf)["outcome"] == "ok"


def test_the_sync_must_be_this_runs_own_and_clean():
    other = "cd" * 8
    for rows, sync, check in (
            ([], 0, "sync"), ([sync_row(other)], 0, "sync"), ([sync_row(origin="manual")], 0, "sync"),
            ([sync_row(None)], 0, "sync"), ([sync_row()], 2, "sync"), ([sync_row()], None, "sync"),
            ([sync_row(outcome="halted", mismatches=None, reason="gh failed")], 2, "sync"),
            ([sync_row(outcome="ok", mismatches=None)], 0, "mismatch"),
            ([sync_row(mismatches={**ZERO, "7": 1, "total": 1})], 0, "mismatch"),
            ([sync_row(mismatches={**ZERO, "7": False})], 0, "mismatch"),
            ([sync_row(), sync_row(mismatches={**ZERO, "4": 1, "total": 1})], 0, "mismatch"),  # the last one counts
            ([sync_row(mismatches={**ZERO, "4": 1, "total": 1}), sync_row()], 0, None),
            ([sync_row(), sync_row(other, outcome="halted")], 0, None),  # another run's line says nothing of this one
            ([sync_row(), sync_row(origin="manual", outcome="halted")], 0, None)):
        with factory_home() as conf:
            put(conf / "roadmap.runs.jsonl", *rows)
            step(load(), sync=sync)
            assert gate_row(conf).get("check") == check, (rows, sync, gate_row(conf))


def test_a_missing_or_malformed_nonce_never_matches():
    for nonce in ("", None, "xyz", "ab", "../../x"):
        with factory_home() as conf:
            put(conf / "roadmap.runs.jsonl", sync_row(nonce))
            step(load(), nonce=nonce)
            assert gate_row(conf)["check"] == "sync", nonce


def test_an_unreadable_ledger_refuses_until_it_is_fixed():
    told = {"item": "RM-1", "pr": 1, "merged": "2026-01-02T00:00:00Z", "metric": "x", "before": 1, "after": None}
    ran = {"run": None, "outcome": "ok"}
    wrong = {"outcomes.jsonl": [json.dumps({**told, **bad}) + "\n" for bad in ({"before": "x"}, {"after": [1]}, {"before": True},
                                                                              {"after": 10 ** 400}, {"pr": "1"},
                                                                              {"points_before": "3"}, {"points_after": 3.0})],
             "runs.jsonl": [json.dumps(row) + "\n" for row in (
                 {"step": "note", "outcome": "ok"}, {**ran, "step": "gate", "run": 1}, {**ran, "step": "grade", "ungraded": None},
                 {**ran, "step": "grade"}, {**ran, "step": "grade", "ungraded": 7}, {**ran, "step": "resume"},
                 {**ran, "step": "resume", "seen": {}}, {**ran, "step": "resume", "seen": None, "drifted": []})]}
    for name in ("runs.jsonl", "queued.jsonl", "grades.jsonl", "judgements.jsonl", "outcomes.jsonl"):
        for text in ("{\"step\": \"ga", "[1]\n", "{\"a\": 1, \"a\": 2}\n", "{\"a\": NaN}\n", *wrong.get(name, [])):
            with factory_home() as conf:
                clean_sync(conf)
                path = conf / "autopilot" / name
                path.parent.mkdir()
                path.write_text(text, encoding="utf-8")
                out = step(load())
                assert "refused: state" in out and name in out, (name, text, out)
                path.write_text(text, encoding="utf-8")  # without the row of that refusal
                out, code = said(load().main, ["bar"])
                assert code == 0 and (name not in ("runs.jsonl", "judgements.jsonl") or f"{name} line 1" in out), (text, out)
                path.unlink()
                step(load())
                assert gate_row(conf)["outcome"] == "ok", name


def test_a_mode_that_is_no_word_leaves_a_row_the_next_run_can_read():
    for bad in (["on"], {"on": 1}, 1, True, None):
        with factory_home({**DRY, "autopilot": {"mode": bad}}) as conf:
            clean_sync(conf)
            assert "refused: config" in step(load()) and gate_row(conf)["mode"] is None, (bad, gate_row(conf))
            configure(conf)
            step(load())
            assert gate_row(conf)["outcome"] == "ok", (bad, gate_row(conf))


def test_the_refusal_after_a_torn_line_is_a_line_of_its_own():
    for torn in ('{"step": "ga', '{"run": null, "step": "gate", "outcome": "ok"}'):  # cut short, or whole and unended
        with factory_home() as conf:
            clean_sync(conf)
            path = conf / "autopilot" / "runs.jsonl"
            path.parent.mkdir()
            path.write_text(torn, encoding="utf-8")
            step(load())
            first, *rest = path.read_text(encoding="utf-8").splitlines()
            row = json.loads(rest[0])
            assert first == torn and row["step"] == "gate" and (row.get("check") == "state") is torn.endswith("ga"), rest
            path.write_text("".join(x + "\n" for x in rest), encoding="utf-8")  # as the message says: remove that line
            step(load())
            assert gate_row(conf)["outcome"] == "ok" and lines(path)[0] == row, "the first refusal is still on record"


def test_a_policy_history_nobody_can_read_is_a_refused_row():
    for text in ("{", "[]\n", '{"rev": 1}\n'):
        with factory_home() as conf:
            clean_sync(conf)
            del os.environ["FACTORY_POLICY"]  # factory/bin/run sets it; another caller may not
            path = conf.parents[1] / "policy-revisions.jsonl"
            path.write_text(text, encoding="utf-8")
            assert "refused: state" in step(load()), text
            assert gate_row(conf)["policy_id"] is None and "policy-revisions.jsonl" in gate_row(conf)["reason"], gate_row(conf)
            path.unlink()
            step(load())
            assert gate_row(conf)["outcome"] == "ok" and gate_row(conf)["policy_id"], gate_row(conf)


def test_a_state_folder_that_cannot_be_used_never_ends_the_run():
    for name, folder, logged in (("autopilot", False, False), ("autopilot/autopilot.lock", True, True),
                                 ("autopilot/append.lock", True, False)):
        with factory_home() as conf:
            clean_sync(conf)
            path = conf / name
            path.parent.mkdir(exist_ok=True)
            path.mkdir() if folder else path.write_text("", encoding="utf-8")
            out = step(load())
            assert "autopilot: step: failed" in out, (name, out)
            assert not logged or lines(conf / "autopilot" / "runs.jsonl")[-1]["outcome"] == "failed", name


def test_on_is_refused_without_the_bar():
    with factory_home(ON) as conf:
        clean_sync(conf)
        step(load())
        assert gate_row(conf)["check"] == "bar", gate_row(conf)


def test_budget_ok_reads_every_ledger_and_never_raises():
    with factory_home() as conf:
        ap, jobs = load(), conf.parents[1] / "work" / "demo" / "jobs"
        assert ap.budget_ok()[0] and ap.budget_ok(10)[0] and not ap.budget_ok(10.01)[0]
        put(jobs / "001-x" / "usage.jsonl", {"day": "2020-01-01", "cost_usd": 500}, {"cost_usd": 500})
        assert ap.budget_ok(10)[0], "only today's rows count"
        put(jobs / "002-x" / "usage.jsonl", {"day": today(), "cost_usd": 45})
        assert ap.budget_ok(5)[0] and not ap.budget_ok(6)[0], "the project's own room is the tighter one"
        put(conf / "autopilot" / "usage.jsonl", {"day": today(), "cost_usd": 5})
        ok, why = ap.budget_ok()
        assert not ok and "50" in why, "autopilot spend counts against the project's day"
        (jobs / "002-x" / "usage.jsonl").unlink()
        (jobs / "reservations.json").write_text(json.dumps({"old": {"usd": 50, "at": 1}}))
        assert ap.budget_ok()[0], "a reservation left by a run that died long ago does not hold the day"
        (jobs / "reservations.json").unlink()
        for bad in ("{", "[1]\n", json.dumps({"day": today()}) + "\n", json.dumps({"day": today(), "cost_usd": -5}) + "\n",
                    json.dumps({"day": today(), "cost_usd": "1"}) + "\n", '{"day": "%s", "cost_usd": NaN}\n' % today()):
            (conf / "autopilot" / "usage.jsonl").write_text(bad)
            ok, why = ap.budget_ok()
            assert not ok and why, bad
        (conf / "autopilot" / "usage.jsonl").unlink()
        for bad in ("{", "[]", '{"r": 1}', '{"r": {"usd": "x", "at": 9999999999}}', '{"r": {"usd": -90, "at": 9999999999}}'):
            (jobs / "reservations.json").write_text(bad)
            assert not ap.budget_ok()[0], bad


def test_quota_ok_decides_as_run_does_and_never_raises():
    path = lambda: Path(os.environ["QUOTA_FILE"])
    with factory_home() as conf:
        ap = load()
        ok, why = ap.quota_ok()
        assert ok and "unknown" in why, "a fresh proxy has no reading until the first model call"
        later, past = stamp(hours=-2), stamp(hours=2)
        for reading, want in (({"5h": {"utilization": 0.5, "reset_at": later}, "7d": {"utilization": 0.9, "reset_at": later}}, True),
                              ({"5h": {"utilization": 0.95, "reset_at": later}}, False),
                              ({"7d": {"utilization": 0.99, "reset_at": later}}, False),
                              ({"7d": {"utilization": 0.99, "reset_at": past}}, True), ({}, True)):
            path().write_text(json.dumps(reading))
            assert ap.quota_ok()[0] is want, reading
        for bad in ("{", "[]", "null"):  # there, and cannot be read: optional work does not start on it
            path().write_text(bad)
            assert not ap.quota_ok()[0], bad
    with factory_home({**DRY, "quota_5h_pct": 40}, {**CENTRAL, "quota_5h_pct": 60}):
        path().write_text(json.dumps({"5h": {"utilization": 0.5, "reset_at": stamp(hours=-2)}}))
        assert not load().quota_ok()[0], "the project's tighter threshold holds"


def test_a_second_run_finds_the_lock_held_and_logs_skipped():
    with factory_home() as conf:
        clean_sync(conf)
        ap = load()
        (conf / "autopilot").mkdir()
        with open(conf / "autopilot" / "autopilot.lock", "w") as held:
            assert ap.proc.try_lock(held)
            step(ap)
            rows = lines(conf / "autopilot" / "runs.jsonl")
            assert [(r["step"], r["outcome"], r["reason"]) for r in rows] == [("lock", "skipped", "locked")], rows
        step(ap)
        assert gate_row(conf)["outcome"] == "ok", "free again"


def test_an_error_inside_the_step_is_a_failed_row_and_the_run_goes_on():
    for error in (RuntimeError("boom"), SystemExit(2)):
        with factory_home() as conf:
            clean_sync(conf)
            ap = load()

            def broken(*a):
                raise error
            ap.gate = broken
            step(ap)
            row = lines(conf / "autopilot" / "runs.jsonl")[-1]
            assert row["outcome"] == "failed" and type(error).__name__ in row["reason"], row


def test_rows_written_by_two_threads_at_once_are_all_whole():
    with factory_home() as conf:
        ap = load()
        (conf / "autopilot").mkdir()
        many = [threading.Thread(target=lambda: [ap.append("runs.jsonl", {"step": "x" * 200}) for _ in range(10)]) for _ in range(4)]
        [t.start() for t in many], [t.join() for t in many]
        assert len(lines(conf / "autopilot" / "runs.jsonl")) == 40


def test_the_command_line():
    with factory_home() as conf:
        clean_sync(conf)
        run = lambda *args: subprocess.run([sys.executable, str(BIN / "autopilot"), *args], capture_output=True, text=True,
                                           timeout=60)
        res = run("step", "--nonce", NONCE, "--sync-exit", "0", "--policy-exit", "0")
        assert res.returncode == 0 and gate_row(conf)["outcome"] == "ok", res
        logged = files(conf)
        for args in ((), ("step",), ("step", "--nonce", NONCE), ("step", "--nonce", NONCE, "--sync-exit", "x",
                                                                 "--policy-exit", "0"),
                     ("step", "--nonce", NONCE, "--sync-exit", "9" * 5000, "--policy-exit", "0")):
            res = run(*args)
            assert res.returncode != 0 and files(conf) == logged and "Traceback" not in res.stderr, (args, res)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
