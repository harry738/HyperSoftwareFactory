"""Tests for rolling a project's knowledge back to a revision, in factory/bin/knowledge.py (RM-018, slice 5b).
Run: python factory/test_knowledge_rollback.py. Needs no Docker, network or model."""

import contextlib
import json
import shutil
import threading
from pathlib import Path

from test_knowledge import home, knowledge, node
from test_knowledge_check import main
from test_knowledge_revisions import (ALPHA, BETA, FILES, add_beta, blobs, disk_full, edit, folder, load, record, refused, rows,
                                      sha)


def rollback(at, rev, project=ALPHA):
    return knowledge.rollback(at, project, rev)


def files(at, project=ALPHA):
    """Every file of the store, its history left out."""
    root = folder(at, project)
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file() and ".history" not in p.parts}


def everything(at):
    return {str(p): p.read_bytes() if p.is_file() else None for p in at.rglob("*") if p.name != "knowledge-revisions.lock"}


def nothing_changes(at, do, want):
    before = everything(at)
    why = refused(do, want)
    assert everything(at) == before and str(at) not in why
    return why


def test_rollback_restores_the_bytes_and_removes_what_came_after():
    with home(FILES) as at:
        record(at)
        edit(at, "INV-0007.md", node("INV-0007", "By hand.\r\n"))
        (folder(at) / "knowledge.json").write_bytes(b'{"version": 1,  "max_nodes": 9}\r\n')
        assert record(at) == 2
        want = files(at)
        edit(at, "INC-0004.md", node("INC-0004"))
        edit(at, "INV-0007.md", node("INV-0007", "Later."))
        (folder(at) / "nodes" / "ADR-0002.md").unlink()
        (folder(at) / "knowledge.json").write_bytes(b'{"version": 1}')
        assert record(at) == 3
        row = rollback(at, 2)
        assert files(at) == want and row == rows(at)[3]
        assert (row["rev"], row["rollback"], row["by"], row["hash"]) == (4, 2, "operator", rows(at)[1]["hash"])
        assert (row["added"], row["changed"], row["removed"]) == (["ADR-0002"], ["INV-0007"], ["INC-0004"])
        assert record(at) == 4 and len(rows(at)) == 4  # the next run finds the store as recorded
        rollback(at, 3)  # and a rollback can be rolled back
        assert "nodes/INC-0004.md" in files(at) and rows(at)[4]["rollback"] == 3


def test_rollback_to_what_is_there_changes_no_file():
    with home(FILES) as at:
        record(at)
        real, wrote = knowledge.os.replace, []
        knowledge.os.replace = lambda a, b: wrote.append(b) or real(a, b)
        try:
            assert rollback(at, 1)["rev"] == 2
        finally:
            knowledge.os.replace = real
        assert wrote == []


def test_an_unrecorded_hand_edit_is_recorded_first():
    with home(FILES) as at:
        record(at)
        edit(at, "INV-0007.md", node("INV-0007", "Never recorded."))
        edit(at, "INC-0004.md", node("INC-0004"))
        assert rollback(at, 1)["rev"] == 3
        assert [r["by"] for r in rows(at)] == ["hand-edit", "hand-edit", "operator"]
        assert "nodes/INC-0004.md" not in files(at)
        rollback(at, 2)
        assert files(at)["nodes/INV-0007.md"] == node("INV-0007", "Never recorded.").encode("utf-8")


def test_another_projects_revision_is_refused():
    with home(FILES) as at:
        add_beta(at)
        record(at), record(at, BETA)
        edit(at, "INV-0007.md", node("INV-0007", "Not recorded."))
        for rev in (2, 3, 0, -1, 10 ** 12):
            assert nothing_changes(at, lambda: rollback(at, rev), "") == f"project 'project-alpha' has no knowledge revision {rev}"
        nothing_changes(at, lambda: rollback(at, 1, "../projects/project-alpha"), "is not a project name")
    with home(FILES) as at:
        nothing_changes(at, lambda: rollback(at, 1), "has no knowledge revision 1")


