"""The egress proxy: which hosts each list lets through. No network needed."""

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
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


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
