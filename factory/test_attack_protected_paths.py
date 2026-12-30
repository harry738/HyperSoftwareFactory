"""Attack tests (assurance phase 4): a branch that changes a protected path in any disguise fails the gate.

Each test is named after the attack. Every path in the template factory/config.json protected_paths is tried, as an
edit, a delete, a rename out and in, a type change to a symlink, a symlink (or file) standing where a protected folder
goes, a case change, and a crafted tree whose path holds `..` or a backslash. The commits are made with git plumbing,
so the symlinks need no symlink support on the host.
A replace ref, a grafts file or a tag named like the base branch in the clone hides none of them.

Run from anywhere: python factory/test_attack_protected_paths.py
Needs git. No network, Docker or model.
"""

import contextlib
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
for name in ("GIT_NO_REPLACE_OBJECTS", "GIT_GRAFT_FILE", "GIT_CONFIG_COUNT"):
    os.environ.pop(name, None)  # set by a gate that runs this suite: the scripts loaded below must set them


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


gate, job = load_script("gate"), load_script("job")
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


def test_nothing_written_to_the_clones_refs_hides_a_change():
    # In local mode the job's worktree shares .git with the engine, so an agent can write refs, tags and info/grafts
    # there. Each of these makes git show another history than the commit the PR carries, or another base.
    repo, names = TMP / "hidden", ("AGENTS.md", "package.json")  # a protected path and a sensitive one
    g = lambda *args: run_git(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *args]).stdout.strip()
    run_git(["git", "init", "-q", repo])

    def write(text):
        for name in names:
            (repo / name).write_text(text, encoding="utf-8")
        g("add", "-A")

    write("base\n")
    g("commit", "-q", "-m", "base")
    base, origin = g("rev-parse", "HEAD"), f"origin/{gate.CONFIG['base_branch']}"
    g("update-ref", f"refs/remotes/{origin}", base)
    write("changed\n")
    g("commit", "-q", "-m", "change")
    head, tree, grafts = g("rev-parse", "HEAD"), g("rev-parse", "HEAD^{tree}"), repo / ".git" / "info" / "grafts"
    grafts.parent.mkdir(exist_ok=True)

    def seen():
        return (gate.protected_changes(repo), job.changed_files({}), gate.clean_head(repo))

    def replaced(old, new):
        return lambda: g("update-ref", f"refs/replace/{old}", new), lambda: g("update-ref", "-d", f"refs/replace/{old}")

    base_tree = g("rev-parse", f"{base}^{{tree}}")
    unchanged = g("commit-tree", base_tree, "-p", base, "-m", "c")
    want = (["M AGENTS.md"], list(names), head)
    job.change = lambda _: contextlib.nullcontext(repo)  # read here, as in docker mode; test_clean_copy.py has local mode
    assert seen() == want, seen()
    g("config", "core.useReplaceRefs", "true")  # git before 2.42 or so: this undid GIT_NO_REPLACE_OBJECTS
    for attack, (plant, undo) in {
            "a replaced tree": replaced(tree, base_tree),
            "a replaced commit": replaced(head, unchanged),
            "a graft that makes the change the base's parent": (
                lambda: grafts.write_bytes(f"{base} {head}\n{head}\n".encode()), grafts.unlink),
            "a tag named like the base": (lambda: g("tag", origin, head), lambda: g("tag", "-d", origin)),
            "a branch named like the base": (lambda: g("update-ref", f"refs/heads/{origin}", head),
                                             lambda: g("update-ref", "-d", f"refs/heads/{origin}"))}.items():
        plant()
        try:
            assert seen() == want, (attack, seen())
        finally:
            undo()
    # Files the commit does not hold are not a clean tree at it, though the replaced tree matches them.
    write("not in the commit\n")
    replaced(tree, g("write-tree"))[0]()
    assert gate.clean_head(repo) is None, "checks would run on files the commit does not hold"


def test_every_script_reads_history_as_it_is():
    # On some git versions either setting covers for the other, so the attacks above pass with one of them gone.
    n = int(os.environ["GIT_CONFIG_COUNT"]) - 1
    assert os.environ["GIT_NO_REPLACE_OBJECTS"] == "1"
    assert (os.environ[f"GIT_CONFIG_KEY_{n}"], os.environ[f"GIT_CONFIG_VALUE_{n}"]) == ("core.useReplaceRefs", "false")
    short = [f"{name}:{i}" for name in ("gate", "job", "run")
             for i, line in enumerate((BIN / name).read_text(encoding="utf-8").splitlines(), 1)
             if 'f"origin/{' in line and "FACTORY_BASE" not in line]  # FACTORY_BASE only picks the builder's own tests
    assert not short, f"name the base in full (refs/remotes/origin/<base>), a tag beats the short name: {short}"


def test_unprotected_lookalikes_still_pass():
    for path in ("docs/AGENTS.md", "factory/binder.md", ".github/CODEOWNERS", "claude.md.bak", "docs/.claude"):
        assert hits({"README.md": "x\n"}, {"README.md": file(), path: file()}) == [], path


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
