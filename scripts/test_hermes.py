"""RM-067 slice 7b: deploy/hermes.py's Telegram side, against a stand-in Telegram on this machine's loopback address.
No real network, no real token, no factory home. The file side is in scripts/test_hermes_files.py.

Run from anywhere: python scripts/test_hermes.py
"""

import contextlib
import http.client
import io
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

for variable in [name for name in os.environ if name.lower().endswith("_proxy")]:
    del os.environ[variable]  # a proxy set on this machine must not get in between, whatever the case of its name
os.environ["no_proxy"] = "127.0.0.1"  # nor one in the Windows registry, which urllib reads only without any of them
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_hermes_files as files  # noqa: E402
from test_hermes_files import ROOT, START, hermes, raises  # noqa: E402

hermes.os.fsync = lambda fd: None  # most of the time here; test_hermes_files.py proves the flush
TOKEN = "1234567:" + "stand-in_token_" * 2
SECRET = TOKEN.split(":")[1]
USER, CHAT = 123456789, 987654321
OK = {"ok": True, "result": []}


def slowly(handler):
    """From here on the handler's answer goes out a byte at a time."""
    write = handler.wfile.write

    def one_by_one(data):
        for n in range(len(data)):
            write(data[n:n + 1])
            time.sleep(0.05)

    handler.wfile.write = one_by_one


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        method = re.fullmatch(rf"/bot{TOKEN}/(getUpdates|sendMessage)", self.path)
        assert method and self.headers["Content-Type"] == "application/json", self.path
        status, answer, *headers = self.server.answer(method[1], json.loads(body))
        answer = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        if self.server.slow == "answer":
            slowly(self)
        self.send_response(status)
        for name, value in [("Content-Length", str(len(answer))), *headers]:
            self.send_header(name, value)
        self.end_headers()
        if self.server.slow == "body":
            slowly(self)
        until = time.monotonic() + 5
        while self.server.slow == "endless" and time.monotonic() < until:
            self.wfile.write(answer * 10_000)
        self.wfile.write(answer)

    def do_GET(self):  # a redirect that was followed
        self.server.strays.append(self.path)
        self.send_error(404)

    def log_message(self, *args):
        pass


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):  # Hermes gave the call up, as a test wants it to
            super().handle_error(request, client_address)


class Api(Server):
    """Telegram's two methods as its documentation has them. What is in script[method] is answered first, in order."""

    def __init__(self, case):
        super().__init__(("127.0.0.1", 0), Handler)
        self.case, self.updates, self.calls, self.strays = case, [], [], []
        self.script, self.refuse, self.hold = {"getUpdates": [], "sendMessage": []}, {}, 0
        self.slow = None
        self.url = f"http://127.0.0.1:{self.server_address[1]}"
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    def answer(self, method, params):
        self.calls.append((method, params))
        if self.script[method]:
            return self.script[method].pop(0)
        if method == "sendMessage":
            for part, status in self.refuse.items():
                if part in params["text"]:
                    return status, failed(status)
            self.case.sent.append(params["text"])
            return 200, {"ok": True, "result": {"message_id": len(self.case.sent)}}
        # An offset confirms every update below it, and Telegram forgets those.
        self.updates = [u for u in self.updates if u["update_id"] >= params.get("offset", 0)]
        if not self.updates:
            self.case.now += params["timeout"]  # nothing to tell: the call is held for that long
            time.sleep(self.hold)
        return 200, {"ok": True, "result": self.updates[:params["limit"]]}

    def polls(self):
        return [params for method, params in self.calls if method == "getUpdates"]


def failed(status, **parameters):
    return {"ok": False, "error_code": status, "description": f"{TOKEN} refused", "parameters": parameters}


class Chat(files.Case):
    """A Hermes with its Telegram side, one round at a time. Its clock moves by what it waits, without waiting."""

    def __init__(self):
        super().__init__()
        self.api, self.slept, self.log = Api(self), [], io.StringIO()
        self.beat()
        self.start()

    def start(self):
        """Also a restart."""
        hermes.API = self.api.url
        self.bot = hermes.Telegram(TOKEN, USER, CHAT, clock=lambda: self.now, sleep=self.sleep)
        self.send = self.bot.send
        self.h = self.hermes()

    def sleep(self, seconds):
        assert 0 <= seconds <= hermes.POLL, seconds
        self.slept.append(seconds)
        self.now += seconds

    def rounds(self, n=1):
        for _ in range(n):
            self.beat()
            with contextlib.redirect_stderr(self.log):
                self.bot.round(self.h)

    def arrives(self, *updates):
        self.api.updates += updates


