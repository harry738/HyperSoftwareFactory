"""deploy/prober.py (RM-071): what it refuses, what it reports, and that nothing the target sent leaves it.

Run from anywhere: python factory/test_prober.py
Uses a local TLS server on 127.0.0.1 with the certificates in factory/fixtures/tls, and a stand-in name lookup, so it
needs no network, git, Docker, model or openssl. The Unix socket test is skipped where Python has no AF_UNIX (Windows).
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
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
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


def start_server():
    key = TMP / "leaf.key"
    key.write_text(leaf_key_pem(), encoding="ascii")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(TLS / "leaf.pem", key)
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
             *(json.dumps({k: v for k, v in good.items() if k != f}).encode() for f in good)]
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
                f"https://x.{HOST}/", "https://canary.example/", "https://xcanary.example/", "https://10.0.0.1/"]:
        assert refused(url=url), url
    assert refused(project="project-beta") and refused(project="project-gamma"), "no other project's list is used"
    (prober.ALLOW / "project-utf16.txt").write_text(HOST, encoding="utf-16")  # what PowerShell's `>` writes
    assert refused(project="project-utf16")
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
        assert dialled == [], dialled
        NAMES[HOST] = ["10.0.0.5", "8.8.8.8", "::1"]
        assert ask()[0]["error"] == "connect"
        assert dialled == [("8.8.8.8", 443)], "only the public address, by number, on 443"
        NAMES.clear()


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
    for error in (RuntimeError(CANARY), MemoryError(), OSError(errno.EMFILE, "Too many open files")):
        with patched(prober, fetch=broken(error)):
            reply, log = ask()
        assert reply["error"] == "internal" and not reply["ok"], (error, reply)
        assert CANARY not in log and type(error).__name__ in log, log
    with patched(prober, listed=broken(PermissionError(errno.EACCES, "denied"))):
        assert ask()[0]["error"] == "internal", "an allow list it cannot read says nothing about the target"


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
    for sent in (b"not json\n", b"", b'{"project": "' + b"x" * 60000 + b'"}\n'):
        assert json.loads(talk(sent))["error"] == "not-allowed", sent[:40]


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


def test_no_allow_folder_no_socket():
    r = subprocess.run([sys.executable, str(ROOT / "deploy" / "prober.py"), str(TMP / "none.sock")], capture_output=True,
                       text=True, timeout=60, env={**os.environ, "ALLOW_DIR": str(TMP / "missing")})
    assert r.returncode == 1 and "no allow list folder" in r.stderr, r
    assert not (TMP / "none.sock").exists()


def test_the_service_answers_on_its_unix_socket():
    if not hasattr(socket, "AF_UNIX"):
        return "skip (no AF_UNIX)"
    path = TMP / "p.sock"
    path.write_text("a stale socket from a killed prober", encoding="utf-8")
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


if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_") and callable(test):
                skipped = test()
                print(f"{skipped or 'ok '} {name}", flush=True)
    finally:
        STOP.set()
    print("all passed")
