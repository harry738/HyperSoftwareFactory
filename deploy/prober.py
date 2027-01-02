"""The prober (RM-071): one health probe of a deployed URL per request, for the release step in control.

Usage: python deploy/prober.py [<socket>]        default /run/prober/prober.sock

It holds no credential and listens only on a Unix socket. Each connection carries one request, a JSON line of up to
64 KiB with exactly these fields, each once:

  project    a plain folder name; $ALLOW_DIR/<project>.txt (default folder /allow/health) lists the hosts it may probe,
             in proxy.py's format, and is read on every request
  url        https:// on port 443, a host on that list, an optional path; no user, query or fragment
  status     the wanted HTTP status, 200 to 399
  contains   text of up to 64 characters that the body must hold, or null
  max_ms     100 to 30000, the limit for the whole probe, from the name lookup to the last byte

It makes one GET with TLS verified, and no cookie, credential or proxy; a redirect is not followed (a 3xx is its status)
and at most 256 KiB of the body is read. The name is resolved once, here, and only a public address is connected to.
The CA certificates are the system's, or those in $SSL_CERT_FILE.

The reply is one JSON line with exactly these fields, and nothing else of what the target sent leaves the prober:

  ok         true only for the wanted status, within max_ms, with `contains` in the body when that was asked for
  status     the HTTP status; null with an error
  ms         how long the probe took
  matched    whether the body holds `contains`; null with an error or when it was not asked for
  error      null, or one of
               not-allowed      the request was refused: its line, a field, the URL, or a host that is not listed
               dns, refused-address, tls, connect, timeout      the target failed; dns is a name that does not exist or
                                has no address, and connect is also a broken HTTP answer
               internal         the prober itself failed, which says nothing about the target; also when the name server
                                gives no answer, or when no address can be reached from this network

Each connection has a process of its own: a target that keeps its probe busy takes no time from another target's probe.
A connection that ends without a reply is the prober's failure too.
"""

import concurrent.futures
import encodings.idna  # noqa: F401  what a name lookup needs; loaded here, or every probe's process would load it again
import errno
import http.client
import ipaddress
import json
import os
import re
import signal
import socket
import ssl
import sys
import threading
import time
from pathlib import Path

import proxy

ALLOW = Path(os.environ.get("ALLOW_DIR", "/allow/health"))
PORT = 443
BODY_CAP = 256 * 1024
LINE_CAP = 64 * 1024
CALLER_SECONDS = 10  # how long a caller may take to send its line or read its reply
FIELDS = {"project", "url", "status", "contains", "max_ms"}
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
URL = re.compile(r"https://((?:[A-Za-z0-9-]+\.)+[A-Za-z0-9-]+)(?::([0-9]+))?(/[A-Za-z0-9._~!$&'()*+,;=:@%/-]*)?")
OWN_FAILURES = {errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.ENOBUFS, socket.EAI_MEMORY,  # not the target's
                socket.EAI_AGAIN, socket.EAI_FAIL}  # the name server gave no answer, or refused to give one
NO_ROUTE = {errno.ENETUNREACH, errno.ENETDOWN, errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT}  # nothing left this machine


class RefusedAddress(Exception):
    """The name has no public address."""


class TimedSocket(ssl.SSLSocket):
    """Gives each read only the time left, so a server that drips bytes cannot outlast max_ms."""
    deadline = 0.0
    ended = False  # whether the target has hung up

    def recv_into(self, *args):
        self.settimeout(left(self.deadline))
        size = super().recv_into(*args)
        self.ended = not size
        return size


class FinalResponse(http.client.HTTPResponse):
    """Skips every interim answer; http.client itself skips only 100. After 101 the connection is no longer HTTP."""

    def begin(self):
        super().begin()
        while 101 < self.status < 200:
            self.headers = None  # else begin() has nothing to do
            super().begin()


