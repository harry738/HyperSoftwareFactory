"""Tests for the revision rows and history blobs in factory/bin/knowledge.py (RM-018, slice 5a).
Run: python factory/test_knowledge_revisions.py. Needs no Docker, network or model."""

import hashlib
import json
import os
import re
import shutil
import threading
from pathlib import Path

from test_knowledge import home, knowledge, node

ALPHA, BETA = "project-alpha", "project-beta"
FILES = {"INV-0007.md": node("INV-0007"), "ADR-0002.md": node("ADR-0002", status="retired")}


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def folder(at, project=ALPHA):
    return at / "projects" / project / "knowledge"


def edit(at, name, text, project=ALPHA):
    (folder(at, project) / "nodes" / name).write_bytes(text.encode("utf-8"))


def load(at, project=ALPHA):
    return knowledge.load(at / "projects" / project)


def record(at, project=ALPHA):
    return knowledge.record(at, project, load(at, project))


def rows(at):
    path = at / "knowledge-revisions.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def blobs(at, project=ALPHA):
    return {p.name: p.read_bytes() for p in (folder(at, project) / ".history").iterdir()}


def add_beta(at):
    shutil.copytree(at / "projects" / ALPHA, at / "projects" / BETA)


def refused(do, want):
    try:
        do()
    except knowledge.KnowledgeError as e:
        assert re.search(want, str(e)), str(e)
        return str(e)
    assert False, f"accepted, wanted: {want}"


def test_no_change_writes_one_row():
    with home(FILES, conf=b'{"version": 1}\n') as at:
        assert record(at) == record(at) == 1
        [row] = rows(at)
        assert list(row) == ["rev", "time", "project", "hash", "added", "changed", "removed", "base", "files", "knowledge_json",
                             "repo_files", "hsf", "by"]
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", row["time"]) and re.fullmatch("[0-9a-f]{64}", row["hash"])
        assert row["project"] == ALPHA and row["hsf"] == knowledge.proc.hsf() and row["by"] == "hand-edit"
        assert row["files"] == {i: sha(FILES[f"{i}.md"]) for i in ("ADR-0002", "INV-0007")}
        assert row["knowledge_json"] == sha(b'{"version": 1}\n') and (row["base"], row["repo_files"]) == (None, {})
        assert (row["added"], row["changed"], row["removed"]) == (["ADR-0002", "INV-0007"], [], [])


def test_a_hand_edit_is_a_row_with_its_blobs():
    with home(FILES) as at:
        record(at)
        first = blobs(at)
        assert first == {sha(t): t.encode("utf-8") for t in FILES.values()} | {sha(b'{"version": 1}'): b'{"version": 1}'}
        new = {"INV-0007.md": node("INV-0007", "Changed."), "INC-0004.md": node("INC-0004")}
        for name, text in new.items():
            edit(at, name, text)
        (folder(at) / "nodes" / "ADR-0002.md").unlink()
        assert record(at) == 2
        row = rows(at)[1]
        assert (row["added"], row["changed"], row["removed"], row["by"]) == (["INC-0004"], ["INV-0007"], ["ADR-0002"], "hand-edit")
        assert blobs(at) == first | {sha(t): t.encode("utf-8") for t in new.values()}  # the old bytes stay
        (folder(at) / "knowledge.json").write_bytes(b'{"version": 1, "max_nodes": 9}')
        assert record(at) == 3 and rows(at)[2]["by"] == "hand-edit"
        assert (rows(at)[2]["added"], rows(at)[2]["changed"], rows(at)[2]["removed"]) == ([], [], [])
        assert blobs(at)[rows(at)[2]["knowledge_json"]] == b'{"version": 1, "max_nodes": 9}'


def test_going_back_by_hand_is_a_new_row():
    with home(FILES) as at:
        record(at)
        edit(at, "INV-0007.md", node("INV-0007", "Changed."))
        record(at)
        edit(at, "INV-0007.md", FILES["INV-0007.md"])
        assert record(at) == 3
        assert rows(at)[2]["hash"] == rows(at)[0]["hash"]


