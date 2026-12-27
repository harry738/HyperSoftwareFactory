"""deploy/prober.py (RM-071): what it refuses, what it reports, and that nothing the target sent leaves it.

Run from anywhere: python factory/test_prober.py
Uses a local TLS server on 127.0.0.1 with the certificates in factory/fixtures/tls, and a stand-in name lookup, so it
needs no network, git, Docker, model or openssl. The Unix socket tests are skipped where Python has no AF_UNIX (Windows).
`--leaf-key` prints the server certificate's key, for the commands in factory/fixtures/tls/README.md.
"""

import contextlib
import errno
import hashlib
import http.server
import io
import ipaddress
import json
import os
import select
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TLS = ROOT / "factory" / "fixtures" / "tls"
HOST = "staging.project-alpha.example"  # a name on leaf.pem
CANARY = "CANARY-7f3a"  # in every part of the /canary response; no reply and no log line may hold it


def leaf_key_pem():
    """leaf.pem's key, derived from a fixed phrase so that no private key is committed: SEC 1 DER for P-256."""
    scalar = hashlib.sha256(b"HSF prober test leaf: public on purpose, trusted nowhere").digest()
    der = bytes.fromhex("30310201010420") + scalar + bytes.fromhex("a00a06082a8648ce3d030107")
    return ssl.DER_cert_to_PEM_cert(der).replace("CERTIFICATE", "EC PRIVATE KEY")


if sys.argv[1:] == ["--leaf-key"]:
    sys.exit(print(leaf_key_pem(), end=""))

sys.path.insert(0, str(ROOT / "deploy"))
import prober  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="prober-test-"))
prober.ALLOW = TMP / "health"
prober.ALLOW.mkdir()
(prober.ALLOW / "project-alpha.txt").write_text(
    f"# staging\n{HOST}\nother.project-alpha.example # not on leaf.pem\n.canary.example\n10.0.0.1\n", encoding="utf-8")
(prober.ALLOW / "project-beta.txt").write_text("staging.project-beta.example\n", encoding="utf-8")

SEEN = []  # (path, headers) of every request the server got
STOP = threading.Event()  # ends the slow handlers, which also end by themselves after SLOW seconds
SLOW = 20
FLOOD = 8 * 1024 * 1024  # what /endless-chunk sends: far more than the prober may keep
MALFORMED = {  # path: an answer that is not HTTP, though http.client takes some of it
    "/negative-chunk": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n-5\r\nready\r\n0\r\n\r\n",
    "/chunk-not-hex": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\nready\r\n0\r\n\r\n",
    "/chunk-cut-short": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nff\r\nready",
    "/chunk-no-end": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nready",
    "/huge-chunk": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + b"f" * 5000 + b"\r\nready",
    "/huge-length": b"HTTP/1.1 200 OK\r\nContent-Length: " + b"9" * 5000 + b"\r\n\r\nready",
    "/bad-version": b"HTTP/9.9 200 OK\r\n\r\nready",
    "/bad-status": b"HTTP/1.1 20x OK\r\n\r\nready",
    "/long-header": b"HTTP/1.1 200 OK\r\nX-Note: " + b"x" * 70000 + b"\r\n\r\nready",
    "/many-headers": b"HTTP/1.1 200 OK\r\n" + b"X-Note: x\r\n" * 1000 + b"\r\nready",
    "/nothing": b"",
    "/only-interim": b"HTTP/1.1 103 Early Hints\r\n\r\n",
    "/cut-in-status-line": b"HTTP/1.1 200 OK",
    "/cut-after-status-line": b"HTTP/1.1 200 OK\r\n",
    "/cut-in-header": b"HTTP/1.1 200 OK\r\nContent-Type: text/ht",
    "/cut-after-header": b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n",
    "/cut-after-interim": b"HTTP/1.1 103 Early Hints\r\nLink: </a.css>\r\n",
    "/cut-after-switch": b"HTTP/1.1 101 Switching Protocols\r\n",
}


