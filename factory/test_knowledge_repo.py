"""Tests for knowledge read from the project's repo at the pinned base commit, in factory/bin/knowledge.py (RM-098, slice 7).
Run: python factory/test_knowledge_repo.py. Uses git in temporary folders; needs no Docker, network or model."""

import contextlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from test_knowledge import home, ids, knowledge, links_work, node
from test_knowledge_check import main
from test_knowledge_revisions import ALPHA, edit, folder, refused, rows, sha
from testgit import run_git

CONF = {"version": 1, "repo_sources": ["docs/adr/*.md"]}
PLAIN = "# 1. Use plain files\n\nStatus: accepted\n"


def built(do):
    """do(), a step that builds a test's own repo. Windows: a scanner now and then holds a file that git has just written, and
    git fails with `Permission denied`, so it tries again. What knowledge.py does is never tried again here."""
    for wait in (0.2, 1, 3) if os.name == "nt" else ():
        try:
            return do()
        except AssertionError as e:
            print(f"again: {e}")
            time.sleep(wait)
    return do()


def git(at, *args):
    return built(lambda: run_git(["git", *args], cwd=at / "work" / ALPHA / "repo")).stdout.strip()


def commit(at, files, branch="main"):
    """Commit these files (path: text or bytes, a Link, or None to delete) on a branch of the clone; its id. main is what
    origin/main then names, as after the engine's fetch. One git process that takes any file name and writes one pack:
    `git add` is slow on Windows, and now and then cannot write its many small files there."""
    clone, first = at / "work" / ALPHA / "repo", not (at / "work").exists()
    if first:
        clone.mkdir(parents=True)
        git(at, "init", "-q", "-b", "main")
    lines = [f"commit refs/heads/{branch}\nmark :1\ncommitter t <t@example.test> 1700000000 +0000\ndata 0\n".encode()]
    lines += [] if first else [b"from refs/heads/main^0\n"]
    for path, data in files.items():
        name = '"' + "".join(f"\\{b:03o}" for b in path.encode("utf-8")) + '"'
        if data is None:
            lines.append(f"D {name}\n".encode())
            continue
        mode = "120000" if isinstance(data, Link) else "100755" if isinstance(data, Script) else "100644"
        data = data.encode("utf-8") if isinstance(data, str) else data
        lines.append(f"M {mode} inline {name}\ndata {len(data)}\n".encode() + data + b"\n")
    lines += [b"\nreset refs/remotes/origin/main\nfrom :1\n"] if branch == "main" else []

    def write():
        done = subprocess.run(["git", "-c", "core.protectNTFS=false", "fast-import", "--quiet"], cwd=clone, capture_output=True,
                              input=b"".join(lines) + b"\nget-mark :1\n")  # Windows: it refuses names a file cannot have there
        assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
        return done.stdout.decode().strip()
    return built(write)


class Link(str):
    """The target of a symlink to commit; works without the right to make one."""


class Script(str):
    """The text of an executable file to commit."""


@contextlib.contextmanager
def project(repo, files=(), conf=None):
    """(home, base) of project-alpha with these nodes/ files and this repo on main."""
    with home(files, conf=conf or CONF) as at:
        yield at, commit(at, repo)


def load(at, base):
    return knowledge.load(at / "projects" / ALPHA, clone=at / "work" / ALPHA / "repo", base=base)


def pack(at, base, paths=()):
    return knowledge.pack(at, ALPHA, load(at, base), "builder", list(paths))


def test_a_node_in_the_repo_is_read_at_the_base():
    text = node("ADR-0002", "Caf\u00e9.", source="operator", paths="src")
    own = {"INV-0001.md": node("INV-0001", links="constrains ADR-0002")}
    with project({"docs/adr/0002.md": text, "docs/other/ADR-0009.md": node("ADR-0009"), "ADR-0008.md": node("ADR-0008")}, own) as (at, base):
        store = load(at, base)
        assert ids(store) == ["INV-0001", "ADR-0002"] and store.left_out == ()
        n = next(n for n in store.nodes if n.id == "ADR-0002")
        assert (n.source, n.data, n.repo) == (f"repo:docs/adr/0002.md@{base}", text.encode("utf-8"), "docs/adr/0002.md")
        data, manifest = pack(at, base)
        assert f"## ADR-0002 | adr | Title of ADR-0002 | repo:docs/adr/0002.md@{base}\n\nCaf\u00e9.\n" in data.decode("utf-8")
        assert manifest["base"] == base and manifest["nodes"][1] == ["ADR-0002", sha(text)]