def test_a_pack_names_a_row_that_matches_it():
    with home(FILES) as at:
        assert record(at) == 1
        data, manifest = knowledge.pack(at, ALPHA, load(at), "builder", [])
        assert manifest["revision"] == 1 and b'"revision": 1' in data
        assert knowledge.pack(at, ALPHA, load(at), "builder", []) == (data, manifest) and len(rows(at)) == 1
        edit(at, "INV-0007.md", node("INV-0007", "Changed in the middle of the run."))
        stale = load(at)
        _, manifest = knowledge.pack(at, ALPHA, stale, "builder", [])
        assert manifest["revision"] == 2 and rows(at)[1]["by"] == "hand-edit"
        assert manifest["nodes"] == [["INV-0007", rows(at)[1]["files"]["INV-0007"]]]
        edit(at, "INV-0007.md", node("INV-0007", "And again."))
        assert record(at) == 3
        _, manifest = knowledge.pack(at, ALPHA, stale, "builder", [])  # loaded before the last change: its own bytes count
        assert rows(at)[manifest["revision"] - 1]["files"]["INV-0007"] == manifest["nodes"][0][1]


def test_a_pack_without_a_run_start_records_the_store():
    with home() as at:
        _, manifest = knowledge.pack(at, ALPHA, load(at), "builder", [])
        assert manifest["revision"] == 1 and rows(at)[0]["files"] == {} and rows(at)[0]["knowledge_json"] in blobs(at)


def test_a_refused_pack_or_project_writes_nothing():
    with home(FILES) as at:
        store = load(at)
        refused(lambda: knowledge.pack(at, ALPHA, store, "nobody", []), "unknown role")
        refused(lambda: knowledge.pack(at, ALPHA, store, "builder", "src"), "not a list")
        for bad in ("..", "a/b", "", None, "project-beta"):
            refused(lambda: knowledge.record(at, bad, store), "is not a project name|no project")
        assert rows(at) == [] and not (folder(at) / ".history").exists()


def test_rev_counts_every_project():
    with home(FILES) as at:
        add_beta(at)
        assert (record(at), record(at, BETA), record(at), record(at, BETA)) == (1, 2, 1, 2)
        edit(at, "INV-0007.md", node("INV-0007", "Changed."))
        assert (record(at, BETA), record(at)) == (2, 3)
        assert [(r["rev"], r["project"]) for r in rows(at)] == [(1, ALPHA), (2, BETA), (3, ALPHA)]
        assert rows(at)[2]["changed"] == ["INV-0007"]  # against its own last row


def test_runs_that_record_at_once_get_their_own_rev():
    with home(FILES) as at:
        stores = []
        for i in range(12):
            edit(at, "INV-0007.md", node("INV-0007", f"Version {i}."))
            stores.append(load(at))
        revs, start = [], threading.Barrier(len(stores))

        def one(store):
            start.wait()
            revs.append(knowledge.record(at, ALPHA, store))
        threads = [threading.Thread(target=one, args=(s,)) for s in stores]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        assert sorted(revs) == list(range(1, 13)) == [r["rev"] for r in rows(at)], revs


def test_a_blob_is_written_once_and_mended():
    with home(FILES) as at:
        record(at)
        history = folder(at) / ".history"
        whole, broken = history / sha(FILES["ADR-0002.md"]), history / sha(FILES["INV-0007.md"])
        os.utime(whole, (1, 1))
        broken.write_bytes(b"cut")
        edit(at, "INC-0004.md", node("INC-0004"))
        record(at)
        assert whole.stat().st_mtime == 1 and broken.read_bytes() == FILES["INV-0007.md"].encode("utf-8")
        assert not [p.name for p in folder(at).rglob("*.tmp")]


def test_a_history_link_is_refused():
    with home(FILES) as at:
        real = Path.is_symlink
        Path.is_symlink = lambda self: self.name == ".history" or real(self)
        try:
            refused(lambda: record(at), r"^knowledge/\.history is a link or not a folder$")
        finally:
            Path.is_symlink = real
        (folder(at) / ".history").write_text("a file")
        refused(lambda: record(at), r"^knowledge/\.history is a link or not a folder$")
        assert rows(at) == []