def update(n, text="/status", date=START, **over):
    """An update as Telegram sends it, with more fields than Hermes reads."""
    return {"update_id": n, "message": {
        "message_id": 70 + n, "from": {"id": USER, "is_bot": False, "first_name": "Op", "language_code": "en"},
        "chat": {"id": CHAT, "first_name": "Op", "type": "private"}, "date": date, "text": text,
        "entities": [{"offset": 0, "length": 5, "type": "bot_command"}], **over}}


# --- getUpdates: what the operator wrote ---

def test_the_operators_message_becomes_an_envelope():
    case = Chat()
    case.arrives(update(5, "/stop alpha 004-dark-mode \u00e9\U0001f600", date=START - 9))
    case.rounds()
    assert case.inbox() == ["1.json"]
    assert case.envelope(1) == {
        "v": 1, "seq": 1, "at": hermes.stamp(START - 9), "source": "telegram", "update_id": 5, "from": USER,
        "chat": CHAT, "chat_type": "private", "message_id": 75, "text": "/stop alpha 004-dark-mode \u00e9\U0001f600"}
    assert case.state()["last_update_id"] == 5 and case.state()["dropped"] == 0


def test_what_is_not_the_operators_text_in_the_private_chat_is_dropped_and_counted():
    others = [
        update(1, chat={"id": CHAT, "type": "group"}), update(2, chat={"id": -100, "type": "supergroup"}),
        update(3, chat={"id": CHAT + 1, "type": "private"}), update(4, **{"from": {"id": USER + 1}}),
        update(5, text=None), update(6, text=["/status"]), update(7, **{"from": None}), update(8, chat=CHAT),
        update(9, chat={"id": str(CHAT), "type": "private"}), update(10, message_id=None), update(11, date="now"),
        {"update_id": 12, "edited_message": update(12)["message"]}, {"update_id": 13, "message": "/status"},
        {"update_id": 14, "channel_post": update(14)["message"]}, {"update_id": 15},
        {"update_id": 16, "callback_query": {"from": {"id": USER}, "data": "/status"}}]
    photo = update(17)
    del photo["message"]["text"]
    photo["message"].update(photo=[], caption="/pause all")
    no_sender = update(18)
    del no_sender["message"]["from"]
    case = Chat()
    case.arrives(*others, photo, no_sender)
    case.rounds()
    assert case.inbox() == [] and case.sent == [], "a stranger gets no answer"
    assert (case.state()["dropped"], case.state()["last_update_id"]) == (18, 18)
    case.start()  # before Telegram heard that they arrived, so it sends them again
    case.rounds()
    assert case.state()["dropped"] == 18, "each is counted once"
    case.arrives(update(19))
    case.rounds()
    assert case.inbox() == ["1.json"]


def test_a_message_that_holds_the_secret_of_the_bot_token_is_dropped():
    # The one BotFather sends with the new token, forwarded by mistake: control must never hold it. The part before the
    # colon is the bot's id, which everyone may know; the part after it is the secret, also without that id.
    number = TOKEN.split(":")[0]
    quotes = [f"Use this token to access the HTTP API: {TOKEN}", SECRET, f"my token is {number}: {SECRET}",
              f"{number}:\n{SECRET}", f"https://example.org/bot{number}%3A{SECRET}/getMe",
              f"{SECRET[:9]}\n{SECRET[9:]}", f"{number}:{SECRET[:20]} {SECRET[20:]}", "\u200b".join(SECRET)]
    case = Chat()
    case.arrives(*(update(n, text) for n, text in enumerate(quotes, 1)), update(50, f"/status {number}:"))
    case.rounds()
    assert case.inbox() == ["1.json"] and case.envelope(1)["update_id"] == 50
    assert case.state()["dropped"] == len(quotes)


def test_a_repeated_update_is_one_envelope():
    case = Chat()
    case.api.script["getUpdates"] = [(200, {"ok": True, "result": [update(7), update(7)]}),
                                     (200, {"ok": True, "result": [update(7), update(8)]})]
    case.rounds(2)
    assert [case.envelope(n)["update_id"] for n in (1, 2)] == [7, 8] and len(case.inbox()) == 2
    assert case.state()["dropped"] == 0


def test_an_update_is_confirmed_only_once_its_envelope_is_on_disk():
    case = Chat()
    case.arrives(*(update(n) for n in range(1, 4)))
    case.rounds()
    assert "offset" not in case.api.polls()[0] and len(case.api.updates) == 3
    case.rounds()
    assert case.api.polls()[1]["offset"] == 4 and case.api.updates == []
    assert len(case.inbox()) == 3