class Handler(http.server.BaseHTTPRequestHandler):
    def reply(self, body, code=200, length=None):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body) if length is None else length))
        self.send_header("Set-Cookie", "s=1")
        self.send_header("Location", "/ok")
        self.end_headers()
        self.wfile.write(body)

    def drip(self, data):
        end = time.monotonic() + SLOW
        while time.monotonic() < end and not STOP.is_set():
            self.wfile.write(data)
            time.sleep(0.05)

    def do_GET(self):
        SEEN.append((self.path, dict(self.headers)))
        path = self.path
        if path == "/redirect":
            self.reply(b"", 302)
        elif path == "/canary":
            self.wfile.write(f"HTTP/1.1 200 {CANARY}\r\nX-Note: {CANARY}\r\n\r\n{CANARY}".encode())
        elif path == "/marker-in-cap":
            self.reply(b"x" * (prober.BODY_CAP - 5) + b"ready" + b"x" * 100)
        elif path == "/marker-past-cap":
            self.reply(b"x" * (prober.BODY_CAP - 4) + b"ready")
        elif path == "/chunked":
            self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nrea\r\n2\r\ndy\r\n0\r\n\r\n")
        elif path == "/cut-short":
            self.reply(b"ready", length=500)
        elif path in MALFORMED:
            self.wfile.write(MALFORMED[path])
        elif path == "/endless-chunk":
            self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n-1\r\n")
            for _ in range(FLOOD // 65536):
                self.wfile.write(b"x" * 65536)
        elif path.startswith("/interim-"):
            self.wfile.write(b"HTTP/1.1 %s Interim\r\nLink: </a.css>\r\n\r\n" % path.removeprefix("/interim-").encode() * 3)
            self.reply(b"status: ready")
        elif path == "/garbage":
            self.wfile.write(f"{CANARY} is not HTTP\r\n\r\n".encode())
        elif path == "/silent":
            STOP.wait(SLOW)
        elif path == "/drip-body":
            self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
            self.drip(b"x")
        elif path == "/drip-headers":
            self.wfile.write(b"HTTP/1.1 200 OK\r\nX-Note: ")
            self.drip(b"x")
        else:
            self.reply(b"status: ready")

    def log_message(self, *args):
        pass


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # the prober hung up, or refused the certificate


def start_server(cert="leaf.pem"):
    key = TMP / "leaf.key"
    key.write_text(leaf_key_pem(), encoding="ascii")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(TLS / cert, key)
    server = Server(("127.0.0.1", 0), Handler)
    # the handshake runs in the request's own thread, so one stalled client cannot hold up the next test
    server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


REAL_LOOKUP = socket.getaddrinfo
NAMES = {}  # what the stand-in lookup answers; any other name is not found
LOOKUPS = []  # every name looked up


def lookup(host, port, *args, **kwargs):
    if host == "127.0.0.1":  # socket.create_connection asks for the address it is given
        return REAL_LOOKUP(host, port, *args, **kwargs)
    LOOKUPS.append(host)
    if host not in NAMES:
        raise socket.gaierror(socket.EAI_NONAME, "not found")
    return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in NAMES[host]]


socket.getaddrinfo = lookup
SERVER_PORT = start_server()