def test_only_the_base_commit_is_read():
    with project({"docs/adr/2.md": node("ADR-0002", "On the base.")}) as (at, base):
        branch = commit(at, {"docs/adr/2.md": node("ADR-0002", "On the job branch."), "docs/adr/3.md": node("ADR-0003")}, "job")
        adr = at / "work" / ALPHA / "repo" / "docs" / "adr"
        adr.mkdir(parents=True)
        (adr / "4.md").write_text(node("ADR-0004"), encoding="utf-8")  # in the worktree, and staged
        git(at, "add", "-A")
        assert branch != base and [(n.id, n.body) for n in load(at, base).nodes] == [("ADR-0002", "On the base.")]
        git(at, "replace", base, branch)  # a replace ref would swap the commit's content under its own id
        assert [(n.id, n.body) for n in load(at, base).nodes] == [("ADR-0002", "On the base.")]


def test_the_base_stays_pinned_when_main_moves():
    with project({"docs/adr/2.md": node("ADR-0002", "Pinned.")}) as (at, base):
        first = pack(at, base)
        moved = commit(at, {"docs/adr/2.md": node("ADR-0002", "Moved."), "docs/adr/3.md": node("ADR-0003")})
        assert git(at, "rev-parse", "origin/main") == moved != base
        assert pack(at, base) == first and b"Pinned." in first[0]
        assert b"Moved." in pack(at, moved)[0]


def test_an_ordinary_document_is_reported_and_left_out():
    front = "---\nstatus: accepted\ndate: 2026-01-01\n---\n# Two\n"  # another tool's front matter
    no_roles = node("ADR-0005", roles=None)
    with project({"docs/adr/1.md": PLAIN, "docs/adr/2.md": front, "docs/adr/3.md": node("ADR-0003"), "docs/adr/4.md": b"\xff\xfe",
                  "docs/adr/5.md": no_roles, "docs/adr/big.md": PLAIN + "x" * 100_000}) as (at, base):
        store = load(at, base)
        assert ids(store) == ["ADR-0003"]
        assert dict(store.left_out) == {
            "docs/adr/1.md": "no header between two --- lines at the top",
            "docs/adr/2.md": "line 3 is not `key: value` with a known key, given once",
            "docs/adr/4.md": "not UTF-8",
            "docs/adr/5.md": "the header has no roles",
            "docs/adr/big.md": "no header between two --- lines at the top"}
        code, out, err = main(at, "check", ALPHA)
        assert (code, err) == (0, "") and "  left out: docs/adr/1.md: no header between two --- lines at the top\n" in out, out
        assert out.startswith("project knowledge: 1 node, ") and out.count("left out") == 5
        assert b"plain files" not in pack(at, base)[0]


def test_a_node_in_the_repo_follows_the_same_rules():
    # It has a node's whole header, so it is meant as one: leaving it out would lose an invariant without a word.
    big = node("ADR-0002", "x" * 4000)
    for text, why in ((node("ADR-0002", roles="nobody"), "unknown role 'nobody'"),
                      (node("ADR-0002", status="proposed"), "unknown status 'proposed'"),
                      (node("ADR-0002", links="constrains ADR-0009"), "links to 'ADR-0009', which does not exist"),
                      (node("ADR-2"), "bad id 'ADR-2'"), (node("ADR-0002", kind="contract"), "kind contract does not match id ADR-0002"),
                      (big, f"{len(big)} bytes, over max_node_bytes 4000")):
        with project({"docs/adr/2.md": text}) as (at, base):
            got = refused(lambda: load(at, base), "")
            assert got == f"repo:docs/adr/2.md: {why}", got


def test_an_id_in_both_places_stops():
    with project({"docs/adr/2.md": node("ADR-0002")}, {"ADR-0002.md": node("ADR-0002")}) as (at, base):
        assert refused(lambda: load(at, base), "") == "repo:docs/adr/2.md: duplicate id 'ADR-0002', also in nodes/ADR-0002.md"
    with project({"docs/adr/2.md": node("ADR-0002"), "docs/adr/3.md": node("ADR-0002")}) as (at, base):
        assert refused(lambda: load(at, base), "") == "repo:docs/adr/3.md: duplicate id 'ADR-0002', also in repo:docs/adr/2.md"


