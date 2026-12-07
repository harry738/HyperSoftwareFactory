"""Post-deploy health probe (RM-071, first slice) against a local http.server stand-in on 127.0.0.1.

Run from anywhere: python factory/test_health.py
Needs no git, Docker, network or model.
"""

import http.server
import subprocess
import sys
import threading
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import health  # noqa: E402

SEEN = []
FLAP = [0]


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        SEEN.append(dict(self.headers))
        if self.path == "/flap":
            FLAP[0] += 1
            code = 200 if FLAP[0] in (1, 3, 4, 5) else 500  # 200 500 200 200 200
        elif self.path == "/slow":
            time.sleep(2)
            code = 200
        else:
            code = 302 if self.path == "/redirect" else 200
        try:
            self.send_response(code)
            self.send_header("Location", "/ok")
            self.send_header("Set-Cookie", "s=1")
            self.end_headers()
            self.wfile.write(b"status: ready")
        except OSError:
            pass  # the probe timed out and hung up

    def log_message(self, *args):
        pass


SERVER = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=SERVER.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % SERVER.server_address[1]


def test_steady_200_is_healthy_and_sends_no_cookie_or_auth():
    r = health.probe(BASE + "/ok", interval=0, contains="ready")
    assert r["healthy"] and len(r["checks"]) == 3, r
    assert all(c["status"] == 200 and c["error"] is None for c in r["checks"])
    assert not any(k.lower() in ("cookie", "authorization") for h in SEEN for k in h), SEEN


def test_flapping_needs_consecutive():
    r = health.probe(BASE + "/flap", interval=0, need=3, attempts=10)
    assert r["healthy"] and [c["status"] for c in r["checks"]] == [200, 500, 200, 200, 200], r


def test_redirect_wrong_body_and_timeout_are_unhealthy():
    r = health.probe(BASE + "/redirect", interval=0, attempts=3, need=1)
    assert not r["healthy"] and r["checks"][0]["status"] == 302 and len(r["checks"]) == 3, r
    r = health.probe(BASE + "/ok", interval=0, attempts=4, need=3, contains="nope")
    assert not r["healthy"] and len(r["checks"]) == 2 and "lacks" in r["reason"], r  # gives up when out of reach
    r = health.probe(BASE + "/slow", timeout=0.3, attempts=1, need=1)
    assert not r["healthy"] and r["checks"][0]["status"] is None and r["checks"][0]["error"], r


def test_bad_urls_refused():
    for url in ("file:///etc/passwd", "http://user:pass@127.0.0.1/", "ftp://127.0.0.1/", "http:///x"):
        try:
            health.probe(url, interval=0)
            assert False, url
        except ValueError:
            pass


def test_cli_exit_codes():
    def cli(*a):
        return subprocess.run([sys.executable, str(BIN / "health.py"), *a], capture_output=True, text=True)
    assert cli(BASE + "/ok", "--interval", "0").returncode == 0
    out = cli(BASE + "/redirect", "--interval", "0", "--attempts", "2", "--need", "1")
    assert out.returncode == 1 and out.stdout.count("\n") == 1 and '"healthy": false' in out.stdout, out
    assert cli("file:///etc/passwd").returncode == 2
    assert cli(BASE + "/ok", "--need", "x").returncode == 2


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    SERVER.shutdown()