@contextlib.contextmanager
def patched(owner, **values):
    old = {k: getattr(owner, k) for k in values}
    for k, v in values.items():
        setattr(owner, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(owner, k, v)


@contextlib.contextmanager
def local(names=(HOST,), trusted=True, **more):
    """The names point at the local server: its port and its loopback address are let through, and its CA is trusted
    the way an operator would add one, with SSL_CERT_FILE, so the prober's own TLS settings are what is tested."""
    NAMES.update({n: ["127.0.0.1"] for n in names})
    if trusted:
        os.environ["SSL_CERT_FILE"] = str(TLS / "ca.pem")
    try:
        with patched(prober, PORT=SERVER_PORT, public=lambda address: True, **more):
            yield
    finally:
        NAMES.clear()
        os.environ.pop("SSL_CERT_FILE", None)


def ask(path="/ok", **changes):
    """(the reply to a request with these changes, what was logged)."""
    req = {"project": "project-alpha", "url": f"https://{HOST}{path}", "status": 200, "contains": None,
           "max_ms": 20000, **changes}
    with contextlib.redirect_stdout(io.StringIO()) as out:
        reply = prober.answer(json.dumps(req).encode() + b"\n")
    assert list(reply) == ["ok", "status", "ms", "matched", "error"], reply
    assert type(reply["ok"]) is bool and type(reply["ms"]) is int, reply
    assert (reply["status"] is None) == (reply["error"] is not None), f"a status or an error, never both: {reply}"
    assert not (reply["ok"] and reply["error"]), reply
    return reply, out.getvalue()


def refused(**changes):
    """Whether a request is refused, before any name is looked up."""
    before = len(LOOKUPS)
    reply, _ = ask(**changes)
    assert reply["error"] != "not-allowed" or len(LOOKUPS) == before, "a refused request looked up a name"
    return reply["error"] == "not-allowed" and not reply["ok"]


def test_a_good_answer_is_ok_with_one_lookup_and_no_credentials():
    with local():
        SEEN.clear()
        LOOKUPS.clear()
        reply, _ = ask(contains="ready")
        assert {**reply, "ms": 0} == {"ok": True, "status": 200, "ms": 0, "matched": True, "error": None}, reply
        assert LOOKUPS == [HOST], "the name is resolved once"
        [(path, headers)] = SEEN
        assert path == "/ok" and headers["Host"].split(":")[0] == HOST, SEEN
        assert not {"cookie", "authorization", "proxy-authorization"} & {k.lower() for k in headers}, headers
        ask()  # the first answer set a cookie
        assert "cookie" not in {k.lower() for k in SEEN[-1][1]}, SEEN


def test_wrong_status_missing_marker_and_no_marker():
    with local():
        reply, _ = ask(status=204)
        assert not reply["ok"] and reply["status"] == 200 and reply["error"] is None, reply
        reply, _ = ask(contains="nope")
        assert not reply["ok"] and reply["matched"] is False and reply["status"] == 200, reply
        reply, _ = ask()
        assert reply["ok"] and reply["matched"] is None, reply
        assert ask("/chunked", contains="ready")[0]["ok"]


def test_a_redirect_is_reported_and_not_followed():
    with local():
        SEEN.clear()
        reply, _ = ask("/redirect")
        assert not reply["ok"] and reply["status"] == 302, reply
        assert ask("/redirect", status=302)[0]["ok"], "a 3xx can be the wanted status"
        assert [p for p, _ in SEEN] == ["/redirect"] * 2, SEEN


def test_a_late_answer_is_not_ok():
    def slow(*args):
        time.sleep(0.15)
        return 200, b""
    with patched(prober, fetch=slow):
        reply, _ = ask(max_ms=100)
    assert not reply["ok"] and reply["ms"] > 100 and reply["status"] == 200, reply


def test_malformed_requests_are_refused():
    good = {"project": "project-alpha", "url": f"https://{HOST}/", "status": 200, "contains": None, "max_ms": 1000}
    lines = [b"", b"\n", b"null", b"[]", b"{", b"\xff\xfe", b"[" * 60000, json.dumps(good).encode()[:-1],
             json.dumps({**good, "headers": {}}).encode(), json.dumps({**good, "method": "POST"}).encode(),
             *(json.dumps({k: v for k, v in good.items() if k != f}).encode() for f in good),
             *(json.dumps(good).encode()[:-1] + b", " + json.dumps({f: good[f]}).encode()[1:] for f in good)]  # f twice
    lines = [line.rstrip(b"\n") + b"\n" for line in lines]
    lines += [b"", json.dumps(good).encode(), json.dumps(good).encode() + b" " * prober.LINE_CAP + b"\n"]
    with contextlib.redirect_stdout(io.StringIO()):
        for line in lines:
            assert prober.answer(line) == {"ok": False, "status": None, "ms": 0, "matched": None,
                                           "error": "not-allowed"}, line[:80]
    bad = {"project": ["", ".", "..", "../project-alpha", "a/b", "a\\b", ".hidden", "project-alpha\n", 1, None, ["project-alpha"]],
           "status": [199, 400, 500, True, "200", 200.0, None],
           "max_ms": [99, 30001, 0, -1, True, "1000", 1000.0, float("nan"), float("inf"), None],
           "contains": ["x" * 65, 1, True, ["ready"], "\ud800"]}
    for field, values in bad.items():
        for value in values:
            assert refused(**{field: value}), (field, value)


def test_the_last_value_inside_each_limit_is_taken():
    assert not refused(status=200) and not refused(status=399) and not refused(contains="x" * 64)
    assert not refused(max_ms=100) and not refused(max_ms=30000)
    line = json.dumps({"project": "project-alpha", "url": f"https://{HOST}/", "status": 200, "contains": None,
                       "max_ms": 1000}).encode()
    with contextlib.redirect_stdout(io.StringIO()):
        assert prober.answer(line + b" " * (prober.LINE_CAP - len(line) - 1) + b"\n")["error"] == "dns"


def test_only_a_plain_https_url_is_taken():
    for url in [f"http://{HOST}/", f"HTTP://{HOST}/", f"ftp://{HOST}/", "file:///etc/passwd", HOST, f"//{HOST}/", "", None, 1,
                "https://", "https:///ok", f"https://user@{HOST}/", f"https://user:pass@{HOST}/", f"https://@{HOST}/",
                f"https://{HOST}/?a=1", f"https://{HOST}?a=1", f"https://{HOST}/?", f"https://{HOST}/#x", f"https://{HOST}#",
                f"https://{HOST}/a b", f"https://{HOST}/\r\nX-Injected: 1", f"https://{HOST}/\n", f"https://{HOST}\n",
                f" https://{HOST}/", f"https://{HOST}\\@evil.example/", f"https://{HOST}/\\x", f"https://{HOST}/\u00e9",
                f"https://{HOST}./", "https://[::1]/", "https://127.0.0.1/", "https://localhost/", "https://2130706433/"]:
        assert refused(url=url), url


def test_port_443_only():
    asked = []

    def fetch(host, path, *rest):
        asked.append((host, path))
        return 200, b""
    with patched(prober, fetch=fetch):
        assert prober.PORT == 443
        for port in (":8443", ":80", ":0443", ":4430", ":", ":443:443", ":-443", ":65979"):  # 65979 is 443 modulo 65536
            assert refused(url=f"https://{HOST}{port}/healthz"), port
        assert asked == [], asked
        for port in ("", ":443"):
            assert ask(url=f"https://{HOST}{port}/healthz")[0]["ok"], port
        assert ask(url=f"https://{HOST}")[0]["ok"] and ask(url=f"https://{HOST.upper()}/healthz")[0]["ok"]
    assert asked == [(HOST, "/healthz")] * 2 + [(HOST, "/"), (HOST, "/healthz")], asked


def test_the_host_must_be_on_the_projects_own_list():
    assert not refused() and not refused(url="https://a.canary.example/"), "listed names are looked up"
    for url in ["https://staging.project-beta.example/", "https://evil.example/", f"https://{HOST}.evil.example/",
                f"https://x.{HOST}/", "https://canary.example/", "https://xcanary.example/", "https://10.0.0.1/",
                "https://a.canary.example.evil.example/", "https://a.canary.examples/"]:
        assert refused(url=url), url
    assert refused(project="project-beta") and refused(project="project-gamma"), "no other project's list is used"
    (prober.ALLOW / "project-utf16.txt").write_text(HOST, encoding="utf-16")  # what PowerShell's `>` writes
    assert refused(project="project-utf16")
    (prober.ALLOW / "project-bom.txt").write_text(f"{HOST.upper()} # staging\n", encoding="utf-8-sig")
    assert not refused(project="project-bom"), "a byte order mark and capitals are read as proxy.py reads them"
    (prober.ALLOW / "project-new.txt").write_text("other.example\n", encoding="utf-8")
    assert refused(project="project-new")
    (prober.ALLOW / "project-new.txt").write_text(HOST, encoding="utf-8")
    assert not refused(project="project-new"), "the list is read on every request"


def test_private_addresses_are_refused_and_never_dialled():
    dialled = []

    def dial(address, *args, **kwargs):
        dialled.append(address)
        raise ConnectionRefusedError(errno.ECONNREFUSED, "refused")
    with patched(socket, create_connection=dial):
        for address in ["127.0.0.1", "127.8.8.8", "10.0.0.5", "172.17.0.1", "192.168.1.10", "169.254.169.254", "100.64.0.1",
                        "0.0.0.0", "::1", "::", "fe80::1", "fc00::1", "::ffff:10.0.0.5", "::ffff:127.0.0.1"]:
            assert not ipaddress.ip_address(address).is_global, address
            NAMES[HOST] = [address]
            assert ask()[0]["error"] == "refused-address", address
        for address in ["224.0.0.1", "239.255.255.250", "ff02::1", "ff0e::1"]:  # some of them count as global
            NAMES[HOST] = [address]
            assert ask()[0]["error"] == "refused-address", f"a multicast address is no host: {address}"
        assert dialled == [], dialled
        NAMES[HOST] = ["10.0.0.5", "8.8.8.8", "::1"]
        assert ask()[0]["error"] == "connect"
        assert dialled == [("8.8.8.8", 443)], "only the public address, by number, on 443"
        dialled.clear()
        NAMES[HOST] = ["8.8.8.8", "10.0.0.5", "9.9.9.9"]
        assert ask()[0]["error"] == "connect"
        assert dialled == [("8.8.8.8", 443), ("9.9.9.9", 443)], "each public address is tried"
        NAMES.clear()


def test_the_next_address_answers_when_the_first_refuses():
    dial = socket.create_connection

    def first_refuses(address, *args):
        if address[0] == "192.0.2.1":
            raise ConnectionRefusedError(errno.ECONNREFUSED, "refused")
        return dial(address, *args)
    with local(), patched(socket, create_connection=first_refuses):
        NAMES[HOST] = ["192.0.2.1", "127.0.0.1"]
        assert ask(contains="ready")[0]["ok"]


def test_nothing_the_target_sent_is_returned_or_logged():
    with local():
        for path, error in (("/canary", None), ("/garbage", "connect")):
            for marker in (None, CANARY, CANARY + "-missing"):
                reply, log = ask(path, contains=marker)
                assert reply["error"] == error, reply
                assert CANARY not in json.dumps(reply) and CANARY not in log, (reply, log)
        assert ask("/canary", contains=CANARY)[0]["matched"] is True


def test_the_body_is_read_up_to_the_cap():
    assert prober.BODY_CAP == 256 * 1024
    with local():
        assert ask("/marker-in-cap", contains="ready")[0]["ok"]
        reply, _ = ask("/marker-past-cap", contains="ready")
        assert not reply["ok"] and reply["matched"] is False, reply


def test_the_cap_holds_for_a_chunk_size_the_target_made_up():
    with local():
        ask()  # what one probe loads for the first time is not counted
        tracemalloc.start()
        try:
            reply, _ = ask("/endless-chunk", contains="ready")
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    assert not reply["ok"], reply
    assert peak < FLOOD / 4, f"the prober held {peak} bytes for a body capped at {prober.BODY_CAP}"


def test_a_malformed_answer_is_the_targets_failure():
    with local():
        for path in MALFORMED:
            for marker in ("ready", None):
                reply, log = ask(path, contains=marker)
                taken = path == "/huge-length" and reply["status"] == 200  # some versions of http.client ignore such a length
                assert (reply["error"] == "connect" or taken) and "FAIL" not in log, (path, marker, reply, log)


def test_an_interim_answer_is_not_the_answer():
    with local():
        for code in (100, 102, 103, 199):
            reply, _ = ask(f"/interim-{code}", contains="ready")
            assert reply["ok"] and reply["status"] == 200, (code, reply)
        assert ask("/interim-101")[0]["status"] == 101, "after a switch of protocol there is no other HTTP answer"


def test_tls_is_verified():
    with local(trusted=False):
        SEEN.clear()
        assert ask()[0]["error"] == "tls", "an unknown CA"
    with local(names=("other.project-alpha.example",)):
        assert ask(url="https://other.project-alpha.example/ok")[0]["error"] == "tls", "a certificate for another name"
    assert SEEN == [], "no request goes over a connection that did not verify"


def test_target_errors_have_their_own_codes():
    assert ask()[0]["error"] == "dns"
    long = "a" * 64 + ".canary.example"  # a label no lookup can encode
    with patched(socket, getaddrinfo=REAL_LOOKUP):
        assert ask(url=f"https://{long}/")[0]["error"] == "dns"
    with socket.socket() as s:  # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        with local():
            with patched(prober, PORT=s.getsockname()[1]):
                assert ask(max_ms=10000)[0]["error"] in ("connect", "timeout")  # Windows: a refusal takes 2 s to report
    with local():
        reply, _ = ask("/cut-short", contains="ready")
        assert reply["error"] == "connect" and not reply["ok"], f"a body shorter than its length is no answer: {reply}"


def test_max_ms_limits_the_whole_probe():
    with local():
        for path in ("/silent", "/drip-body", "/drip-headers"):
            start = time.monotonic()
            reply, _ = ask(path, max_ms=1000)
            assert reply["error"] == "timeout" and not reply["ok"], (path, reply)
            assert time.monotonic() - start < 8, f"{path} held the prober past max_ms"

        def slow_lookup(host, *args, **kwargs):
            STOP.wait(SLOW)
            raise socket.gaierror(socket.EAI_NONAME, "late")
        with patched(socket, getaddrinfo=slow_lookup):
            start = time.monotonic()
            assert ask(max_ms=300)[0]["error"] == "timeout"
            assert time.monotonic() - start < 8, "a slow name lookup held the prober past max_ms"


def test_hung_lookups_of_one_project_do_not_fail_another():
    freed = threading.Event()

    def lookup_beta_hangs(host, *args, **kwargs):
        if host == "staging.project-beta.example":
            freed.wait(SLOW)
        return lookup(host, *args, **kwargs)

    def beta():
        return ask(project="project-beta", url="https://staging.project-beta.example/", max_ms=100)[0]["error"]
    before = threading.active_count()
    with local(), patched(socket, getaddrinfo=lookup_beta_hangs):
        try:
            assert [beta() for _ in range(20)] == ["timeout"] * 20
            assert ask(contains="ready", max_ms=5000)[0]["ok"], "a healthy host fails for another host's name server"

            def none_left(thread):
                raise RuntimeError("can't start new thread")
            with patched(threading.Thread, start=none_left):
                reply, log = ask(max_ms=5000)
                assert reply["error"] == "internal" and "FAIL" in log, f"no thread left is the prober's failure: {reply}"
                assert reply["ms"] < 1000, "and is said at once"
        finally:
            freed.set()
        end = time.monotonic() + 8
        while threading.active_count() > before + 5 and time.monotonic() < end:
            time.sleep(0.05)
        assert threading.active_count() <= before + 5, "a lookup's thread ends with the lookup"


def test_the_handshake_gets_only_the_time_the_connection_left():
    dial = socket.create_connection

    def slow_dial(*args):
        raw = dial(*args)
        time.sleep(3)
        return raw
    with socket.create_server(("127.0.0.1", 0)) as mute:  # it accepts and never says a word
        with local(), patched(prober, PORT=mute.getsockname()[1]), patched(socket, create_connection=slow_dial):
            reply, _ = ask(max_ms=4000)
    assert reply["error"] == "timeout" and reply["ms"] < 6000, reply


def test_its_own_failures_are_internal():
    def broken(error):
        def fetch(*args):
            raise error
        return fetch
    own = [OSError(code, "out of files or memory") for code in (errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.ENOBUFS)]
    for error in (RuntimeError(CANARY), MemoryError(), socket.gaierror(socket.EAI_MEMORY, "no memory"), *own):
        with patched(prober, fetch=broken(error)):
            reply, log = ask()
        assert reply["error"] == "internal" and not reply["ok"], (error, reply)
        assert CANARY not in log and type(error).__name__ in log, log
    with patched(prober, listed=broken(PermissionError(errno.EACCES, "denied"))):
        assert ask()[0]["error"] == "internal", "an allow list it cannot read says nothing about the target"
    with patched(prober, ALLOW=TMP / "unmounted"):
        reply, log = ask()
        assert reply["error"] == "internal" and "FAIL" in log, f"the lists are gone, not the host's line: {reply}"


def test_its_own_network_outage_is_not_the_targets_failure():
    def resolver_says(error):
        def fails(host, *args, **kwargs):
            raise error
        return patched(socket, getaddrinfo=fails)
    for error in (socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution"),  # no name server answers
                  socket.gaierror(socket.EAI_FAIL, "Non-recoverable failure"),  # the name server refuses to answer
                  OSError(errno.EIO, "EAI_SYSTEM"), ConnectionRefusedError(errno.ECONNREFUSED, "EAI_SYSTEM")):
        with resolver_says(error):
            reply, log = ask()
        assert reply["error"] == "internal" and "FAIL" in log, (error, reply)
    for code in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)):
        with resolver_says(socket.gaierror(code, "no such name, or no address for it")):
            assert ask()[0]["error"] == "dns", code

    dial, refusal = socket.create_connection, ConnectionRefusedError(errno.ECONNREFUSED, "refused")

    def dial_with(failures):
        def fails(address, *args):
            if address[0] in failures:
                raise failures[address[0]]
            return dial(address, *args)
        return patched(socket, create_connection=fails)
    for code in (errno.ENETUNREACH, errno.ENETDOWN, errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT):
        no_route = OSError(code, "no way out of here")
        with local():
            NAMES[HOST] = ["192.0.2.1", "2001:db8::1"]
            with dial_with({"192.0.2.1": no_route, "2001:db8::1": no_route}):
                reply, log = ask()
                assert reply["error"] == "internal" and "FAIL" in log, (code, reply)
            for v4, v6 in ((refusal, no_route), (no_route, refusal)):  # a host without IPv6 is no outage
                with dial_with({"192.0.2.1": v4, "2001:db8::1": v6}):
                    assert ask()[0]["error"] == "connect", (code, v4, v6)
            NAMES[HOST] = ["2001:db8::1", "127.0.0.1"]
            with dial_with({"2001:db8::1": no_route}):
                assert ask(contains="ready")[0]["ok"], code


