"""The egress proxy: CONNECT allowlists and the authenticating model reverse proxy. No network needed."""

import asyncio
import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
import proxy  # noqa: E402

proxy.ALLOW = Path(tempfile.mkdtemp())
(proxy.ALLOW / "base.txt").write_text("# comment\nmodel.example.com\n.example.org  # subdomains only\n")
(proxy.ALLOW / "control.txt").write_text("github.com\napi.github.com\n")
(proxy.ALLOW / "project-alpha.txt").write_text("registry.example.net\n")
(proxy.ALLOW / "project-beta.txt").write_text("broken.example.net\n", encoding="utf-16")  # as PowerShell 5.1 writes it


def test_base_hosts_are_on_both_lists():
    for which in ("control", "job"):
        assert proxy.allowed("model.example.com", which) and proxy.allowed("a.example.org", which), which
        for host in ["example.org", "model.example.com.evil.test", "evilmodel.example.com"]:
            assert not proxy.allowed(host, which), (which, host)


def test_github_is_on_the_control_list_only():
    for host in ["github.com", "api.github.com"]:
        assert proxy.allowed(host, "control"), host
        assert not proxy.allowed(host, "job"), host


def test_repo_allowlists_keep_anthropic_and_github_off_the_job_connect_list():
    saved = proxy.ALLOW
    try:
        proxy.ALLOW = ROOT / "deploy" / "allow"
        for host in ("github.com", "api.github.com", "api.anthropic.com", "platform.claude.com"):
            assert proxy.allowed(host, "control"), host
            assert not proxy.allowed(host, "job"), f"{host} must not be on the job CONNECT list"
    finally:
        proxy.ALLOW = saved


def test_a_project_file_adds_to_the_job_list_only():
    assert proxy.allowed("registry.example.net", "job")
    assert not proxy.allowed("registry.example.net", "control")


def test_a_broken_project_file_does_not_remove_the_base_hosts():
    assert not proxy.allowed("broken.example.net", "job")  # skipped with a message
    assert proxy.allowed("model.example.com", "job") and proxy.allowed("registry.example.net", "job")
    assert proxy.allowed("model.example.com", "control") and proxy.allowed("github.com", "control")


def test_any_other_list_name_gets_the_job_list():
    for which in ("", "Control", "controls", "anything"):
        assert not proxy.allowed("github.com", which), which
        assert proxy.allowed("model.example.com", which), which


def test_the_list_comes_from_allow_list():
    saved = proxy.LIST
    try:
        proxy.LIST = "control"
        assert proxy.allowed("github.com")
        proxy.LIST = "job"
        assert not proxy.allowed("github.com") and proxy.allowed("registry.example.net")
    finally:
        proxy.LIST = saved


async def status(request, port):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"{request} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    line = await reader.readline()
    writer.close()
    return line.split()[1].decode()


