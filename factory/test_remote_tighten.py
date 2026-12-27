"""The commands that slow or stop work (RM-096, slice 4c): pause, pause all and stop, each previewed and then confirmed
with /ok, in factory/bin/remote.py. A fixture home in a temporary folder, the real proc.approved(), and a stand-in for
`factory job stop`: no network, no Telegram, no model.

Run from anywhere: python factory/test_remote_tighten.py
"""

import json
import re
import sys
from datetime import timedelta
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
import remote  # noqa: E402
from test_remote_tick import Desk  # noqa: E402

JOB = "004-dark-mode"


class Engine(Desk):
    """A desk whose actions are the real approval check and a stand-in for `factory job`, which notes its calls."""

    def __init__(self, *args, **block):
        super().__init__(*args, **block)
        self.calls, self.result = [], (0, "")
        self.actions = remote.Actions(self.run_job, self.run_stop, proc.approved)

    def run_job(self, project, *args):
        self.calls.append((project, *args))
        return self.result

    def run_stop(self, project, job, why):
        self.calls.append((project, "stop", job, why))
        if self.result[0] == 0:
            self.job(project, job, stage="needs-human", stopped_in="build")
            return 0, f"{job}: needs-human, stopped in build: {why}\nand a second line"
        return self.result

    def job(self, project="alpha", name=JOB, **fields):
        path = self.jobs(project) / name / "job.json"
        path.parent.mkdir(exist_ok=True)
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
            "id": name, "issue": int(name[:3]), "stage": "build", "round": 2, "pr": 12, "cost_usd": 1.0}
        path.write_text(json.dumps({**old, **fields}), encoding="utf-8")

    def stopped(self, project="alpha"):
        return (self.home / "work" / project / "stop").exists()

    def checks(self, project="alpha"):
        """The proc.approved() rows of a project: (action, target, whether it was approved)."""
        path = self.jobs(project) / "events.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [(r["approval"], r["target"], r["ok"]) for r in rows if "approval" in r]

    def preview(self, text):
        """Send a command and take the approval from its reply."""
        reply = self.say(text)
        found = re.search(r"^/ok ([0-9a-f]{16})", reply, re.M)
        assert found, reply
        return found[1]

    def tail(self, *fields):
        """The last audit rows, a tuple of `fields` each, from the last preview on."""
        rows = self.rows(1)
        first = max(n for n, r in enumerate(rows) if r["decision"] == "previewed")
        return [tuple(r[f] for f in fields) for r in rows[first:]]


def refused(reply, *parts):
    assert reply.startswith("refused: ") and all(part in reply for part in parts), reply


def test_stop_is_previewed_and_then_confirmed():
    d = Engine()
    d.job()
    reply = d.say(f"/stop alpha {JOB}")
    approval = proc.approval("stop", JOB, {"stage": "build", "round": 2, "pr": 12})
    for part in (f"/stop alpha {JOB}", "build", "round 2", "PR #12", "needs-human", f"/ok {approval}", "5 min"):
        assert part in reply, (part, reply)
    assert d.calls == [] and d.checks() == [], "a preview does nothing"
    reply = d.say(f"/ok {approval}")
    assert d.calls == [("alpha", "stop", JOB, "Stopped by the operator from Telegram.")]
    assert "exit 0" in reply and "stopped in build" in reply and "second line" not in reply, reply
    assert d.checks() == [("stop", JOB, True)], "one approval, logged once"
    assert d.tail("command", "class", "step", "decision", "job", "approval", "exit") == [
        ("stop", "tighten", "preview", "previewed", JOB, approval, None),
        ("stop", "tighten", "confirm", "confirmed", JOB, approval, None),
        ("stop", "tighten", "confirm", "ran", JOB, approval, 0)]
    assert d.state["pending"] == {}
    refused(d.say(f"/ok {approval}"), "expired", "nothing waits")
    assert len(d.calls) == 1


def test_an_issue_number_is_its_job():
    d = Engine()
    d.job()
    d.say(f"/ok {d.preview('/stop alpha 4')}")
    assert d.calls[0][:3] == ("alpha", "stop", JOB)
    d.job(name="044-again", issue=4)
    refused(d.say("/stop alpha 4"), "several jobs")