def test_no_ca_certificates_is_internal_and_not_the_targets_tls():
    empty = TMP / "empty.pem"
    empty.write_text("", encoding="ascii")
    with local():
        for bundle in (TMP / "missing.pem", empty, TMP):
            os.environ["SSL_CERT_FILE"] = str(bundle)
            assert ask()[0]["error"] == "internal", bundle
        os.environ["SSL_CERT_FILE"] = str(TLS / "ca.pem")
        assert ask()[0]["ok"]


def test_a_trusted_certificate_need_not_be_a_ca():
    """A target's own self-signed certificate, trusted by naming it in SSL_CERT_FILE."""
    with local(), patched(prober, PORT=start_server("self-signed.pem")):
        assert ask()[0]["error"] == "tls", "not trusted yet"
        os.environ["SSL_CERT_FILE"] = str(TLS / "self-signed.pem")
        assert ask(contains="ready")[0]["ok"]


def test_the_ca_bundle_of_a_system_that_names_only_a_folder():
    folder = TMP / "certs"  # Debian: OpenSSL's own settings may name no file, and it would open the folder's files later
    folder.mkdir()
    found = ssl.get_default_verify_paths()._replace(cafile=None, capath=str(folder))
    with local(trusted=False), patched(ssl, get_default_verify_paths=lambda: found):
        assert ask()[0]["error"] == "internal", "no bundle there"
        (folder / "ca-certificates.crt").write_bytes((TLS / "ca.pem").read_bytes())
        assert ask()[0]["ok"]
    nothing = found._replace(capath=None)
    with local(trusted=False), patched(ssl, get_default_verify_paths=lambda: nothing), \
            patched(ssl.SSLContext, load_default_certs=lambda *args: None):
        assert ask()[0]["error"] == "internal", "a system with no certificates at all"


