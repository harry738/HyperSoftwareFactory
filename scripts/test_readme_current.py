"""RM-070: the README and docs/operator-guide.md describe what exists. They name holdouts, the optional
policy.md, per-job claims, `factory roadmap <project> streak` and the dashboard's pause/resume/sync POSTs,
and the README's feature matrix does not call the holdout checks planned."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
GUIDE = (ROOT / "docs" / "operator-guide.md").read_text(encoding="utf-8")


def test_docs_name_the_built_features():
    docs = README + GUIDE
    for needle in ("reference/config.md#holdouts", "policy.md", "policy_md_sha256", "claim-reclaimed",
                   "/pause", "/resume", "/sync"):
        assert needle in docs, needle
    assert "factory roadmap project-alpha streak" in README


def test_readme_does_not_call_holdout_checks_planned():
    row = re.search(r"^\| Holdout checks \| ([^|]+) \|.*RM-070", README, re.M)
    assert row, "no Holdout checks row naming RM-070 in the feature matrix"
    assert row.group(1).strip() != "Planned", row.group(0)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