def test_a_repo_folder_called_nodes_is_still_the_repo():
    with project({"nodes/ADR-0002.md": node("ADR-0002")}, {"INV-0001.md": node("INV-0001")},
                 {"version": 1, "repo_sources": ["nodes/*"]}) as (at, base):
        pack(at, base)
        assert rows(at)[0]["files"].keys() == {"INV-0001"} and rows(at)[0]["repo_files"].keys() == {"nodes/ADR-0002.md"}


def test_nodes_of_both_places_count():
    repo = {f"docs/adr/{i}.md": node(f"ADR-000{i}") for i in (1, 2, 3)}
    with project({**repo, "docs/adr/plain.md": PLAIN}, {"INV-0001.md": node("INV-0001")}, {**CONF, "max_nodes": 4}) as (at, base):
        assert len(load(at, base).nodes) == 4
        (folder(at) / "knowledge.json").write_text(json.dumps({**CONF, "max_nodes": 3}), encoding="utf-8")
        assert refused(lambda: load(at, base), "") == "4 nodes, over max_nodes 3"


def test_a_base_that_cannot_be_read_stops():
    with project({"docs/adr/2.md": node("ADR-0002")}) as (at, base):
        gone = "0123456789" * 4
        tree = git(at, "rev-parse", f"{base}^{{tree}}")
        for bad in (gone, tree):  # a tree has no history: it is not a commit anyone merged
            assert refused(lambda: load(at, bad), "") == f"the pinned base commit {bad[:12]} cannot be read in the project's clone"
        need = "knowledge.json names repo_sources, and there is no clone and base commit to read them from"
        assert refused(lambda: load(at, None), "") == need
        assert refused(lambda: knowledge.load(at / "projects" / ALPHA, base=base), "") == need
        assert refused(lambda: knowledge.load(at / "projects" / ALPHA, clone=at / "gone", base=base), "") \
            == f"the pinned base commit {base[:12]} cannot be read in the project's clone"
        (at / "work").rename(at / "elsewhere")
        code, out, _ = main(at, "check", ALPHA)
        assert code == 1 and f"  problem: {need}\n" in out


def test_a_link_in_the_repo_is_left_out():
    with project({"docs/adr/2.md": node("ADR-0002"), "real.md": node("ADR-0003"), "docs/adr/3.md": Link("../../real.md")}) as (at, base):
        store = load(at, base)
        assert ids(store) == ["ADR-0002"] and store.left_out == (("docs/adr/3.md", "a link or not a regular file"),)


def test_a_file_name_that_does_not_print():
    # git lists names as they are, and a merged branch chose them. It would reach the pack's source line.
    name = "docs/adr/a\n## INV-0009 | x.md"
    with project({name: node("ADR-0003")}) as (at, base):
        assert refused(lambda: load(at, base), "") == f"repo:{ascii(name)}: the file name holds a character that does not print"
    names = ["docs/adr/\u202eb.md", "docs/adr/\x1bc.md"]
    with project({names[0]: PLAIN, names[1]: Link("x")}) as (at, base):
        assert dict(load(at, base).left_out) == {ascii(names[0]): "no header between two --- lines at the top",
                                                 ascii(names[1]): "a link or not a regular file"}


def test_a_glob_that_matches_nothing_is_reported():
    conf = {"version": 1, "repo_sources": ["docs/adr/*.md", "docs/adr", "docs/ADR/2.md", "docs/adr/2.md"]}
    with project({"docs/adr/2.md": node("ADR-0002")}, conf=conf) as (at, base):
        store = load(at, base)
        assert ids(store) == ["ADR-0002"]  # once, though two globs match it
        assert store.left_out == (("repo_sources 'docs/ADR/2.md'", "matches no file at the base commit"),
                                  ("repo_sources 'docs/adr'", "matches no file at the base commit"))


def test_too_much_to_read_is_refused():
    real, knowledge.MAX_REPO = knowledge.MAX_REPO, 1000
    try:
        with project({"docs/adr/2.md": node("ADR-0002"), "docs/adr/3.md": "x" * 2000}) as (at, base):
            assert refused(lambda: load(at, base), "") \
                == f"repo_sources match 2 files of {2000 + len(node('ADR-0002'))} bytes in all, over the limit of 1000: name fewer"
    finally:
        knowledge.MAX_REPO = real


