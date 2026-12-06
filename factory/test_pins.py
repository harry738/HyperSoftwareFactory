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


def test_links_are_not_followed():
    outside = project({"secret": "python 3.99\nrequires-python = '>=3.99'\n", ".github/workflows/ci.yml": FLOW})
    root, via = project({}), project({})
    (root / ".github" / "workflows").mkdir(parents=True)
    try:
        for name in [*pins.VERSION_FILES, ".tool-versions", "pyproject.toml", "package.json", ".github/workflows/ci.yml"]:
            (root / name).symlink_to(outside / "secret")
        (via / ".github").symlink_to(outside / ".github", target_is_directory=True)
    except OSError:  # Windows without the symlink privilege; CI's Ubuntu runs it
        print("skip test_links_are_not_followed: no symlinks here")
        return
    assert pins.scan(root) == [] and pins.scan(via) == [] and pins.scan(outside) != []


def test_a_bad_file_drops_only_its_own_source():
    root = project({".python-version": "3.12\n"})
    (root / ".github" / "workflows" / "ci.yml").mkdir(parents=True)
    (root / ".nvmrc").mkdir()
    (root / "package.json").write_bytes(b'{"engines": {"node": "20"}}' + b" " * 300_000)
    assert pins.scan(root) == [("python", "3.12", ".python-version")]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
