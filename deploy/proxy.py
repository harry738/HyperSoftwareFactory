"""The factory's only way out:

  PROXY_MODE=connect (default, port 3128): an HTTPS (CONNECT, port 443) proxy
  for listed hosts. Rules are one host per line in $ALLOW_DIR/*.txt;
  ".example.com" matches its subdomains; any other form (`*`, an IP, a port, a
  scheme, a path, ".com") is skipped with a SKIPPED line. The files are read on every request,
  so a change needs no restart. $ALLOW_LIST picks the list:

    control   base.txt and control.txt (the model service and GitHub)
    job       base.txt and every other file, a project's registries (no GitHub, no model)

  Any other value gets the job list, the shorter one.

  PROXY_MODE=model (port $MODEL_PORT, default 3129): an authenticating HTTP/1.1
  reverse proxy for agent stages only. It accepts POST to /v1/messages and
  /v1/messages/count_tokens, strips client Authorization and x-api-key headers,
  injects Authorization: Bearer $CLAUDE_CODE_OAUTH_TOKEN, and forwards over TLS
  to $MODEL_UPSTREAM_HOST (default api.anthropic.com) after refusing private,
  loopback and link-local addresses. Job containers never hold the real token.
  A request body above $MODEL_MAX_BODY bytes (default 32 MiB; a value that is not a positive integer falls back to
  the default, with one message) is refused with 413, and more than 100 header lines with 431.
  From each response's anthropic-ratelimit- headers (only those: never the body, never a request header) it
  writes the subscription's 5-hour and 7-day window readings to $QUOTA_FILE, which `run` reads before each stage.

  All of the above is the Claude lab: $MODEL_LAB unset or exactly `claude`. Any other $MODEL_LAB serves that lab
  from $MODEL_PROFILE, a JSON object with exactly the keys paths (plain origin-form paths), auth_header (a header
  name, never a framing or hop-by-hop one), auth_scheme ("Bearer" or ""), credential_env (the env var holding the
  lab's credential, never CLAUDE_CODE_OAUTH_TOKEN, GH_TOKEN or GITHUB_TOKEN) and models (the allowed model names);
  $MODEL_UPSTREAM_HOST must then be set explicitly. A missing or invalid profile is logged once (BAD_MODEL_PROFILE)
  and every request gets 503. Such a lab accepts POST to its paths only, strips the client's credential headers
  (the Claude ones and auth_header), injects `auth_header: auth_scheme $credential_env`, and refuses a chunked body
  or one without Content-Length with 411. It reads the whole body before it connects upstream and pins the model:
  a body that is not strict UTF-8 JSON, or whose top-level object has no, a duplicate or an unlisted `model`, is
  refused with 403. The body is forwarded unchanged, and no quota file is written for such a lab.
"""

import asyncio
import ipaddress
import json
import math
import os
import re
import socket
import ssl
from datetime import datetime, timezone
from pathlib import Path

ALLOW = Path(os.environ.get("ALLOW_DIR", "/allow"))
LIST = os.environ.get("ALLOW_LIST", "job")
MODE = os.environ.get("PROXY_MODE", "connect")
HOST = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")

MODEL_PORT = int(os.environ.get("MODEL_PORT", "3129"))
MODEL_HOST = os.environ.get("MODEL_UPSTREAM_HOST", "api.anthropic.com")
MODEL_UPSTREAM_PORT = int(os.environ.get("MODEL_UPSTREAM_PORT", "443"))
MODEL_UPSTREAM_TLS = os.environ.get("MODEL_UPSTREAM_TLS", "1") != "0"
MODEL_ALLOW_PRIVATE = os.environ.get("MODEL_ALLOW_PRIVATE", "0") == "1"
DEFAULT_MAX_BODY = 32 * 1024 * 1024
MAX_HEADER_LINES = 100