def test_stop_of_a_job_that_moved_is_refused():
    d = Engine()
    d.job()
    approval = d.preview(f"/stop alpha {JOB}")
    d.job(stage="review")
    refused(d.say(f"/ok {approval}"), "changed", "Send the command again")
    assert d.calls == [] and d.checks() == [("stop", JOB, False)]
    for stage in ("merged", "rejected", "needs-info", "needs-human"):
        d.job(stage=stage)
        refused(d.say(f"/stop alpha {JOB}"), f"already {stage}")
    refused(d.say("/stop alpha 005-nothing"), "no such job")
    d.job(stage="approve")
    approval = d.preview(f"/stop alpha {JOB}")
    (d.jobs() / JOB / "job.json").unlink()
    refused(d.say(f"/ok {approval}"), "no such job")
    assert d.calls == []


def test_a_stop_that_fails_says_so():
    d = Engine()
    d.job()
    d.result = (1, "job: 004-dark-mode is already merged\x1b[0m\nTraceback")
    refused(d.say(f"/ok {d.preview(f'/stop alpha {JOB}')}"), "exit 1", "already merged")
    assert d.tail("decision", "exit")[-1] == ("refused", 1)

    def slow(*args):
        d.calls.append(args)
        raise TimeoutError("a path or a token could be in here")

    d.actions = d.actions._replace(stop=slow)
    d.service = None
    refused(d.say(f"/ok {d.preview(f'/stop alpha {JOB}')}"), "TimeoutError", "may have")
    assert d.tail("decision", "exit")[-2:] == [("confirmed", None), ("refused", None)]
    assert "token" not in json.dumps(d.rows()) and d.state["pending"] == {}


def test_a_confirmed_command_always_has_its_outcome_in_the_log():
    d = Engine()
    d.job()
    d.result = (1, "no")
    approval = d.preview(f"/stop alpha {JOB}")
    d.service.state["refusals"] = {"hour": "2026-12-06T12", "counts": {"failed": 30, "changed": 30, "expired": 30}}
    refused(d.say(f"/ok {approval}"), "exit 1")
    assert d.tail("decision", "exit") == [("previewed", None), ("confirmed", None), ("refused", 1)]
    after = len(d.rows())
    refused(d.say(f"/ok {approval}"), "expired")
    assert [r["decision"] for r in d.rows(after)] == ["expired"], "and so has one that never ran"


def test_a_request_ends_after_confirm_minutes():
    d = Engine(confirm_minutes=2)
    d.job()
    approval = d.preview(f"/stop alpha {JOB}")
    d.now += timedelta(minutes=2)
    refused(d.say(f"/ok {approval}"), "expired")
    approval = d.preview(f"/stop alpha {JOB}")
    d.now -= timedelta(minutes=30)  # the clock was set back: it would count for half an hour more
    refused(d.say(f"/ok {approval}"), "expired")
    assert d.calls == [] and d.checks() == []


def test_the_settings_count_again_at_ok():
    for change in (lambda d: d.central["remote"].update(commands=["status"]),
                   lambda d: d.central["remote"].update(projects=["beta"]),
                   lambda d: d.config({"remote": {"enabled": False}}, "alpha")):
        d = Engine()
        d.job()
        approval = d.preview(f"/stop alpha {JOB}")
        change(d)
        d.config()
        refused(d.say(f"/ok {approval}"))
        assert d.calls == [] and d.checks() == []


def test_two_projects_may_have_the_same_job():
    d = Engine()
    d.job("alpha")
    d.job("beta")
    approval = d.preview(f"/stop alpha {JOB}")
    refused(d.say(f"/stop beta {JOB}"), f"/stop alpha {JOB}", "/cancel")
    d.say(f"/ok {approval}")
    assert [call[0] for call in d.calls] == ["alpha"]
    d.say(f"/ok {d.preview(f'/stop beta {JOB}')}")
    assert [call[0] for call in d.calls] == ["alpha", "beta"]


def test_a_code_on_a_tighten_command_is_ignored():
    d = Engine()
    d.job()
    d.say(f"/ok {d.preview(f'/stop alpha {JOB}')} 123456")
    assert len(d.calls) == 1 and d.tail("totp")[-1] == ("n/a",) and d.state["totp_failures"] == []
    assert "123456" not in json.dumps(d.rows())


def test_pause_writes_the_stop_file():
    d = Engine()
    approval = d.preview("/pause alpha")
    assert approval == proc.approval("pause", "alpha", {"paused": False}), "as the dashboard makes it"
    assert not d.stopped()
    reply = d.say(f"/ok {approval}")
    assert "alpha: paused" in reply and d.stopped() and not d.stopped("beta")
    assert (d.home / "work" / "alpha" / "stop").read_bytes() == b"Paused by the operator from Telegram.\n"
    assert d.checks() == [("pause", "alpha", True)] and d.calls == []
    assert d.tail("command", "project", "decision") == [
        ("pause", "alpha", "previewed"), ("pause", "alpha", "confirmed"), ("pause", "alpha", "ran")]
    refused(d.say("/pause alpha"), "already paused")


