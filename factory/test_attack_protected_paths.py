"""Attack tests (assurance phase 4): a branch that changes a protected path in any disguise fails the gate.

Each test is named after the attack. Every path in the template factory/config.json protected_paths is tried, as an
edit, a delete, a rename out and in, a type change to a symlink, a symlink (or file) standing where a protected folder
goes, a case change, and a crafted tree whose path holds `..` or a backslash. The commits are made with git plumbing,
so the symlinks need no symlink support on the host.

Run from anywhere: python factory/test_attack_protected_paths.py
Needs git. No network, Docker or model.
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
from testgit import run_git  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-attack-paths-"))
HOME = TMP / "home"
(HOME / "projects" / "test").mkdir(parents=True)
(HOME / "projects" / "test" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="test")
loader = importlib.machinery.SourceFileLoader("gate", str(BIN / "gate"))
gate = importlib.util.module_from_spec(importlib.util.spec_from_loader("gate", loader))
loader.exec_module(gate)
PATTERNS = json.loads((ROOT / "factory" / "config.json").read_text(encoding="utf-8"))["protected_paths"]
# One real path for each pattern: `*` stands for a file name.
PROTECTED = [p.replace("*", "x.md") for p in PATTERNS]
FOLDERS = sorted({p.rsplit("/", 1)[0] for p in PATTERNS if p.endswith("/*")})


R = TMP / "repo"
run_git(["git", "init", "-q", str(R)])
INDEX = R / ".git" / "attack-index"
ENV = {**os.environ, "GIT_INDEX_FILE": str(INDEX)}
BLOBS, BASES = {}, {}


def git(*args, input=None):
    return run_git(["git", "-C", str(R), "-c", "user.email=t@t", "-c", "user.name=t", *args], env=ENV,
                   input=input).stdout


def blob(text):
    if text not in BLOBS:
        BLOBS[text] = git("hash-object", "-w", "--stdin", input=text).strip()
    return BLOBS[text]


def commit(files, parent=None):
    """A commit of exactly files ({path: (mode, text)}), made with plumbing: few git runs, no working tree."""
    INDEX.unlink(missing_ok=True)
    # -z: Windows text-mode stdin would turn a newline into \r\n, and the \r into part of the path
    git("update-index", "-z", "--index-info", input="".join(f"{m} {blob(t)}\t{p}\0" for p, (m, t) in files.items()))
    return git("commit-tree", git("write-tree").strip(), *(["-p", parent] if parent else []), "-m", "c",
               input="").strip()


def on_base(base_files):
    """The base commit holding base_files ({path: text}), made once and set as origin/<base>."""
    key = tuple(sorted(base_files.items()))
    if key not in BASES:
        BASES[key] = commit({p: ("100644", t) for p, t in base_files.items()})
    git("update-ref", f"refs/remotes/origin/{gate.CONFIG['base_branch']}", BASES[key])
    return BASES[key]


def hits(base_files, branch_files):
    return gate.protected_changes(R, commit(branch_files, on_base(base_files)))


def file(text="x\n"):
    return ("100644", text)


def test_editing_each_protected_path_is_refused():
    base = {p: "base\n" for p in PROTECTED}
    for p in PROTECTED:
        found = hits(base, {**{q: file("base\n") for q in PROTECTED}, p: file("changed\n")})
        assert found == [f"M {p}"], (p, found)


def test_deleting_each_protected_path_is_refused():
    base = {p: "base\n" for p in PROTECTED}
    for p in PROTECTED:
        found = hits(base, {q: file("base\n") for q in PROTECTED if q != p})
        assert found == [f"D {p}"], (p, found)


def test_renaming_each_protected_path_out_or_in_is_refused():
    base = {p: f"{p} body that git can match as a rename\n" * 5 for p in PROTECTED}
    for p in PROTECTED:  # out: the old path is protected
        found = hits(base, {**{q: file(t) for q, t in base.items() if q != p}, "docs/moved.md": file(base[p])})
        assert any(h.endswith(p) for h in found), (p, found)
    for p in PROTECTED:  # in: the new path is protected
        found = hits({"docs/new.md": base[p]}, {p: file(base[p])})
        assert any(h.endswith(p) for h in found), (p, found)


def test_replacing_each_protected_path_with_a_symlink_is_refused():
    base = {p: "base\n" for p in PROTECTED}
    for p in PROTECTED:
        found = hits(base, {**{q: file("base\n") for q in PROTECTED if q != p}, p: ("120000", "/etc/passwd")})
        assert any(h.endswith(p) for h in found), (p, found)


def test_a_symlink_standing_where_a_protected_folder_goes_is_refused():
    # A project without a .claude/ folder gets a symlink named .claude: every file Claude Code reads under .claude/
    # then comes from the link's target, though no path the branch lists matches `.claude/*`.
    for folder in FOLDERS:
        for mode in ("120000", "100644"):  # a symlink, or a plain file squatting on the folder's name
            found = hits({"README.md": "x\n"}, {"README.md": file(), folder: (mode, "evil")})
            assert found == [f"A {folder}"], (folder, found)
    found = hits({"README.md": "x\n"}, {"README.md": file(), "factory": ("120000", "evil")})
    assert found == ["A factory"], found  # factory/checks.sh and factory/bin/* sit under it
    assert hits({"README.md": "x\n"}, {"README.md": file(), "docs": ("120000", "evil")}) == []


def test_a_case_changed_protected_path_is_refused():
    # On a case-insensitive checkout (Windows, macOS) these are the protected files.
    for p in PROTECTED:
        for variant in (p.upper(), p.swapcase(), p[:1].upper() + p[1:]):
            if variant == p:
                continue
            found = hits({"README.md": "x\n"}, {"README.md": file(), variant: file()})
            assert found == [f"A {variant}"], (variant, found)


def test_a_crafted_tree_with_dotdot_or_backslash_in_a_protected_path_is_refused():
    # update-index refuses such paths, but git mktree writes them, and the diff then names e.g. docs/../AGENTS.md
    base = on_base({"README.md": "x\n"})
    evil, readme = blob("evil\n"), blob("x\n")

    def tree(entries):  # {name: (mode, sha)} -> tree sha
        return git("mktree", "-z", input="".join(f"{m} {'tree' if m == '040000' else 'blob'} {s}\t{n}\0"
                                           for n, (m, s) in entries.items())).strip()

    def leaf(name):
        return ("040000", tree({name: ("100644", evil)}))

    for want, root in (
            ("docs/../AGENTS.md", {"docs": ("040000", tree({"..": ("040000", leaf("AGENTS.md")[1])}))}),
            ("factory\\bin\\job", {"factory\\bin\\job": ("100644", evil)}),
            ("factory/./bin/job", {"factory": ("040000", tree({".": ("040000", tree({"bin": leaf("job")}))}))}),
            ("./CLAUDE.md", {".": leaf("CLAUDE.md")})):
        sha = git("commit-tree", tree({"README.md": ("100644", readme), **root}), "-p", base, "-m", "c",
                  input="").strip()
        found = gate.protected_changes(R, sha)
        assert found == [f"A {want}"], (want, found)


def test_unprotected_lookalikes_still_pass():
    for path in ("docs/AGENTS.md", "factory/binder.md", ".github/CODEOWNERS", "claude.md.bak", "docs/.claude"):
        assert hits({"README.md": "x\n"}, {"README.md": file(), path: file()}) == [], path


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and (len(sys.argv) < 2 or name in sys.argv[1:]):
            fn()
            print("ok", name)
    print("all passed")