def test_a_missing_or_changed_blob_is_refused():
    for name, text in (("INV-0007", FILES["INV-0007.md"]), ("knowledge.json", '{"version": 1}')):
        for broken in (None, b"", b"other"):
            with home(FILES) as at:
                record(at)
                edit(at, "INV-0007.md", node("INV-0007", "Later."))
                (folder(at) / "knowledge.json").write_bytes(b'{"version": 1, "max_nodes": 9}')
                record(at)
                edit(at, "INV-0007.md", node("INV-0007", "Not recorded."))
                blob = folder(at) / ".history" / sha(text)
                blob.unlink() if broken is None else blob.write_bytes(broken)
                nothing_changes(at, lambda: rollback(at, 1), f"^revision 1: the copy of {name} in knowledge/.history is missing or changed$")


def test_a_broken_store_can_be_rolled_back():
    # The moment a rollback is needed most: a hand edit stopped every stage.
    def cycle(at):
        edit(at, "INV-0007.md", node("INV-0007", status="superseded", supersedes="INV-0007"))

    def not_a_node(at):
        edit(at, "INV-0007.md", "x")

    def too_big(at):
        edit(at, "INV-0007.md", node("INV-0007", "x" * 5000))

    def no_nodes(at):
        shutil.rmtree(folder(at) / "nodes")

    def bad_settings(at):
        (folder(at) / "knowledge.json").write_bytes(b"{")

    def no_settings(at):
        (folder(at) / "knowledge.json").unlink()
    for damage in (cycle, not_a_node, too_big, no_nodes, bad_settings, no_settings):
        with home(FILES) as at:
            record(at)
            want = files(at)
            damage(at)
            broken = files(at)
            refused(lambda: load(at), "")
            assert rollback(at, 1)["rev"] == 3, damage.__name__
            assert files(at) == want and load(at) and [r["by"] for r in rows(at)] == ["hand-edit", "hand-edit", "operator"]
            assert set(broken.values()) <= set(blobs(at).values())  # the broken bytes are kept
            if damage is not no_nodes:  # a store without nodes is a valid one
                nothing_changes(at, lambda: rollback(at, 2), "^revision 2(:| does not load now; )")  # and never put back


def test_a_file_that_cannot_be_recorded_is_not_deleted():
    for name in ("notes.md", "INV-0007.txt", "inv-0009.md"):
        with home(FILES) as at:
            record(at)
            edit(at, name, "The only copy.")
            nothing_changes(at, lambda: rollback(at, 1), f"^nodes/{name}: not a node file, so it cannot be recorded; move it away first$")
    with home(FILES) as at:
        record(at)
        (folder(at) / "nodes" / "INV-0009.md").mkdir()
        nothing_changes(at, lambda: rollback(at, 1), "^nodes/INV-0009.md: not a node file")
    with home(FILES) as at:
        record(at)
        real = Path.is_symlink
        for name, want in (("INV-0007.md", "^nodes/INV-0007.md: not a node file"), ("nodes", "^knowledge/nodes is a link"),
                           ("knowledge", "^knowledge is a link"), ("knowledge.json", "^knowledge.json: ")):
            Path.is_symlink = lambda self: self.name == name or real(self)
            try:
                nothing_changes(at, lambda: rollback(at, 1), want)
            finally:
                Path.is_symlink = real


def test_a_revision_that_does_not_load_now_is_refused():
    with home(FILES) as at:
        record(at)
        edit(at, "INV-0007.md", node("INV-0007", "Later."))
        record(at)
        (at / "config.json").write_text('{"runner": "docker", "knowledge": {"max_nodes": 100}}', encoding="utf-8")
        nothing_changes(at, lambda: rollback(at, 1), "^revision 1 does not load now; knowledge.json: max_nodes: 500 is above the")


def test_a_row_cannot_name_a_file_outside_the_store():
    with home(FILES) as at:
        record(at)
        log = at / "knowledge-revisions.jsonl"
        [row] = rows(at)
        for change in ({"files": {"../../config": sha("x")}}, {"files": {"INV-0007.md": sha("x")}}, {"files": {"INV-0007": "../x"}},
                       {"files": {"INV-0007": None}}, {"knowledge_json": "../../config.json"}, {"knowledge_json": None}):
            log.write_text(json.dumps({**row, **change}) + "\n", encoding="utf-8")
            nothing_changes(at, lambda: rollback(at, 1), "^revision 1: ")