def body_cap(raw):
    """MODEL_MAX_BODY as a positive int; anything else falls back to the default, said once at startup."""
    if raw is not None and raw.strip().isdigit() and int(raw) > 0:
        return int(raw)
    if raw is not None:
        print(f"BAD MODEL_MAX_BODY {raw[:40]!r}: using {DEFAULT_MAX_BODY}", flush=True)
    return DEFAULT_MAX_BODY


MODEL_MAX_BODY = body_cap(os.environ.get("MODEL_MAX_BODY"))  # never raised by a request header
MODEL_TOKEN = None  # tests may override; production reads CLAUDE_CODE_OAUTH_TOKEN from the environment
MODEL_PATHS = frozenset({"/v1/messages", "/v1/messages/count_tokens"})
HEADER_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
QUOTA_FILE = Path(os.environ.get("QUOTA_FILE", "/run/quota/quota.json"))  # the quota volume, read-only in control
QUOTA_HEADER = re.compile(rb"anthropic-ratelimit-unified-(5h|7d)-(utilization|status|reset)")
QUOTA_NAMES = set()  # the rate-limit header names seen, logged once each so the operator can check them
STRIP_HEADERS = frozenset({
    "host", "authorization", "x-api-key", "connection", "proxy-connection",
    "keep-alive", "upgrade", "te", "trailer", "expect", "proxy-authorization",
})
MODEL_LAB = os.environ.get("MODEL_LAB", "claude")
PROFILE_KEYS = frozenset({"paths", "auth_header", "auth_scheme", "credential_env", "models"})
PROFILE_BAD_HEADERS = frozenset({
    "content-length", "transfer-encoding", "host", "connection", "proxy-connection",
    "keep-alive", "upgrade", "te", "trailer", "expect",
})
PROFILE_BAD_CREDENTIALS = frozenset({"CLAUDE_CODE_OAUTH_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"})
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def files(which):
    """The rule files of a list, base.txt first: a project's broken file must not take the base hosts with it."""
    if which == "control":
        return [ALLOW / "base.txt", ALLOW / "control.txt"]
    projects = sorted(f for f in ALLOW.glob("*.txt") if f.name not in ("base.txt", "control.txt"))
    return [ALLOW / "base.txt", *projects]


SKIPPED = set()  # (file, rule) pairs already reported, so a bad rule is printed once, not on every request


def rule_ok(rule):
    """Why a rule is refused, or None: a host name, or ".name.tld" for its subdomains. No `*`, IP, port, scheme or path."""
    name = rule[1:] if rule.startswith(".") else rule
    if not HOST.fullmatch(name):
        return "suffix needs two labels" if rule.startswith(".") and name.count(".") == 0 else "not a host name"
    if name.rsplit(".", 1)[1].isdigit():
        return "IP address"
    return None


def allowed(host, which=None):
    for f in files(LIST if which is None else which):
        try:
            lines = f.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError) as e:  # PowerShell's `>` writes UTF-16
            print(f"SKIPPED {f.name}: save it as UTF-8 ({e})", flush=True)
            continue
        for line in lines:
            rule = line.split("#", 1)[0].strip().lower()
            if rule and (why := rule_ok(rule)):
                if (f.name, rule) not in SKIPPED:
                    SKIPPED.add((f.name, rule))
                    print(f"SKIPPED {f.name}: {rule[:100]}: {why}", flush=True)
                continue
            if rule and (host == rule or (rule.startswith(".") and host.endswith(rule))):
                return True
    return False


async def connect(host, port=443, *, allow_private=False, tls=False):
    """Resolve here and refuse private, loopback and link-local addresses, so no
    listed name can be pointed at the Docker host or the local network."""
    ssl_ctx = ssl.create_default_context() if tls else None
    for *_, addr in await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM):
        if allow_private or ipaddress.ip_address(addr[0]).is_global:
            try:
                kw = {"ssl": ssl_ctx, "server_hostname": host} if tls else {}
                return await asyncio.wait_for(asyncio.open_connection(addr[0], port, **kw), 10)
            except (OSError, asyncio.TimeoutError):
                continue
    raise OSError(f"no usable address for {host}")


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()
    except OSError:
        writer.close()


