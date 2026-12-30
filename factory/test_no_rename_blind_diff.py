"""Every git diff or log call that lists paths turns rename detection off (RM-111).
Run: python factory/test_no_rename_blind_diff.py

With rename detection on, `--name-only` prints only the new path of a rename, so a protected file moved to a harmless
name slips past a path check; `--name-status` prints both paths only to a reader that parses its R records. So a line
in factory/bin/*, scripts/*.py or .github/workflows/*.yml that passes `--name-only` or `--name-status` must also pass
`--no-renames` on that line. A reader that handles renames on purpose says so with `# rename-ok: <reason>` on the
call's line or the line above. Docstrings, test files and `ls-tree`/`ls-files` (which never detect renames) are skipped."""

import ast
import re
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LISTS = re.compile(r"--name-(only|status)\b")
SKIP = re.compile(r"--no-renames\b|\bls-(tree|files)\b")
MARKER = re.compile(r"#\s*rename-ok:\s*\S")


def docstring_lines(text):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    lines = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr) \
                and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            lines.update(range(body[0].lineno, body[0].end_lineno + 1))
    return lines


def violations(root):
    root = Path(root)
    files = [*(root / "factory" / "bin").glob("*"), *(root / "scripts").glob("*.py"),
             *(root / ".github" / "workflows").glob("*.yml")]
    hits = []
    for path in sorted(p for p in files if p.is_file() and not p.name.startswith("test_")):
        text = path.read_text(encoding="utf-8", errors="replace")
        skip = docstring_lines(text) if path.suffix != ".yml" else set()
        lines = text.splitlines()
        for n, line in enumerate(lines, 1):
            if n in skip or not LISTS.search(line) or SKIP.search(line):
                continue
            if MARKER.search(line) or (n > 1 and MARKER.search(lines[n - 2])):
                continue
            hits.append(f"{path.relative_to(root).as_posix()}:{n}")
    return hits


def test_repo_has_no_rename_blind_diff():
    assert violations(REPO) == [], violations(REPO)


def test_scan_catches_a_bare_name_only_and_honours_the_exceptions():
    with tempfile.TemporaryDirectory() as tmp:
        bin_, scripts, flows = (Path(tmp) / p for p in ("factory/bin", "scripts", ".github/workflows"))
        for d in (bin_, scripts, flows):
            d.mkdir(parents=True)
        (bin_ / "tool").write_text(
            '#!/usr/bin/env python3\n"""Docs: `git diff --name-only base...head`."""\n'
            'a = git("diff", "--name-only", base)\n'
            'b = git("diff", "--no-renames", "--name-only", base)\n'
            '# rename-ok: parses R records\n'
            'c = git("diff", "-z", "--name-status", base)\n'
            'd = git("ls-tree", "-r", "--name-only", ref)\n'
            'e = git("log", "--name-status", ref)\n', encoding="utf-8")
        (scripts / "test_x.py").write_text('git("diff", "--name-only")\n', encoding="utf-8")
        (scripts / "x.py").write_text('def f():\n    """git diff --name-only"""\n    git("diff", "--name-only")\n',
                                      encoding="utf-8")
        (flows / "ci.yml").write_text("run: |\n  git diff --name-only a b  # rename-ok: docs check\n"
                                      "  echo\n  git diff --name-status -z a b\n", encoding="utf-8")
        assert violations(tmp) == [".github/workflows/ci.yml:4","factory/bin/tool:3", "factory/bin/tool:8",
                                   "scripts/x.py:3"], violations(tmp)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