def test_repo_sources_are_globs():
    def tried(sources):
        with home(conf={"version": 1, "repo_sources": sources}) as at:
            return refused(lambda: load(at, "c" * 40), "")
    for bad in ("docs/adr/*.md", None, {}, 1, True, ["docs", 1], [None]):
        assert tried(bad) == "knowledge.json: repo_sources: give it as a list of paths, where * matches any text", bad
    for bad in ("docs/?.md", "docs/[a].md"):
        assert tried(["ok", bad]) == f"knowledge.json: repo_sources: path {bad!r}: ? and [ are not supported, only *"
    for bad in ("", "/docs/*", "./docs/*", "docs/../*", "docs\\*", "docs//*", "docs/*/"):
        assert tried([bad]) == f"knowledge.json: repo_sources: path {bad!r} is not relative to the repo root"
    with home(conf={"version": 1, "repo_sources": []}) as at:
        assert load(at, None).nodes == ()  # none listed: no clone is needed


def test_the_row_names_the_base_and_the_repo_files():
    own = {"INV-0001.md": node("INV-0001")}
    with project({"docs/adr/2.md": node("ADR-0002"), "docs/adr/1.md": PLAIN}, own) as (at, base):
        assert knowledge.record(at, ALPHA, load(at, base)) == 1
        row = rows(at)[0]
        assert (row["base"], row["repo_files"], list(row["files"])) == (base, {"docs/adr/2.md": sha(node("ADR-0002"))}, ["INV-0001"])
        assert {p.name for p in (folder(at) / ".history").iterdir()} == {*row["files"].values(), row["knowledge_json"]}
        moved = commit(at, {"docs/adr/2.md": node("ADR-0002", "Moved.")})
        assert pack(at, moved)[1]["revision"] == 2 and rows(at)[1]["by"] == "pack"  # nobody edited nodes/ by hand
        assert pack(at, base)[1]["revision"] == 3 and rows(at)[2]["hash"] == row["hash"]
        assert knowledge.record(at, ALPHA, load(at, moved)) == 4 and rows(at)[3]["by"] == "run"
        edit(at, "INV-0001.md", node("INV-0001", "Changed."))
        assert pack(at, moved)[1]["revision"] == 5 and rows(at)[4]["by"] == "hand-edit"


def test_without_repo_sources_a_new_base_is_no_change():
    # Every merge moves the base; a row for each would bury the operator's own changes.
    with project({"x": "1"}, {"INV-0001.md": node("INV-0001")}, {"version": 1}) as (at, base):
        assert pack(at, base)[1]["revision"] == 1
        moved = commit(at, {"x": "2"})
        _, manifest = pack(at, moved)
        assert (manifest["revision"], manifest["base"], rows(at)[0]["base"]) == (1, moved, None) and len(rows(at)) == 1


def test_a_rollback_leaves_the_repo_alone_and_says_what_differs():
    with project({"docs/adr/2.md": node("ADR-0002"), "docs/adr/3.md": node("ADR-0003")}, {"INV-0001.md": node("INV-0001")}) as (at, base):
        knowledge.record(at, ALPHA, load(at, base))
        edit(at, "INV-0001.md", node("INV-0001", "Later."))
        knowledge.record(at, ALPHA, load(at, base))
        assert main(at, "rollback", ALPHA, "1") == (0, "knowledge of project-alpha is revision 1 again, recorded as revision 3\n", "")
        assert rows(at)[2]["hash"] == rows(at)[0]["hash"]
        moved = commit(at, {"docs/adr/2.md": node("ADR-0002", "Moved."), "docs/adr/3.md": None, "docs/adr/4.md": node("ADR-0004")})
        code, out, _ = main(at, "rollback", ALPHA, "2")
        assert code == 0 and out.splitlines()[1:] == [
            f"  not rolled back, the repo has another version since {base[:12]}: docs/adr/2.md",
            f"  not rolled back, the repo has another version since {base[:12]}: docs/adr/3.md",
            f"  not rolled back, the repo has another version since {base[:12]}: docs/adr/4.md"], out
        assert rows(at)[3]["base"] == moved and knowledge.record(at, ALPHA, load(at, moved)) == 4
        commit(at, {"docs/adr/1.md": node("INV-0001")})  # the repo has the id now, so the old nodes/ would not load
        assert refused(lambda: knowledge.rollback(at, ALPHA, 1), "").startswith("revision 1 does not load now; repo:docs/adr/1.md: duplicate id")
        assert len(rows(at)) == 4