def refuse(writer, status):
    writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())


def origin_path(target):
    """The path (before any query string) of a plain ASCII origin-form target, or None."""
    if not target.startswith("/") or any(ord(c) <= 0x20 or ord(c) >= 0x7F or c in ("\\", "#") for c in target):
        return None
    path = target.partition("?")[0]
    return None if ".." in path.split("/") else path


def model_path_allowed(target, paths=None):
    """True only for plain ASCII origin-form paths on MODEL_PATHS, or on paths (optional query string preserved)."""
    path = origin_path(target)
    return path is not None and path in (MODEL_PATHS if paths is None else paths)


def load_profile(env):
    """(profile, None) for a valid MODEL_PROFILE in env, else (None, reason). Wrong JSON types are refused, not coerced."""
    if "MODEL_PROFILE" not in env:
        return None, "MODEL_PROFILE is not set"
    try:
        profile = json.loads(env["MODEL_PROFILE"])
    except (ValueError, RecursionError):
        return None, "MODEL_PROFILE is not JSON"
    if not isinstance(profile, dict) or set(profile) != PROFILE_KEYS:
        return None, f"MODEL_PROFILE must be an object with exactly the keys {', '.join(sorted(PROFILE_KEYS))}"
    paths, header, scheme = profile["paths"], profile["auth_header"], profile["auth_scheme"]
    cred, models = profile["credential_env"], profile["models"]
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and origin_path(p) == p for p in paths):
        return None, "paths must be a non-empty list of plain origin-form paths"
    if not isinstance(header, str) or not HEADER_NAME.fullmatch(header) or header.lower() in PROFILE_BAD_HEADERS:
        return None, "auth_header must be a header name, not a framing or hop-by-hop one"
    if not isinstance(scheme, str) or scheme not in ("Bearer", ""):
        return None, 'auth_scheme must be "Bearer" or ""'
    if not isinstance(cred, str) or not ENV_NAME.fullmatch(cred) or cred.upper() in PROFILE_BAD_CREDENTIALS:
        return None, "credential_env must be an env var name other than the Claude and GitHub tokens"
    if not isinstance(models, list) or not models or not all(isinstance(m, str) and m for m in models):
        return None, "models must be a non-empty list of non-empty strings"
    if not env.get("MODEL_UPSTREAM_HOST"):
        return None, "MODEL_UPSTREAM_HOST must be set explicitly"
    return {**profile, "paths": frozenset(paths), "models": frozenset(models)}, None


LAB_PROFILE = None  # the validated profile of a non-Claude MODEL_LAB; None refuses every request with 503
if MODEL_LAB != "claude":
    LAB_PROFILE, _why = load_profile(os.environ)
    if _why:
        print(f"BAD_MODEL_PROFILE {MODEL_LAB[:40]!r}: {_why}", flush=True)


class _Pairs(list):
    """A JSON object kept as its key-value pairs, so duplicate keys stay visible."""


def pinned_model(body, models):
    """(allowed, model) for a request body: allowed only when it is strict UTF-8 JSON whose top-level object has
    exactly one `model` member, a string listed in models. model is that string, or None; nothing else is read."""
    try:
        value = json.loads(body.decode("utf-8"), object_pairs_hook=_Pairs)
    except Exception:  # bad UTF-8 or JSON, RecursionError on deep nesting: whatever it is, refuse
        return False, None
    if not isinstance(value, _Pairs):
        return False, None
    named = [v for k, v in value if k == "model"]
    model = named[0] if len(named) == 1 and isinstance(named[0], str) else None
    return model is not None and model in models, model