def test_running_out_of_files_is_not_the_targets_failure():
    """In the middle of a probe: with no descriptor left the resolver says that the name is unknown."""
    real = socket.socket

    def none_left(*args, **kwargs):
        raise OSError(errno.EMFILE, "Too many open files")

    def lookup_out_of_files(host, *args, **kwargs):
        socket.socket = none_left
        raise socket.gaierror(socket.EAI_NONAME, "not found")
    with patched(socket, socket=real, getaddrinfo=lookup_out_of_files):
        assert ask()[0]["error"] == "internal"

    def first_out_of_files(address, *args):
        raise OSError(*((errno.EMFILE, "files") if address[0] == "192.0.2.1" else (errno.ECONNREFUSED, "refused")))
    with local(), patched(socket, create_connection=first_out_of_files):
        NAMES[HOST] = ["192.0.2.1", "192.0.2.2"]
        assert ask()[0]["error"] == "internal", "an address it could not try is not one that refused"


def talk(sent):
    """What handle() writes back on a connection that sent these bytes."""
    ours, theirs = socket.socketpair()
    with ours, contextlib.redirect_stdout(io.StringIO()):
        t = threading.Thread(target=prober.handle, args=(theirs,))
        t.start()
        ours.settimeout(30)
        ours.sendall(sent)
        ours.shutdown(socket.SHUT_WR)
        got = b"".join(iter(lambda: ours.recv(65536), b""))
        t.join(30)
        assert not t.is_alive()
    return got


