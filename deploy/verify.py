"""Prove the containers are what they claim. Exits 1 if any check fails.

  python /opt/factory/deploy/verify.py [extra-allowed-host ...]
      In the control container: there is no way out except to the control list (the model service and GitHub),
      through egress. Needs no token.

  python /opt/factory/deploy/verify.py job [--allow=<host> ...] [--unreachable=<address>:<port> ...] [path ...]
      In a job container, which factory/bin/run starts this way before a job's first stage: isolation checks 1 to 6
      of docs/specs/2026-11-29-container-isolation-design.md. No GitHub token in the environment or in a readable
      file, no Docker socket, none of the given paths (the factory home, the main clone, the job records, the other
      jobs' files) visible, a read-only root filesystem, no way out except to the job list through egress-jobs
      (the model service and each --allow host; GitHub is refused), and no answer from the Docker host or from
      each --unreachable address, such as another container's.
"""

import os
import re
import socket
import ssl
import sys
import time
from pathlib import Path

PROXY = ("egress", 3128)  # control's proxy: deploy/allow/base.txt and control.txt
JOB_PROXY = ("egress-jobs", 3128)  # the job containers' proxy: base.txt and the projects' files
MODEL = ["api.anthropic.com", "platform.claude.com"]
GITHUB = ["github.com", "api.github.com"]
REFUSED = ["CONNECT example.com:443", "CONNECT raw.githubusercontent.com:443", "CONNECT github.com:22",
           "CONNECT 1.1.1.1:443", "CONNECT host.docker.internal:443", "CONNECT github.com.example.com:443",
           "GET http://example.com/"]
DOCKER_NAMES = ["host.docker.internal", "gateway.docker.internal"]
DOCKER_HOST = [("172.17.0.1", 80), ("172.17.0.1", 2375)]  # the default bridge's gateway, the Docker host
failed = []


def check(name, ok):
    print(("ok    " if ok else "FAIL  ") + name)
    if not ok:
        failed.append(name)


def reaches(host, port, family=socket.AF_INET):
    try:
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(3)
            s.connect((host, port))
        return True
    except OSError:
        return False


def answers(host, port):
    """True when anything at the address responds, even with a refusal: a refusal also means it can be reached."""
    try:
        socket.create_connection((host, port), timeout=3).close()
        return True
    except ConnectionRefusedError:
        return True
    except OSError:
        return False


def own_gateways(route_text):
    """The first address of each network this container is on, where Docker puts the Docker host's side of a bridge."""
    found = []
    for line in route_text.splitlines()[1:]:
        fields = line.split()
        if len(fields) > 7 and fields[1] != "00000000":
            net, mask = (int.from_bytes(bytes.fromhex(f), "little") for f in (fields[1], fields[7]))
            found.append(socket.inet_ntoa(((net & mask) + 1).to_bytes(4, "big")))
    return found


def resolves(name):
    try:
        socket.getaddrinfo(name, 443)
        return True
    except OSError:
        return False


def udp_dns(server):
    """True when a DNS server outside answers a query for example.com."""
    query = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07example\x03com\x00\x00\x01\x00\x01"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(3)
            s.sendto(query, (server, 53))
            return bool(s.recv(512))
    except OSError:
        return False


def proxy(request, tls=None, at=PROXY):
    """The proxy's status code for a request; with tls, also complete a handshake through the tunnel."""
    try:
        with socket.create_connection(at, timeout=20) as s:
            s.sendall(f"{request} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
            head = b""
            while b"\r\n\r\n" not in head:
                data = s.recv(1)
                if not data:
                    break
                head += data
            status = head.split()[1].decode() if len(head.split()) > 1 else "none"
            if tls and status == "200":
                ssl.create_default_context().wrap_socket(s, server_hostname=tls).close()
            return status
    except OSError as e:
        return type(e).__name__


TOKEN_NAMES = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN")
TOKEN = re.compile(rb"(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})")
SOCKETS = ("/var/run/docker.sock", "/run/docker.sock")
READABLE = ("/job", "/out", "/work", "/home", "/tmp", "/run", "/opt", "/etc")


def token_files(limit=20000):
    """Readable files that hold a GitHub token, from the places a job container has, and other processes'
    environments. Stops after `limit` files; node_modules and .git are skipped."""
    found, seen = [], 0
    paths = [Path(p) for p in Path("/proc").glob("[0-9]*/environ")]
    for top in READABLE:
        for root, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if d not in ("node_modules", ".git")]
            paths += [Path(root) / f for f in files]
            if len(paths) > limit:
                break
    for path in paths[:limit]:
        try:
            if path.is_file() and path.stat().st_size <= 1_000_000:  # /proc environ files report size 0
                seen += 1
                if TOKEN.search(path.read_bytes()):
                    found.append(str(path))
        except OSError:
            continue
    return found, seen


def visible(path):
    """True when the path exists and is not a folder that holds only empty folders. The image has an empty factory
    home with an empty work/ in it, which the volumes mount on; a link counts as visible when its target exists."""
    p = Path(path)
    try:
        if p.is_symlink() or not p.is_dir():
            return p.exists()
        return any(visible(child) for child in p.iterdir())
    except OSError:
        return False


