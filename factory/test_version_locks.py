"""Build identity reads git without taking .git/index.lock (RM-108): every git call passes
--no-optional-locks, so the many processes that work out the identity during a run never block
the operator's or another agent's commit, checkout or pull in the same checkout."""

import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import version  # noqa: E402


def test_every_git_call_passes_no_optional_locks():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        factory = root / "factory"
        factory.mkdir()
        (factory / "VERSION").write_text("0.1.0\n", encoding="utf-8")
        g = ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "-C", str(root)]
        subprocess.run(g + ["init", "-q"], check=True, stdout=subprocess.PIPE)
        subprocess.run(g + ["add", "."], check=True, stdout=subprocess.PIPE)
        subprocess.run(g + ["commit", "-q", "-m", "init"], check=True, stdout=subprocess.PIPE)
        calls, real = [], subprocess.run

        def spy(cmd, *a, **k):
            calls.append(list(cmd))
            return real(cmd, *a, **k)

        version.subprocess.run = spy
        try:
            rev = version.revision(factory)
        finally:
            version.subprocess.run = real
        assert len(rev) == 7, rev  # still the clean commit
        git_calls = [c for c in calls if c and c[0] == "git"]
        assert any("status" in c for c in git_calls), git_calls
        for c in git_calls:
            assert c[1] == "--no-optional-locks", c


if __name__ == "__main__":
    test_every_git_call_passes_no_optional_locks()
    print("ok")