def test_one_line_in_one_line_out():
    line = json.dumps({"project": "project-alpha", "url": f"https://{HOST}/canary", "status": 200, "contains": "CANARY",
                       "max_ms": 20000}).encode() + b"\n"
    with local():
        got = talk(line + line)
    assert got.endswith(b"\n") and got.count(b"\n") == 1 and json.loads(got)["ok"], got
    assert CANARY.encode() not in got
    padded = line[:-2].ljust(prober.LINE_CAP - 1) + b"}"  # a whole request, up to the cap
    for sent in (b"not json\n", b"", b'{"project": "' + b"x" * 60000 + b'"}\n', line[:-1], padded + b', "method": "POST"}\n'):
        with local():
            assert json.loads(talk(sent))["error"] == "not-allowed", (sent[:40], sent[-40:])


def test_a_caller_that_hangs_up_or_says_nothing_does_not_hold_a_thread():
    ours, theirs = socket.socketpair()
    ours.close()
    with contextlib.redirect_stdout(io.StringIO()):
        prober.handle(theirs)
    ours, theirs = socket.socketpair()
    with ours, patched(prober, CALLER_SECONDS=0.2):
        t = threading.Thread(target=prober.handle, args=(theirs,), daemon=True)
        t.start()
        t.join(8)
        assert not t.is_alive(), "a silent caller held the thread"
        ours.settimeout(5)
        assert ours.recv(100) == b"", "no request, no reply"
    ours, theirs = socket.socketpair()
    with ours, contextlib.redirect_stdout(io.StringIO()):
        threading.Thread(target=prober.handle, args=(theirs,), daemon=True).start()
        ours.settimeout(30)
        ours.sendall(b" " * (prober.LINE_CAP + 1))  # and no end of the line
        assert json.loads(ours.recv(1000))["error"] == "not-allowed", "a line past the cap is not read on"
    ours, theirs = socket.socketpair()
    with ours, patched(prober, CALLER_SECONDS=0.5):
        t = threading.Thread(target=prober.handle, args=(theirs,), daemon=True)
        t.start()
        end = time.monotonic() + 8
        with contextlib.suppress(OSError):  # until the prober hangs up
            while t.is_alive() and time.monotonic() < end:
                ours.sendall(b" ")
                time.sleep(0.1)
        assert time.monotonic() < end, "a caller that drips bytes held the thread"


