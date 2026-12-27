"""The remote service (RM-096, slice 4a): what it needs to start, and how it reads the inbox, in factory/bin/remote.py.
A fixture home and the two drop folders in a temporary folder: no network, no Telegram, no model.

Run from anywhere: python factory/test_remote_serve.py
"""

import io
import json
import os
import signal
import sys
from datetime import timedelta
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
import remote  # noqa: E402
from test_remote_tick import Desk  # noqa: E402


def serve(d, *argv, sleep=None):
    """(exit code, what it printed) of `factory remote serve`; without `sleep`, one tick of it."""
    real, said = sys.stderr, io.StringIO()
    sys.stderr = said
    try:
        return remote.main(["serve", *(argv or () if sleep else ("--once",))], d.home, d.into, d.out,
                           clock=lambda: d.now, actions=d.actions, sleep=sleep), said.getvalue()
    finally:
        sys.stderr = real


def inbox(d):
    """What the audit log says of each envelope: (inbox_seq, decision, reason's first words)."""
    return [(r["inbox_seq"], r["decision"], (r["reason"] or "").split(":")[0]) for r in d.rows(1)]


def test_once_is_one_tick():
    d = Desk()
    d.event()
    code, said = serve(d)
    assert code == 0 and d.beat["state"] == "ok" and len(d.sent()) == 1
    assert "totp.key" in said and "enroll" in said, "it says why resume and retry are refused"
    (d.remote / "totp.key").write_bytes(b"t" * 20)
    assert serve(d) == (0, "")


def test_a_second_one_is_refused():
    d = Desk()
    with (d.remote / "serve.lock").open("w") as held:
        assert proc.try_lock(held)
        code, said = serve(d)
    assert code == 1 and "serve.lock" in said and not (d.out / "heartbeat.json").exists()
    assert serve(d)[0] == 0


def test_it_goes_on_until_the_runner_changes():
    d, naps = Desk(), []

    def sleep(seconds):
        naps.append(seconds)
        if len(naps) == 3:
            d.central["runner"] = "local"
            d.config()

    code, said = serve(d, sleep=sleep)
    assert code == 1 and naps == [2, 2, 2] and "docker" in said and d.beat["state"] == "runner-local"
    assert serve(d)[0] == 1, "and it does not start again"


def test_a_signal_ends_it_after_the_tick():
    d, naps = Desk(), []
    before = signal.getsignal(signal.SIGTERM)

    def sleep(seconds):
        naps.append(seconds)
        signal.raise_signal(signal.SIGTERM)

    assert serve(d, sleep=sleep)[0] == 0 and naps == [2]
    assert signal.getsignal(signal.SIGTERM) == before
    d.rows()


def test_it_does_not_start_on_what_it_cannot_trust():
    log, key, state = "audit.jsonl", "audit.key", "state.json"

    def shorter(d):
        d.said = 0
        d.say("/nope")
        path = d.remote / log
        path.write_bytes(path.read_bytes().splitlines(keepends=True)[0])

    def edit(d):
        path = d.remote / log
        path.write_bytes(path.read_bytes().replace(b'"host"', b'"ran"'))

    for ruin, named in ((lambda d: (d.remote / state).unlink(), state),
                        (lambda d: (d.remote / state).write_text("{"), state),
                        (lambda d: (d.remote / state).write_text(json.dumps({**d.state, "locked": None})), "locked"),
                        (lambda d: (d.remote / state).write_text(json.dumps({**d.state, "audit_head": None})), "audit_head"),
                        (lambda d: (d.remote / state).write_text(json.dumps({**d.state, "pending": {"a" * 16: {}}})), "pending"),
                        (lambda d: (d.remote / key).unlink(), key),
                        (lambda d: (d.remote / key).write_bytes(b"short"), key),
                        (lambda d: (d.remote / log).unlink(), log),
                        (edit, "row 0"), (shorter, "truncated"),
                        (lambda d: (d.home / "config.json").write_text("{"), "config.json"),
                        (lambda d: (d.home / "config.json").unlink(), "docker"),
                        (lambda d: [p.unlink() for p in d.remote.iterdir()] and d.remote.rmdir(), "init")):
        d = Desk()
        ruin(d)
        beat = (d.out / "heartbeat.json").exists()
        d.envelope(d.said + 1)
        code, said = serve(d)
        assert code == 1 and named in said, (named, said)
        assert (d.out / "heartbeat.json").exists() == beat


