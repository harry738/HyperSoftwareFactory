"""The model proxy's per-lab profile (RM-088, slice 5a): MODEL_LAB, MODEL_PROFILE, the model pin and no quota file.
Runs deploy/proxy.py's handle_model on 127.0.0.1 against a stand-in upstream on 127.0.0.1. No model calls."""

import asyncio
import contextlib
import importlib.util
import io
import json
import os
import tempfile
from pathlib import Path

PROXY = Path(__file__).resolve().parents[1] / "deploy" / "proxy.py"
CREDENTIAL = "stand-in-lab-credential"
PLACEHOLDER = "placeholder-from-the-job"
PROFILE = {"paths": ["/v1/chat"], "auth_header": "x-lab-key", "auth_scheme": "",
           "credential_env": "LAB_STAND_IN_KEY", "models": ["lab-model-1", "lab-model-2"]}
BASE_ENV = {"MODEL_UPSTREAM_HOST": "127.0.0.1", "MODEL_UPSTREAM_TLS": "0", "MODEL_ALLOW_PRIVATE": "1"}


@contextlib.contextmanager
def environ(values):
    """Set (or, for None, remove) env vars; restore os.environ exactly afterwards."""
    saved = dict(os.environ)
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


def load(env):
    """A fresh deploy/proxy.py loaded as deploy/verify.py's load_proxy_module() does; returns (module, stdout)."""
    out = io.StringIO()
    with environ(env), contextlib.redirect_stdout(out):
        spec = importlib.util.spec_from_file_location("factory_deploy_proxy", PROXY)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod, out.getvalue()


def lab(profile=PROFILE, **extra):
    return load({**BASE_ENV, "MODEL_LAB": "stand-in-lab", "MODEL_PROFILE": json.dumps(profile), **extra})


