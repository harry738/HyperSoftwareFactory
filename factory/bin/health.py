"""Post-deploy health probe (RM-071, first slice). `job watch` runs it on config.json deploy.health_url (RM-062).

Usage: python factory/bin/health.py <url> [--expect-status 200] [--contains TEXT] [--need 3]
           [--attempts 10] [--interval 3] [--timeout 5]
Prints one JSON line {healthy, checks, reason}; exits 0 healthy, 1 unhealthy, 2 bad arguments.

Healthy only after `need` consecutive good checks: the status equals expect_status and, when `contains` is given,
the first 64 KiB of the body holds it. Any bad check resets the run; it gives up after `attempts`, or as soon as
the attempts left cannot make the run. Only http and https, no credentials in the URL, redirects are not followed
(a 3xx is a bad check), no cookies or auth headers are sent and no proxy is used.
"""

import argparse
import http.client
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BODY_CAP = 64 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # urllib then raises HTTPError with the 3xx status


# ponytail: no proxy support; a deploy behind a proxy needs it added explicitly.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def check_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ValueError("only http and https URLs are probed")
    if "@" in parts.netloc:
        raise ValueError("credentials in the URL are refused")
    if not parts.hostname:
        raise ValueError("the URL has no host")


def _once(url, timeout):
    start = time.monotonic()
    status, body, error = None, b"", None
    try:
        with _OPENER.open(urllib.request.Request(url, headers={"User-Agent": "hsf-health"}), timeout=timeout) as resp:
            status, body = resp.status, resp.read(BODY_CAP)
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            body = e.read(BODY_CAP)
        except (OSError, http.client.HTTPException):
            pass
        e.close()
    except (OSError, http.client.HTTPException, ValueError) as e:
        error = str(getattr(e, "reason", e)) or type(e).__name__
    return status, body, error, int((time.monotonic() - start) * 1000)


def probe(url, expect_status=200, timeout=5, attempts=10, interval=3, need=3, contains=None):
    check_url(url)
    if need < 1 or attempts < need or timeout <= 0 or interval < 0:
        raise ValueError("need >= 1, attempts >= need, timeout > 0 and interval >= 0 are required")
    checks, run, why = [], 0, ""
    for i in range(attempts):
        if i:
            time.sleep(interval)
        status, body, error, ms = _once(url, timeout)
        if error is None and status != expect_status:
            error = "status %s, expected %s" % (status, expect_status)
        if error is None and contains is not None and contains.encode("utf-8") not in body:
            error = "body lacks the expected text"
        checks.append({"status": status, "ms": ms, "error": error})
        run, why = (run + 1, why) if error is None else (0, error)
        if run >= need:
            return {"healthy": True, "checks": checks, "reason": "%d consecutive good checks" % need}
        if attempts - i - 1 < need - run:
            break
    return {"healthy": False, "checks": checks,
            "reason": "%d consecutive good checks not reached in %d attempts; last failure: %s"
                      % (need, len(checks), why)}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="health.py", description="Probe a deployed URL until it is healthy.")
    ap.add_argument("url")
    ap.add_argument("--expect-status", type=int, default=200)
    ap.add_argument("--contains")
    ap.add_argument("--need", type=int, default=3)
    ap.add_argument("--attempts", type=int, default=10)
    ap.add_argument("--interval", type=float, default=3)
    ap.add_argument("--timeout", type=float, default=5)
    a = ap.parse_args(argv)  # argparse exits 2 on bad arguments
    try:
        result = probe(a.url, a.expect_status, a.timeout, a.attempts, a.interval, a.need, a.contains)
    except ValueError as e:
        print(json.dumps({"healthy": False, "checks": [], "reason": str(e)}))
        return 2
    print(json.dumps(result))
    return 0 if result["healthy"] else 1


if __name__ == "__main__":
    sys.exit(main())