def test_a_rollback_that_stops_half_way_can_be_run_again():
    with home({f"INV-000{i}.md": node(f"INV-000{i}") for i in range(1, 5)}) as at:
        record(at)
        want = files(at)
        for i in range(1, 5):
            edit(at, f"INV-000{i}.md", node(f"INV-000{i}", "Later."))
        edit(at, "INV-0009.md", node("INV-0009"))
        record(at)
        real = knowledge.os.replace

        def full(a, b):
            if Path(b).name == "INV-0003.md":
                raise OSError(28, "No space left on device", str(b))
            return real(a, b)
        knowledge.os.replace = full
        try:
            why = refused(lambda: rollback(at, 1), "^the rollback stopped part way, so run it again: No space left on device$")
        finally:
            knowledge.os.replace = real
        assert str(at) not in why and len(rows(at)) == 2 and files(at) != want
        rollback(at, 1)
        assert files(at) == want


class Killed(BaseException):
    """The process stops here: nothing after it runs, not even an `except Exception`."""


@contextlib.contextmanager
def stopped_at(name, error):
    """Writing the file of this name in a store raises error, before it changes anything."""
    real = knowledge.os.replace

    def replace(a, b):
        if Path(b).name == name:
            raise error
        return real(a, b)
    knowledge.os.replace = replace
    try:
        yield
    finally:
        knowledge.os.replace = real


THREE = [f"INV-000{i}.md" for i in (1, 2, 3)]


def three(at):
    """Revision 1 and 2 of three nodes, and the files of revision 1."""
    record(at)
    want = files(at)
    for name in THREE:
        edit(at, name, node(name[:-3], "Later."))
    record(at)
    return want


def test_half_a_rollback_is_no_store():
    # Some nodes of one revision and some of another: nobody chose it, so no stage reads it and no row says somebody did.
    for error in (OSError(28, "No space left on device"), Killed()):
        with home({n: node(n[:-3]) for n in THREE}) as at:
            want, old = three(at), load(at)
            with stopped_at("INV-0002.md", error):
                for _ in range(2):  # the second time too
                    try:
                        rollback(at, 1)
                    except (knowledge.KnowledgeError, Killed) as e:
                        assert type(e) is Killed or str(e) == "the rollback stopped part way, so run it again: No space left on device"
            why = "'rollback 1' was stopped half way through changing the knowledge: run it again"
            for do in (lambda: load(at), lambda: record(at), lambda: knowledge.record(at, ALPHA, old),
                       lambda: knowledge.pack(at, ALPHA, old, "builder", [])):
                assert refused(do, "") == why
            assert main(at, "check", ALPHA) == (1, f"project knowledge\n  problem: {why}\n", "")
            assert len(rows(at)) == 2
            rollback(at, 1)
            assert files(at) == want and [(r["by"], r["changed"], r.get("rollback")) for r in rows(at)[2:]] \
                == [("operator", [n[:-3] for n in THREE], 1)]
            assert load(at) and record(at) == 3


def test_a_rollback_whose_row_is_missing_is_not_finished():
    with home({n: node(n[:-3]) for n in THREE}) as at:
        want = three(at)
        with disk_full("knowledge-revisions.jsonl"):
            refused(lambda: rollback(at, 1), "^cannot write knowledge-revisions.jsonl")
        refused(lambda: load(at), "^'rollback 1' was stopped half way")
        rollback(at, 1)
        assert files(at) == want and [r["by"] for r in rows(at)] == ["hand-edit", "hand-edit", "operator"]


def test_half_a_rollback_can_go_to_another_revision():
    with home({n: node(n[:-3]) for n in THREE}) as at:
        three(at)
        later = files(at)
        edit(at, "INV-0003.md", node("INV-0003", "Last."))
        assert record(at) == 3
        for rev, name in ((1, "INV-0002.md"), (2, "INV-0003.md")):
            with stopped_at(name, OSError(28, "No space left on device")):
                refused(lambda: rollback(at, rev), "^the rollback stopped part way")
        rollback(at, 2)
        assert files(at) == later and [r["by"] for r in rows(at)[3:]] == ["operator"]


