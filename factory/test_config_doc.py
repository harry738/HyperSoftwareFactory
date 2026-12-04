"""Check that reference/config.md documents every top-level key of the
config.json template, plus `repo` and `council`, which onboard and the
council stage use but the template leaves out, and every setting of the
run profile blocks (`schedule`, `tests`, `merge`, and `pr`'s reserved keys).

Run from anywhere: python factory/test_config_doc.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory" / "bin"))
import proc  # noqa: E402


def test_every_key_is_documented():
    keys = [*json.loads((ROOT / "factory" / "config.json").read_text(encoding="utf-8")), "repo", "council"]
    doc = (ROOT / "reference" / "config.md").read_text(encoding="utf-8")
    missing = [k for k in keys if f"`{k}`" not in doc]
    assert not missing, f"reference/config.md has no `key` entry for: {', '.join(missing)}"


def test_every_run_profile_setting_is_documented():
    keys = [f"{block}.{key}" for block, keys in proc.PROFILE.items() for key in keys] + [f"pr.{k}" for k in proc.PR_RESERVED]
    doc = (ROOT / "reference" / "config.md").read_text(encoding="utf-8")
    missing = [k for k in keys if f"`{k}`" not in doc]
    assert not missing, f"reference/config.md has no `block.key` entry for: {', '.join(missing)}"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