def test_pause_after_the_desk_paused_is_refused():
    d = Engine()
    approval = d.preview("/pause alpha")
    (d.home / "work" / "alpha" / "stop").write_text("by hand", encoding="utf-8")
    refused(d.say(f"/ok {approval}"), "already paused")
    assert (d.home / "work" / "alpha" / "stop").read_text(encoding="utf-8") == "by hand"


def test_pause_all_pauses_what_is_not_paused():
    d = Engine(("alpha", "beta", "gamma", "delta"))
    (d.home / "work" / "beta" / "stop").touch()
    d.config({"remote": {"enabled": False}}, "delta")
    reply = d.say("/pause all")
    for part in ("will pause: alpha, gamma", "already paused: beta", "not touched, takes no commands: delta"):
        assert part in reply, (part, reply)
    approval = proc.approval("pause-all", "all", {"alpha": False, "beta": True, "gamma": False})
    assert f"/ok {approval}" in reply and not d.stopped()
    reply = d.say(f"/ok {approval}")
    assert "paused: alpha, gamma" in reply and "skipped: beta" in reply, reply
    assert [d.stopped(p) for p in ("alpha", "beta", "gamma", "delta")] == [True, True, True, False]
    assert [d.checks(p) for p in ("alpha", "beta", "gamma", "delta")] == [
        [("pause", "alpha", True)], [], [("pause", "gamma", True)], []]
    row = d.rows()[-1]
    assert (row["command"], row["project"], row["decision"], row["approval"]) == ("pause", "all", "ran", approval)
    assert "alpha, gamma" in row["reason"] and "beta" in row["reason"]
    refused(d.say("/pause all"), "already paused")


def test_pause_all_after_a_change_does_nothing():
    d = Engine()
    approval = d.preview("/pause all")
    (d.home / "work" / "beta" / "stop").touch()
    refused(d.say(f"/ok {approval}"), "changed")
    assert not d.stopped("alpha") and d.checks("alpha") == [] and d.checks("beta") == []
    (d.home / "work" / "beta" / "stop").unlink()
    approval = d.preview("/pause all")
    d.config({"remote": {"enabled": False}}, "beta")
    refused(d.say(f"/ok {approval}"), "changed")
    assert not d.stopped("alpha")


def test_pause_all_goes_on_past_a_project_that_fails():
    d = Engine()

    def approve(jobs, action, target, shown, given):
        if target == "alpha":
            raise PermissionError("/a/path")
        return proc.approved(jobs, action, target, shown, given)

    d.actions = d.actions._replace(approve=approve)
    reply = d.say(f"/ok {d.preview('/pause all')}")
    assert "paused: beta" in reply and "failed: alpha (PermissionError)" in reply and "/a/path" not in reply, reply
    assert d.stopped("beta") and d.tail("decision")[-1] == ("ran",)
    d.config({"remote": {"enabled": False}}, "beta")
    refused(d.say(f"/ok {d.preview('/pause all')}"), "alpha (PermissionError)")


def test_after_a_slow_command_the_settings_are_read_again():
    d = Engine()
    d.job()

    def slow(*args):
        d.now += timedelta(seconds=45)
        d.central["remote"]["commands"] = ["status"]
        d.config()
        return d.run_stop(*args)

    d.actions = d.actions._replace(stop=slow)
    stop, pause = d.preview(f"/stop alpha {JOB}"), d.preview("/pause alpha")
    d.envelope(d.said + 1, f"/ok {stop}")
    d.envelope(d.said + 2, f"/ok {pause}")
    d.tick()
    assert len(d.calls) == 1 and d.beat["acked_through"] == d.said + 1, "the second one waits for the next tick"
    d.tick()
    assert d.beat["acked_through"] == d.said + 2 and not d.stopped()


def test_nothing_runs_without_its_row():
    d = Engine()
    d.job()
    approval = d.preview(f"/stop alpha {JOB}")
    real, d.envelope_seq = remote.audit_append, d.said + 1

    def full(path, key, state, row, now=None):
        if row.get("step") == "confirm":
            raise OSError(28, "No space left on device")
        return real(path, key, state, row, now)

    remote.audit_append = full
    try:
        d.envelope(d.envelope_seq, f"/ok {approval}")
        d.tick()
        raise AssertionError("it went on")
    except OSError as e:
        assert e.errno == 28
    finally:
        remote.audit_append = real
    assert d.calls == [] and d.checks() == []


