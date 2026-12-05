"""CI parity (RM-080): the engine reads a project's CI and version files for python/node pins and puts them in the
spec writer's and builder's prompt header.

Run from anywhere: python factory/test_pins.py
"""

import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import pins

FLOW = """jobs:
  test:
    strategy:
      matrix:
        py: ['3.10', '3.12']
    steps:
      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.py }}
      - uses: actions/setup-node@v4
        with:
          node-version: "20"  # LTS
      - uses: actions/setup-python@v5
        with: {}
      - with:
          python-version: '3.11'
"""


def project(files):
    root = Path(tempfile.mkdtemp())
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def test_reads_every_source():
    root = project({".github/workflows/ci.yml": FLOW, ".tool-versions": "nodejs 18.19.0\nruby 3.3\n",
                    ".nvmrc": "v20.11.1\n", ".python-version": "3.11.9\n",
                    "pyproject.toml": '[project]\nrequires-python = ">=3.10"\n',
                    "package.json": '{"engines": {"node": ">=18"}}'})
    assert pins.scan(root) == [
        ("node", "20", ".github/workflows/ci.yml"), ("python", "3.11", ".github/workflows/ci.yml"),
        ("node", "18.19.0", ".tool-versions"), ("node", "v20.11.1", ".nvmrc"), ("python", "3.11.9", ".python-version"),
        ("python", ">=3.10", "pyproject.toml"), ("node", ">=18", "package.json")]


def test_nothing_pinned_says_nothing():
    assert pins.scan(project({"README.md": "hi", "package.json": "not json"})) == []
    assert pins.note(project({})) == ""
    assert pins.scan(Path(tempfile.mkdtemp()) / "missing") == []


def test_note_names_pins_and_what_to_do():
    text = pins.note(project({".nvmrc": "20\n"}))
    assert text.startswith("CI runtime pins: node 20 (.nvmrc).") and "Assumptions" in text and "build.md" in text


def test_run_puts_note_in_spec_and_build_headers():
    run = (BIN / "run").read_text(encoding="utf-8")
    assert "import pins" in run
    assert 'if agent in ("spec-writer", "builder") and worktree.is_dir():' in run
    assert 'header = f"{header} {pins.note(worktree)}".rstrip()' in run


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