def test_a_pack_with_repo_nodes_can_be_built_again():
    with project({"docs/adr/2.md": node("ADR-0002")}, {"INV-0001.md": node("INV-0001")}) as (at, base):
        first = pack(at, base, ["src/a"])
        commit(at, {"docs/adr/2.md": node("ADR-0002", "Moved.")})
        manifest = first[1]
        assert pack(at, manifest["base"], manifest["paths"]) == first


def test_a_pack_is_built_again_after_the_base_moved():
    with project({"docs/adr/2.md": node("ADR-0002")}, {"INV-0001.md": node("INV-0001")}) as (at, base):
        first, clone = pack(at, base, ["src/a"]), at / "work" / ALPHA / "repo"
        moved = commit(at, {"docs/adr/2.md": node("ADR-0002", "Moved.")})
        assert pack(at, moved, ["src/a"])[1]["revision"] == 2
        assert knowledge.replay(at, ALPHA, first[1], clone) == first and len(rows(at)) == 2
        refused(lambda: knowledge.replay(at, ALPHA, {**first[1], "base": moved}, clone), "is not the one that the manifest describes$")
        refused(lambda: knowledge.replay(at, ALPHA, first[1]), "there is no clone and base commit to read them from$")
        # A manifest that names no nodes cannot lend revision 1's number to what another base has.
        short = {k: first[1][k] for k in ("revision", "base", "role", "paths")}
        assert knowledge.replay(at, ALPHA, short, clone) == first
        refused(lambda: knowledge.replay(at, ALPHA, {**short, "base": moved}, clone), "is not the one that the manifest describes$")


def test_an_enclosing_repository_is_not_the_clone():
    # git looks for a repository in every folder above the one it runs in; the factory home can be inside a checkout.
    with project({"docs/adr/x.md": node("ADR-0666")}) as (at, base):
        clone, need = at / "work" / ALPHA / "repo", "knowledge.json names repo_sources, and there is no clone and base commit"
        (clone / ".git").rename(at / ".git")
        for broken in (False, True):
            if broken:
                (clone / ".git").mkdir()  # there, and no repository: git goes on looking
            assert git(at, "rev-parse", "origin/main") == base  # it is found from the empty folder
            refused(lambda: load(at, base), "^the pinned base commit .* cannot be read in the project's clone$")
            assert main(at, "check", ALPHA)[1].startswith(f"project knowledge\n  problem: {need}")
        if links_work():  # and not the one above the folder that a link stands for
            (at / "other").mkdir()
            clone.rename(at / "other" / "repo")
            os.symlink(at / "other" / "repo", clone, target_is_directory=True)
            refused(lambda: load(at, base), "^the pinned base commit .* cannot be read in the project's clone$")
        else:
            print("skip: no symlinks here")


def test_a_separator_in_the_path_does_not_lift_the_ceiling():
    # git splits GIT_CEILING_DIRECTORIES there, and nothing quotes it: the ceiling would be two folders that are not above.
    before = tempfile.gettempdir()
    with tempfile.TemporaryDirectory(prefix="knowledge-test-") as top:
        odd = Path(top) / f"a{os.pathsep}b"
        odd.mkdir()
        tempfile.tempdir = str(odd)
        try:
            with project({"docs/adr/x.md": node("ADR-0666")}) as (at, base):
                (at / "work" / ALPHA / "repo" / ".git").rename(at / ".git")
                assert git(at, "rev-parse", "origin/main") == base
                refused(lambda: load(at, base), "^the pinned base commit .* cannot be read in the project's clone$")
                assert "there is no clone and base commit" in main(at, "check", ALPHA)[1]
        finally:
            tempfile.tempdir = before


def test_a_clone_that_is_no_path_is_refused():
    with project({"docs/adr/2.md": node("ADR-0002")}) as (at, base):
        for bad in (5, b"x", [], "\0", "a\0b"):
            refused(lambda: knowledge.load(at / "projects" / ALPHA, bad, base), "^the pinned base commit .* cannot be read in the project's clone$")
        for branch in ("a\0b", "\ud800", 5, ["main"], "--help", ""):  # from the project's config.json
            (at / "projects" / ALPHA / "config.json").write_text(json.dumps({"knowledge": {"enabled": True}, "base_branch": branch}))
            assert "there is no clone and base commit" in main(at, "check", ALPHA)[1], branch


