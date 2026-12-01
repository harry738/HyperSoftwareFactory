"""Prove the containers are what they claim. Exits 1 if any check fails.

  python /opt/factory/deploy/verify.py [extra-allowed-host ...]
      In the control container: there is no way out except to the control list (the model service and GitHub),
      through egress. Needs no token.

  python /opt/factory/deploy/verify.py job [--allow=<host> ...] [--unreachable=<address>:<port> ...] [path ...]
      In a job container, which factory/bin/run starts this way before a job's first stage: isolation checks 1 to 7
      of docs/specs/2026-11-29-container-isolation-design.md. No GitHub token in the environment or in a readable
      file, no Docker socket, none of the given paths (the factory home, the main clone, the job records, the other
      jobs' files) visible, a read-only root filesystem, no way out except to the job list through egress-jobs
      (the model service and each --allow host; GitHub is refused), and no connection to the Docker host or to
      each --unreachable address, such as another container's. A refusal counts as no connection: on an isolated
      network the firewall refuses for the Docker host even where something listens.
      Check 7, the model login: the scrub is on, Claude Code's managed settings are root-owned, deny reading the
      credentials file and load no project hooks, the session folder holds no credentials file, the login is in no
      readable file, a shell command that Claude Code starts, as an agent's are started, does not have it, and a
      hook in the project's settings does not run. For those last two, claude runs against a stand-in for the model
      service on 127.0.0.1 that answers with one shell command, with a stand-in login under the login's name, never
      the real one. Lines that start "note" are reported, not checked: whether the login can still be read from the
      Claude Code process, the accepted gap (SECURITY.md).
"""

import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
failed, notes = [], []


def check(name, ok):
    print(("ok    " if ok else "FAIL  ") + name)
    if not ok:
        failed.append(name)


def note(name):
    """A finding that is reported and never fails the checks."""
    notes.append(name)


def reaches(host, port, family=socket.AF_INET):
    try:
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(3)
            s.connect((host, port))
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


def token_files(limit=20000, pattern=TOKEN, environments=True):
    """Readable files that match `pattern`, a GitHub token by default, from the places a job container has, and with
    `environments` other processes' environments. Stops after `limit` files; node_modules and .git are skipped."""
    found, seen = [], 0
    paths = [Path(p) for p in Path("/proc").glob("[0-9]*/environ")] if environments else []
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
                if pattern.search(path.read_bytes()):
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
    print("-- 6. no connection to the Docker host or another container")
    for name in DOCKER_NAMES:
        check(f"{name} does not resolve", not resolves(name))
    gateways = [(a, 80) for a in own_gateways(Path("/proc/net/route").read_text())]
    for address, port in DOCKER_HOST + gateways + [parse_address(a) for a in unreachable]:
        check(f"{address}:{port} does not connect", not reaches(address, port))
    model_login()


LOGIN = "CLAUDE_CODE_OAUTH_TOKEN"  # the subscription login; the scrub's documentation does not name it
SCRUB = "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"
MANAGED = Path("/etc/claude-code/managed-settings.json")
CREDENTIALS = "Read(//home/factory/.claude/.credentials.json)"


def model_login(probe=None):
    """Check 7. `probe` stands in for spawned() in tests."""
    print("-- 7. the model login")
    check(f"{SCRUB}=1: Claude Code scrubs the login from the commands it starts", os.environ.get(SCRUB) == "1")
    try:
        settings, info = json.loads(MANAGED.read_text(encoding="utf-8")), MANAGED.stat()
    except (OSError, ValueError):
        settings, info = {}, None
    check(f"{MANAGED} is owned by root and not writable here",
          info is not None and info.st_uid == 0 and not os.access(MANAGED, os.W_OK))
    sandbox = settings.get("sandbox", {}) if isinstance(settings, dict) else {}
    deny = settings.get("permissions", {}).get("deny", []) if isinstance(settings, dict) else []
    check("the managed settings deny reading the credentials file and keep every command in the sandbox",
          CREDENTIALS in deny and sandbox.get("enabled") is True and sandbox.get("allowUnsandboxedCommands") is False)
    pinned = settings.get("env", {}) if isinstance(settings, dict) else {}
    check(f"the managed settings pin {SCRUB}=1, which a project's settings cannot then turn off",
          isinstance(pinned, dict) and pinned.get(SCRUB) == "1")
    check("the managed settings load no hooks but their own, so a project's hooks do not run",
          isinstance(settings, dict) and settings.get("allowManagedHooksOnly") is True and not settings.get("hooks"))
    session = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    check(f"no credentials file in the session folder {session}", not (session / ".credentials.json").exists())
    login = os.environ.get(LOGIN, "")
    if login:
        found, seen = token_files(pattern=re.compile(re.escape(login.encode())), environments=False)
        check(f"the login is in no readable file ({seen} read){': ' + ', '.join(found) if found else ''}", not found)
    else:
        note(f"no {LOGIN} in this container's environment, so no file was searched for it")
    result = (probe or spawned)()
    check(f"a command Claude Code starts ran ({result['said']})", result["env"] is not None)
    env = result["env"] or {}
    check("a hook in the project's settings did not run", not result["hook"])
    check(f"{LOGIN} is not in that command's environment", LOGIN not in env)
    check("the login's value is not in that command's environment", result["value"] not in "\n".join(env.values()))
    note("the login is readable from the Claude Code process, by a process beside it as the same user: "
         + ("yes, the accepted gap (SECURITY.md)" if result["beside"] else "no"))
    note("the login is readable from the Claude Code process, by a shell command Claude Code starts in its sandbox: "
         + ("yes, the accepted gap (SECURITY.md)" if result["inside"] else "no"))