def parse_model_headers(raw_lines, strip=()):
    """Parse and validate HTTP/1.1 headers for model reverse proxying; strip names more (lower-case) headers to drop.
    Returns (forwarded_headers, content_length, chunked, expect_continue). Raises ValueError on malformed/smuggled framing."""
    headers = []
    hop = set(STRIP_HEADERS) | set(strip)
    content_length = None
    chunked = False
    expect_continue = False
    for line in raw_lines:
        if b":" not in line:
            raise ValueError("malformed header")
        raw_name, raw_val = line.split(b":", 1)
        name = raw_name.decode("ascii")
        val = raw_val.decode("latin1").strip()
        if not HEADER_NAME.fullmatch(name) or "\r" in val or "\n" in val:
            raise ValueError("invalid header")
        low = name.lower()
        if low == "connection":
            tokens = {part.strip().lower() for part in val.split(",") if part.strip()}
            if tokens & {"content-length", "transfer-encoding"}:
                raise ValueError("framing header listed in connection")
            hop.update(tokens)
        elif low == "expect" and val.lower() == "100-continue":
            expect_continue = True
        elif low == "content-length":
            if content_length is not None or not val.isdigit():
                raise ValueError("invalid or duplicate content-length")
            content_length = int(val)
        elif low == "transfer-encoding":
            if chunked or val.lower() != "chunked":
                raise ValueError("unsupported or duplicate transfer-encoding")
            chunked = True
        headers.append((name, val))
    if chunked and content_length is not None:
        raise ValueError("both transfer-encoding and content-length")
    forwarded = [(n, v) for n, v in headers if n.lower() not in hop]
    return forwarded, content_length, chunked, expect_continue


async def forward_length(reader, upstream, length):
    remaining = length
    while remaining > 0:
        data = await asyncio.wait_for(reader.read(min(65536, remaining)), 300)
        if not data:
            raise EOFError("truncated request body")
        upstream.write(data)
        await upstream.drain()
        remaining -= len(data)


class BodyTooLarge(ValueError):
    pass


async def forward_chunked(reader, upstream, limit):
    total = 0
    while True:
        line = await asyncio.wait_for(reader.readline(), 300)
        if not line.endswith(b"\r\n"):
            raise ValueError("bad chunk header")
        size_hex = line[:-2].split(b";", 1)[0].strip()
        if not re.fullmatch(rb"[0-9A-Fa-f]+", size_hex):
            raise ValueError("bad chunk size")
        size = int(size_hex, 16)
        total += len(line) + (size + 2 if size else 0)  # wire bytes: size line, extensions, data and CRLF
        if total > limit:
            raise BodyTooLarge("chunked body over MODEL_MAX_BODY")
        upstream.write(line)
        await upstream.drain()
        if size == 0:
            while True:
                trailer = await asyncio.wait_for(reader.readline(), 60)
                if not trailer:
                    raise EOFError("truncated chunk trailer")
                total += len(trailer)
                if total > limit:
                    raise BodyTooLarge("chunked trailer over MODEL_MAX_BODY")
                upstream.write(trailer)
                await upstream.drain()
                if trailer == b"\r\n":
                    return
        await forward_length(reader, upstream, size)
        crlf = await asyncio.wait_for(reader.readexactly(2), 60)
        if crlf != b"\r\n":
            raise ValueError("missing chunk terminator")
        upstream.write(crlf)
        await upstream.drain()


