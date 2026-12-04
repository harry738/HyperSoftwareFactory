"""scripts/ci-scope.sh picks the narrowest test suite a PR's changed files allow, and scripts/test.sh runs it."""
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASH = shutil.which("bash") or "bash"  # from PATH: on Windows a bare "bash" can find WSL's before Git's


def scope(*files):
    return subprocess.run([BASH, (ROOT / "scripts" / "ci-scope.sh").as_posix()], input="\n".join(files) + "\n",
                          capture_output=True, text=True, check=True).stdout.strip()


def test_scope():
    assert scope("README.md", "reference/build-plan.md") == "docs"
    assert scope("README.md", "factory/dashboard-pixel.html", "scripts/test_dashboard_browser.py") == "dashboard"
    assert scope("scripts/factory-dashboard.py", "factory/bin/job") == "full"
    assert scope("factory/dashboard.html", "README.md", "factory/test_run.py") == "full"  # order does not matter
    assert scope(".claude/agents/builder.md") == "full", "agent prompts are read by the engine"
    assert scope("reference/config.md") == "full", "factory/test_config_doc.py reads it, and config changes come with code"
    assert scope(".github/workflows/tests.yml") == "full"
    assert scope() == "full", "no files is no reason to skip anything"


def test_an_unknown_suite_is_refused():
    res = subprocess.run([BASH, (ROOT / "scripts" / "test.sh").as_posix(), "some"], capture_output=True, text=True)
    assert res.returncode == 2 and "unknown suite" in res.stderr, res.stderr


if __name__ == "__main__":
    test_scope()
    print("ok  the scope follows the changed files")
    test_an_unknown_suite_is_refused()
    print("ok  an unknown suite is refused")
    print("all passed")