def left(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def listed(project, host):
    """Whether the host is on the project's list. A rule proxy.py would skip allows nothing here either."""
    try:
        lines = (ALLOW / f"{project}.txt").read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        if not ALLOW.is_dir():  # the mount is gone, which says nothing about the host
            raise
        return False
    rules = [line.split("#", 1)[0].strip().lower() for line in lines]
    return any(host == r or (r.startswith(".") and host.endswith(r)) for r in rules if r and proxy.rule_ok(r) is None)


def once(pairs):
    """A JSON object as a dict; a repeated field is refused, where json alone would keep the last one."""
    if len(dict(pairs)) != len(pairs):
        raise ValueError("a field is given twice")
    return dict(pairs)


def check(line):
    """(host, path, status, marker, max_ms) of a request line. Raises ValueError for a request that is refused."""
    if len(line) > LINE_CAP or not line.endswith(b"\n"):
        raise ValueError(f"a request is one whole line of up to {LINE_CAP} bytes")
    req = json.loads(line, object_pairs_hook=once)
    if not isinstance(req, dict) or set(req) != FIELDS:
        raise ValueError(f"a request has exactly the fields {', '.join(sorted(FIELDS))}")
    project, url, status, contains, max_ms = (req[f] for f in ("project", "url", "status", "contains", "max_ms"))
    if not (isinstance(project, str) and PROJECT.fullmatch(project)):
        raise ValueError("project is not a plain folder name")
    parts = URL.fullmatch(url) if isinstance(url, str) else None
    if not parts or parts[2] not in (None, str(PORT)):
        raise ValueError(f"url is not a plain https:// URL on port {PORT}")
    if not (isinstance(status, int) and 200 <= status <= 399):
        raise ValueError("status is not a whole number from 200 to 399")
    if not (isinstance(max_ms, int) and 100 <= max_ms <= 30000):
        raise ValueError("max_ms is not a whole number from 100 to 30000")
    if contains is not None and not (isinstance(contains, str) and len(contains) <= 64):
        raise ValueError("contains is not null or a string of up to 64 characters")
    host = parts[1].lower()
    if not listed(project, host):
        raise ValueError("the host is not on the project's list")
    return host, parts[3] or "/", status, None if contains is None else contains.encode(), max_ms


def public(address):
    ip = ipaddress.ip_address(address)
    return ip.is_global and not ip.is_multicast


def trust():
    """A probe's TLS settings, with the CA certificates read here: OpenSSL skips a CA file that it cannot read, and the
    target's certificate would then take the blame."""
    paths = ssl.get_default_verify_paths()
    bundle = os.environ.get("SSL_CERT_FILE") or paths.cafile
    if not bundle and paths.capath:  # Debian's bundle; OpenSSL would open the folder's files during the handshake
        bundle = os.path.join(paths.capath, "ca-certificates.crt")
    context = ssl.create_default_context(cafile=bundle)  # no bundle: Windows, whose certificates are not in files
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if not context.cert_store_stats()["x509"]:  # not x509_ca: a target's own self-signed certificate can be trusted too
        raise FileNotFoundError("no trusted certificates")
    context.sslsocket_class = TimedSocket
    return context


def lookup(host, deadline):
    """What getaddrinfo says. It has no time limit, so it gets a thread, which can outlive the probe; in the service it
    ends with the probe's process."""
    found = concurrent.futures.Future()

    def run():
        try:
            found.set_result(socket.getaddrinfo(host, PORT, type=socket.SOCK_STREAM))
        except (socket.gaierror, UnicodeError) as e:
            found.set_exception(e)
        except Exception:  # EAI_SYSTEM comes as a plain OSError, which fetch() must not take for the target's
            found.set_exception(RuntimeError("the lookup failed"))
    threading.Thread(target=run, daemon=True).start()
    return found.result(left(deadline))


def fetch(host, path, context, deadline):
    """(status, the body up to BODY_CAP) of one GET, all of it before the deadline."""
    found = lookup(host, deadline)
    failed = RefusedAddress()
    for address in [a[4][0] for a in found if public(a[4][0])]:
        try:
            raw = socket.create_connection((address, PORT), left(deadline))
        except OSError as e:
            if e.errno in OWN_FAILURES:
                raise
            if e.errno not in NO_ROUTE or isinstance(failed, RefusedAddress):  # without IPv6 here, IPv4's error counts
                failed = e
            continue
        with raw:
            raw.settimeout(left(deadline))  # the whole handshake's limit
            tls = context.wrap_socket(raw, server_hostname=host)
        with tls:
            tls.deadline = deadline
            conn = http.client.HTTPSConnection(host, PORT, context=context)
            conn.sock = tls  # already connected to the checked address: http.client must not look the name up again
            conn.response_class = FinalResponse
            conn.request("GET", path, headers={"User-Agent": "hsf-health", "Connection": "close"})
            try:
                with conn.getresponse() as resp:
                    if tls.ended:  # http.client takes that for the end of the headers
                        raise ConnectionError("the headers ended early")
                    body = bytearray(BODY_CAP)  # not read(BODY_CAP): a chunk size of -1 makes that read to the end
                    size = resp.readinto(body)
                    if resp.length and size < BODY_CAP:
                        raise ConnectionError("the body ended early")
                    return resp.status, body[:size]
            except ValueError as e:  # http.client lets it out for some malformed answers
                raise ConnectionError("not an HTTP answer") from e
    raise failed


def probe(host, path, want, marker, max_ms):
    """The reply for one probe."""
    context = trust()
    status = matched = error = None
    start = time.monotonic()
    try:
        status, body = fetch(host, path, context, start + max_ms / 1000)
        matched = None if marker is None else marker in body
    except TimeoutError:
        error = "timeout"
    except RefusedAddress:
        error = "refused-address"
    except ssl.SSLError:
        error = "tls"
    except (OSError, http.client.HTTPException, UnicodeError) as e:
        if getattr(e, "errno", None) in OWN_FAILURES | NO_ROUTE:
            raise
        error = "connect"
        if isinstance(e, (socket.gaierror, UnicodeError)):  # UnicodeError: a label too long to look up
            socket.socket().close()  # out of files, the resolver says "not found"; this then says what is wrong
            error = "dns"
    ms = int((time.monotonic() - start) * 1000)
    print(f"PROBE {host} {error or status} {ms} ms", flush=True)
    return reply(status == want and ms <= max_ms and matched is not False, status, ms, matched, error)


def reply(ok=False, status=None, ms=0, matched=None, error=None):
    return {"ok": ok, "status": status, "ms": ms, "matched": matched, "error": error}


def answer(line):
    """The reply to a request line, whatever goes wrong."""
    try:
        try:
            request = check(line)
        except (ValueError, RecursionError) as e:  # RecursionError: deeply nested JSON
            print(f"DENY {str(e)[:200]!r}", flush=True)
            return reply(error="not-allowed")
        return probe(*request)
    except Exception as e:  # the name only: the text could quote the target
        print(f"FAIL {type(e).__name__}", flush=True)
        return reply(error="internal")


def handle(conn):
    with conn:
        try:
            deadline = time.monotonic() + CALLER_SECONDS
            sent = b""
            while b"\n" not in sent and len(sent) <= LINE_CAP:
                conn.settimeout(left(deadline))
                part = conn.recv(LINE_CAP)
                if not part:
                    break
                sent += part
            answered = answer(sent[:sent.find(b"\n") + 1])  # nothing of a line that was cut short
            conn.settimeout(CALLER_SECONDS)
            conn.sendall(json.dumps(answered).encode() + b"\n")
        except OSError:
            pass  # the caller hung up or took too long


def handle_apart(conn, listener):
    """handle() in a process of its own. Threads would share Python's lock, and an endless answer keeps that busy."""
    try:
        if os.fork():
            return
    except OSError as e:  # no process left; the caller gets no reply
        print(f"FAIL {type(e).__name__}", flush=True)
        return
    try:
        listener.close()  # else this process would keep the socket alive after the service has ended
        handle(conn)
    finally:
        os._exit(0)


def listen(listener, path):
    """Binds the socket. Only a socket that nobody listens on, left by a prober that was killed, is replaced."""
    if Path(path).is_socket():
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(CALLER_SECONDS)
            code = s.connect_ex(path) or errno.EADDRINUSE
            if code != errno.ECONNREFUSED:
                raise OSError(code, os.strerror(code))
        Path(path).unlink()
    listener.bind(path)  # refuses a path that holds any other file
    os.chmod(path, 0o600)  # control runs as the same user; nobody else may connect
    listener.listen()


def serve(path):
    if not ALLOW.is_dir():  # the mount is missing: with no socket, control sees a prober that is down, not a refusal
        sys.exit(f"prober: no allow list folder at {ALLOW}")
    if not hasattr(socket, "AF_UNIX"):
        sys.exit("prober: this system's Python has no Unix sockets")
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)  # the kernel then clears ended processes away
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        try:
            listen(s, path)
        except OSError as e:
            sys.exit(f"prober: cannot listen on {path}: {e}")
        print(f"prober: listening on {path}, allow lists in {ALLOW}", flush=True)
        while True:
            conn, _ = s.accept()
            with conn:
                handle_apart(conn, s)


if __name__ == "__main__":
    if len(sys.argv) > 2 or sys.argv[1:2] in (["-h"], ["--help"]):
        sys.exit(__doc__.strip())
    serve(sys.argv[1] if len(sys.argv) == 2 else "/run/prober/prober.sock")
