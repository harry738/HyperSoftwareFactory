"""The model proxy's request limits (RM-087): MODEL_MAX_BODY and the header-line cap. Local stand-in upstream only."""

import asyncio
import contextlib
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import proxy  # noqa: E402

CAP = 64


async def exchange(payload, raw=False):
    """Run payload through handle_model against a localhost stand-in; return (response, bodies upstream received).
    raw=True: the stand-in records every byte after the request head unparsed (it cannot parse chunk extensions)."""
    seen = []

    async def upstream(reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin1").lower()
            if raw:  # until EOF, or 1 s idle; then answer 200 as a real upstream would
                body = b""
                with contextlib.suppress(asyncio.TimeoutError):
                    while data := await asyncio.wait_for(reader.read(65536), 1):
                        body += data
            elif "transfer-encoding: chunked" in head:
                body = b""
                while size := int((await reader.readline()).strip(), 16):
                    body += await reader.readexactly(size)
                    await reader.readexactly(2)
                await reader.readline()
            else:
                body = await reader.readexactly(int(head.split("content-length:")[1].split("\r\n")[0]))
            seen.append(body)
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
            await writer.drain()
        except (OSError, ValueError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    saved = (proxy.MODEL_HOST, proxy.MODEL_UPSTREAM_PORT, proxy.MODEL_UPSTREAM_TLS,
             proxy.MODEL_ALLOW_PRIVATE, proxy.MODEL_TOKEN, proxy.MODEL_MAX_BODY)
    try:
        async with await asyncio.start_server(upstream, "127.0.0.1", 0) as up:
            proxy.MODEL_HOST, proxy.MODEL_UPSTREAM_PORT = "127.0.0.1", up.sockets[0].getsockname()[1]
            proxy.MODEL_UPSTREAM_TLS, proxy.MODEL_ALLOW_PRIVATE = False, True
            proxy.MODEL_TOKEN, proxy.MODEL_MAX_BODY = "stand-in-token", CAP
            async with await asyncio.start_server(proxy.handle_model, "127.0.0.1", 0) as srv:
                reader, writer = await asyncio.open_connection("127.0.0.1", srv.sockets[0].getsockname()[1])
                writer.write(payload)
                await writer.drain()
                resp = await asyncio.wait_for(reader.read(), 5)
                writer.close()
                await asyncio.sleep(0.05)
                return resp, seen
    finally:
        (proxy.MODEL_HOST, proxy.MODEL_UPSTREAM_PORT, proxy.MODEL_UPSTREAM_TLS,
         proxy.MODEL_ALLOW_PRIVATE, proxy.MODEL_TOKEN, proxy.MODEL_MAX_BODY) = saved


def post(extra, body=b""):
    return b"POST /v1/messages HTTP/1.1\r\nHost: x\r\n" + extra + b"\r\n" + body


def test_an_under_cap_body_is_forwarded_intact():
    body = b"x" * CAP
    resp, seen = asyncio.run(exchange(post(b"Content-Length: %d\r\n" % CAP, body)))
    assert resp.startswith(b"HTTP/1.1 200 OK") and seen == [body], (resp, seen)


def test_an_over_cap_content_length_gets_413_and_upstream_sees_nothing():
    resp, seen = asyncio.run(exchange(post(b"Content-Length: %d\r\n" % (CAP + 1), b"x" * (CAP + 1))))
    assert resp.startswith(b"HTTP/1.1 413 ") and seen == [], (resp, seen)


def test_an_over_cap_chunked_body_is_aborted_with_413():
    chunks = b"28\r\n" + b"a" * 40 + b"\r\n28\r\n" + b"b" * 40 + b"\r\n0\r\n\r\n"
    resp, seen = asyncio.run(exchange(post(b"Transfer-Encoding: chunked\r\n", chunks)))
    assert resp.startswith(b"HTTP/1.1 413 ") and seen == [], (resp, seen)


def test_chunk_extensions_and_trailers_count_toward_the_cap():
    for chunks in (b"1;e=" + b"x" * 200 + b"\r\na\r\n0\r\n\r\n",
                   b"1;e\r\na\r\n0\r\nX-T: " + b"t" * 200 + b"\r\n\r\n"):
        resp, seen = asyncio.run(exchange(post(b"Transfer-Encoding: chunked\r\n", chunks), raw=True))
        assert resp.startswith(b"HTTP/1.1 413 "), resp
        assert len(seen) == 1 and len(seen[0]) <= CAP and b"\r\n\r\n" not in seen[0], seen


def test_101_header_lines_are_refused_and_100_pass():
    resp, seen = asyncio.run(exchange(post(b"".join(b"X-H%d: v\r\n" % i for i in range(100)))))
    assert resp.startswith(b"HTTP/1.1 431 ") and seen == [], (resp, seen)
    resp, seen = asyncio.run(exchange(post(b"".join(b"X-H%d: v\r\n" % i for i in range(98)) + b"Content-Length: 0\r\n")))
    assert resp.startswith(b"HTTP/1.1 200 OK") and seen == [b""], (resp, seen)


def test_a_bad_model_max_body_falls_back_to_the_default():
    assert proxy.DEFAULT_MAX_BODY == 32 * 1024 * 1024
    assert proxy.body_cap(None) == proxy.body_cap("") == proxy.DEFAULT_MAX_BODY
    assert proxy.body_cap("1048576") == 1048576
    for bad in ("0", "-5", "abc", "1e9", " "):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert proxy.body_cap(bad) == proxy.DEFAULT_MAX_BODY, bad
        assert out.getvalue().count("BAD MODEL_MAX_BODY") == 1, (bad, out.getvalue())


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