def test_a_hermes_that_cannot_write_the_envelope_leaves_the_update_with_telegram():
    case = Chat()
    case.arrives(update(1))
    write = hermes.write_json

    def full(path, value, *most):
        raise OSError(28, "No space left on device")

    hermes.write_json = full
    try:
        raises(OSError, case.rounds)
    finally:
        hermes.write_json = write
    case.start()
    case.rounds()
    assert case.envelope(1)["update_id"] == 1


def test_the_first_message_after_a_quiet_week_is_not_confirmed_unread():
    # Telegram then numbers on from a random update_id. One below an old offset would be forgotten, not delivered.
    case = Chat()
    case.arrives(update(900_000_000))
    case.rounds(3)
    case.arrives(update(5))
    case.rounds()
    assert [case.envelope(n)["update_id"] for n in (1, 2)] == [900_000_000, 5]
    case.start()
    case.arrives(update(3))  # and after a restart
    case.rounds()
    assert len(case.api.updates) == 2


def test_the_first_message_after_a_long_outage_is_not_confirmed_unread():
    # The same when the polls failed all that time: the offset of the last batch is then as old as the outage.
    case = Chat()
    case.arrives(update(900_000_000))
    case.rounds()
    case.api.script["getUpdates"] = [(502, b"")] * 3
    while case.api.script["getUpdates"]:
        case.rounds()
    case.api.updates.clear()  # Telegram keeps an update for a day
    case.arrives(update(5, "/pause all"))
    case.rounds(10)
    assert [case.envelope(n)["update_id"] for n in (1, 2)] == [900_000_000, 5] and len(case.inbox()) == 2
    assert case.state()["dropped"] == 0


def test_a_batch_whose_confirmation_failed_is_confirmed_later_and_comes_in_once():
    case = Chat()
    case.arrives(update(1), update(2, **{"from": {"id": USER + 1}}), update(3))
    case.rounds()
    case.api.script["getUpdates"] = [(502, b"")]
    case.rounds(10)
    assert case.api.updates == [], "confirmed"
    assert [case.envelope(n)["update_id"] for n in (1, 2)] == [1, 3] and len(case.inbox()) == 2
    assert case.state()["dropped"] == 1


def slow_link(case, fits):
    """From here on an answer with more than `fits` updates does not arrive in the time that its call has."""
    answer = case.api.answer

    def cut_short(method, params):
        status, got, *headers = answer(method, params)
        if method != "getUpdates" or len(got["result"]) <= fits:
            return status, got, *headers
        case.now += params["timeout"] + hermes.MARGIN
        return status, b'{"ok": true, "result": ['

    case.api.answer = cut_short


def stranger(n):
    return update(n, **{"from": {"id": USER + 1}})


def test_a_batch_that_fails_for_its_size_comes_in_one_by_one():
    # Strangers can fill a batch with messages that are too much for the time a call has, and stop the commands.
    case = Chat()
    slow_link(case, 1)
    case.arrives(*(update(n) for n in range(1, 6)))
    case.rounds(20)
    assert [json.loads(p.read_bytes())["update_id"] for p in sorted((case.remote_in / "in").iterdir())] == [
        1, 2, 3, 4, 5]


def test_strangers_on_a_slow_link_cost_two_failed_polls_and_not_one_for_each_message():
    # Each failed poll takes a minute, and control refuses a command that is older than confirm_minutes, 5 by default.
    for fits in (1, 3, 7, 19):
        case = Chat()
        case.rounds(2)  # idle, so the polls are long
        slow_link(case, fits)
        case.arrives(*(stranger(n) for n in range(1, 61)), update(61, "/pause all"))
        began = case.now
        while case.inbox() == [] and case.now < began + 600:
            case.rounds()
        assert case.inbox() and case.now - began <= 2 * (hermes.POLL + hermes.MARGIN + 2), (fits, case.now - began)


def test_a_stranger_who_goes_on_writing_does_not_keep_the_commands_out():
    case = Chat()
    case.rounds(2)
    slow_link(case, 1)
    began, sent = case.now, 0
    while case.now < began + 4500:
        while (date := began + 30 * sent) <= case.now:  # a message every 30 seconds, each 17th one the operator's
            sent += 1
            case.arrives(update(sent, "/pause all", date=date) if sent % 17 == 0 else stranger(sent))
        case.rounds()
        assert len(case.api.updates) <= 10, "what waits at Telegram does not grow"
        for name in case.inbox():
            late = case.now - hermes.when(case.envelope(int(name[:-5]))["at"])
            assert late <= 240, late
            (case.remote_in / "in" / name).unlink()  # as after control has read it
    assert case.h.inbox_next >= 9, "eight commands"