def test_envelopes_are_handled_in_order_and_acked():
    d = Desk()
    for seq in (3, 1, 2):
        d.envelope(seq)
    d.tick()
    assert inbox(d) == [(1, "refused", "unknown command"), (2, "refused", "unknown command"),
                        (3, "refused", "unknown command")]
    assert d.beat["acked_through"] == d.state["inbox_through"] == 3
    assert [(m["kind"], m["reply_to"]) for m in d.sent().values()] == [("reply", 1), ("reply", 2), ("reply", 3)]
    row = d.rows(1)[0]
    assert (row["from"], row["chat"], row["command"]) == (1001, 1001, None) and len(row["text_sha256"]) == 64
    d.tick()
    assert len(d.rows()) == 4, "and each once, though its file is still there"


def test_a_half_written_file_waits_for_its_name():
    d = Desk()
    d.envelope(1)
    path = d.into / "in" / "1.json"
    path.rename(path.with_name(".1.json.tmp"))
    d.tick()
    assert inbox(d) == [] and d.beat["acked_through"] == 0
    path.with_name(".1.json.tmp").rename(path)
    d.tick()
    assert [row[0] for row in inbox(d)] == [1]


def test_a_missing_number_is_waited_for_and_then_skipped():
    d = Desk()
    d.envelope(1)
    d.envelope(4)
    d.tick()
    d.tick(58)
    assert d.beat["acked_through"] == 1, "4 waits for 2 and 3"
    d.envelope(4)  # not too old when its turn comes
    d.tick(4)
    assert inbox(d) == [(1, "refused", "unknown command"), (None, "gap", "inbox files 2 to 3 never came"),
                        (4, "refused", "unknown command")]
    d.envelope(6)
    d.tick()
    d.envelope(5)
    d.tick(30)
    assert [row[0] for row in inbox(d)][-2:] == [5, 6], "one that comes late is still in order"


def test_one_that_comes_after_its_number_was_skipped_is_in_the_log():
    d = Desk()
    d.envelope(1)
    d.envelope(5)
    d.tick()
    d.tick(61)
    assert inbox(d)[1:] == [(None, "gap", "inbox files 2 to 4 never came"), (5, "refused", "unknown command")]
    d.envelope(3, "/pause alpha")
    assert d.tick() == [] and d.state["pending"] == {} and d.beat["acked_through"] == 5
    d.tick()
    assert inbox(d)[3:] == [(3, "malformed", "malformed")], "once, and 1 and 5 were handled: they only wait for Hermes"
    d.service = None
    d.envelope(2, "/pause alpha")
    d.tick()
    assert (2, "malformed", "malformed") in inbox(d)[4:], "over a restart too"
    d.prune()
    d.envelope(6)
    d.tick()
    assert inbox(d)[-1] == (6, "refused", "unknown command") and d.beat["acked_through"] == 6


def test_only_the_newest_gaps_are_kept():
    d, real = Desk(), remote.GAPS_KEPT
    d.serve()
    remote.GAPS_KEPT = 3
    try:
        for seq in range(2, 12, 2):
            d.service.state["inbox_missing"] = {"seq": seq - 1, "since": d.at(-120)}  # as if two minutes went by
            d.envelope(seq)
            d.tick()
    finally:
        remote.GAPS_KEPT = real
    assert d.state["inbox_gaps"] == [[5, 5], [7, 7], [9, 9]], "so state.json does not grow for ever"


def test_a_clock_set_back_does_not_hold_the_inbox():
    d = Desk()
    d.envelope(2)
    d.tick()
    d.now -= timedelta(hours=3)
    d.envelope(2)
    d.tick()
    d.tick(58)
    assert d.beat["acked_through"] == 0
    d.tick(2)
    assert d.beat["acked_through"] == 2, "a minute after that, not three hours"