def record_quota(header_lines, status=None):
    """Write quota.json from a response's anthropic-ratelimit- headers: each window's utilization, status and
    reset_at, and observed_at. A non-429 response without them leaves the last reading in place; a 429 without
    fresh utilization for both windows (or with a rejected status) records limited_at without advancing
    observed_at, so an earlier below-threshold reading cannot clear the 429 or a blind warning."""
    seen = {}
    for line in header_lines:
        name, _, value = line.partition(b":")
        name, value = name.strip().lower(), value.strip().decode("latin1")
        if not name.startswith(b"anthropic-ratelimit-"):
            continue
        if name not in QUOTA_NAMES:  # names only, never values, and only header-token characters of them
            QUOTA_NAMES.add(name)
            print(f"QUOTA_HEADER {''.join(HEADER_NAME.findall(name.decode('latin1')))[:100]}", flush=True)
        if not (m := QUOTA_HEADER.fullmatch(name)):
            continue
        window, field = m.group(1).decode(), m.group(2).decode()
        try:
            if field == "utilization" and math.isfinite(number := float(value)):
                seen.setdefault(window, {})["utilization"] = number
            elif field == "reset":
                at = datetime.fromtimestamp(int(value), timezone.utc)
                seen.setdefault(window, {})["reset_at"] = at.strftime("%Y-%m-%dT%H:%M:%SZ")
            elif field == "status" and re.fullmatch(r"[a-z_]{1,32}", value):
                seen.setdefault(window, {})["status"] = value
        except (ValueError, OverflowError, OSError):
            continue
    complete = all("utilization" in seen.get(w, {}) and seen[w].get("status") != "rejected" for w in ("5h", "7d"))
    unmeasured_429 = status == 429 and not complete
    if not seen and not unmeasured_429:
        return
    try:
        reading = json.loads(QUOTA_FILE.read_text(encoding="utf-8"))
        reading = reading if isinstance(reading, dict) else {}
    except (OSError, ValueError):
        reading = {}
    if not seen and not reading:  # no prior reading exists to invalidate; keep quota unknown
        return
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for window, fields in seen.items():
        reading[window] = {**(reading.get(window) if isinstance(reading.get(window), dict) else {}), **fields}
    if seen:
        reading["observed_at"] = now
    if unmeasured_429 or (not complete and "limited_at" in reading):
        reading["limited_at"] = now
    elif complete:
        reading.pop("limited_at", None)
    tmp = QUOTA_FILE.with_name(f".{QUOTA_FILE.name}.tmp")  # same folder, then a rename: readers never see half a file
    try:
        tmp.write_text(json.dumps(reading), encoding="utf-8")
        os.replace(tmp, QUOTA_FILE)
    except OSError as e:
        print(f"FAIL_QUOTA {e}", flush=True)


async def forward_response(up_reader, writer, relayed=None, quota=True):
    """Forward response status, headers (forcing Connection: close), and stream body byte-for-byte.
    quota=False (a non-Claude lab) never calls record_quota()."""
    head = await asyncio.wait_for(up_reader.readuntil(b"\r\n\r\n"), 300)
    if relayed is not None:
        relayed.append(True)
    lines = head[:-4].split(b"\r\n")
    parts = lines[0].split(b" ", 2)
    status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
    if quota:
        record_quota(lines[1:], status)
    out = [lines[0]]
    for line in lines[1:]:
        if line.split(b":", 1)[0].strip().lower() in (b"connection", b"keep-alive"):
            continue
        out.append(line)
    out.append(b"Connection: close")
    writer.write(b"\r\n".join(out) + b"\r\n\r\n")
    await writer.drain()
    await pipe(up_reader, writer)


async def handle(reader, writer):
    upstream = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        method, target = head.split(b"\r\n", 1)[0].decode("ascii").split(" ")[:2]
        host, _, port = target.rpartition(":")
        host = host.lower().rstrip(".")
        if method != "CONNECT" or port != "443" or not HOST.fullmatch(host) or not allowed(host):
            print(f"DENY {method[:20]!r} {target[:200]!r}", flush=True)
            return refuse(writer, "403 Forbidden")
        try:
            up_reader, upstream = await connect(host)
        except OSError as e:
            print(f"FAIL {host}: {e}", flush=True)
            return refuse(writer, "502 Bad Gateway")
        print(f"ALLOW {host}", flush=True)
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await asyncio.gather(pipe(reader, upstream), pipe(up_reader, writer))
    except (OSError, ValueError, EOFError, asyncio.TimeoutError, asyncio.LimitOverrunError):
        pass
    finally:
        writer.close()
        if upstream:
            upstream.close()