def test_a_failure_that_was_not_for_the_size_makes_the_batches_smaller_for_a_while_only():
    # Or strangers who write fast would keep the commands out after it, on any link.
    case = Chat()
    case.arrives(*(stranger(n) for n in range(1, 401)))  # so many that they do not run out here

    def limits(failures, rounds):
        case.api.script["getUpdates"] = [(502, b"")] * failures
        while case.api.script["getUpdates"]:
            case.rounds()
        case.api.calls.clear()
        while len(case.api.polls()) < rounds:
            case.rounds()
        return [p["limit"] for p in case.api.polls()]

    assert limits(5, 7) == [1, 2, 4, 8, 16, 20, 20], "an outage: one update failed too"
    assert limits(1, 7) == [1, 2, 4, 8, 10, 10, 10], "a size that failed is not tried again soon"
    case.now += 600
    assert limits(0, 3) == [10, 20, 20]


def test_a_backlog_comes_in_batches_and_nothing_is_lost():
    case = Chat()
    case.arrives(*(update(n, "\U0001f600" * 2048) for n in range(1, 51)))
    case.rounds(4)
    assert [case.envelope(n)["update_id"] for n in range(1, 51)] == list(range(1, 51))
    assert all(p["limit"] == hermes.BATCH for p in case.api.polls())


def test_only_messages_and_edits_are_asked_for():
    case = Chat()
    case.rounds()
    assert case.api.polls()[0]["allowed_updates"] == ["message", "edited_message"]


# --- sendMessage: what control wrote ---

def test_a_message_is_sent_as_plain_text_to_the_operators_chat():
    case = Chat()
    text = "alpha *004* <b>x</b> https://example.org \u00e9\U0001f600"
    case.outbox(1, text)
    case.rounds()
    assert [params for method, params in case.api.calls if method == "sendMessage"] == [
        {"chat_id": CHAT, "text": text, "link_preview_options": {"is_disabled": True}}]  # and so no parse_mode
    assert case.state()["sent_through"] == 1


def test_a_text_telegram_refuses_is_named_and_does_not_block_the_next():
    for status in (400, 403, 413):
        case = Chat()
        case.api.refuse = {"poison": status}
        for n, text in enumerate(("one", "poison", "three"), 1):
            case.outbox(n, text)
        case.rounds()
        assert case.sent == ["one", "outbox message 2 was refused by Telegram and was not sent", "three"], status
        assert case.state()["sent_through"] == 3
        case.rounds()
        case.start()
        case.rounds()
        assert len(case.sent) == 3, "once, also across a restart"


def test_a_chat_that_refuses_everything_holds_the_messages_until_it_takes_them():
    # The operator blocked the bot or never pressed Start. No message can get through, so passing over them loses all.
    case = Chat()
    case.api.refuse = {"": 403}
    for n in range(1, 4):
        case.outbox(n, f"m{n}")
    case.rounds(20)
    assert case.sent == [] and case.state()["sent_through"] == 0
    assert "HTTP 403" in case.log.getvalue()
    case.arrives(update(1))
    case.rounds()
    assert case.inbox() == ["1.json"], "commands still come in"
    case.api.refuse = {}
    case.now += hermes.HOLD_MAX
    case.rounds()
    assert case.sent == ["m1", "m2", "m3"]


def test_every_other_failure_keeps_the_message():
    ok = {"ok": True, "result": {}}
    for bad in [(401, failed(401)), (404, failed(404)), (408, b""), (409, failed(409)), (429, failed(429)),
                (429, b""), (500, b"<html>"), (502, failed(502)), (302, b""), (200, b""), (200, b"{"),
                (200, failed(200)), (200, []), (200, {"ok": 1}), (201, ok), (200, b"[" * 100_000), (200, b"\xff\xfe")]:
        case = Chat()
        case.api.script["sendMessage"] = [bad]
        case.outbox(1, "one")
        case.rounds()
        assert case.sent == [] and case.state()["sent_through"] == 0, bad
        case.now += hermes.HOLD_MAX
        case.rounds()
        assert case.sent == ["one"] and case.state()["sent_through"] == 1, bad