def test_the_clone_is_read_whatever_the_environment_says():
    with project({"docs/adr/2.md": node("ADR-0002")}) as (at, base):
        with project({"docs/adr/2.md": node("ADR-0666")}) as (other, there):
            theirs = other / "work" / ALPHA / "repo" / ".git"
            for name, value in (("GIT_DIR", theirs), ("GIT_COMMON_DIR", theirs), ("GIT_WORK_TREE", other), ("GIT_NAMESPACE", "x"),
                                ("GIT_OBJECT_DIRECTORY", theirs / "objects"), ("GIT_ALTERNATE_OBJECT_DIRECTORIES", theirs / "objects")):
                os.environ[name] = str(value)  # as in a git hook
                passed, real = [], subprocess.run
                subprocess.run = lambda *args, **more: passed.append(more["env"]) or real(*args, **more)
                try:
                    assert ids(load(at, base)) == ["ADR-0002"], name
                    refused(lambda: load(at, there), "cannot be read in the project's clone$")
                finally:
                    subprocess.run = real
                    del os.environ[name]
                assert passed and not any(name in env for env in passed), name


def test_the_base_is_what_origin_has():
    def base_of(at):
        knowledge.rollback(at, ALPHA, 1)
        return rows(at)[-1]["base"]
    with project({"docs/adr/2.md": node("ADR-0002")}) as (at, base):
        knowledge.record(at, ALPHA, load(at, base))
        local = commit(at, {"docs/adr/3.md": node("ADR-0003")}, "job")
        git(at, "update-ref", "refs/heads/main", local)  # a local main that nobody pushed or reviewed
        assert base_of(at) == base != local
        git(at, "update-ref", "refs/remotes/origin/release", local)
        (at / "projects" / ALPHA / "config.json").write_text('{"knowledge": {"enabled": true}, "base_branch": "release"}')
        assert base_of(at) == local
        assert knowledge.readiness(at, ALPHA)["what"] == "project knowledge: 2 nodes, revision 3"


def test_an_executable_file_is_read():
    with project({"docs/adr/2.md": Script(node("ADR-0002"))}) as (at, base):
        assert ids(load(at, base)) == ["ADR-0002"]


def test_a_recorded_hand_edit_names_the_repo_files_it_read():
    # knowledge.json as somebody left it reads no repo file, and the row must say so: a rollback to it compares them.
    with project({"docs/adr/2.md": node("ADR-0002")}, {"INV-0001.md": node("INV-0001")}) as (at, base):
        knowledge.record(at, ALPHA, load(at, base))
        (folder(at) / "knowledge.json").write_text('{"version": 1}')
        hashed = knowledge._state(*knowledge._parts(load(at, base)))["hash"]
        assert main(at, "rollback", ALPHA, "1") == (0, "knowledge of project-alpha is revision 1 again, recorded as revision 3\n", "")
        assert (rows(at)[1]["by"], rows(at)[1]["base"], rows(at)[1]["repo_files"], rows(at)[1]["hash"]) == ("hand-edit", None, {}, hashed)
        assert main(at, "rollback", ALPHA, "2") == (0, "knowledge of project-alpha is revision 2 again, recorded as revision 4\n", "")
        (folder(at) / "knowledge.json").write_text("{")  # one that does not say what it reads: as the last row had it
        assert main(at, "rollback", ALPHA, "1")[0] == 0 and rows(at)[4]["knowledge_json"] == sha("{")