async def handle_lab_model(reader, writer):
    """handle_model for a non-Claude MODEL_LAB: every check, and the whole body, before any upstream connection."""
    upstream = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        profile = LAB_PROFILE
        if profile is None:
            return refuse(writer, "503 Service Unavailable")
        lines = head[:-4].split(b"\r\n")
        parts = lines[0].decode("ascii").split(" ")
        if len(parts) != 3 or parts[2] not in ("HTTP/1.1", "HTTP/1.0"):
            return refuse(writer, "400 Bad Request")
        if len(lines) - 1 > MAX_HEADER_LINES:
            return refuse(writer, "431 Request Header Fields Too Large")
        method, target, _ = parts
        if method != "POST" or not model_path_allowed(target, profile["paths"]):
            print(f"DENY_MODEL {method[:20]!r} {target[:200]!r}", flush=True)
            return refuse(writer, "403 Forbidden")
        try:
            headers, content_length, chunked, expect_continue = parse_model_headers(
                lines[1:], strip={profile["auth_header"].lower()})
        except ValueError:
            return refuse(writer, "400 Bad Request")
        if chunked or content_length is None:
            return refuse(writer, "411 Length Required")
        if content_length > MODEL_MAX_BODY:
            print(f"DENY_MODEL body {content_length} over {MODEL_MAX_BODY}", flush=True)
            return refuse(writer, "413 Content Too Large")
        credential = os.environ.get(profile["credential_env"], "").strip()
        if not credential or "\r" in credential or "\n" in credential:
            print(f"FAIL_MODEL missing {profile['credential_env']}", flush=True)
            return refuse(writer, "503 Service Unavailable")
        if expect_continue:
            writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
            await writer.drain()
        body = bytearray()
        while len(body) < content_length:
            data = await asyncio.wait_for(reader.read(min(65536, content_length - len(body))), 300)
            if not data:
                raise EOFError("truncated request body")
            body += data
        allowed_model, model = pinned_model(bytes(body), profile["models"])
        if not allowed_model:
            print("DENY_MODEL model" + ("" if model is None else f" {model[:100]!r}"), flush=True)
            return refuse(writer, "403 Forbidden")
        try:
            up_reader, upstream = await connect(MODEL_HOST, MODEL_UPSTREAM_PORT,
                                                allow_private=MODEL_ALLOW_PRIVATE, tls=MODEL_UPSTREAM_TLS)
        except OSError as e:
            print(f"FAIL_MODEL {MODEL_HOST}: {e}", flush=True)
            return refuse(writer, "502 Bad Gateway")
        print(f"ALLOW_MODEL {method} {target[:200]}", flush=True)
        auth = f"{profile['auth_scheme']} {credential}" if profile["auth_scheme"] else credential
        out_head = [
            f"POST {target} HTTP/1.1",
            f"Host: {MODEL_HOST}",
            f"{profile['auth_header']}: {auth}",
            "Connection: close",
            *(f"{k}: {v}" for k, v in headers),
        ]
        upstream.write(("\r\n".join(out_head) + "\r\n\r\n").encode("latin1") + bytes(body))
        await upstream.drain()
        await forward_response(up_reader, writer, quota=False)
    except (OSError, ValueError, EOFError, asyncio.TimeoutError, asyncio.LimitOverrunError):
        pass
    finally:
        writer.close()
        if upstream:
            upstream.close()