# --- waiting ---

def test_an_idle_hermes_polls_long_and_a_backlog_or_an_expected_reply_makes_it_short():
    case = Chat()
    case.rounds(3)
    # At once after a start, so that what waits in the outbox does not wait for Telegram.
    assert [p["timeout"] for p in case.api.polls()] == [0, 50, 50]
    case.api.calls.clear()
    for n in range(1, 2 * hermes.SEND_MAX + 2):
        case.outbox(n, f"m{n}")
    case.rounds(4)
    assert [p["timeout"] for p in case.api.polls()] == [50, 0, 0, 50]
    assert len(case.sent) == 2 * hermes.SEND_MAX + 1

    # control answers a command within seconds, or a minute when it runs the engine: a long poll would sit on the reply.
    case.arrives(update(1))
    case.rounds()
    case.api.calls.clear()
    began = case.now
    while case.api.calls == [] or case.api.polls()[-1]["timeout"] != 50:
        case.rounds()
    assert {p["timeout"] for p in case.api.polls()[:-1]} == {2}
    assert 90 <= case.now - 50 - began <= 95
    case.arrives(update(2, **{"from": {"id": USER + 1}}))
    case.rounds(2)
    assert case.api.polls()[-1]["timeout"] == 50, "a stranger's message speeds nothing up"


def test_failures_in_a_row_wait_longer_and_a_success_starts_over():
    case = Chat()
    case.api.script["getUpdates"] = [(500, b"")] * 8
    began, at = case.now, []
    while case.api.script["getUpdates"]:
        before = len(case.api.calls)
        case.rounds()
        if len(case.api.calls) > before:
            at.append(case.now - began)
    waits = [b - a for a, b in zip(at, at[1:])]
    assert waits == [2, 4, 8, 16, 32, 60, 60], waits
    case.rounds(5)
    case.api.script["getUpdates"] = [(500, b"")]
    case.rounds()
    case.slept.clear()
    case.rounds()
    assert case.slept == [2]


def test_telegrams_retry_after_is_kept_to_and_the_operators_commands_still_come_in():
    case = Chat()
    case.api.script["sendMessage"] = [(429, failed(429, retry_after=130))]
    case.outbox(1, "one")
    case.rounds()
    began = case.now
    case.arrives(update(1, "/pause all"))
    case.rounds()
    assert case.inbox() == ["1.json"], "the pause does not wait for the send"
    while case.sent == []:
        assert len([c for c in case.api.calls if c[0] == "sendMessage"]) == 1
        case.rounds()
    assert 130 <= case.now - began <= 135, case.now - began


def test_a_retry_after_that_makes_no_sense_does_not_stop_hermes_for_good():
    for after in (10 ** 14, 10 ** 400, -5, 0, True, 2.5, "9", None, []):
        case = Chat()
        case.api.script["sendMessage"] = [(429, failed(429, retry_after=after))]
        case.outbox(1, "one")
        case.rounds()
        assert case.bot.held("sendMessage") >= 2, after
        case.now += hermes.RETRY_AFTER_MAX
        case.rounds()
        assert case.sent == ["one"], after


def test_alerts_still_go_out_while_getupdates_is_refused():
    # 409: a webhook is set on the bot, or another program polls it.
    case = Chat()
    case.api.script["getUpdates"] = [(409, failed(409))] * 50
    case.rounds(2)
    case.outbox(1, "line stopped")
    case.rounds(3)
    assert case.sent == ["line stopped"] and case.api.script["getUpdates"]
    assert "HTTP 409" in case.log.getvalue()


def test_a_getupdates_that_is_held_for_long_does_not_hold_the_alerts():
    # The test above has short waits, which a round sleeps out before its tick.
    case = Chat()
    case.api.script["getUpdates"] = [(429, failed(429, retry_after=1800))]
    case.rounds()
    case.outbox(1, "line stopped")
    began = case.now
    while case.sent == [] and case.now < began + 1800:
        case.rounds()
    assert case.sent == ["line stopped"] and case.now - began <= hermes.POLL, case.now - began
    assert case.bot.held("getUpdates") > 1700