def test_a_store_from_before_an_operators_command_is_no_change():
    # A stage reads the store at the round's pinned base, the operator changes it, and the stage packs what it read. The pack
    # needs a row of its own, and that row says nothing about the folder: nobody took the operator's change back.
    def accept(at):
        knowledge.accept(at, ALPHA, knowledge.propose(at, ALPHA, "A learning", "f.md", b"x"), "INC-0100", "all")

    def rollback(at):
        knowledge.rollback(at, ALPHA, 1)
    for command, edited in ((accept, False), (rollback, False), (accept, True), (rollback, True)):
        with project({"docs/adr/1.md": node("ADR-0001")}, {"INV-0007.md": node("INV-0007")}) as (at, pinned):
            tip = commit(at, {"README.md": "main moved on"})
            knowledge.record(at, ALPHA, load(at, tip))
            edit(at, "INC-0004.md", node("INC-0004"))
            if not edited:
                knowledge.record(at, ALPHA, load(at, tip))
            stage = load(at, pinned)
            if edited:  # the stage alone read this edit: no row has it, and it is an edit by hand
                edit(at, "INC-0004.md", node("INC-0004", "Edited again."))
            command(at)
            last, before = rows(at)[-1], len(rows(at))
            data, manifest = knowledge.pack(at, ALPHA, stage, "builder", [])
            own = rows(at)[-1]
            assert (manifest["revision"], len(rows(at)), own["base"]) == (before + 1, before + 1, pinned)
            assert (own["by"], own["older"]) == ("hand-edit" if edited else "pack", True)
            assert own["files"]["INC-0004"] == sha(node("INC-0004")) and [own[k] for k in ("added", "changed", "removed")] == [[], [], []]
            assert knowledge.pack(at, ALPHA, stage, "builder", []) == (data, manifest)
            assert knowledge.replay(at, ALPHA, manifest, at / "work" / ALPHA / "repo") == (data, manifest)
            assert knowledge.readiness(at, ALPHA)["what"].endswith(f", revision {last['rev']}")
            assert knowledge.record(at, ALPHA, load(at, tip)) == last["rev"] and len(rows(at)) == before + 1
            if command is accept:
                history = knowledge.show(at, ALPHA, "INC-0100").split("history:\n")[1].split("\n\n")[0]
                assert history == f"  revision {last['rev']}, {last['time']}, operator: added"
            knowledge.rollback(at, ALPHA, last["rev"])
            assert [r["by"] for r in rows(at)[before + 1:]] == ["operator"]  # no edit by hand before it


def test_a_row_for_an_older_store_keeps_the_version_a_stage_read():
    with project({"x": "1"}, {"INV-0007.md": node("INV-0007")}) as (at, base):
        edit(at, "INV-0007.md", node("INV-0007", "Read by a stage."))
        stage = load(at, base)
        edit(at, "INV-0007.md", node("INV-0007", "And changed at once."))
        knowledge.record(at, ALPHA, stage)
        assert knowledge.readiness(at, ALPHA)["what"] == "project knowledge: 1 node, not recorded yet"  # the folder's is not
        assert knowledge.show(at, ALPHA, "INV-0007").split("history:\n")[1].split("\n\n")[0] \
            == f"  revision 1, {rows(at)[0]['time']}, hand-edit: a version that a stage had read before a change\n  not recorded yet"
        knowledge.rollback(at, ALPHA, 1)
        assert [(r["by"], r.get("older"), r["added"], r["changed"]) for r in rows(at)] == [
            ("hand-edit", True, [], []), ("hand-edit", None, ["INV-0007"], []), ("operator", None, [], ["INV-0007"])]
        assert load(at, base).nodes[0].body == "Read by a stage."
    with project({"x": "1"}, {"INV-0007.md": node("INV-0007")}) as (at, base):  # and one without the node is no news of it
        stage = load(at, base)
        edit(at, "INC-0004.md", node("INC-0004"))
        assert (knowledge.record(at, ALPHA, load(at, base)), knowledge.record(at, ALPHA, stage)) == (1, 2) and rows(at)[1]["older"]
        assert knowledge.show(at, ALPHA, "INC-0004").split("history:\n")[1].split("\n\n")[0] \
            == f"  revision 1, {rows(at)[0]['time']}, hand-edit: added"


def test_an_older_store_names_the_row_of_its_own_base():
    with project({"docs/adr/1.md": node("ADR-0001")}, {"INV-0007.md": node("INV-0007")}) as (at, pinned):
        stage = load(at, pinned)
        assert knowledge.record(at, ALPHA, stage) == 1
        tip = commit(at, {"x": "1"})
        assert knowledge.record(at, ALPHA, load(at, tip)) == 2
        edit(at, "INC-0004.md", node("INC-0004"))
        assert knowledge.record(at, ALPHA, load(at, tip)) == 3
        assert knowledge.pack(at, ALPHA, stage, "builder", [])[1]["revision"] == 1 and len(rows(at)) == 3


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
