"""CI parity (RM-080): the python and node versions a project's CI and version files pin, read by script so the
spec writer and builder are told where CI may differ from the container they run in. No model reads the files.

Sources: `python-version:` / `node-version:` in `.github/workflows/*.yml`, `.tool-versions`, `.nvmrc`,
`.node-version`, `.python-version`, `requires-python` in `pyproject.toml`, `engines.node` in `package.json`.

    pins.scan(worktree)  -> [("python", "3.11", ".github/workflows/ci.yml"), ...]
    pins.note(worktree)  -> one prompt sentence, or "" when nothing is pinned

The worktree is the builder's: a file reached through a link, over the size cap, or unreadable is skipped, so a
committed link cannot pull a host file into a prompt and a bad file cannot stop the stage. Pins are only advice.
"""

import json
import re
from pathlib import Path

import proc

LIMIT = 200_000  # bytes: a larger source is skipped

WORKFLOW_KEY = re.compile(r"^\s*-?\s*(python|node)-version\s*:\s*(.+?)\s*$", re.M)
TOOL_NAMES = {"python": "python", "nodejs": "node", "node": "node"}
VERSION_FILES = {".nvmrc": "node", ".node-version": "node", ".python-version": "python"}


def clean(value):
    value = value.split(" #", 1)[0].strip().strip("[]")
    return ", ".join(v.strip().strip("'\"") for v in value.split(",") if v.strip())


def read(root, name):
    """The text of the regular file root/name, or "" when it is missing, over LIMIT, unreadable or under a link."""
    try:
        data = proc._read_no_links(root, name, LIMIT)
    except OSError:  # the Windows fallback reads without catching
        data = None
    return data.decode("utf-8", errors="replace") if data else ""


def scan(worktree):
    root, found = Path(worktree), []
    try:
        flows = sorted(f.name for f in (root / ".github" / "workflows").glob("*.y*ml"))
    except OSError:
        flows = []
    for name in flows:
        source = f".github/workflows/{name}"
        for tool, value in WORKFLOW_KEY.findall(read(root, source)):
            if "${{" not in value and clean(value):  # a matrix reference is not a pin
                found.append((tool, clean(value), source))
    for line in read(root, ".tool-versions").splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) >= 2 and parts[0] in TOOL_NAMES:
            found.append((TOOL_NAMES[parts[0]], " ".join(parts[1:]), ".tool-versions"))
    for name, tool in VERSION_FILES.items():
        words = read(root, name).split()
        if words:
            found.append((tool, words[0], name))
    m = re.search(r"^\s*requires-python\s*=\s*['\"]([^'\"]+)['\"]", read(root, "pyproject.toml"), re.M)
    if m:
        found.append(("python", m.group(1), "pyproject.toml"))
    try:
        node = (json.loads(read(root, "package.json") or "{}").get("engines") or {}).get("node")
    except (ValueError, AttributeError):
        node = None
    if isinstance(node, str) and node.strip():
        found.append(("node", node.strip(), "package.json"))
    return found


def note(worktree):
    found = scan(worktree)
    if not found:
        return ""
    listed = "; ".join(f"{tool} {version} ({source})" for tool, version, source in found)
    return (f"CI runtime pins: {listed}. Compare them with `python --version` and `node --version` where you run, "
            "and record any difference (spec: Assumptions; build: build.md), since CI runs the pinned versions.")