def test_no_allow_folder_no_socket():
    r = subprocess.run([sys.executable, str(ROOT / "deploy" / "prober.py"), str(TMP / "none.sock")], capture_output=True,
                       text=True, timeout=60, env={**os.environ, "ALLOW_DIR": str(TMP / "missing")})
    assert r.returncode == 1 and "no allow list folder" in r.stderr, r
    assert not (TMP / "none.sock").exists()


def test_a_file_at_the_socket_path_is_kept():
    path = TMP / "notes.txt"
    path.write_text("not a socket", encoding="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "deploy" / "prober.py"), str(path)], capture_output=True, text=True,
                       timeout=60, env={**os.environ, "ALLOW_DIR": str(prober.ALLOW)})
    assert r.returncode == 1 and r.stderr.startswith("prober: ") and r.stderr.count("\n") == 1, r
    assert path.read_text(encoding="utf-8") == "not a socket"


def test_the_service_answers_on_its_unix_socket():
    if not hasattr(socket, "AF_UNIX"):
        return "skip (no AF_UNIX)"
    path = TMP / "p.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:  # left by a prober that was killed
        stale.bind(str(path))
    p = subprocess.Popen([sys.executable, str(ROOT / "deploy" / "prober.py"), str(path)], stdout=subprocess.PIPE, text=True,
                         env={**os.environ, "ALLOW_DIR": str(prober.ALLOW)})
    try:
        assert "listening on" in p.stdout.readline()
        assert path.stat().st_mode & 0o777 == 0o600, oct(path.stat().st_mode)
        for _ in range(2):  # the service outlives a request
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(30)
                s.connect(str(path))
                s.sendall(json.dumps({"project": "project-alpha", "url": "https://evil.example/", "status": 200,
                                      "contains": None, "max_ms": 1000}).encode() + b"\n")
                assert json.loads(s.makefile().readline())["error"] == "not-allowed"
    finally:
        p.kill()
        p.wait()


def test_a_probe_loads_no_code_on_the_targets_time():
    """The service starts a process for each probe, so what a probe loads it loads every time, and `ms` would count it."""
    line = json.dumps({"project": "project-alpha", "url": f"https://{HOST}/ok", "status": 200, "contains": None,
                       "max_ms": 30000}).encode() + b"\n"
    code = f"""
import sys
sys.path.insert(0, {str(ROOT / "deploy")!r})
import socket, prober
real_fetch, real_lookup = prober.fetch, socket.getaddrinfo
def lookup(host, *args, **kwargs):
    host.encode("idna")  # as the real one does
    return real_lookup("127.0.0.1", *args, **kwargs)
def fetch(*args):
    before = set(sys.modules)
    result = real_fetch(*args)
    print("loaded:", sorted(set(sys.modules) - before))
    return result
socket.getaddrinfo, prober.fetch, prober.PORT, prober.public = lookup, fetch, {SERVER_PORT}, lambda address: True
print(prober.answer({line!r})["ok"])
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "ALLOW_DIR": str(prober.ALLOW), "SSL_CERT_FILE": str(TLS / "ca.pem")})
    assert "loaded: []\n" in r.stdout and r.stdout.endswith("True\n"), r


def start(path):
    """The service's end, when it does not start: (exit code, what it said)."""
    r = subprocess.run([sys.executable, str(ROOT / "deploy" / "prober.py"), str(path)], capture_output=True, text=True,
                       timeout=60, env={**os.environ, "ALLOW_DIR": str(prober.ALLOW)})
    return r.returncode, r.stderr


