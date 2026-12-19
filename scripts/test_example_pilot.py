"""The worked example in reference/example-pilot/ is synthetic and matches what the factory reads: its config.json
uses only keys the template factory/config.json has, and the template factory/checks.sh points at its checks.sh.
The tracked tree names the first pilot project only in the old Windows-patch code-comment marker (the name and a colon).

Run from anywhere: python scripts/test_example_pilot.py
Needs Python and git. No GitHub access and no model calls.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "reference" / "example-pilot"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "factory"))
from testgit import run_git  # noqa: E402

OLD = "bin" + "ley"  # split so this file does not match its own check


def test_example_config_uses_template_keys():
    template = json.loads((ROOT / "factory" / "config.json").read_text(encoding="utf-8"))
    example = json.loads((EXAMPLE / "config.json").read_text(encoding="utf-8"))
    extra = sorted(set(example) - set(template))
    assert not extra, f"reference/example-pilot/config.json has keys the template lacks: {extra}"


def test_template_checks_points_at_the_example():
    text = (ROOT / "factory" / "checks.sh").read_text(encoding="utf-8")
    assert "reference/example-pilot/checks.sh" in text, "factory/checks.sh does not point at the example"
    assert (EXAMPLE / "checks.sh").is_file()


def test_old_pilot_name_only_in_the_marker():
    files = run_git(["git", "ls-files", "-z"], cwd=ROOT).stdout
    hits = []
    for name in filter(None, files.split("\0")):
        path = ROOT / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if re.search(OLD + r"(?!:)", line, re.I):
                hits.append(f"{name}:{n}")
    assert not hits, f"the old pilot name outside the `{OLD}:` marker: {hits}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
