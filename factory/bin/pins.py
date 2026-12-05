"""CI parity (RM-080): the python and node versions a project's CI and version files pin, read by script so the
spec writer and builder are told where CI may differ from the container they run in. No model reads the files.

Sources: `python-version:` / `node-version:` in `.github/workflows/*.yml`, `.tool-versions`, `.nvmrc`,
`.node-version`, `.python-version`, `requires-python` in `pyproject.toml`, `engines.node` in `package.json`.

    pins.scan(worktree)  -> [("python", "3.11", ".github/workflows/ci.yml"), ...]
    pins.note(worktree)  -> one prompt sentence, or "" when nothing is pinned
"""

import json
import re
from pathlib import Path

WORKFLOW_KEY = re.compile(r"^\s*-?\s*(python|node)-version\s*:\s*(.+?)\s*$", re.M)
TOOL_NAMES = {"python": "python", "nodejs": "node", "node": "node"}
VERSION_FILES = {".nvmrc": "node", ".node-version": "node", ".python-version": "python"}


def clean(value):
    value = value.split(" #", 1)[0].strip().strip("[]")
    return ", ".join(v.strip().strip("'\"") for v in value.split(",") if v.strip())


def scan(worktree):
    root, found = Path(worktree), []
    flows = root / ".github" / "workflows"
    for flow in sorted(flows.glob("*.y*ml")) if flows.is_dir() else []:
        for tool, value in WORKFLOW_KEY.findall(flow.read_text(encoding="utf-8", errors="replace")):
            if "${{" not in value and clean(value):  # a matrix reference is not a pin
                found.append((tool, clean(value), flow.relative_to(root).as_posix()))
    tv = root / ".tool-versions"
    if tv.is_file():
        for line in tv.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split("#", 1)[0].split()
            if len(parts) >= 2 and parts[0] in TOOL_NAMES:
                found.append((TOOL_NAMES[parts[0]], " ".join(parts[1:]), ".tool-versions"))
    for name, tool in VERSION_FILES.items():
        f = root / name
        if f.is_file() and f.read_text(encoding="utf-8", errors="replace").strip():
            found.append((tool, f.read_text(encoding="utf-8", errors="replace").split()[0], name))
    py = root / "pyproject.toml"
    if py.is_file():
        m = re.search(r"^\s*requires-python\s*=\s*['\"]([^'\"]+)['\"]", py.read_text(encoding="utf-8", errors="replace"), re.M)
        if m:
            found.append(("python", m.group(1), "pyproject.toml"))
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            node = (json.loads(pkg.read_text(encoding="utf-8")).get("engines") or {}).get("node")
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