async def run(mod, payloads, env=None, client=None):
    """Send each payload on its own connection through handle_model; return (responses, upstream requests,
    upstream connection count, stdout). The stand-in answers with Anthropic rate-limit headers."""
    seen, count = [], [0]

    async def upstream(reader, writer):
        count[0] += 1
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            length = [ln.split(b":", 1)[1] for ln in head.split(b"\r\n") if ln.lower().startswith(b"content-length:")]
            seen.append(head + (await reader.readexactly(int(length[0])) if length else b""))
            writer.write(b"HTTP/1.1 200 OK\r\nanthropic-ratelimit-unified-5h-utilization: 0.5\r\n"
                         b"anthropic-ratelimit-unified-7d-utilization: 0.25\r\nContent-Length: 2\r\n\r\nok")
            await writer.drain()
        except (OSError, ValueError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    out, responses = io.StringIO(), []
    with environ(env or {"LAB_STAND_IN_KEY": CREDENTIAL}), contextlib.redirect_stdout(out):
        async with await asyncio.start_server(upstream, "127.0.0.1", 0) as up:
            mod.MODEL_UPSTREAM_PORT = up.sockets[0].getsockname()[1]
            async with await asyncio.start_server(mod.handle_model, "127.0.0.1", 0) as srv:
                port = srv.sockets[0].getsockname()[1]
                for payload in payloads:
                    reader, writer = await asyncio.open_connection("127.0.0.1", port)
                    if client:
                        responses.append(await client(reader, writer))
                    else:
                        writer.write(payload)
                        await writer.drain()
                        responses.append(await asyncio.wait_for(reader.read(), 10))
                    writer.close()
                await asyncio.sleep(0.05)
    return responses, seen, count[0], out.getvalue()


def post(body, path="/v1/chat", extra=b"", method=b"POST"):
    return (method + b" " + path.encode() + b" HTTP/1.1\r\nHost: x\r\n" + extra
            + b"Content-Length: %d\r\n\r\n" % len(body) + body)


def exchange(mod, *payloads, **kw):
    return asyncio.run(run(mod, payloads, **kw))


GOOD = b'{"model":"lab-model-1","messages":[]}'


def refused(status, responses, count):
    return all(r.startswith(b"HTTP/1.1 " + status) for r in responses) and count == 0


# --- the profile validator ---

def test_a_valid_profile_is_accepted():
    mod, out = lab()
    profile, why = mod.load_profile({**BASE_ENV, "MODEL_PROFILE": json.dumps(PROFILE)})
    assert why is None and profile["auth_header"] == "x-lab-key" and "lab-model-1" in profile["models"], why
    assert mod.LAB_PROFILE is not None and "BAD_MODEL_PROFILE" not in out, out


def test_invalid_profiles_are_rejected():
    mod, _ = lab()

    def bad(**change):
        return json.dumps({**PROFILE, **change})
    extra = dict(PROFILE, quota="x")
    missing = {k: v for k, v in PROFILE.items() if k != "models"}
    cases = {
        "no MODEL_PROFILE": None,
        "not JSON": "{paths:",
        "a JSON list": json.dumps([PROFILE]),
        "a missing key": json.dumps(missing),
        "an extra key": json.dumps(extra),
        "a path with ?": bad(paths=["/v1/chat?x=1"]),
        "a path with ..": bad(paths=["/v1/../chat"]),
        "no paths": bad(paths=[]),
        "a path of the wrong type": bad(paths=[["/v1/chat"]]),
        "an auth_header with a space": bad(auth_header="x lab"),
        "auth_scheme Basic": bad(auth_scheme="Basic"),
        "auth_scheme true": bad(auth_scheme=True),
        "credential_env CLAUDE_CODE_OAUTH_TOKEN": bad(credential_env="CLAUDE_CODE_OAUTH_TOKEN"),
        "credential_env GH_TOKEN": bad(credential_env="GH_TOKEN"),
        "credential_env GITHUB_TOKEN": bad(credential_env="GITHUB_TOKEN"),
        "credential_env claude_code_oauth_token": bad(credential_env="claude_code_oauth_token"),
        "credential_env not a name": bad(credential_env="1KEY"),
        "empty models": bad(models=[]),
        "a non-string model": bad(models=["lab-model-1", 7]),
        "an empty model": bad(models=[""]),
        "auth_header Content-Length": bad(auth_header="Content-Length"),
        "auth_header transfer-encoding": bad(auth_header="transfer-encoding"),
        "auth_header HOST": bad(auth_header="HOST"),
    }
    for name, raw in cases.items():
        env = dict(BASE_ENV) if raw is None else {**BASE_ENV, "MODEL_PROFILE": raw}
        profile, why = mod.load_profile(env)
        assert profile is None and why, name
    profile, why = mod.load_profile({"MODEL_PROFILE": json.dumps(PROFILE)})
    assert profile is None and "MODEL_UPSTREAM_HOST" in why, why
    profile, why = mod.load_profile({"MODEL_PROFILE": json.dumps(PROFILE), "MODEL_UPSTREAM_HOST": ""})
    assert profile is None, why


def test_a_bad_profile_is_logged_once_and_every_request_gets_503():
    mod, out = load({**BASE_ENV, "MODEL_LAB": "stand-in-lab", "MODEL_PROFILE": "not json"})
    responses, _, count, req_out = exchange(mod, post(GOOD), b"GET / HTTP/9\r\n\r\n")
    assert refused(b"503 ", responses, count), (responses, count)
    assert (out + req_out).count("BAD_MODEL_PROFILE") == 1 and "stand-in-lab" in out, out
    mod, out = load({**BASE_ENV, "MODEL_LAB": "", "MODEL_PROFILE": None})
    responses, _, count, _ = exchange(mod, post(GOOD))
    assert refused(b"503 ", responses, count) and out.count("BAD_MODEL_PROFILE") == 1, (responses, out)


# --- requests through a lab profile ---

def test_only_post_to_a_profile_path_is_forwarded():
    mod, _ = lab()
    responses, _, count, out = exchange(mod, post(GOOD, method=b"GET"), post(GOOD, path="/v1/messages"))
    assert refused(b"403 ", responses, count) and out.count("DENY_MODEL") == 2, (responses, out)
    responses, seen, count, _ = exchange(mod, post(GOOD, path="/v1/chat?beta=1"))
    assert responses[0].startswith(b"HTTP/1.1 200 OK") and count == 1, responses
    assert seen[0].startswith(b"POST /v1/chat?beta=1 HTTP/1.1\r\nHost: 127.0.0.1\r\n"), seen


def test_client_credentials_are_stripped_and_the_lab_credential_injected():
    mod, _ = lab()
    extra = (b"X-LAB-Key: " + PLACEHOLDER.encode() + b"\r\nAuthorization: Bearer " + PLACEHOLDER.encode()
             + b"\r\nx-api-key: " + PLACEHOLDER.encode() + b"\r\nx-lab-key: " + PLACEHOLDER.encode() + b"\r\n")
    responses, seen, count, out = exchange(mod, post(GOOD, extra=extra))
    assert responses[0].startswith(b"HTTP/1.1 200 OK") and count == 1, responses
    lines = seen[0].lower().split(b"\r\n")
    assert PLACEHOLDER.encode() not in seen[0], seen
    assert not any(ln.startswith((b"authorization:", b"x-api-key:")) for ln in lines), seen
    assert seen[0].split(b"\r\n").count(b"x-lab-key: " + CREDENTIAL.encode()) == 1, seen
    assert CREDENTIAL not in out, out
    mod, _ = lab(dict(PROFILE, auth_header="Authorization", auth_scheme="Bearer"))
    responses, seen, count, out = exchange(mod, post(GOOD, extra=b"authorization: Bearer x\r\n"))
    assert seen[0].split(b"\r\n")[2] == b"Authorization: Bearer " + CREDENTIAL.encode(), seen
    assert b"Bearer x\r\n" not in seen[0] and CREDENTIAL not in out, (seen, out)


def test_a_missing_or_empty_credential_gets_503():
    mod, _ = lab()
    for value in (None, "", "  ", "a\nb"):
        responses, _, count, out = exchange(mod, post(GOOD), env={"LAB_STAND_IN_KEY": value})
        assert refused(b"503 ", responses, count), (value, responses)
        assert "FAIL_MODEL missing LAB_STAND_IN_KEY" in out, out


def test_chunked_or_lengthless_bodies_get_411():
    mod, _ = lab()
    chunked = b"POST /v1/chat HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n" + b"%x\r\n" % len(GOOD) + GOOD + b"\r\n0\r\n\r\n"
    responses, _, count, _ = exchange(mod, chunked, b"POST /v1/chat HTTP/1.1\r\nHost: x\r\n\r\n")
    assert refused(b"411 ", responses, count), (responses, count)


def test_an_over_cap_body_gets_413():
    mod, _ = lab()
    mod.MODEL_MAX_BODY = 16
    responses, _, count, out = exchange(mod, post(GOOD))
    assert refused(b"413 ", responses, count) and "DENY_MODEL body" in out, (responses, out)


def test_expect_100_continue_is_answered_before_the_body():
    mod, _ = lab()
    head = b"POST /v1/chat HTTP/1.1\r\nExpect: 100-continue\r\nContent-Length: %d\r\n\r\n" % len(GOOD)

    async def client(reader, writer):
        writer.write(head)
        await writer.drain()
        interim = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        writer.write(GOOD)
        await writer.drain()
        return interim + await asyncio.wait_for(reader.read(), 10)
    responses, seen, count, _ = exchange(mod, b"", client=client)
    assert responses[0].startswith(b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK"), responses
    assert count == 1 and seen[0].endswith(b"\r\n\r\n" + GOOD), seen


def test_bodies_without_a_listed_model_get_403():
    mod, _ = lab()
    bodies = [b'{"model":"other-model"}', b'{"messages":[]}', b'{"model":7}', b"not json", b'["lab-model-1"]',
              b'{"model":"LAB-MODEL-1"}']
    for body in bodies:
        responses, _, count, out = exchange(mod, post(body))
        assert refused(b"403 ", responses, count) and "DENY_MODEL model" in out, (body, responses, out)
    _, _, _, out = exchange(mod, post(b'{"model":"other-model","secret":"body-text"}'))
    assert "'other-model'" in out and "body-text" not in out, out


def test_a_duplicate_model_key_gets_403_listed_first():
    mod, _ = lab()
    responses, _, count, _ = exchange(mod, post(b'{"model":"lab-model-1","model":"other-model"}'))
    assert refused(b"403 ", responses, count), responses


def test_a_duplicate_model_key_gets_403_listed_last():
    mod, _ = lab()
    responses, _, count, _ = exchange(mod, post(b'{"model":"other-model","model":"lab-model-1"}'))
    assert refused(b"403 ", responses, count), responses


def test_utf16_and_deeply_nested_bodies_get_403_and_the_proxy_keeps_serving():
    mod, _ = lab()
    for body in ('{"model":"lab-model-1"}'.encode("utf-16"), '{"model":"lab-model-1"}'.encode("utf-16-le"),
                 b"[" * 100000):
        responses, seen, count, _ = exchange(mod, post(body), post(GOOD))
        assert responses[0].startswith(b"HTTP/1.1 403 "), (body[:20], responses)
        assert responses[1].startswith(b"HTTP/1.1 200 OK") and count == 1 and len(seen) == 1, responses


def test_a_listed_model_body_is_forwarded_byte_for_byte():
    mod, _ = lab()
    body = b'{ "messages" : [ {"role":"user","content":"hi"} ],\n\t"model":   "lab-model-2" , "z":1.50 }'
    responses, seen, count, _ = exchange(mod, post(body, extra=b"Content-Type: application/json\r\n"))
    assert responses[0].startswith(b"HTTP/1.1 200 OK") and count == 1, responses
    head, _, sent = seen[0].partition(b"\r\n\r\n")
    assert sent == body, sent
    assert head.split(b"\r\n") == [b"POST /v1/chat HTTP/1.1", b"Host: 127.0.0.1", b"x-lab-key: " + CREDENTIAL.encode(),
                                   b"Connection: close", b"Content-Type: application/json",
                                   b"Content-Length: %d" % len(body)], head


def test_a_lab_request_writes_no_quota_file():
    mod, _ = lab()
    calls = []
    original = mod.record_quota
    mod.record_quota = lambda *a: calls.append(a) or original(*a)
    with tempfile.TemporaryDirectory() as tmp:
        mod.QUOTA_FILE = Path(tmp) / "quota.json"
        responses, _, count, _ = exchange(mod, post(GOOD))
        assert responses[0].startswith(b"HTTP/1.1 200 OK") and count == 1, responses
        assert list(Path(tmp).iterdir()) == [] and calls == [], calls


# --- the Claude lab is unchanged ---

def test_the_claude_lab_forwards_as_before():
    body = b'{"model":"on-no-list"}'
    request = (b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer " + PLACEHOLDER.encode()
               + b"\r\nx-api-key: " + PLACEHOLDER.encode() + b"\r\nContent-Type: application/json\r\n"
               + b"Content-Length: %d\r\n\r\n" % len(body) + body)
    expected = (b"POST /v1/messages HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer stand-in-token\r\n"
                b"Connection: close\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
    for lab_value in (None, "claude"):
        mod, out = load({**BASE_ENV, "MODEL_LAB": lab_value, "MODEL_PROFILE": "not json"})
        assert mod.MODEL_LAB == "claude" and mod.LAB_PROFILE is None and "BAD_MODEL_PROFILE" not in out, out
        mod.MODEL_TOKEN = "stand-in-token"
        with tempfile.TemporaryDirectory() as tmp:
            mod.QUOTA_FILE = Path(tmp) / "quota.json"
            responses, seen, count, _ = exchange(mod, request)
            assert responses[0].startswith(b"HTTP/1.1 200 OK") and count == 1, responses
            assert seen == [expected], seen
            assert json.loads(mod.QUOTA_FILE.read_text(encoding="utf-8"))["5h"]["utilization"] == 0.5


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
