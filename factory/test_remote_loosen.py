"""The commands that let work go on (RM-096, slice 5): resume and retry, whose /ok needs a one-time code, in
factory/bin/remote.py. A fixture home in a temporary folder, the real proc.approved(), and a stand-in for
`factory job retry` that checks its approval as cmd_retry does: no network, no Telegram, no model.

Run from anywhere: python factory/test_remote_loosen.py
"""

import hashlib
import json
import sys
from datetime import timedelta
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
import remote  # noqa: E402
from test_remote_tighten import JOB, Engine, refused  # noqa: E402

KEY = b"t" * 20
RETRY = f"/retry alpha {JOB}"


class Loose(Engine):
    """An enrolled desk with one job that a limit stopped, and alpha paused."""

    def __init__(self, *args, **block):
        super().__init__(*args, **block)
        (self.remote / "totp.key").write_bytes(KEY)
        self.job(stage="needs-human", stopped_in="build")
        self.stop = self.home / "work" / "alpha" / "stop"
        self.stop.write_text("Paused by the operator from the dashboard.\n", encoding="utf-8")

    def code(self, ahead=0):
        """The code of the step the next message is read in, or of one `ahead` of it."""
        return remote.totp(KEY, int(self.now.timestamp() + 2) // 30 + ahead)

    def bad(self):
        return next(c for c in ("111111", "222222", "333333", "444444", "555555", "777777") if c not in map(self.code, range(-2, 3)))

    def later(self):
        self.now += timedelta(seconds=30)
        return self.code()

    def stage(self):
        return json.loads((self.jobs() / JOB / "job.json").read_text(encoding="utf-8"))["stage"]

    def run_job(self, project, verb, job, approval=None):
        self.calls.append((project, verb, job, approval))
        if self.result[0]:
            return self.result
        now = json.loads((self.jobs(project) / job / "job.json").read_text(encoding="utf-8"))
        shown = {"stopped_in": now.get("stopped_in"), "round": now["round"], "pr": now["pr"], "head": "abc"}
        if approval is None:
            return 0, (f"{job}: stopped_in build, round 2, pr 12, head abc.\nTo put it back in build with a fresh budget, "
                       f"approve exactly this:\n  job retry {job} {proc.approval('retry', job, shown)}\n")
        if not proc.approved(self.jobs(project), "retry", job, shown, approval):
            return 1, f"job: {job} is not what approval {approval} was for"
        self.job(project, job, stage="build", stopped_in=None)
        return 0, f"{job}: back in build (round 2)"

    def same(self):
        """Nothing that a loosen command is about has changed."""
        return self.stop.exists() and self.stage() == "needs-human" and self.checks() == []


def test_retry_with_a_good_code():
    d = Loose()
    reply = d.say(RETRY)
    approval = proc.approval("retry", JOB, {"stopped_in": "build", "round": 2, "pr": 12, "head": "abc"})
    for part in (RETRY, "stopped_in build", "back in build", f"/ok {approval} <code>"):
        assert part in reply, (part, reply)
    assert d.calls == [("alpha", "retry", JOB, None)] and d.same()
    code = d.code()
    reply = d.say(f"/ok {approval} {code}")
    assert "exit 0" in reply and "back in build" in reply and d.stage() == "build", reply
    assert d.calls[1:] == [("alpha", "retry", JOB, approval)]
    assert d.checks() == [("retry", JOB, True)], "only `job retry` logs the approval"
    assert d.tail("command", "class", "step", "totp", "decision", "exit") == [
        ("retry", "loosen", "preview", "n/a", "previewed", 0), ("retry", "loosen", "confirm", "ok", "confirmed", None),
        ("retry", "loosen", "confirm", "ok", "ran", 0)]
    assert code not in json.dumps(d.rows()) and code not in json.dumps(d.state) and code not in reply
    assert d.rows()[-1]["text_sha256"] == hashlib.sha256(f"/ok {approval} <code>".encode()).hexdigest(), "nor to be guessed"
    assert d.state["pending"] == {} and d.stop.exists()


def test_resume_with_a_good_code():
    d = Loose()
    approval = d.preview("/resume alpha")
    assert approval == proc.approval("resume", "alpha", {"paused": True}), "as the dashboard makes it"
    assert d.same()
    reply = d.say(f"/ok {approval} {d.code()}")
    assert "alpha: resumed" in reply and "factory loop" in reply and not d.stop.exists(), reply
    assert d.checks() == [("resume", "alpha", True)] and d.calls == []
    refused(d.say("/resume alpha"), "not paused")


def test_without_a_good_code_nothing_changes():
    for command in ("/resume alpha", RETRY):
        d = Loose()
        approval = d.preview(command)
        calls = len(d.calls)
        refused(d.say(f"/ok {approval}"), "no code")
        assert d.state["totp_failures"] == [], "a code that was not sent is not a wrong one"
        refused(d.say(f"/ok {approval} {d.bad()}"), "wrong code")
        assert len(d.state["totp_failures"]) == 1 and d.same() and len(d.calls) == calls
        assert [r[0] for r in d.tail("totp")] == ["n/a", "n/a", "bad"]
        assert d.bad() not in json.dumps(d.rows())
        assert "refused" not in d.say(f"/ok {approval} {d.code()}"), "the request waited for the right one"


def test_a_code_works_once():
    d = Loose()
    code = d.code()
    d.say(f"/ok {d.preview('/resume alpha')} {code}")
    assert not d.stop.exists()
    approval = d.preview(RETRY)
    refused(d.say(f"/ok {approval} {code}"), "used")
    assert d.tail("totp", "decision")[-1] == ("replay", "refused") and d.stage() == "needs-human"
    assert len(d.state["totp_failures"]) == 1
    d.say(f"/ok {approval} {d.later()}")
    assert d.stage() == "build"


def test_the_code_is_spent_before_anything_runs():
    d = Loose()
    seen = []

    def job(*args):
        seen.append(d.state["totp_last_step"])  # what a restart would read
        return d.run_job(*args)

    d.actions = d.actions._replace(job=job)
    approval = d.preview(RETRY)
    d.say(f"/ok {approval} {d.code()}")
    assert seen[0] == 0 and seen[1] == int(d.now.timestamp()) // 30


def test_five_wrong_codes_lock_what_loosens():
    d = Loose()
    d.job(name="005-login")
    approval = d.preview(RETRY)
    for n in range(5):
        reply = d.say(f"/ok {approval} {d.bad()}")
        refused(reply, "wrong code")
        assert ("locked" in reply) == (n == 4), (n, reply)
    assert d.state["locked"] is True and d.beat["locked"] is True
    locks = [m for m in d.sent().values() if (m["key"] or "").startswith("lock:")]
    assert len(locks) == 1 and locks[0]["severity"] == "critical", "one alert"
    refused(d.say(f"/ok {approval} {d.later()}"), "locked")
    refused(d.say("/resume alpha"), "locked")
    assert d.rows()[-1]["decision"] == "locked" and d.same()
    d.service = None  # a restart does not open it
    d.say(f"/cancel {approval}")
    refused(d.say(RETRY), "locked")
    assert "alpha" in d.say("/status alpha")
    d.say(f"/ok {d.preview('/stop alpha 005-login')}")
    assert d.calls[-1][:3] == ("alpha", "stop", "005-login"), "read and tighten go on"


def test_one_request_at_a_time():
    d = Loose()
    approval = d.preview("/resume alpha")
    for command in (RETRY, "/resume alpha"):
        refused(d.say(command), "one at a time", approval)
    assert d.calls == [], "not even a preview"
    d.job(name="005-login")
    tighten = d.preview("/stop alpha 005-login")
    d.say(f"/cancel {approval}")
    assert approval != d.preview(RETRY) and tighten in d.state["pending"]
    d.now += timedelta(minutes=6)
    d.preview(RETRY)  # the old one ended, so it holds no place


def test_without_a_key_nothing_loosens():
    d = Loose()
    approval = d.preview("/resume alpha")
    (d.remote / "totp.key").unlink()
    refused(d.say(f"/ok {approval} {d.code()}"), "totp.key")
    d.say(f"/cancel {approval}")
    for command in ("/resume alpha", RETRY):
        refused(d.say(command), "totp.key")
    (d.remote / "totp.key").write_bytes(b"short")
    refused(d.say(RETRY), "totp.key")
    assert d.same() and d.calls == []


def test_a_target_that_changed_is_refused():
    d = Loose()
    approval = d.preview(RETRY)
    d.job(round=3)
    refused(d.say(f"/ok {approval} {d.code()}"), "exit 1", "is not what approval")
    assert d.stage() == "needs-human" and d.checks() == [("retry", JOB, False)]
    d.later()
    approval = d.preview("/resume alpha")
    d.stop.unlink()
    refused(d.say(f"/ok {approval} {d.code()}"), "not paused")
    assert d.checks()[1:] == []


def test_a_retry_that_has_no_preview_is_refused():
    d = Loose()
    for result in ((1, "job: 004-dark-mode wasn't stopped by a limit"), (0, "nothing to approve"), (0, None), None):
        d.actions = d.actions._replace(job=lambda *args: result)
        d.service = None
        refused(d.say(RETRY))
        assert d.state["pending"] == {}
    assert d.same()


def test_feedback_is_no_command():
    d = Loose()
    refused(d.say(f"/feedback alpha {JOB} do it"), "unknown command")
    assert d.calls == []


def test_no_code_comes_back_from_the_hash_of_a_message():
    """A code that was typed wrong is not spent, so for a minute the log must not give it back: whatever its digits are,
    the row is the same."""
    d = Loose()
    approval, code = d.preview("/resume alpha"), d.code()

    def said(text):
        d.say(text)
        row = d.rows()[-1]
        assert text not in json.dumps(row) and row["decision"] in ("refused", "expired") and row["totp"] == "n/a", row
        return row["text_sha256"]

    arabic = str.maketrans("0123456789", "".join(chr(0x660 + n) for n in range(10)))
    for form in (lambda c: f"/ok {approval} {c[:3]} {c[3:]}", lambda c: f"/ok {approval} {c}.",
                 lambda c: f"/ok {approval}{c}", lambda c: f"/ok {approval} <{c}>", lambda c: f"/ok {approval} {' '.join(c)}",
                 lambda c: f"/ok {approval} {c[:3]}-{c[3:]}", lambda c: f"/ok {approval} {c.translate(arabic)}",
                 lambda c: c, lambda c: f"/ok{c} {approval}", lambda c: f"/ok {approval} {c}\n{c}"):
        assert said(form(code)) == said(form("908172" if code != "908172" else "908173")), form("123456")
    assert d.state["totp_last_step"] == 0 and d.state["totp_failures"] == [], "none was a try"
    assert said("/nope alpha") != said("/nope beta") and said(f"/ok {'a' * 16}") != said(f"/ok {'1' * 16}")
    assert "alpha: resumed" in d.say(f"/ok {approval} {d.later()}")


def test_resume_waits_for_the_approval_check():
    d = Loose()
    d.actions = d.actions._replace(approve=lambda *args: False)
    refused(d.say(f"/ok {d.preview('/resume alpha')} {d.code()}"), "changed")
    assert d.stop.exists() and d.state["totp_last_step"], "and the code is spent all the same"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
