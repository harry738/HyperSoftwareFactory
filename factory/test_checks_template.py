"""The template checks.sh (RM-077): parses, fails by default, and carries opt-in examples."""
import subprocess
import sys
import tempfile
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent / "checks.sh"
sys.path.insert(0, str(TEMPLATE.parent / "bin"))
import proc  # noqa: E402

BASH = proc.bash()  # Windows: not shutil.which, which finds WSL bash outside Git Bash


def test_template_parses_with_bash_n():
    assert subprocess.run([BASH, "-n", str(TEMPLATE)], capture_output=True).returncode == 0


def test_template_fails_by_default():
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run([BASH, str(TEMPLATE)], cwd=d, capture_output=True, text=True)
    assert r.returncode == 1, r
    assert "no checks yet" in r.stderr


def test_examples_are_commented_and_after_the_exit():
    lines = TEMPLATE.read_text(encoding="utf-8").splitlines()
    exit_at = lines.index("exit 1")
    tail = lines[exit_at + 1:]
    assert all(not ln.strip() or ln.lstrip().startswith("#") for ln in tail), "examples must stay commented"
    text = "\n".join(tail)
    for tool in ("gitleaks", "osv-scanner", "lizard"):
        assert tool in text, f"missing {tool} example"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
