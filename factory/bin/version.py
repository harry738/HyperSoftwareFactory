"""HSF's version and build identity (RM-108).

factory/VERSION is the one version, SemVer 2.0.0. The build identity adds the commit
as SemVer build metadata: 0.1.0+abc1234, plus .dirty when tracked files have local
changes. Without git (a container with no .git) the commit comes from HSF_REVISION,
else it is "unknown"; reading the commit never raises. A VERSION that is not valid
SemVer raises ValueError: a broken install stops instead of stamping a wrong version.
"""

import os
import re
import subprocess
from pathlib import Path

FACTORY = Path(__file__).resolve().parent.parent  # factory/, which holds VERSION

# The regular expression semver.org gives for SemVer 2.0.0.
SEMVER = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
                    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
                    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?")
BUILD = re.compile(r"[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*")  # SemVer build metadata


def is_semver(text):
    return bool(SEMVER.fullmatch(text))


def read_version(factory=FACTORY):
    """factory/VERSION, validated. A version with its own build metadata is refused: the identity adds it."""
    text = (Path(factory) / "VERSION").read_text(encoding="utf-8").strip()
    if not is_semver(text) or "+" in text:
        raise ValueError(f"{Path(factory) / 'VERSION'} is not a SemVer 2.0.0 version without build metadata: {text!r}")
    return text


def _git(root, *args):
    # --no-optional-locks: `git status` would otherwise refresh the index and briefly take
    # .git/index.lock, and every factory process reads the identity in the operator's checkout.
    return subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], capture_output=True, text=True,
                          timeout=10, stdin=subprocess.DEVNULL, check=True).stdout.strip()


def revision(factory=FACTORY):
    """The commit as build metadata: abc1234 or abc1234.dirty, else HSF_REVISION, else unknown."""
    root = Path(factory).resolve().parent
    try:
        # Only the checkout factory/ itself sits in: a copy inside some other repo is not that repo's commit.
        if Path(_git(root, "rev-parse", "--show-toplevel")).resolve() == root:
            sha = _git(root, "rev-parse", "--short=7", "HEAD")
            # ponytail: tracked files only; an untracked file does not make the build dirty
            dirty = _git(root, "status", "--porcelain", "--untracked-files=no")
            if re.fullmatch(r"[0-9a-f]{7,40}", sha):
                return sha + (".dirty" if dirty else "")
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    env = os.environ.get("HSF_REVISION", "").strip()
    return env if BUILD.fullmatch(env) else "unknown"


def identity(factory=FACTORY):
    """The build identity, e.g. 0.1.0+abc1234 or 0.1.0+abc1234.dirty."""
    return f"{read_version(factory)}+{revision(factory)}"