def test_twenty_a_tick():
    d = Desk()
    for seq in range(1, 26):
        d.envelope(seq)
    d.tick()
    assert d.beat["acked_through"] == 20
    d.tick()
    assert d.beat["acked_through"] == 25


def test_a_flooded_inbox_stops_everything_until_the_host_resets_it():
    d = Desk()
    for seq in range(1, 501):
        d.envelope(seq)
    d.now += timedelta(hours=1)  # all too old, so the ticks here only count them
    d.tick()
    assert d.beat["state"] == "ok" and d.beat["acked_through"] == 20, "500 are not too many"
    d.envelope(501)
    alert, = d.tick()
    assert alert["severity"] == "critical" and alert["key"].startswith("flood:"), alert
    assert d.beat["state"] == "flooded" and d.beat["acked_through"] == 20 and d.state["flooded"] is True
    assert [r["decision"] for r in d.rows(21)] == ["flooded"]
    for path in (d.into / "in").iterdir():
        path.unlink()
    d.envelope(21)
    d.service = None
    assert d.tick(60) == [] and d.beat["state"] == "flooded" and d.beat["acked_through"] == 20, "only the host clears it"
    assert len(d.rows()) == 22


def test_files_that_are_no_envelopes_flood_it_too():
    d = Desk()
    for n in range(5001):
        (d.into / "in" / f"junk{n}").touch()
    d.tick()
    assert d.beat["state"] == "flooded"


def test_an_old_envelope_is_not_run():
    d = Desk()
    for seconds, want in ((-301, "expired"), (-299, "unknown command"), (200, "unknown command"), (400, "expired")):
        reply = d.say("/nope", at=d.at(seconds + 2))
        assert want in reply, (seconds, reply)
    assert [r["decision"] for r in d.rows(1)] == ["expired", "refused", "refused", "expired"]


def test_a_stranger_gets_no_answer():
    d = Desk()
    for more in ({"from": 7}, {"chat": 7}, {"chat_type": "group"}):
        assert d.say("/nope", **more) is None, more
    assert inbox(d) == [(n, "refused", "identity") for n in (1, 2, 3)]
    assert d.beat["acked_through"] == 3 and d.sent() == {}


def test_a_malformed_file_is_passed_over_and_counted_past_30_an_hour():
    d = Desk()
    for seq in range(1, 36):
        d.envelope(seq, v=2)
    d.envelope(36)
    d.tick()
    d.tick()
    assert d.beat["acked_through"] == 36 and [m["reply_to"] for m in d.sent().values()] == [36]
    assert [r["decision"] for r in d.rows(1)] == ["malformed"] * 30 + ["refused"]
    d.tick(3600)
    assert "5 more" in d.rows(32)[0]["reason"], "the hour's summary"


def test_a_name_hermes_does_not_write_is_malformed_once():
    d = Desk()
    for name in ("007.json", "0.json", "1" * 40 + ".json"):
        (d.into / "in" / name).write_text("{}", encoding="utf-8")
    d.envelope(1)
    d.tick()
    d.tick()
    assert sorted(r["decision"] for r in d.rows(1)) == ["malformed"] * 3 + ["refused"]
    assert d.beat["acked_through"] == 1


def test_an_inbox_that_is_no_folder_ends_nothing():
    def link(d):
        try:
            (d.into / "in").symlink_to(d.top / "elsewhere", target_is_directory=True)
        except OSError:  # Windows: links need a right that a test may not have
            (d.into / "in").touch()

    for make in (link, lambda d: (d.into / "in").touch()):
        d = Desk()
        d.envelope(1)
        (d.into / "in").rename(d.top / "elsewhere")
        make(d)
        d.event()
        assert [m["kind"] for m in d.tick()] == ["alert"], "the watchdog goes on"
        d.tick()
        row, = d.rows(1)
        assert d.beat["acked_through"] == 0 and row["reason"].startswith("the inbox cannot be read"), row


