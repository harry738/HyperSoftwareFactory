"""RM-111: one number check for config values, and digit checks that only pass ASCII digits. Hostile values get a
message, never an exception; a `.isdigit()` without `.isascii()` on the same line is refused, as "²".isdigit() is True
and int("²") raises.

Run from anywhere: python factory/test_input_validators.py
"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE / "bin"))
import council  # noqa: E402
import proc  # noqa: E402

HOSTILE = [None, [], {}, True, 1e400, float("nan"), "١٢٣", "²", 10**30, 10**400]


def test_validators_name_hostile_values():
    checks = [proc._one_of("full"), proc._whole(0, 100), lambda v: proc.whole_number(v, 0, 100),
              lambda v: proc.finite_number(v, 0, 1)]
    for check in checks:
        for v in HOSTILE:
            assert isinstance(check(v), str), (check, v)
    for v in HOSTILE[:-2]:
        assert isinstance(proc.finite_number(v), str), v
    assert proc.finite_number(10**400) is None, "unbounded, a huge int is still a finite number"
    assert proc._one_of(True)(True) is None and proc._one_of(True)(1) == "use true"
    assert proc._whole(0, 100)(7) is None and proc.whole_number(0, 0, 0) is None
    assert proc.finite_number(0.5, 0, 1) is None and proc.finite_number(-3) is None
    assert proc.finite_number(2, 0, 1) == "give it as a finite number from 0 to 1"
    assert proc.finite_number(-1, low=0) == "give it as a finite number of at least 0"


def test_ascii_digits_only():
    assert council.options(["--last", "²"]) is None and council.options(["--last", "3"])["--last"] == 3
    for bad in ("²²²-x", "١٢٣-x"):
        try:
            proc.port({"ports": {"base": 9000, "step": 2}}, bad, 0)
            raise AssertionError(f"{bad} got a port")
        except ValueError as e:
            assert "does not start with its number" in str(e), e
    res = subprocess.run([sys.executable, str(HERE / "bin" / "proc.py"), "stop-port", "²"], capture_output=True,
                         text=True, encoding="utf-8")
    assert res.returncode != 0 and "Traceback" not in res.stderr, res.stderr


def test_dashboard_refuses_non_ascii_length():
    spec = importlib.util.spec_from_file_location("dash", ROOT / "scripts" / "factory-dashboard.py")
    fd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fd)
    with tempfile.TemporaryDirectory() as tmp:
        fd.CONFIG_PATH, fd.HOME = Path(tmp) / "projects.yaml", Path(tmp) / "home"
        (fd.HOME / "projects" / "gamma").mkdir(parents=True)
        (fd.HOME / "projects" / "gamma" / "config.json").write_text(json.dumps({"repo": "your-org/project-alpha"}))
        fd.Handler.projects = fd.load_projects()
        server = ThreadingHTTPServer(("127.0.0.1", 0), fd.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        headers = {"Origin": base, "Content-Type": "application/json", "Content-Length": "²"}
        try:
            urllib.request.urlopen(urllib.request.Request(base + "/gamma/fix", data=b"{}", method="POST", headers=headers))
            raise AssertionError("a non-ASCII Content-Length was accepted")
        except urllib.error.HTTPError as e:
            assert e.code == 400, e.code
        finally:
            server.shutdown()


# A bare .isdigit() left on purpose, by file and line text, with why it is safe or which follow-up moves it.
ALLOWED = {
    ("factory/bin/factory", "argv[2].isdigit()"): "follow-up: the run issue argument, typed by the operator",
    ("factory/bin/job", "if arg.isdigit():"): "follow-up: the issue argument, typed by the operator",
    ("factory/bin/job", "args[0].isdigit():"): "follow-up: the create issue argument, typed by the operator",
    ("factory/bin/job", "p.name[:3].isdigit()"): "job folder names are the engine's own NNN-slug",
    ("factory/bin/mutate.py", "s[i + 1:i + 4].isdigit()"): "git quotes every non-ASCII byte as an octal escape",
    ("factory/bin/roadmap", "any(c.isdigit() for c in token)"): "no int(): only whether a token looks like an id",
    ("factory/bin/roadmap", "if p.isdigit() else"): "follow-up: roadmap ids are repo text",
}


def test_no_bare_isdigit():
    found, used = [], set()
    for path in sorted([*(ROOT / "factory" / "bin").rglob("*"), *(ROOT / "scripts").rglob("*")]):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if ".isdigit()" not in line or ".isascii()" in line:
                continue
            key = next((k for k in ALLOWED if k[0] == rel and k[1] in line), None)
            if key:
                used.add(key)
            else:
                found.append(f"{rel}:{n}: {line.strip()}")
    assert not found, "a bare .isdigit() passes non-ASCII digits; add .isascii():\n" + "\n".join(found)
    assert used == set(ALLOWED), f"allowlist entries that match nothing: {set(ALLOWED) - used}"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