def test_a_getupdates_that_is_held_does_not_slow_down_what_goes_out():
    # A reply that is expected, a backlog and a send to try again are as quick as while the polls work.
    case = Chat()
    case.arrives(update(1))
    case.rounds()
    case.api.script["getUpdates"] = [(429, failed(429, retry_after=1800))]
    case.rounds()
    case.rounds(2)
    assert case.slept == [hermes.REPLY_POLL] * 2, "a reply is expected"
    case.now += hermes.REPLY_WAIT
    for n in range(1, 2 * hermes.SEND_MAX + 2):
        case.outbox(n, f"m{n}")
    case.slept.clear()
    case.rounds(3)
    assert case.slept == [50, 0, 0] and len(case.sent) == 2 * hermes.SEND_MAX + 1, "a backlog"
    case.api.script["sendMessage"] = [(429, failed(429, retry_after=7))]
    case.outbox(99, "again")
    case.slept.clear()
    case.rounds(2)
    assert case.slept == [50, 7] and case.sent[-1] == "again", "a send to try again"
    assert case.bot.held("getUpdates") > 1500


def test_a_log_that_cannot_be_written_stops_nothing():
    # A full disk, or a reader of the log that is gone. The operator's /pause matters more than the line about it.
    case = Chat()
    reader, writer = os.pipe()
    os.close(reader)
    case.log = open(writer, "w")
    raises(OSError, lambda: print("x", file=case.log, flush=True))
    case.api.refuse = {"poison": 400}
    case.outbox(1, "poison")
    case.outbox(2, "two")
    case.arrives(update(1, "/pause all"))
    case.rounds(2)
    assert case.inbox() == ["1.json"] and case.state()["sent_through"] == 2
    assert case.sent == ["outbox message 1 was refused by Telegram and was not sent", "two"]
    with contextlib.suppress(OSError):
        case.log.close()


def test_hermes_json_shows_when_telegram_last_answered():
    # It is what the dashboard shows as Hermes's age. A Hermes that Telegram refuses must not look alive there.
    case = Chat()
    case.api.script["getUpdates"] = [(401, failed(401))]
    case.rounds()
    assert case.state()["at"] == hermes.stamp(0), "it never answered"
    case.rounds(2)
    answered = case.state()["at"]
    assert answered >= hermes.stamp(START)
    case.now += 10
    case.api.script["getUpdates"] = [(401, failed(401))] * 50
    case.rounds(20)
    assert case.state()["at"] == answered and case.now > START + 300
    case.start()
    case.rounds()
    assert case.state()["at"] == answered, "nor after a restart"


def test_an_answer_that_is_not_a_list_of_updates_is_a_failure_and_writes_nothing():
    good = update(5)
    for result in (None, {}, "x", 5, [None], [[]], [{}], [{**good, "update_id": "5"}], [{**good, "update_id": True}],
                   [{**good, "update_id": -1}], [good, {"message": good["message"]}]):
        case = Chat()
        case.api.script["getUpdates"] = [(200, {"ok": True, "result": result})]
        case.rounds()
        assert case.inbox() == [] and case.bot.held("getUpdates") == 2, result
        assert "getUpdates" in case.log.getvalue(), result
        case.arrives(good)
        case.rounds(2)
        assert case.inbox() == ["1.json"], result


def test_a_poll_that_telegram_holds_to_the_end_is_no_failure():
    # Held for real here, for longer than the poll or the margin alone: the answer also needs its time on the way.
    case = Chat()
    case.rounds()
    real = hermes.POLL, hermes.MARGIN
    hermes.POLL, hermes.MARGIN = 3, 3
    case.api.hold = 3.5
    try:
        case.rounds()
    finally:
        hermes.POLL, hermes.MARGIN = real
    assert case.api.polls()[-1]["timeout"] == 3 and case.bot.failed == {}, case.log.getvalue()
    assert real[1] >= 5


def test_an_answer_that_is_too_large_is_a_failure():
    # The rest of it is not read. It would be taken otherwise, so nothing else here refuses it.
    case = Chat()
    case.api.script["getUpdates"] = [
        (200, b'{"ok": true, "result": [], "x": "' + b"x" * hermes.ANSWER_MAX + b'"}')]
    case.rounds()
    assert "getUpdates: JSONDecodeError" in case.log.getvalue() and case.bot.held("getUpdates") == 2


def given_up(case, limit=0.3):
    """One round of a call whose answer would take longer than `limit`. It must end in a timeout, and not much later."""
    margin, hermes.MARGIN = hermes.MARGIN, limit
    try:
        began = time.monotonic()
        case.rounds()
        took = time.monotonic() - began
    finally:
        hermes.MARGIN = margin
    assert took < 15 and "getUpdates: TimeoutError" in case.log.getvalue(), (took, case.log.getvalue())


