"""Checks that the legacy per-repo /factory skill and the install-by-copy settings are gone (RM-056),
that the docs no longer point at them, and that the files still in use stay.

Run from anywhere: python factory/test_legacy_removed.py
Needs Python only. No GitHub access and no model calls.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REMOVED = [".claude/skills/factory/SKILL.md", "factory/settings.example.json"]
DOCS = ["AGENTS.md", "README.md", ".claude/skills/README.md", "SKILL.md"]
STALE = [".claude/skills/factory", "settings.example.json"]
KEPT = [".claude/hooks/no-hand-merge.py", "factory/checks.sh", "factory/config.json"]


def test_legacy_files_absent():
    for name in REMOVED:
        assert not (ROOT / name).exists(), f"{name} should be deleted"


def test_docs_do_not_point_at_them():
    for name in DOCS:
        text = (ROOT / name).read_text(encoding="utf-8")
        for phrase in STALE:
            assert phrase not in text, f"{name} names {phrase!r}"


def test_files_in_use_stay():
    for name in KEPT:
        assert (ROOT / name).is_file(), f"{name} is still in use and must stay"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