@contextlib.contextmanager
def service(path, first=""):
    """The service on this socket, after these lines; ended with every process it started."""
    code = f"import sys; sys.path.insert(0, {str(ROOT / 'deploy')!r}); import prober\n{first}\nprober.serve({str(path)!r})"
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, start_new_session=True,
                         env={**os.environ, "ALLOW_DIR": str(prober.ALLOW), "SSL_CERT_FILE": str(TLS / "ca.pem")})
    try:
        assert "listening on" in p.stdout.readline()
        yield p
    finally:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        p.stdout.close()


@contextlib.contextmanager
def called(path, url_path="/ok"):
    """A connection that has sent a request to the service on this socket."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(15)
        s.connect(str(path))
        s.sendall(json.dumps({"project": "project-alpha", "url": f"https://{HOST}{url_path}", "status": 200,
                              "contains": None, "max_ms": 30000}).encode() + b"\n")
        yield s


FAKE_FETCH = """
import ctypes
def fetch(host, path, *rest):
    if path == "/busy":
        print("busy", flush=True)
        ctypes.PyDLL(None).sleep(40)  # PyDLL keeps Python's lock: no other thread of this process runs
    return 200, b""
prober.fetch = fetch
"""


def test_a_probe_that_keeps_python_busy_does_not_hold_up_another():
    """An endless stream of interim answers, chunks or trailers does so for the whole of max_ms."""
    if not hasattr(socket, "AF_UNIX"):
        return "skip (no AF_UNIX)"
    path = TMP / "busy.sock"
    with service(path, FAKE_FETCH) as p, called(path, "/busy") as busy:
        assert p.stdout.readline() == "busy\n"
        with called(path) as s:
            assert json.loads(s.recv(1000))["ok"]  # or no reply within its 15 s
        p.kill()  # only the service: the busy probe goes on
        p.wait()
        with service(path, FAKE_FETCH), called(path) as s:
            assert json.loads(s.recv(1000))["ok"], "a probe left behind keeps the socket from the next service"
        assert not select.select([busy], [], [], 0)[0], "the busy probe ended too soon, so this shows nothing"


def zombies(parent):
    """The ended processes that this one started and has not cleared away; none where there is no /proc."""
    found = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        with contextlib.suppress(OSError):  # gone since
            state, ppid = stat.read_text(errors="replace").rpartition(")")[2].split()[:2]
            if state == "Z" and ppid == str(parent):
                found.append(stat)
    return found


def test_the_service_outlives_having_no_process_left():
    if not hasattr(socket, "AF_UNIX"):
        return "skip (no AF_UNIX)"
    path = TMP / "fork.sock"
    no_process = """
import errno, os
fork = os.fork
def fails_once():
    os.fork = fork
    raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
os.fork = fails_once
"""
    with service(path, FAKE_FETCH + no_process) as p:
        # the service may close before the request is sent, so called() itself can raise
        with contextlib.suppress(ConnectionResetError, BrokenPipeError), called(path) as s:
            assert s.recv(1000) == b"", "no reply, which control counts as the prober's failure"
        assert p.stdout.readline().startswith("FAIL ")
        for _ in range(3):
            with called(path) as s:
                assert json.loads(s.recv(1000))["ok"]
        assert not zombies(p.pid), "ended probes would use up the container's processes"


def test_a_second_service_does_not_take_the_socket():
    if not hasattr(socket, "AF_UNIX"):
        return "skip (no AF_UNIX)"
    path = TMP / "two.sock"
    with service(path, FAKE_FETCH):
        code, said = start(path)
        assert code == 1 and said.startswith("prober: cannot listen on ") and said.count("\n") == 1, (code, said)
        with called(path) as s:
            assert json.loads(s.recv(1000))["ok"], "the first one is still reached"


def test_a_socket_path_it_cannot_use_ends_in_one_line():
    if not hasattr(socket, "AF_UNIX"):
        return "skip (no AF_UNIX)"
    folder = TMP / "locked"
    folder.mkdir()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
        stale.bind(str(folder / "p.sock"))
    cases = [("", 0o755), (TMP / "none" / "p.sock", 0o755), (TMP / ("x" * 150), 0o755)]
    if os.geteuid():  # root may do anything in any folder
        cases += [(folder / "p.sock", 0o555), (folder / "p.sock", 0)]
    try:
        for path, mode in cases:
            folder.chmod(mode)
            code, said = start(path)
            assert code == 1 and said.startswith("prober: cannot listen on ") and said.count("\n") == 1, (path, mode, said)
    finally:
        folder.chmod(0o755)


if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_") and callable(test):
                skipped = test()
                print(f"{skipped or 'ok '} {name}", flush=True)
    finally:
        STOP.set()
    print("all passed")
