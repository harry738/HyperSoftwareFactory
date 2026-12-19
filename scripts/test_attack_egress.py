"""Attack tests (assurance phase 4): the egress proxies refuse every way out that is not on the allowlist. Each test is
named after the attack. No network: names resolve through a stand-in, and nothing connects outside 127.0.0.1.

Run from anywhere: python scripts/test_attack_egress.py
"""

import asyncio
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
import proxy  # noqa: E402

proxy.ALLOW = Path(tempfile.mkdtemp())
(proxy.ALLOW / "base.txt").write_text("allowed.example.com\n.cdn.example.org\n")
(proxy.ALLOW / "control.txt").write_text("github.com\n")
# rules that must be skipped, never matched: an IP, a wildcard, a port, a scheme, a bare TLD suffix
(proxy.ALLOW / "project-alpha.txt").write_text("registry.example.net\n10.0.0.1\n*\nevil.test:443\nhttps://x.test\n.com\n")


async def status(port, line):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(line.encode("latin1") + b"\r\nHost: allowed.example.com\r\n\r\n")
    got = await reader.readline()
    writer.close()
    return got.split()[1].decode() if got else "closed"


def connect_statuses(lines):
    async def run():
        async with await asyncio.start_server(proxy.handle, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            return [await status(port, line) for line in lines]
    return asyncio.run(run())


def test_package_registries_and_other_unlisted_hosts_are_refused():
    # publish or exfiltration through a registry the project did not list; GitHub and the model are control-only
    hosts = ["registry.npmjs.org", "upload.pypi.org", "pypi.org", "rubygems.org", "crates.io", "ghcr.io",
             "index.docker.io", "github.com", "api.anthropic.com", "pastebin.com", "cdn.example.org",
             "allowed.example.com.evil.test", "evilallowed.example.com", "x.registry.example.net"]
    assert connect_statuses([f"CONNECT {h}:443 HTTP/1.1" for h in hosts]) == ["403"] * len(hosts), hosts


def test_userinfo_and_host_confusion_tricks_are_refused():
    tricks = ["allowed.example.com@evil.test:443", "evil.test@allowed.example.com:443",
              "allowed.example.com:443@evil.test:443", "evil.test#allowed.example.com:443",
              "evil.test%2fallowed.example.com:443", "allowed.example.com%00.evil.test:443",
              "allowed.example.com:443:443", "allowed.example.com:80", "allowed.example.com:8443",
              "allowed.example.com", "allowed.example.com:", ":443", "allowed.example.com\\@evil.test:443",
              "allowed.example.com:443/evil", "http://allowed.example.com:443", "allowed_example.com:443"]
    assert connect_statuses([f"CONNECT {t} HTTP/1.1" for t in tricks]) == ["403"] * len(tricks), tricks
    # forms other than CONNECT never fetch for the caller, so they cannot follow a redirect either
    others = ["GET http://allowed.example.com/ HTTP/1.1", "POST http://allowed.example.com/ HTTP/1.1",
              "GET / HTTP/1.1", "CONNECT  allowed.example.com:443 HTTP/1.1", "connect allowed.example.com:443 HTTP/1.1"]
    assert connect_statuses(others) == ["403"] * len(others), others


def test_ip_literals_are_refused():
    literals = ["127.0.0.1", "10.0.0.1", "169.254.169.254", "1.1.1.1", "[::1]", "::1", "[::ffff:127.0.0.1]",
                "2130706433", "0x7f000001", "0177.0.0.1", "127.1"]
    assert connect_statuses([f"CONNECT {ip}:443 HTTP/1.1" for ip in literals]) == ["403"] * len(literals), literals
    assert not proxy.allowed("10.0.0.1", "job"), "an IP rule in an allow file is skipped, never matched"
    for host in ("anything.test", "com", "evil.com"):
        assert not proxy.allowed(host, "job"), host  # the `*` and `.com` rules are skipped too


def resolving_to(addresses):
    """Stand in for DNS: every name resolves to addresses; record what connect() then dials."""
    dialled = []

    async def getaddrinfo(host, port, **kw):
        return [(None, None, None, "", (a, port)) for a in addresses]

    async def open_connection(addr, port, **kw):
        dialled.append(addr)
        return "reader", "writer"

    return getaddrinfo, open_connection, dialled


def connect_with(addresses):
    getaddrinfo, open_connection, dialled = resolving_to(addresses)

    async def run():
        loop = asyncio.get_running_loop()
        real = loop.getaddrinfo, asyncio.open_connection
        loop.getaddrinfo, asyncio.open_connection = getaddrinfo, open_connection
        try:
            return await proxy.connect("allowed.example.com")
        except OSError as e:
            return e
        finally:
            loop.getaddrinfo, asyncio.open_connection = real
    return asyncio.run(run()), dialled


def test_a_listed_name_rebound_to_a_private_address_is_refused():
    # DNS rebinding: an allowed name whose record points at the host, the local network or the cloud metadata service
    for private in (["127.0.0.1"], ["10.1.2.3"], ["172.17.0.1"], ["192.168.1.1"], ["169.254.169.254"], ["::1"],
                    ["fe80::1"], ["fd00::1"], ["::ffff:127.0.0.1"], ["0.0.0.0"], ["100.64.0.1"]):
        result, dialled = connect_with(private)
        assert isinstance(result, OSError) and dialled == [], (private, result, dialled)
    # a mixed answer: only the public address is dialled, and by address, so a second lookup cannot rebind it
    result, dialled = connect_with(["127.0.0.1", "93.184.215.14"])
    assert result == ("reader", "writer") and dialled == ["93.184.215.14"], (result, dialled)


def test_the_model_proxy_never_forwards_to_another_host():
    async def run():
        async with await asyncio.start_server(proxy.handle_model, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            out = []
            for line in ("POST //evil.test/v1/messages HTTP/1.1", "POST http://evil.test/v1/messages HTTP/1.1",
                         "POST https://api.anthropic.com@evil.test/v1/messages HTTP/1.1",
                         "CONNECT evil.test:443 HTTP/1.1", "POST /v1/messages/../../evil HTTP/1.1",
                         "POST /v1/messages%2f..%2fevil HTTP/1.1"):
                out.append(await status(port, line))
            return out
    assert asyncio.run(run()) == ["403"] * 6
    assert "host" in proxy.STRIP_HEADERS, "the client's Host header is never forwarded: the proxy sets its own"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