async def handle_model(reader, writer):
    if MODEL_LAB != "claude":
        return await handle_lab_model(reader, writer)
    upstream = None
    relayed = []
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        lines = head[:-4].split(b"\r\n")
        parts = lines[0].decode("ascii").split(" ")
        if len(parts) != 3 or parts[2] not in ("HTTP/1.1", "HTTP/1.0"):
            return refuse(writer, "400 Bad Request")
        if len(lines) - 1 > MAX_HEADER_LINES:
            return refuse(writer, "431 Request Header Fields Too Large")
        method, target, _ = parts
        if method != "POST" or not model_path_allowed(target):
            print(f"DENY_MODEL {method[:20]!r} {target[:200]!r}", flush=True)
            return refuse(writer, "403 Forbidden")
        try:
            headers, content_length, chunked, expect_continue = parse_model_headers(lines[1:])
        except ValueError:
            return refuse(writer, "400 Bad Request")
        if content_length is not None and content_length > MODEL_MAX_BODY:
            print(f"DENY_MODEL body {content_length} over {MODEL_MAX_BODY}", flush=True)
            return refuse(writer, "413 Content Too Large")
        token = (MODEL_TOKEN if MODEL_TOKEN is not None else os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")).strip()
        if not token:
            print("FAIL_MODEL missing CLAUDE_CODE_OAUTH_TOKEN", flush=True)
            return refuse(writer, "503 Service Unavailable")
        try:
            up_reader, upstream = await connect(MODEL_HOST, MODEL_UPSTREAM_PORT,
                                                allow_private=MODEL_ALLOW_PRIVATE, tls=MODEL_UPSTREAM_TLS)
        except OSError as e:
            print(f"FAIL_MODEL {MODEL_HOST}: {e}", flush=True)
            return refuse(writer, "502 Bad Gateway")
        if expect_continue:
            writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
            await writer.drain()
        print(f"ALLOW_MODEL {method} {target[:200]}", flush=True)
        out_head = [
            f"POST {target} HTTP/1.1",
            f"Host: {MODEL_HOST}",
            f"Authorization: Bearer {token}",
            "Connection: close",
            *(f"{k}: {v}" for k, v in headers),
        ]
        upstream.write(("\r\n".join(out_head) + "\r\n\r\n").encode("latin1"))
        await upstream.drain()
        async def send_body():
            if chunked:
                await forward_chunked(reader, upstream, MODEL_MAX_BODY)
            elif content_length:
                await forward_length(reader, upstream, content_length)

        upload = asyncio.create_task(send_body())
        response = asyncio.create_task(forward_response(up_reader, writer, relayed))
        try:
            done, _ = await asyncio.wait({upload, response}, return_when=asyncio.FIRST_COMPLETED)
            if response in done:
                if not upload.done():
                    upload.cancel()
                    try:
                        await upload
                    except (asyncio.CancelledError, OSError, ValueError, EOFError, asyncio.TimeoutError):
                        pass
                response.result()
            else:
                try:
                    upload.result()
                except OSError:
                    # Upstream may have closed write-side after sending an early error response; relay if readable.
                    await response
                except BaseException:
                    response.cancel()
                    try:
                        await response
                    except (asyncio.CancelledError, OSError, ValueError, EOFError, asyncio.TimeoutError):
                        pass
                    raise
                else:
                    await response
        finally:
            for task in (upload, response):
                if not task.done():
                    task.cancel()
    except BodyTooLarge:
        upstream.close()  # abort, so upstream never sees a complete request
        print(f"DENY_MODEL chunked body over {MODEL_MAX_BODY}", flush=True)
        if not relayed:
            refuse(writer, "413 Content Too Large")
    except (OSError, ValueError, EOFError, asyncio.TimeoutError, asyncio.LimitOverrunError):
        pass
    finally:
        writer.close()
        if upstream:
            upstream.close()


async def main():
    if MODE == "model":
        async with await asyncio.start_server(handle_model, "0.0.0.0", MODEL_PORT) as server:
            await server.serve_forever()
    else:
        async with await asyncio.start_server(handle, "0.0.0.0", 3128) as server:
            await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
