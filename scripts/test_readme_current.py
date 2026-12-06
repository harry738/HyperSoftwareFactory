"""RM-070: README describes what exists. It names holdouts, the optional policy.md, per-job claims,
`factory roadmap <project> streak` and the dashboard's pause/resume/sync POSTs, and no longer calls the
holdout checks planned."""

import re
from pathlib import Path

README = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")


def test_readme_names_the_built_features():
    for needle in ("reference/config.md#holdouts", "policy.md", "policy_md_sha256", "claim-reclaimed",
                   "factory roadmap project-alpha streak", "/pause", "/resume", "/sync"):
        assert needle in README, needle


def test_readme_does_not_call_holdout_checks_planned():
    rows = [l for l in README.splitlines() if l.startswith("| Holdout checks |")]
    assert rows and all("Planned" not in r for r in rows), rows
    assert "RM-070" in README


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