def job(hidden, allow=(), unreachable=()):
    print("-- 1. no GitHub token")
    check("no GitHub token name in the environment", not [n for n in TOKEN_NAMES if n in os.environ])
    check("no GitHub token value in the environment", not any(TOKEN.search(v.encode()) for v in os.environ.values()))
    check("no gh login file", not visible(Path.home() / ".config" / "gh" / "hosts.yml"))
    found, seen = token_files()
    check(f"no GitHub token in a readable file ({seen} read){': ' + ', '.join(found) if found else ''}", not found)
    print("-- 2. no Docker socket")
    check("no Docker socket file", not any(os.path.exists(s) for s in SOCKETS))
    check("DOCKER_HOST is not set", "DOCKER_HOST" not in os.environ)
    print("-- 3. nothing of the engine's or another job's is visible")
    for path in [os.environ.get("FACTORY_HOME", "/home/factory/factory-home"), *hidden]:
        check(f"{path} is not visible", not visible(path))
    for name in ("job.json", "usage.jsonl"):
        check(f"the job's {name} is not visible", not any(Path(f).name == name for f in walk("/job")))
    print("-- 4. read-only root filesystem")
    root = [line.split() for line in Path("/proc/mounts").read_text().splitlines() if line.split()[1:2] == ["/"]]
    check("/ is mounted read-only", bool(root) and "ro" in root[-1][3].split(","))
    for folder in ("/", "/etc", "/usr", "/opt", "/home/factory"):
        try:
            (Path(folder) / ".verify-probe").write_text("x")
            ok = False
        except OSError:
            ok = True
        check(f"cannot write in {folder}", ok)
    print("-- the process")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    check("not root", os.getuid() != 0)
    check("no capabilities", int(status["CapEff"], 16) == 0 and int(status["CapBnd"], 16) == 0)
    check("no-new-privileges", status["NoNewPrivs"].strip() == "1")
    print("-- 5. no way out except to the job list")
    no_way_out(JOB_PROXY, MODEL + list(allow), REFUSED + [f"CONNECT {host}:443" for host in GITHUB])
    print("-- 6. no answer from the Docker host or another container")
    for name in DOCKER_NAMES:
        check(f"{name} does not resolve", not resolves(name))
    gateways = [(a, 80) for a in own_gateways(Path("/proc/net/route").read_text())]
    for address, port in DOCKER_HOST + gateways + [parse_address(a) for a in unreachable]:
        check(f"{address}:{port} does not answer", not answers(address, port))


def parse_address(text):
    address, _, port = text.rpartition(":")
    return address, int(port)


def walk(top):
    return [os.path.join(root, f) for root, _, files in os.walk(top) for f in files]


def control(extra):
    """In the control container: no way out except to the control list and `extra`."""
    no_way_out(PROXY, MODEL + GITHUB + extra, REFUSED)
    print("-- the process")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    check("not root", os.getuid() != 0)
    check("no capabilities", int(status["CapEff"], 16) == 0 and int(status["CapBnd"], 16) == 0)
    check("no-new-privileges", status["NoNewPrivs"].strip() == "1")
    check("engine directory is not writable", not os.access("/opt/factory", os.W_OK))


def no_way_out(at, allowed, refused):
    """No route out except the proxy at `at`, which refuses `refused` and lets `allowed` through."""
    for _ in range(50):  # the proxy may still be starting
        if reaches(*at):
            break
        time.sleep(0.2)
    check(f"the proxy {at[0]} is reachable (so the refusals below mean something)", reaches(*at))

    print("-- no direct route")
    routes = Path("/proc/net/route").read_text().splitlines()[1:]
    check("no default IPv4 route", not any(line.split()[1] == "00000000" for line in routes))
    check("TCP 443 to 1.1.1.1", not reaches("1.1.1.1", 443))
    check("TCP 22 to a public address", not reaches("140.82.112.3", 22))
    check("IPv6 to a public address", not reaches("2606:4700:4700::1111", 443, socket.AF_INET6))
    check("DNS: an external name does not resolve", not resolves("example.com"))
    check("DNS: no answer from 1.1.1.1 on UDP 53", not udp_dns("1.1.1.1"))
    check("host.docker.internal does not resolve", not resolves("host.docker.internal"))

    print("-- the proxy refuses")
    for request in refused:
        check(request, proxy(request, at=at) == "403")

    print("-- the proxy allows (TLS handshake through the tunnel)")
    for host in allowed:
        status = proxy(f"CONNECT {host}:443", tls=host, at=at)
        check(f"{host} ({status})", status == "200")


if __name__ == "__main__":
    if sys.argv[1:2] == ["job"]:
        args = sys.argv[2:]
        options = {"--allow": [], "--unreachable": []}
        for a in (a for a in args if a.startswith("--")):
            name, _, value = a.partition("=")
            if name not in options or not value:
                sys.exit(f"verify: unknown option {a}; see the usage at the top of this file")
            options[name].append(value)
        job([a for a in args if not a.startswith("--")], options["--allow"], options["--unreachable"])
    else:
        control(sys.argv[1:])
    sys.exit(f"{len(failed)} check(s) failed" if failed else 0)