def test_an_error_costs_only_its_envelope():
    d, real = Desk(), remote.parse

    def parse(text, *rest):
        if text == "/boom":
            raise KeyError("the text of this could hold anything")
        return real(text, *rest)

    remote.parse = parse
    try:
        reply = d.say("/boom")
    finally:
        remote.parse = real
    assert "KeyError" in reply and "anything" not in reply
    assert "unknown command" in d.say("/nope")
    assert [r["decision"] for r in d.rows(1)] == ["refused", "refused"]


def test_nothing_runs_when_the_log_cannot_take_a_row():
    d = Desk()
    d.tick()
    log = d.remote / "audit.jsonl"
    log.write_bytes(log.read_bytes() + b"{}\n")
    d.envelope(1)
    try:
        d.tick()
        raise AssertionError("it went on")
    except remote.Refused as e:
        assert e.reason == "audit"
    assert d.sent() == {} and d.state["inbox_through"] == 0


def test_a_setting_counts_from_the_next_tick():
    d = Desk()
    assert "unknown command" not in (d.say("/status") or "")
    d.central["remote"]["commands"] = ["jobs"]
    d.config()
    assert "unknown command" in d.say("/status")
    d.central["remote"]["commands"] = ["jobs", "merge"]
    d.config()
    d.envelope(3, "/jobs alpha")
    d.tick()
    assert d.beat["state"] == "config-invalid" and d.beat["acked_through"] == 2
    assert [r["inbox_seq"] for r in d.rows(1)] == [1, 2, None] and "remote.commands" in d.rows(3)[0]["reason"]
    d.central["remote"]["commands"] = ["status"]
    d.config()
    d.tick()
    assert d.beat["state"] == "ok" and d.beat["acked_through"] == 3


def test_a_project_can_only_opt_out():
    d = Desk()
    d.config({"remote": {"enabled": False}}, "beta")
    assert "opted out" in d.say("/jobs beta")
    d.config({"remote": {"enabled": True, "commands": ["retry"]}}, "beta")
    assert "opted out" in d.say("/jobs beta"), "what it may not say turns it off"
    d.say("/nope")
    told = [r["reason"] for r in d.rows(1) if r["step"] == "config"]
    assert len(told) == 1 and "beta" in told[0], told
    (d.home / "projects" / "beta" / "config.json").unlink()
    assert "opted out" in d.say("/jobs beta")
    assert "opted out" not in (d.say("/jobs alpha") or "")


def test_a_clock_set_back_starts_the_wait_again():
    d = Desk()
    d.envelope(2)
    d.tick()
    d.now -= timedelta(seconds=10)
    d.tick(0)
    assert d.beat["acked_through"] == 0, "1 may still come"
    d.envelope(1)
    d.tick()
    assert inbox(d) == [(1, "refused", "unknown command"), (2, "refused", "unknown command")]


def test_the_wait_goes_on_over_a_restart():
    d = Desk()
    d.envelope(2)
    for seconds, through in ((0, 0), (30, 0), (29, 0), (2, 2)):
        d.now += timedelta(seconds=seconds)
        assert serve(d)[0] == 0  # a process of its own each time
        assert d.state["inbox_through"] == through, seconds
    assert inbox(d) == [(None, "gap", "inbox files 1 to 1 never came"), (2, "refused", "unknown command")]


def test_a_log_cut_back_with_its_state_is_not_served():
    d = Desk()
    d.say("/nope")
    old = {name: (d.remote / name).read_bytes() for name in ("audit.jsonl", "state.json")}
    d.say("/nope")
    for name, data in old.items():  # the two agree, and only heartbeat.json, in another volume, knows of the row
        (d.remote / name).write_bytes(data)
    beat = d.beat
    code, said = serve(d)
    assert code == 1 and "truncated after row 1" in said and "heartbeat.json" in said, said
    assert d.beat == beat


def test_every_refusal_of_a_command_has_its_row():
    d = Desk()
    for seq in range(1, 36):
        d.envelope(seq)
    d.tick()
    d.tick()
    assert [r["inbox_seq"] for r in d.rows(1)] == list(range(1, 36)) and d.state["refusals"] is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
