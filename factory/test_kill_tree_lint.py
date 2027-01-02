"""No bare kill after a timeout (RM-111). A handler for TimeoutExpired, or an `except BaseException` around a
communicate or wait, that stops the child with .kill() or .terminate() and no kill_tree leaves the child's own
children running. Parses every Python file (not tests) under factory/bin, deploy and scripts, extensionless
python scripts included. Short leaf gh, git and docker calls with a timeout and no kill in the handler pass.

Run from anywhere: python factory/test_kill_tree_lint.py
"""

import ast
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWED = {("factory/bin/proc.py", "communicate"), ("factory/bin/proc.py", "wait_tail"),
           # a leaf `docker compose exec` client: the holder inside control ends on stdin EOF or its own deadline
           ("deploy/update.py", "release")}


def sources():
    for top in ("factory/bin", "deploy", "scripts"):
        for path in sorted((ROOT / top).rglob("*")):
            if not path.is_file() or path.name.startswith("test_") or "__pycache__" in path.parts:
                continue
            if path.suffix == ".py" or (not path.suffix and path.read_bytes()[:64].startswith(b"#!")
                                        and b"python" in path.read_bytes()[:64]):
                yield path


def names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | \
           {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


def calls(nodes, attrs):
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in attrs
               for body in nodes for n in ast.walk(body))


def bare_kills(path, root=ROOT):
    rel = path.relative_to(root).as_posix()
    tree = ast.parse(path.read_text(encoding="utf-8"), rel)
    owner = {}  # each try's innermost function: inner functions are walked after the ones holding them
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        owner.update({id(t): fn.name for t in ast.walk(fn) if isinstance(t, ast.Try)})
    found = []
    for t in [n for n in ast.walk(tree) if isinstance(n, ast.Try)]:
        fn = owner.get(id(t), "<module>")
        if (rel, fn) in ALLOWED:
            continue
        for h in t.handlers:
            caught = names(h.type) if h.type else {"BaseException"}
            if not ("TimeoutExpired" in caught or
                    "BaseException" in caught and calls(t.body, {"communicate", "wait"})):
                continue
            if calls(h.body, {"kill", "terminate"}) and not any("kill_tree" in names(b) for b in h.body):
                found.append(f"{rel}:{h.lineno} in {fn}")
    return found


def test_no_bare_kill_after_a_timeout():
    files = list(sources())
    seen = {p.relative_to(ROOT).as_posix() for p in files}
    assert {"factory/bin/job", "factory/bin/proc.py", "deploy/verify.py"} <= seen, "the lint reads too few files"
    found = sorted({f for path in files for f in bare_kills(path)})
    assert not found, ("a timeout handler stops only the direct child; use proc.kill_tree or proc.communicate "
                       "(and start_new_session=not proc.WINDOWS):\n  " + "\n  ".join(found))


def test_the_lint_sees_a_bare_kill():
    with tempfile.TemporaryDirectory() as tmp:  # never in factory/bin: other tests read that folder at the same time
        sample = Path(tmp) / "sample.py"
        sample.write_text("import subprocess\ndef f(p):\n    try:\n        p.communicate(timeout=1)\n"
                          "    except subprocess.TimeoutExpired:\n        p.kill()\n")
        found = bare_kills(sample, Path(tmp))
        assert found == ["sample.py:5 in f"], found


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