def test_pause_all_names_what_it_cannot_touch():
    untouched = "not touched, takes no commands: "
    d = Engine(("alpha",))
    (d.home / "projects" / "alpha" / "config.json").write_text('{"daily_budget_usd": 5,}', encoding="utf-8")
    reply = d.say("/pause all")
    refused(reply, "nothing was paused", untouched + "alpha")
    assert "already paused" not in reply and not d.stopped(), reply
    d = Engine()
    for project in ("alpha", "beta"):
        d.config({"remote": {"enabled": False}}, project)
    reply = d.say("/pause all")
    refused(reply, "nothing was paused", untouched + "alpha, beta")
    assert "already paused" not in reply, reply
    d.config({}, "alpha")
    reply = d.say(f"/ok {d.preview('/pause all')}")
    assert "paused: alpha" in reply and untouched + "beta" in reply, reply
    refused(d.say("/pause all"), untouched + "beta", "already paused: alpha")
    d.central["remote"]["projects"] = []
    d.config()
    refused(d.say("/pause all"), "nothing was paused", "no project is listed")
    assert "no project is listed" in d.say("/status")


def no_approval(*args):
    raise PermissionError("/a/path")


def test_pause_all_names_every_project_that_may_still_run():
    names = [f"project-number-{n:02}-with-a-long-name" for n in range(12)]
    d = Engine(names)
    for name in names[:10]:
        d.config({"remote": {"enabled": False}}, name)
    for name in names[10:]:
        (d.home / "work" / name / "stop").touch()
    refused(d.say("/pause all"), "nothing was paused", *names)
    assert all(name in d.rows()[-1]["reason"] for name in names)
    d = Engine(names)
    d.actions = d.actions._replace(approve=no_approval)
    refused(d.say(f"/ok {d.preview('/pause all')}"), *(f"{name} (PermissionError)" for name in names))
    assert all(name in d.rows()[-1]["reason"] for name in names)


def test_a_list_too_long_for_a_message_says_that_it_goes_on():
    names = [f"project-number-{n:03}-with-a-long-name" for n in range(100)]
    d = Engine(names)
    d.config({"remote": {"enabled": False}}, names[0])
    (d.home / "work" / names[1] / "stop").touch()
    real, d.actions = d.actions, d.actions._replace(approve=no_approval)
    approval = d.preview("/pause all")  # it finds the /ok line, which comes after the list
    reply = d.say(f"/ok {approval}")
    refused(reply, names[2])
    assert reply.endswith(" ...") and d.rows()[-1]["reason"].endswith(" ..."), reply[-80:]
    d.service, d.actions = None, real._replace(
        approve=lambda jobs, action, target, *rest: (no_approval if target == names[-1] else real.approve)(
            jobs, action, target, *rest))
    said = d.say("/pause all")
    assert f"takes no commands: {names[0]}" in said and " ..." in said, said
    reply = d.say(re.search(r"^/ok [0-9a-f]{16}", said, re.M)[0])
    assert d.stopped(names[-2]) and not d.stopped(names[-1])
    for text in (reply, d.rows()[-1]["reason"]):  # what may still run comes first
        assert f"{names[-1]} (PermissionError)" in text and names[0] in text and text.endswith("..."), text


def test_nothing_is_done_when_the_approval_check_says_no():
    d = Engine()
    d.job()
    d.actions = d.actions._replace(approve=lambda *args: False)
    refused(d.say(f"/ok {d.preview('/pause alpha')}"), "changed")
    refused(d.say(f"/ok {d.preview('/pause all')}"), "failed: alpha", "beta")
    refused(d.say(f"/ok {d.preview(f'/stop alpha {JOB}')}"), "changed")
    assert not d.stopped("alpha") and not d.stopped("beta") and d.calls == []


def test_a_request_is_spent_before_anything_runs():
    class Killed(BaseException):
        pass

    def stop(*args):
        seen.append((d.state["pending"], d.rows()[-1]["decision"]))  # what a restart would read
        raise Killed

    d, seen = Engine(), []
    d.job()
    d.actions, real = d.actions._replace(stop=stop), d.actions
    approval = d.preview(f"/stop alpha {JOB}")
    try:
        d.say(f"/ok {approval}")
        raise AssertionError("it was not killed")
    except Killed:
        pass
    assert seen == [({}, "confirmed")]
    d.service, d.actions = None, real
    refused(d.say(f"/ok {approval}"), "expired")
    assert d.calls == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