def test_an_edit_after_half_a_rollback_is_recorded():
    with home({n: node(n[:-3]) for n in THREE}) as at:
        want = three(at)
        with stopped_at("INV-0003.md", OSError(28, "No space left on device")):
            refused(lambda: rollback(at, 1), "^the rollback stopped part way")
        edit(at, "INV-0002.md", node("INV-0002", "By hand."))
        rollback(at, 1)
        assert files(at) == want and [r["by"] for r in rows(at)[2:]] == ["hand-edit", "operator"]
        assert blobs(at)[rows(at)[2]["files"]["INV-0002"]] == node("INV-0002", "By hand.").encode("utf-8")


def test_a_half_done_mark_that_is_damaged_still_stops():
    for damage in (b"", b"{", b"[]", b'{"revs": "x"}', b'{"command": 7, "revs": [true, "1", 9]}'):
        with home(FILES) as at:
            record(at)
            (folder(at) / "unfinished.json").write_bytes(damage)
            refused(lambda: load(at), "was stopped half way through changing the knowledge: run it again$")
            rollback(at, 1)
            assert load(at) and len(rows(at)) == 2


def test_what_a_rollback_replaces_has_a_good_copy_first():
    # The copy in .history can be the only other one: a rollback that cannot be rolled back would lose the text.
    for broken in (None, b"damaged"):
        with home(FILES) as at:
            record(at)
            edit(at, "INV-0007.md", node("INV-0007", "Newer."))
            edit(at, "INV-0008.md", node("INV-0008", "The only text."))
            (folder(at) / "knowledge.json").write_bytes(b'{"version": 1, "max_nodes": 9}')
            record(at)
            want = files(at)
            for data in want.values():
                blob = folder(at) / ".history" / sha(data)
                if data != FILES["ADR-0002.md"].encode("utf-8"):
                    blob.unlink() if broken is None else blob.write_bytes(broken)
            assert rollback(at, 1)["rev"] == 3 and "nodes/INV-0008.md" not in files(at)
            rollback(at, 2)
            assert files(at) == want


def test_a_revision_is_a_whole_number():
    with home(FILES) as at:
        record(at)
        edit(at, "INV-0008.md", node("INV-0008"))
        record(at)
        for bad in (True, 1.0, "1", None, [1]):
            assert nothing_changes(at, lambda: rollback(at, bad), "") == f"project 'project-alpha' has no knowledge revision {bad!r}"


def test_a_reader_never_sees_half_a_rollback():
    names = [f"INV-00{i}.md" for i in range(10, 22)]
    with home({n: node(n[:-3], "One.") for n in names}) as at:
        record(at)
        for n in names:
            edit(at, n, node(n[:-3], "Two."))
        record(at)
        seen, done = [], threading.Event()

        def read():
            while not done.is_set():
                seen.append({n.body for n in load(at).nodes})
        reader = threading.Thread(target=read)
        reader.start()
        try:
            for i in range(10):
                rollback(at, 1 + i % 2)
        finally:
            done.set()
            reader.join(60)
        assert seen and all(len(bodies) == 1 for bodies in seen), seen


def test_the_rollback_command():
    with home(FILES) as at:
        record(at)
        want = files(at)
        edit(at, "INV-0007.md", node("INV-0007", "Later."))
        assert main(at, "rollback", ALPHA, "1") == (0, "knowledge of project-alpha is revision 1 again, recorded as revision 3\n", "")
        assert files(at) == want
        assert main(at, "rollback", ALPHA, "9") == (1, "", "factory: project 'project-alpha' has no knowledge revision 9\n")
        for bad in ("", "-1", "1.0", "x", "9" * 5000, "\u0661"):
            code, out, err = main(at, "rollback", ALPHA, bad)
            assert (code, out) == (2, "") and err.startswith("usage: "), bad


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