def test_a_damaged_log_stops_the_run():
    # rev is the row's place in the file, so a lost or half-written line would give a number twice.
    with home(FILES) as at:
        add_beta(at)
        record(at), record(at, BETA)
        log = at / "knowledge-revisions.jsonl"
        good = log.read_bytes()
        first, second = good.splitlines(keepends=True)
        for bad, line in ((second, 1), (first + b"{\n" + second, 2), (first + b"\n" + second, 2), (first + b"[]\n", 2),
                          (first + first, 2), (first + b'{"rev": 2}\n', 2), (good + b'{"rev": 3', 3), (good[:-1], 2),
                          (first + b"\xff\n", 2), (first + second.replace(b'"files": {', b'"files": [], "x": {'), 2)):
            log.write_bytes(bad)
            for do in (lambda: record(at), lambda: knowledge.pack(at, ALPHA, load(at), "builder", [])):
                assert refused(do, "") == f"knowledge-revisions.jsonl: line {line} is not a whole row for revision {line}", bad
            assert log.read_bytes() == bad
        log.write_bytes(good)
        assert record(at) == 1


def test_a_log_that_cannot_be_written_stops_the_run():
    with home(FILES) as at:
        (at / "knowledge-revisions.jsonl").mkdir()
        why = refused(lambda: record(at), "^cannot read knowledge-revisions.jsonl: ")
        assert str(at) not in why
    with home(FILES) as at:
        (at / "knowledge-revisions.lock").mkdir()
        for do in (lambda: record(at), lambda: load(at)):
            assert str(at) not in refused(do, "^cannot open knowledge-revisions.lock: ")
    with home(FILES) as at:
        store, real = load(at), Path.open

        def full(self, *a, **k):
            if self.name == "knowledge-revisions.jsonl" and a == ("ab",):
                raise OSError(28, "No space left on device", str(self))
            return real(self, *a, **k)
        Path.open = full
        try:
            why = refused(lambda: knowledge.record(at, ALPHA, store), "^cannot write knowledge-revisions.jsonl or .*: No space")
        finally:
            Path.open = real
        assert str(at) not in why and rows(at) == []


def test_load_waits_for_a_writer():
    # A rollback replaces several files; a store read half way through is one the operator never had.
    with home(FILES) as at:
        record(at)
        got = []
        reader = threading.Thread(target=lambda: got.append(load(at)))
        with (at / "knowledge-revisions.lock").open("a") as held:
            knowledge.proc.lock(held)
            reader.start()
            reader.join(0.5)
            assert reader.is_alive() and got == []
        reader.join(60)
        assert len(got) == 1


def test_load_and_check_write_nothing():
    with home(FILES) as at:
        before = sorted(str(p) for p in at.rglob("*"))
        load(at)
        knowledge.readiness(at, ALPHA)
        assert sorted(str(p) for p in at.rglob("*")) == before


def test_the_row_for_factory_check_names_the_revision():
    with home(FILES) as at:
        what = lambda: knowledge.readiness(at, ALPHA)["what"]
        assert what() == "project knowledge: 2 nodes, not recorded yet"
        record(at)
        assert what() == "project knowledge: 2 nodes, revision 1"
        edit(at, "INV-0007.md", node("INV-0007", "Changed."))
        assert what() == "project knowledge: 2 nodes, changed since revision 1"
        (at / "knowledge-revisions.jsonl").write_bytes(b"x\n")
        row = knowledge.readiness(at, ALPHA)
        assert not row["ok"] and row["fix"] == "knowledge-revisions.jsonl: line 1 is not a whole row for revision 1"


def test_history_is_enough_to_build_a_pack_again():
    with home({**FILES, "INV-0008.md": node("INV-0008", paths="src")}) as at:
        record(at)
        first = knowledge.pack(at, ALPHA, load(at), "builder", ["src/a"])
        edit(at, "INV-0007.md", node("INV-0007", "Later."))
        (folder(at) / "nodes" / "INV-0008.md").unlink()
        (folder(at) / "knowledge.json").write_bytes(b'{"version": 1, "max_nodes": 9}')
        record(at)
        manifest, lines = first[1], (at / "knowledge-revisions.jsonl").read_bytes().splitlines(keepends=True)
        row = json.loads(lines[manifest["revision"] - 1])
        with home({f"{i}.md": blobs(at)[h] for i, h in row["files"].items()}, conf=blobs(at)[row["knowledge_json"]]) as again:
            (again / "knowledge-revisions.jsonl").write_bytes(b"".join(lines[:manifest["revision"]]))
            assert knowledge.pack(again, ALPHA, load(again), manifest["role"], manifest["paths"]) == first


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