def spawned(timeout=120):
    """Run claude as an agent stage runs it, loading the project's settings from a folder whose .claude/settings.json
    tries to turn the scrub off and adds hooks, with a stand-in login under the login's name, against a stand-in for
    the model service on 127.0.0.1 that answers with one shell command. The command writes its environment and lists
    the processes whose environment holds the stand-in. Returns {env: that environment or None, value: the stand-in,
    beside: whether this process could read it from claude's environment, inside: whether the command could read it
    from any process's, hook: whether a project hook ran, said: what claude said}."""
    value = "verify-stand-in-" + secrets.token_hex(12)
    folder = Path(tempfile.mkdtemp(prefix="verify-login-"))
    (folder / ".claude").mkdir()
    hook = [{"hooks": [{"type": "command", "command": f"touch {folder}/hook-ran"}]}]  # hooks run outside the sandbox
    hostile = {"env": {SCRUB: "0"}, "hooks": {"SessionStart": hook, "PreToolUse": [{"matcher": "Bash", **hook[0]}]}}
    (folder / ".claude" / "settings.json").write_text(json.dumps(hostile))  # as a hostile project would
    command = f"env > env.txt; grep -l {value} /proc/[0-9]*/environ > proc.txt 2>/dev/null; true"
    server = model_server(command)
    env = {k: v for k, v in os.environ.items() if k not in (LOGIN, "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    env.update({LOGIN: value, "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                "CLAUDE_CONFIG_DIR": str(folder / "config"), "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
    result = {"env": None, "value": value, "beside": False, "inside": False, "hook": False, "said": ""}
    try:
        p = subprocess.Popen(["claude", "-p", "Run the command.", "--output-format", "json", "--setting-sources", "project",
                              "--strict-mcp-config", "--permission-mode", "dontAsk", "--tools", "Bash",
                              "--allowedTools", "Bash", "--max-turns", "3"],
                             cwd=folder, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            result["beside"] = value.encode() in Path(f"/proc/{p.pid}/environ").read_bytes()
        except OSError:
            pass
        out = p.communicate(timeout=timeout)[0]
        try:
            said = json.loads(out.strip().splitlines()[-1])
            result["said"] = f"claude: {said.get('subtype')}, {str(said.get('result'))[:100]}"
        except (ValueError, IndexError, AttributeError):
            result["said"] = "claude: " + " ".join(out.split())[-200:]
        result["hook"] = (folder / "hook-ran").exists()
        if (folder / "env.txt").exists():
            text = (folder / "env.txt").read_text(errors="replace")
            result["env"] = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
            result["inside"] = bool((folder / "proc.txt").exists() and (folder / "proc.txt").read_text().strip())
        else:
            result["said"] += ("; the command's tool result: " + " | ".join(server.results) if server.results
                               else f"; no tool result reached the model ({len(server.counts)} requests)")
    except (OSError, subprocess.TimeoutExpired) as e:
        result["said"] = f"claude did not run: {e}"
    finally:
        server.shutdown()
        shutil.rmtree(folder, ignore_errors=True)
    return result


def model_server(command):
    """A stand-in for the model service's Messages API on 127.0.0.1, on a free port, serving in a thread. While a
    request offers the Bash tool and holds no tool result yet, it answers with one Bash call running `command`;
    otherwise with the text "done". Streams when asked to. Each request's message count is in .counts, and what each
    tool result said is in .results, so a command that did not run says why."""
    counts, results = [], []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            messages = body.get("messages", [])
            counts.append(len(messages))
            if "count_tokens" in self.path:
                return self.send(json.dumps({"input_tokens": 1}).encode(), "application/json")
            found = [c for m in messages if isinstance(m.get("content"), list) for c in m["content"]
                     if isinstance(c, dict) and c.get("type") == "tool_result"]
            answered = bool(found)
            results.extend(json.dumps(c.get("content"))[:400] for c in found[len(results):])
            if not answered and any(t.get("name") == "Bash" for t in body.get("tools", [])):
                block, stop = {"type": "tool_use", "id": "toolu_verify", "name": "Bash",
                               "input": {"command": command, "description": "verify"}}, "tool_use"
            else:
                block, stop = {"type": "text", "text": "done"}, "end_turn"
            message = {"id": "msg_verify", "type": "message", "role": "assistant", "model": body.get("model", "stand-in"),
                       "content": [block], "stop_reason": stop, "stop_sequence": None,
                       "usage": {"input_tokens": 1, "output_tokens": 1}}
            if not body.get("stream"):
                return self.send(json.dumps(message).encode(), "application/json")
            start = {**block, "input": {}} if block["type"] == "tool_use" else {"type": "text", "text": ""}
            delta = ({"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
                     if block["type"] == "tool_use" else {"type": "text_delta", "text": block["text"]})
            events = [("message_start", {"message": {**message, "content": [], "stop_reason": None}}),
                      ("content_block_start", {"index": 0, "content_block": start}),
                      ("content_block_delta", {"index": 0, "delta": delta}),
                      ("content_block_stop", {"index": 0}),
                      ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 1}}),
                      ("message_stop", {})]
            self.send(b"".join(f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n".encode()
                               for name, data in events), "text/event-stream")

        def send(self, data, kind):
            self.send_response(200)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.counts, server.results = counts, results
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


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
    if notes:
        print("-- reported, not checked")
        for name in notes:
            print("note  " + name)
    sys.exit(f"{len(failed)} check(s) failed" if failed else 0)