async def refusals():
    async with await asyncio.start_server(proxy.handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        for request in ["CONNECT example.com:443", "CONNECT model.example.com:22", "GET http://model.example.com/",
                        "CONNECT 127.0.0.1:443"]:
            assert await status(request, port) == "403", request

    try:  # a listed name that points at this machine or the local network is refused
        await proxy.connect("localhost")
        raise AssertionError("connected to a loopback address")
    except OSError:
        pass


def test_the_proxy_refuses_what_is_not_listed_and_local_addresses():
    asyncio.run(refusals())


async def raw_http(port, payload):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(payload)
    await writer.drain()
    resp = await reader.read()
    writer.close()
    return resp


async def run_model_proxy_tests():
    seen = []

    async def upstream_handler(reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head[:-4].split(b"\r\n")
            req_line = lines[0].decode("ascii")
            hdrs = {}
            for line in lines[1:]:
                k, v = line.decode("latin1").split(":", 1)
                hdrs[k.lower().strip()] = v.strip()
            if "early413" in req_line:
                err = b"too large"
                writer.write(f"HTTP/1.1 413 Payload Too Large\r\nContent-Length: {len(err)}\r\nConnection: close\r\n\r\n".encode() + err)
                await writer.drain()
                return
            if hdrs.get("transfer-encoding", "").lower() == "chunked":
                chunks = []
                while True:
                    sz = int((await reader.readline()).strip().split(b";", 1)[0], 16)
                    if sz == 0:
                        await reader.readline()
                        break
                    chunks.append(await reader.readexactly(sz))
                    await reader.readexactly(2)
                body = b"".join(chunks)
            else:
                body = await reader.readexactly(int(hdrs.get("content-length", "0")))
            seen.append({"req": req_line, "headers": hdrs, "body": body.decode("utf-8")})
            if "stream" in req_line:
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: keep-alive\r\n\r\n")
                await writer.drain()
                writer.write(b"event: message_start\ndata: {\"a\":1}\n\n")
                await writer.drain()
                writer.write(b"event: message_stop\ndata: {}\n\n")
                await writer.drain()
            else:
                out = json.dumps({"ok": True, "echo": body.decode("utf-8")}).encode()
                limits = ("anthropic-ratelimit-unified-status: allowed\r\n"
                          "anthropic-ratelimit-unified-5h-utilization: 0.42\r\nanthropic-ratelimit-unified-5h-status: allowed\r\n"
                          "anthropic-ratelimit-unified-5h-reset: 1767225600\r\nAnthropic-Ratelimit-Unified-7d-Utilization: 0.9\r\n"
                          "anthropic-ratelimit-unified-7d-status: allowed_warning\r\nanthropic-ratelimit-unified-7d-reset: 1767830400\r\n"
                          "x-other-utilization: 0.99\r\n") if "quota" in req_line else ""
                code = "429 Too Many Requests" if "limit429" in req_line else "200 OK"
                writer.write(f"HTTP/1.1 {code}\r\nContent-Type: application/json\r\n{limits}Content-Length: {len(out)}\r\n\r\n".encode() + out)
                await writer.drain()
        finally:
            writer.close()

    saved = (proxy.MODEL_HOST, proxy.MODEL_UPSTREAM_PORT, proxy.MODEL_UPSTREAM_TLS,
             proxy.MODEL_ALLOW_PRIVATE, proxy.MODEL_TOKEN, proxy.QUOTA_FILE)
    proxy.QUOTA_FILE = Path(tempfile.mkdtemp()) / "quota.json"
    try:
        async with await asyncio.start_server(upstream_handler, "127.0.0.1", 0) as up:
            up_port = up.sockets[0].getsockname()[1]
            proxy.MODEL_HOST = "127.0.0.1"
            proxy.MODEL_UPSTREAM_PORT = up_port
            proxy.MODEL_UPSTREAM_TLS = False
            proxy.MODEL_ALLOW_PRIVATE = True
            real_tok = "sk-ant-oat01-" + "testtoken1" * 3
            proxy.MODEL_TOKEN = real_tok

            async with await asyncio.start_server(proxy.handle_model, "127.0.0.1", 0) as srv:
                port = srv.sockets[0].getsockname()[1]

                # 1. Strips dummy Authorization + x-api-key + Host, injects real Bearer token, preserves query & beta headers
                body = b'{"model":"claude","messages":[]}'
                resp = await raw_http(port, (
                    f"POST /v1/messages?beta=true HTTP/1.1\r\n"
                    f"Host: egress-model:3129\r\n"
                    f"Authorization: Bearer factory-proxy-placeholder\r\n"
                    f"x-api-key: sk-ant-api03-dummy\r\n"
                    f"anthropic-beta: oauth-2025-04-20\r\n"
                    f"Content-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n"
                ).encode() + body)
                assert resp.startswith(b"HTTP/1.1 200 OK\r\n") and b"Connection: close\r\n" in resp, resp
                assert json.loads(resp.split(b"\r\n\r\n", 1)[1])["echo"] == body.decode(), resp
                req = seen[-1]
                assert req["req"] == "POST /v1/messages?beta=true HTTP/1.1", req
                assert req["headers"]["authorization"] == f"Bearer {real_tok}", req
                assert "x-api-key" not in req["headers"], req
                assert req["headers"]["host"] == "127.0.0.1", req
                assert req["headers"]["anthropic-beta"] == "oauth-2025-04-20", req
                assert req["headers"]["connection"] == "close", req
                assert not proxy.QUOTA_FILE.exists(), "a response without rate-limit headers writes no reading"

                # 1b. The rate-limit response headers become quota.json; nothing from the request goes in it
                resp = await raw_http(port, (
                    "POST /v1/messages?quota=1 HTTP/1.1\r\nHost: egress-model:3129\r\n"
                    "Authorization: Bearer factory-proxy-placeholder\r\nx-api-key: sk-ant-api03-request-only\r\n"
                    "anthropic-ratelimit-unified-5h-utilization: 0.01\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n").encode() + body)
                assert resp.startswith(b"HTTP/1.1 200 OK\r\n") and b"anthropic-ratelimit-unified-5h-utilization: 0.42" in resp, resp
                text = proxy.QUOTA_FILE.read_text(encoding="utf-8")
                reading = json.loads(text)
                assert reading["5h"] == {"utilization": 0.42, "status": "allowed", "reset_at": "2026-01-01T00:00:00Z"}, reading
                assert reading["7d"] == {"utilization": 0.9, "status": "allowed_warning", "reset_at": "2026-01-08T00:00:00Z"}, reading
                assert set(reading) == {"5h", "7d", "observed_at"}, reading
                for secret in (real_tok, "placeholder", "request-only", "0.01", "0.99", "claude"):
                    assert secret not in text, (secret, text)
                assert not list(proxy.QUOTA_FILE.parent.glob(".*tmp")), "the temporary file is renamed into place"
                await raw_http(port, (f"POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body)
                assert proxy.QUOTA_FILE.read_text(encoding="utf-8") == text, "a response without them keeps the last reading"

                # 1c. A headerless 429 records limited_at without advancing observed_at; a fresh 200 clears it
                resp = await raw_http(port, (f"POST /v1/messages?limit429=1 HTTP/1.1\r\nHost: x\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body)
                assert resp.startswith(b"HTTP/1.1 429 Too Many Requests\r\n"), resp
                after_429 = json.loads(proxy.QUOTA_FILE.read_text(encoding="utf-8"))
                assert after_429["observed_at"] == reading["observed_at"], (after_429, reading)
                assert after_429.get("limited_at", "") >= reading["observed_at"], after_429
                await raw_http(port, (f"POST /v1/messages?quota=1 HTTP/1.1\r\nHost: x\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body)
                cleared = json.loads(proxy.QUOTA_FILE.read_text(encoding="utf-8"))
                assert "limited_at" not in cleared, cleared

                # 2. Chunked request body + SSE streaming response (and /v1/messages/count_tokens allowed)
                chunked = (
                    b"POST /v1/messages/count_tokens?stream=1 HTTP/1.1\r\n"
                    b"Host: egress-model:3129\r\n"
                    b"Transfer-Encoding: chunked\r\n\r\n"
                    b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n"
                )
                resp = await raw_http(port, chunked)
                assert b"text/event-stream" in resp and b"event: message_start" in resp and b"event: message_stop" in resp, resp
                assert b"Connection: close" in resp and b"keep-alive" not in resp.lower(), resp
                assert seen[-1]["body"] == "hello world", seen[-1]

                # 3. Disallowed methods, paths, fragments, and control chars refused with 403
                for bad in (
                    b"GET /v1/messages HTTP/1.1\r\nHost: x\r\n\r\n",
                    b"GET /v1/models HTTP/1.1\r\nHost: x\r\n\r\n",
                    b"POST /v1/organizations HTTP/1.1\r\nHost: x\r\n\r\n",
                    b"POST /v1/messages/../models HTTP/1.1\r\nHost: x\r\n\r\n",
                    b"POST http://api.anthropic.com/v1/messages HTTP/1.1\r\nHost: x\r\n\r\n",
                    b"POST /v1/messages#frag HTTP/1.1\r\nHost: x\r\n\r\n",
                    b"POST /v1/messages?a=\x01 HTTP/1.1\r\nHost: x\r\n\r\n",
                ):
                    r = await raw_http(port, bad)
                    assert r.startswith(b"HTTP/1.1 403 Forbidden\r\n"), (bad, r)

                # 4. Smuggled framing (both CL and TE, duplicate CL/TE, framing header in Connection) refused with 400
                for bad in (
                    b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n",
                    b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\nContent-Length: 5\r\n\r\n",
                    b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n",
                    b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n\r\n",
                    b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nConnection: content-length\r\nContent-Length: 2\r\n\r\n{}",
                    b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nConnection: transfer-encoding\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
                ):
                    r = await raw_http(port, bad)
                    assert r.startswith(b"HTTP/1.1 400 Bad Request\r\n"), (bad, r)

                # 4b. Malformed RFC 9112 chunk sizes (+5, 0x5) aborted without upstream completion
                before_bad_chunk = len(seen)
                for bad_sz in (b"+5", b"0x5"):
                    r = await raw_http(port, (
                        b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n"
                        + bad_sz + b"\r\nhello\r\n0\r\n\r\n"
                    ))
                    assert not r.startswith(b"HTTP/1.1 200"), (bad_sz, r)
                assert len(seen) == before_bad_chunk, seen

                # 4c. Early upstream rejection (413) mid-upload is relayed immediately without waiting for full body
                r = await asyncio.wait_for(raw_http(port, (
                    b"POST /v1/messages?early413=1 HTTP/1.1\r\n"
                    b"Host: egress-model:3129\r\n"
                    b"Content-Length: 10000000\r\n\r\n"
                    b"partial..."
                )), 5)
                assert r.startswith(b"HTTP/1.1 413 Payload Too Large\r\n") and r.endswith(b"too large"), r

                # 5. Missing token returns 503 and never contacts upstream
                before = len(seen)
                proxy.MODEL_TOKEN = ""
                r = await raw_http(port, b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{}")
                assert r.startswith(b"HTTP/1.1 503 Service Unavailable\r\n") and len(seen) == before, (r, seen)

                # 6. Private upstream refused when MODEL_ALLOW_PRIVATE is False (502)
                proxy.MODEL_TOKEN = real_tok
                proxy.MODEL_ALLOW_PRIVATE = False
                r = await raw_http(port, b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{}")
                assert r.startswith(b"HTTP/1.1 502 Bad Gateway\r\n") and len(seen) == before, r
    finally:
        (proxy.MODEL_HOST, proxy.MODEL_UPSTREAM_PORT, proxy.MODEL_UPSTREAM_TLS,
         proxy.MODEL_ALLOW_PRIVATE, proxy.MODEL_TOKEN, proxy.QUOTA_FILE) = saved


def test_a_rate_limit_header_name_is_logged_as_header_token_characters_only():
    saved = proxy.QUOTA_FILE
    proxy.QUOTA_FILE = Path(tempfile.mkdtemp()) / "quota.json"
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            proxy.record_quota([b"anthropic-ratelimit-odd\x1b]0;x\x07 (name): 1"])
    finally:
        proxy.QUOTA_FILE = saved
    assert out.getvalue() == "QUOTA_HEADER anthropic-ratelimit-odd0xname\n", out.getvalue()


def test_a_429_without_fresh_utilization_marks_limited_at_without_advancing_observed_at():
    saved = proxy.QUOTA_FILE
    proxy.QUOTA_FILE = Path(tempfile.mkdtemp()) / "quota.json"
    try:
        proxy.record_quota([], status=429)
        assert not proxy.QUOTA_FILE.exists(), "a headerless 429 with no prior reading keeps quota unknown"
        proxy.QUOTA_FILE.write_text(json.dumps({
            "5h": {"utilization": 0.4, "status": "allowed", "reset_at": "2026-01-01T05:00:00Z"},
            "7d": {"utilization": 0.2, "status": "allowed", "reset_at": "2026-01-08T00:00:00Z"},
            "observed_at": "2026-01-01T00:00:00Z",
        }), encoding="utf-8")
        proxy.record_quota([], status=429)
        r = json.loads(proxy.QUOTA_FILE.read_text(encoding="utf-8"))
        assert r["observed_at"] == "2026-01-01T00:00:00Z" and r["limited_at"] > r["observed_at"], r
        proxy.record_quota([b"anthropic-ratelimit-unified-5h-status: rejected"], status=429)
        r = json.loads(proxy.QUOTA_FILE.read_text(encoding="utf-8"))
        assert r["5h"]["status"] == "rejected" and r["limited_at"] == r["observed_at"], r
        proxy.record_quota([
            b"anthropic-ratelimit-unified-5h-utilization: 0.4",
            b"anthropic-ratelimit-unified-5h-status: allowed",
            b"anthropic-ratelimit-unified-7d-utilization: 0.2",
            b"anthropic-ratelimit-unified-7d-status: allowed",
        ], status=429)
        r = json.loads(proxy.QUOTA_FILE.read_text(encoding="utf-8"))
        assert "limited_at" not in r and r["5h"]["status"] == "allowed", r
    finally:
        proxy.QUOTA_FILE = saved


def test_the_model_proxy_authenticates_streams_and_enforces_paths():
    asyncio.run(run_model_proxy_tests())


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
