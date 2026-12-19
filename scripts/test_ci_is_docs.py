"""scripts/ci_is_docs.sh, the docs-only classifier .github/workflows/tests.yml uses to skip the suite on a pull
request. It fails closed: only the root README.md, Markdown under docs/ and image files skip.

Run from anywhere: python scripts/test_ci_is_docs.py
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory" / "bin"))
import proc  # noqa: E402

SKIP = ["README.md", "docs/guide.md", "docs/specs/deep/x.md", "docs/assets/a.png", "Brand/logo.svg", "x.jpg",
        "a/b.jpeg", "c.gif", "d.webp"]
RUN = ["AGENTS.md", "CLAUDE.md", "SECURITY.md", "CHANGELOG.md", "LICENSE", "factory/LICENSE", "SKILL.md",
       ".claude/skills/x/SKILL.md", ".claude/agents/builder.md", "docs/x.py", "docs/README", "Brand/x.sh",
       "Brand/kit.zip", "reference/build-plan.md", "reference/config.md", "reference/p/checks.sh",
       "reference/p/config.json", "config/README.template.md", "changelog.d/i305.md", "factory/notes.md",
       "sub/README.md", "factory/bin/run", "scripts/ci_is_docs.sh", ".github/workflows/tests.yml", "docs.md",
       "x.png.sh"]


def is_docs(*paths):
    r = subprocess.run([proc.bash(), str(ROOT / "scripts" / "ci_is_docs.sh"), *paths], capture_output=True,
                       text=True, stdin=subprocess.DEVNULL)
    assert r.returncode in (0, 1), (paths, r.returncode, r.stderr)
    return r.returncode == 0


def test_only_readme_docs_markdown_and_images_skip():
    for p in SKIP:
        assert is_docs(p), p
    for p in RUN:
        assert not is_docs(p), p


def test_one_code_path_or_no_path_runs_the_suite():
    assert is_docs("README.md", "docs/guide.md")
    assert not is_docs("README.md", "AGENTS.md")
    assert not is_docs()


def test_the_workflow_calls_the_script():
    wf = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert 'bash scripts/ci_is_docs.sh "$1"' in wf


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