def test_a_telegram_that_does_not_answer_is_given_up():
    case = Chat()
    stuck = threading.Event()
    answer = case.api.answer

    def slow(method, params):
        stuck.wait(30)
        return answer(method, params)

    case.api.answer = slow
    try:
        given_up(case)
    finally:
        stuck.set()


def test_an_answer_that_trickles_in_is_given_up():
    # A socket's own timeout starts again with every byte. Until the call ends nothing is sent and hermes.json ages.
    for slow in ("answer", "body"):
        case = Chat()
        case.api.slow = slow
        case.api.script["getUpdates"] = [(200, json.dumps(OK).encode() + b" " * 600)]
        given_up(case)
    case = Chat()
    with proxied(case, b"HTTP/1.1 200 OK\r\nX: " + b"x" * 600 + b"\r\n\r\n", slow=True) as seen:
        given_up(case)
    assert seen


def test_an_answer_that_comes_in_fast_and_never_ends_is_given_up():
    # No read ever waits for it, so no timeout of the socket ends it. The stand-in stops after 5 seconds.
    case = Chat()
    case.api.slow = "endless"
    case.api.script["getUpdates"] = [(200, b"1\r\n \r\n", ("Transfer-Encoding", "chunked"))]
    given_up(case)


def test_the_proxys_answer_and_telegrams_have_one_time_limit_together():
    answers = b"HTTP/1.1 200 OK\r\n\r\n", b'HTTP/1.1 200\r\n\r\n{"ok":true,"result":[]}'
    secure = http.client.HTTPSConnection.connect
    http.client.HTTPSConnection.connect = http.client.HTTPConnection.connect  # no TLS inside the tunnel: no certificate
    try:
        case = Chat()
        with proxied(case, *answers) as seen:
            case.rounds()
        assert case.bot.failed == {} and any(line.startswith(b"POST /bot") for line in seen), case.log.getvalue()
        with proxied(case, *answers, slow=True):
            given_up(case, 2.5)  # the first takes 1 second and the second 2
    finally:
        http.client.HTTPSConnection.connect = secure


# --- the token ---

def test_the_token_goes_to_telegram_only():
    text = (ROOT / "deploy" / "hermes.py").read_text(encoding="utf-8")
    assert re.findall(r"https?://[^\s\"']+", text) == ["https://api.telegram.org"]
    case, other = Chat(), Chat()
    away = ("Location", f"{other.api.url}/bot{TOKEN}/getUpdates")
    for status in (301, 302, 303, 307, 308):
        case.api.script["getUpdates"].append((status, b"", away))
        case.api.script["sendMessage"].append((status, b"", away))
    case.outbox(1, "one")
    while case.api.script["getUpdates"] or case.api.script["sendMessage"]:
        case.rounds()
    assert other.api.calls == other.api.strays == [], "a redirect is not followed"


@contextlib.contextmanager
def proxy(*answers, slow=False):
    """A proxy that gives these answers to the requests of a connection, the first one to the CONNECT: its address, and
    the lines it has seen."""
    seen = []

    class Proxy(socketserver.StreamRequestHandler):
        def handle(self):
            if slow:
                slowly(self)
            for answer in answers:
                body = 0
                while (line := self.rfile.readline()) not in (b"\r\n", b""):
                    seen.append(line)
                    if line.lower().startswith(b"content-length:"):
                        body = int(line.split(b":")[1])
                self.rfile.read(body)
                self.wfile.write(answer)

    with Server(("127.0.0.1", 0), Proxy) as server:
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}", seen
        finally:
            server.shutdown()


@contextlib.contextmanager
def proxied(case, *answers, slow=False):
    """The case's Hermes behind such a proxy: what the proxy has seen."""
    with proxy(*answers, slow=slow) as (url, seen):
        os.environ["HTTPS_PROXY"] = url
        try:
            hermes.API = "https://telegram.invalid"  # no such host: a call that misses the proxy reaches no one
            case.bot = hermes.Telegram(TOKEN, USER, CHAT, clock=lambda: case.now, sleep=case.sleep)
            yield seen
        finally:
            del os.environ["HTTPS_PROXY"]


