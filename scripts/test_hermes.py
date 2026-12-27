"""RM-067 slice 7b: deploy/hermes.py's Telegram side, against a stand-in Telegram on this machine's loopback address.
No real network, no real token, no factory home. The file side is in scripts/test_hermes_files.py.

Run from anywhere: python scripts/test_hermes.py
"""

import contextlib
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

os.environ["no_proxy"] = "127.0.0.1"  # a proxy set on this machine must not get in between
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_hermes_files as files  # noqa: E402
from test_hermes_files import ROOT, START, hermes, raises  # noqa: E402

hermes.os.fsync = lambda fd: None  # most of the time here; test_hermes_files.py proves the flush
TOKEN = "1234567:" + "stand-in_token_" * 2
SECRET = TOKEN.split(":")[1]
USER, CHAT = 123456789, 987654321
OK = {"ok": True, "result": []}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        method = re.fullmatch(rf"/bot{TOKEN}/(getUpdates|sendMessage)", self.path)
        assert method and self.headers["Content-Type"] == "application/json", self.path
        status, answer, *headers = self.server.answer(method[1], json.loads(body))
        answer = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        self.send_response(status)
        for name, value in [("Content-Length", str(len(answer))), *headers]:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(answer)

    def do_GET(self):  # a redirect that was followed
        self.server.strays.append(self.path)
        self.send_error(404)

    def log_message(self, *args):
        pass


class Api(socketserver.ThreadingTCPServer):
    """Telegram's two methods as its documentation has them. What is in script[method] is answered first, in order."""
    daemon_threads = True

    def __init__(self, case):
        super().__init__(("127.0.0.1", 0), Handler)
        self.case, self.updates, self.calls, self.strays = case, [], [], []
        self.script, self.refuse, self.hold = {"getUpdates": [], "sendMessage": []}, {}, 0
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

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):  # Hermes gave the call up, as a test wants it to
            super().handle_error(request, client_address)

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


def test_a_message_that_quotes_the_bot_token_is_dropped():
    # The one BotFather sends with the new token, forwarded by mistake: control must never hold it.
    case = Chat()
    case.arrives(update(1, f"Use this token to access the HTTP API: {TOKEN}"), update(2))
    case.rounds()
    assert case.envelope(1)["update_id"] == 2 and case.state()["dropped"] == 1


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


def test_a_telegram_that_does_not_answer_is_given_up():
    case = Chat()
    margin, hermes.MARGIN = hermes.MARGIN, 0.3
    stuck = threading.Event()
    answer = case.api.answer

    def slow(method, params):
        stuck.wait(20)
        return answer(method, params)

    case.api.answer = slow
    try:
        began = time.monotonic()
        case.rounds()
        assert time.monotonic() - began < 15 and "TimeoutError" in case.log.getvalue(), case.log.getvalue()
    finally:
        hermes.MARGIN = margin
        stuck.set()
    assert margin >= 5, "a long poll that Telegram ends on time is no failure"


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


def test_the_proxy_sees_the_host_and_not_the_token():
    seen = []

    class Proxy(socketserver.StreamRequestHandler):
        def handle(self):
            while (line := self.rfile.readline()) not in (b"\r\n", b""):
                seen.append(line)
            self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

    case = Chat()
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Proxy) as proxy:
        threading.Thread(target=proxy.serve_forever, args=(0.05,), daemon=True).start()
        os.environ["HTTPS_PROXY"] = f"http://127.0.0.1:{proxy.server_address[1]}"
        try:
            case.start()
            hermes.API = "https://api.telegram.org"
            case.bot = hermes.Telegram(TOKEN, USER, CHAT, clock=lambda: case.now, sleep=case.sleep)
            case.rounds()
        finally:
            del os.environ["HTTPS_PROXY"]
            proxy.shutdown()
    assert seen[0].startswith(b"CONNECT api.telegram.org:443 HTTP/1."), seen
    assert SECRET.encode() not in b"".join(seen)
    assert "getUpdates" in case.log.getvalue() and SECRET not in case.log.getvalue(), case.log.getvalue()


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
            while not (len(case.sent) == 2 and case.inbox() and any("offset" in p for p in case.api.polls())):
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