def test_the_proxy_sees_the_host_and_not_the_token():
    case = Chat()
    with proxied(case, b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n") as seen:
        case.rounds()
    assert seen[0].startswith(b"CONNECT telegram.invalid:443 HTTP/1."), seen
    assert SECRET.encode() not in b"".join(seen)
    assert "getUpdates" in case.log.getvalue() and SECRET not in case.log.getvalue(), case.log.getvalue()


def test_these_tests_do_not_use_the_proxy_of_this_machine():
    # On Linux https_proxy goes before HTTPS_PROXY, so the test above would send its CONNECT to a proxy out there.
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import test_hermes\n"
            "test_hermes.test_the_proxy_sees_the_host_and_not_the_token()")
    with proxy(b"HTTP/1.1 403 Forbidden\r\n\r\n") as (url, seen):
        r = subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts")], capture_output=True, text=True,
                           timeout=60, env={**os.environ, "https_proxy": url, "all_proxy": url, "no_proxy": "",
                                            "TMPDIR": str(files.TMP)})
    assert seen == [] and r.returncode == 0, (seen, r.stderr)


def environment(**over):
    env = {**os.environ, "TELEGRAM_BOT_TOKEN": TOKEN, "HERMES_USER_ID": str(USER), "HERMES_CHAT_ID": str(CHAT), **over}
    return {name: value for name, value in env.items() if value is not None}


def test_it_runs_and_the_token_is_in_no_file_and_no_log():
    case = Chat()
    case.stop()
    case.now, case.api.hold = time.time(), 0.2  # that process has a real clock
    case.beat()
    case.api.refuse = {"poison": 400}
    case.api.script["getUpdates"] = [(401, failed(401)), (302, b"", ("Location", f"/bot{TOKEN}/x"))]
    case.api.script["sendMessage"] = [(200, b"not JSON " + TOKEN.encode())]
    case.outbox(1, "poison")
    case.outbox(2, "two")
    case.arrives(update(1, "/status"), update(2, TOKEN))
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import hermes\n"
            "hermes.API = sys.argv[2]; hermes.main(*sys.argv[3:])")
    out = case.dir / "output.txt"
    with open(out, "wb") as log:
        p = subprocess.Popen([sys.executable, "-c", code, str(ROOT / "deploy"), case.api.url, str(case.remote_in),
                              str(case.remote_out)], stdout=log, stderr=log, env=environment())
        try:
            until = time.monotonic() + 60
            while not (len(case.sent) == 2 and case.inbox() and any(p.get("offset") == 3 for p in case.api.polls())):
                assert p.poll() is None and time.monotonic() < until, (p.returncode, case.sent, out.read_text())
                time.sleep(0.05)
        finally:
            p.kill()
            p.wait(30)
    log = out.read_text(encoding="utf-8")
    assert "HTTP 401" in log and "HTTP 302" in log and "HTTP 400" in log and "getUpdates works" in log, log
    assert case.sent == ["outbox message 1 was refused by Telegram and was not sent", "two"]
    assert case.envelope(1)["text"] == "/status" and case.state()["dropped"] == 1
    everything = [p for p in case.dir.rglob("*") if p.is_file()]
    assert {"hermes.json", ".told.json", "output.txt", "1.json"} <= {p.name for p in everything}
    for path in everything:
        assert SECRET.encode() not in path.read_bytes(), path


def test_it_does_not_start_without_its_three_settings_and_does_not_repeat_them():
    case = Chat()
    case.stop()
    bad = [("TELEGRAM_BOT_TOKEN", v)
           for v in (None, "", SECRET, f"{TOKEN}/x", f"{TOKEN}\nX", f"x{TOKEN}", f"{TOKEN}\u00e9")]
    bad += [(name, v) for name in ("HERMES_USER_ID", "HERMES_CHAT_ID")
            for v in (None, "", "0", "-100123", "@operator", "12 34", "1.0", "\u0661\u0662", "9" * 40)]
    saved = dict(os.environ)
    for name, value in bad:
        try:
            env = environment(**{name: value})
            os.environ.clear()
            os.environ.update(env)
            why = str(raises(SystemExit, lambda: hermes.main(case.remote_in, case.remote_out)))
        finally:
            os.environ.clear()
            os.environ.update(saved)
        assert name in why and SECRET not in why and (not value or value not in why), (name, value, why)
    assert case.api.calls == []
    r = subprocess.run([sys.executable, str(ROOT / "deploy" / "hermes.py")], capture_output=True, text=True, timeout=60,
                       env=environment(TELEGRAM_BOT_TOKEN=None))
    assert r.returncode == 1 and "TELEGRAM_BOT_TOKEN" in r.stderr and "Traceback" not in r.stderr, r.stderr


if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_"):
                test()
                print(f"ok  {name}", flush=True)
    finally:
        for case in files.Case.every:
            case.stop()  # Windows: a folder with an open file in it stays
        shutil.rmtree(files.TMP, ignore_errors=True)
    print("all passed")
