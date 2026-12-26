"""Tests for factory/bin/knowledge.py (RM-018, RM-098): reference/design/rm018-knowledge.md.
Run: python factory/test_knowledge.py. Needs no git, Docker, network or model."""

import dataclasses
import json
import os
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import knowledge  # noqa: E402


def node(id, body="Body.", **fields):
    """A node file's text: a valid header for id, with fields changed, added or (None) left out."""
    header = {"id": id, "kind": knowledge.KINDS.get(id[:3], "adr"), "status": "accepted", "title": f"Title of {id}",
              "roles": "all", "source": "operator", **fields}
    return "---\n" + "".join(f"{k}: {v}\n" for k, v in header.items() if v is not None) + f"---\n{body}\n"


def load(files, change=None, conf=None):
    """The store loaded from a project folder with these nodes/ files (name: text or bytes) and this knowledge.json
    (an object or raw bytes); change(folder) edits the knowledge folder first."""
    with tempfile.TemporaryDirectory(prefix="knowledge-test-") as tmp:
        root = Path(tmp) / "knowledge"
        (root / "nodes").mkdir(parents=True)
        conf = {"version": 1} if conf is None else conf
        (root / "knowledge.json").write_bytes(conf if isinstance(conf, bytes) else json.dumps(conf).encode("utf-8"))
        for name, text in files.items():
            (root / "nodes" / name).write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        if change:
            change(root)
        return knowledge.load(Path(tmp))


def refused(files, *want, change=None, conf=None):
    """load() refuses the store with exactly these problems."""
    try:
        load(files, change, conf)
    except knowledge.KnowledgeError as e:
        assert e.args == want, e.args
        assert str(e) == "; ".join(want)
        return
    assert False, f"accepted, wanted: {want}"


def links_work():
    with tempfile.TemporaryDirectory(prefix="knowledge-test-") as tmp:
        try:
            os.symlink(tmp, Path(tmp) / "link", target_is_directory=True)
        except (OSError, NotImplementedError):
            return False
        return True


GOOD = {
    "INV-0007.md": """---
id: INV-0007
kind: invariant
status: accepted
title: Job state has one writer
roles: builder, reviewer-code, approver
paths: factory/bin/job, docs/*.md
links: constrains ADR-0002, learned-from INC-0003
source: operator
supersedes:
---
Only `factory/bin/job` writes job.json.

---
Any other script calls it.
""",
    "ADR-0002.md": node("ADR-0002", source="repo:docs/adr/0002.md@0123abc"),
    "INC-0003.md": node("INC-0003", source="inbox:PROP-012-fix-001", status="retired"),
    "CON-0001.md": node("CON-0001", roles="reviewer-redteam", links="implements ADR-0002, depends-on DEP-0001"),
    "DEP-0001.md": node("DEP-0001", paths="a/b/", links=""),
}


def test_a_valid_store_is_clean_and_every_field_is_read():
    store = load(GOOD)
    assert knowledge.problems(store) == []
    assert sorted(n.id for n in store.nodes) == ["ADR-0002", "CON-0001", "DEP-0001", "INC-0003", "INV-0007"]
    n = next(n for n in store.nodes if n.id == "INV-0007")
    assert (n.file, n.kind, n.status, n.title) == ("nodes/INV-0007.md", "invariant", "accepted", "Job state has one writer")
    assert n.roles == ("builder", "reviewer-code", "approver") and n.paths == ("factory/bin/job", "docs/*.md")
    assert n.links == (("constrains", "ADR-0002"), ("learned-from", "INC-0003"))
    assert (n.source, n.supersedes) == ("operator", "")
    assert n.body == "Only `factory/bin/job` writes job.json.\n\n---\nAny other script calls it."
    assert n.data == GOOD["INV-0007.md"].encode("utf-8")  # the bytes as read: what the revision hash is of


def test_windows_newlines_read_the_same():
    n = load({"INV-0001.md": node("INV-0001", "One.\nTwo.").replace("\n", "\r\n")}).nodes[0]
    assert (n.id, n.title, n.body) == ("INV-0001", "Title of INV-0001", "One.\nTwo.")


def test_each_file_is_read_once():
    real, read = Path.read_bytes, []
    Path.read_bytes = lambda self: read.append(self.name) or real(self)
    try:
        load(GOOD)
    finally:
        Path.read_bytes = real
    assert sorted(read) == sorted([*GOOD, "knowledge.json"]), read


def test_a_malformed_header_is_refused():
    name = "INV-0001.md"
    for text in ("no header\n", "", "\n" + node("INV-0001"), "---\nid: INV-0001\n", node("INV-0001").replace("---\n", "----\n")):
        refused({name: text}, f"nodes/{name}: no header between two --- lines at the top")
    for text, line in ((node("INV-0001", colour="red"), 8), (node("INV-0001").replace("kind:", "kind"), 3),
                       (node("INV-0001").replace("kind:", "id:"), 3), (node("INV-0001", title="one\u2028id: two"), 6),
                       (node("INV-0001").replace("kind:", "\nkind:"), 3), (node("INV-0001").replace("kind:", " kind:"), 3)):
        refused({name: text}, f"nodes/{name}: line {line} is not `key: value` with a known key, given once")
    refused({name: node("INV-0001", title="", source=None)}, f"nodes/{name}: the header has no title, source")
    refused({name: node("INV-0001", roles="")}, f"nodes/{name}: the header has no roles")
    refused({name: node("INV-0001").encode() + b"\xff"}, f"nodes/{name}: not UTF-8")


def test_ids_and_file_names():
    for bad in ("INV-7", "XYZ-0001", "INV-00012", "inv-0001", "INV-\u0661\u0661\u0661\u0661"):
        refused({"INV-0001.md": node(bad)}, f"nodes/INV-0001.md: bad id {bad!r}")
    refused({"INV-0001.md": node("INV-0002")}, "nodes/INV-0001.md: id INV-0002 does not match the file name")
    refused({"INV-0001.txt": node("INV-0001")}, "nodes/INV-0001.txt: id INV-0001 does not match the file name")
    refused({"INV-0001.md": node("INV-0001"), "INV-0002.md": node("INV-0001")},
            "nodes/INV-0002.md: id INV-0001 does not match the file name",
            "nodes/INV-0002.md: duplicate id INV-0001, also in nodes/INV-0001.md")


def test_kind_status_title_and_source():
    refused({"INV-0001.md": node("INV-0001", kind="rule")}, "nodes/INV-0001.md: unknown kind 'rule'")
    refused({"INV-0001.md": node("INV-0001", kind="adr")}, "nodes/INV-0001.md: kind adr does not match id INV-0001")
    refused({"INV-0001.md": node("INV-0001", status="proposed")}, "nodes/INV-0001.md: unknown status 'proposed'")
    load({"INV-0001.md": node("INV-0001", title="t" * 120)})
    refused({"INV-0001.md": node("INV-0001", title="t" * 121)}, "nodes/INV-0001.md: title is 121 characters, over 120")
    for bad in ("me", "operator x", "repo:docs/a.md", "repo:docs/a.md@main", "inbox:7"):
        refused({"INV-0001.md": node("INV-0001", source=bad)}, f"nodes/INV-0001.md: bad source {bad!r}")


def test_unknown_roles():
    # Exact names: "../x" or "BUILDER" must not pass on a case-insensitive disk.
    refused({"INV-0001.md": node("INV-0001", roles="builder, reviewer, ../x, BUILDER,")},
            "nodes/INV-0001.md: unknown role 'reviewer', '../x', 'BUILDER', ''")
    for role in ("intake", "spec-writer", "holdout", "builder", "reviewer-code", "reviewer-security", "reviewer-ux",
                 "reviewer-ui", "approver", "all"):
        load({"INV-0001.md": node("INV-0001", roles=role)})


def test_paths_mean_one_thing():
    for bad in ("src/?.py", "src/[ab].py"):
        refused({"INV-0001.md": node("INV-0001", paths=f"ok, {bad}")},
                f"nodes/INV-0001.md: path {bad!r}: ? and [ are not supported, only *")
    # An entry no repo path can equal would silently keep the node out of every pack.
    for bad in ("/src", "./src", "src/../x", "src//x", "src\\x", "a,", "docs/*/", "/"):
        entry = bad.split(",")[-1].strip()
        refused({"INV-0001.md": node("INV-0001", paths=bad)},
                f"nodes/INV-0001.md: path {entry!r} is not relative to the repo root")


def test_links():
    for bad in ("blocks ADR-0001", "constrains", "constrains ADR-0001 ADR-0002", "ADR-0001"):
        refused({"INV-0001.md": node("INV-0001", links=bad)}, f"nodes/INV-0001.md: bad link {bad!r}")
    refused({"INV-0001.md": node("INV-0001", links="constrains ADR-0009", supersedes="INV-0009")},
            "nodes/INV-0001.md: links to ADR-0009, which does not exist",
            "nodes/INV-0001.md: supersedes INV-0009, which does not exist")


def test_a_link_or_a_folder_is_refused_not_followed():
    refused({}, "nodes/INV-0001.md: a link or not a regular file", change=lambda k: (k / "nodes" / "INV-0001.md").mkdir())
    real = Path.is_symlink  # Windows: a host without symlink rights still tests that each is asked
    for name, want in (("INV-0001.md", "nodes/INV-0001.md: a link or not a regular file"),
                       ("nodes", "knowledge/nodes is missing, a link or not a folder"),
                       ("knowledge.json", "knowledge.json is missing, a link or not a regular file"),
                       ("knowledge", "knowledge is missing, a link or not a folder")):
        Path.is_symlink = lambda self: self.name == name or real(self)
        try:
            refused({"INV-0001.md": node("INV-0001")}, want)
        finally:
            Path.is_symlink = real
    if not links_work():
        print("skip: no symlinks here")
        return

    def link_node(k):
        (k / "real.md").write_text(node("INV-0001"), encoding="utf-8")
        os.symlink(k / "real.md", k / "nodes" / "INV-0001.md")

    def link_folder(name):
        def change(k):
            folder = k / name if name else k
            folder.rename(k.parent / "real")
            os.symlink(k.parent / "real", folder, target_is_directory=True)
        return change
    refused({}, "nodes/INV-0001.md: a link or not a regular file", change=link_node)
    refused({}, "knowledge/nodes is missing, a link or not a folder", change=link_folder("nodes"))
    refused({}, "knowledge is missing, a link or not a folder", change=link_folder(""))


def test_a_missing_folder_is_refused():
    refused({}, "knowledge/nodes is missing, a link or not a folder", change=lambda k: (k / "nodes").rmdir())
    refused({}, "knowledge is missing, a link or not a folder", change=lambda k: k.rename(k.parent / "gone"))


def test_a_missing_knowledge_json_is_refused():
    refused({}, "knowledge.json is missing, a link or not a regular file", change=lambda k: (k / "knowledge.json").unlink())


def test_an_unreadable_file_is_refused_without_its_local_path():
    real = Path.read_bytes
    for name in ("INV-0001.md", "knowledge.json"):
        def denied(self):
            if self.name == name:
                raise PermissionError(13, "Permission denied", str(self))
            return real(self)
        Path.read_bytes = denied
        try:
            refused({"INV-0001.md": node("INV-0001")}, f"cannot read {name}: Permission denied")
        finally:
            Path.read_bytes = real


def test_every_problem_is_listed():
    refused({"ADR-0001.md": "x", "INV-0001.md": node("INV-0001", kind="rule", status="new"), "INV-0002.md": node("INV-0002")},
            "nodes/ADR-0001.md: no header between two --- lines at the top",
            "nodes/INV-0001.md: unknown kind 'rule'", "nodes/INV-0001.md: unknown status 'new'")


def test_knowledge_json_defaults_and_values():
    want = {"max_node_bytes": 4000, "max_pack_bytes": 32000, "max_nodes": 500}
    assert load({}).settings == {"version": 1, "repo_sources": [], **want}
    assert load({}, conf={"version": 1, "max_nodes": 7}).settings == {"version": 1, "repo_sources": [], **want, "max_nodes": 7}
    raw = b'{ "version": 1, "repo_sources": [] }\r\n'
    assert load({}, conf=raw).knowledge_json == raw  # the bytes as read: what the revision and manifest hash


def test_knowledge_json_is_refused():
    for bad in (b"{", b"", b"\xff"):
        refused({}, "knowledge.json is not valid JSON", conf=bad)
    refused({}, "knowledge.json is not a JSON object", conf=[1])
    refused({}, "knowledge.json: unknown key 'max_node'", "knowledge.json: unknown key 'Version'",
            conf={"version": 1, "max_node": 5, "Version": 1})
    for conf in ({}, {"version": 2}, {"version": "1"}, {"version": True}, {"version": None}, {"version": 1.0}):
        refused({}, f"knowledge.json: version {json.dumps(conf.get('version'))} is not one this engine reads (1)", conf=conf)
    for key in ("max_node_bytes", "max_pack_bytes", "max_nodes"):
        for bad in (0, -1, 1.5, "9", True, None, [9]):
            refused({}, f"knowledge.json: {key}: give it as a positive whole number", conf={"version": 1, key: bad})


def test_repo_sources_are_refused_until_they_are_read():
    # Knowledge the operator listed must not be left out in silence (slice 7 reads it).
    for bad in (["docs/adr/*.md"], "docs/adr/*.md", None, {}):
        refused({}, "knowledge.json: repo_sources: this engine does not read them yet; leave it out or empty",
                conf={"version": 1, "repo_sources": bad})


def test_node_size_limit():
    text = node("INV-0001", "x\u00e9")  # bytes count, not characters, and the header counts too
    size = len(text.encode("utf-8"))
    load({"INV-0001.md": text}, conf={"version": 1, "max_node_bytes": size})
    refused({"INV-0001.md": text}, f"nodes/INV-0001.md: {size} bytes, over max_node_bytes {size - 1}",
            conf={"version": 1, "max_node_bytes": size - 1})
    head = len(node("INV-0001", ""))
    load({"INV-0001.md": node("INV-0001", "x" * (4000 - head))})
    refused({"INV-0001.md": node("INV-0001", "x" * (4001 - head))},
            "nodes/INV-0001.md: 4001 bytes, over max_node_bytes 4000")


def test_node_count_limit():
    files = {f"INV-000{i}.md": node(f"INV-000{i}", status="retired" if i == 1 else "accepted") for i in (1, 2, 3)}
    load(files, conf={"version": 1, "max_nodes": 3})
    refused(files, "3 nodes, over max_nodes 2", conf={"version": 1, "max_nodes": 2})  # of any status
    store = load(files, conf={"version": 1, "max_nodes": 3})
    assert knowledge.problems(store) == []
    repo = dataclasses.replace(store.nodes[0], file="docs/adr/ADR-0001.md", id="ADR-0001", kind="adr")
    assert knowledge.problems(dataclasses.replace(store, nodes=(*store.nodes, repo))) == ["4 nodes, over max_nodes 3"]


def test_a_superseded_node_says_so():
    old = {s: node("ADR-0001", status=s) for s in knowledge.STATUSES}
    for how in ({"supersedes": "ADR-0001"}, {"links": "supersedes ADR-0001"}):
        new = node("ADR-0002", **how)
        load({"ADR-0001.md": old["superseded"], "ADR-0002.md": new})
        for status in ("accepted", "retired"):
            refused({"ADR-0001.md": old[status], "ADR-0002.md": new},
                    f"nodes/ADR-0002.md: supersedes ADR-0001, whose status is {status}, not superseded")


def test_supersedes_cycles():
    def ring(*pairs, how=lambda b: {"supersedes": b}):
        return {f"ADR-000{a}.md": node(f"ADR-000{a}", status="superseded", **how(f"ADR-000{b}")) for a, b in pairs}
    chain = {**ring((1, 2), (2, 3)), "ADR-0003.md": node("ADR-0003", status="superseded")}
    load(chain)
    refused(ring((1, 1)), "supersedes cycle: ADR-0001, ADR-0001")
    refused(ring((1, 2), (2, 1)), "supersedes cycle: ADR-0001, ADR-0002, ADR-0001")
    refused(ring((1, 2), (2, 3), (3, 1), how=lambda b: {"links": f"supersedes {b}"}),
            "supersedes cycle: ADR-0001, ADR-0002, ADR-0003, ADR-0001")
    refused({**ring((1, 2), (2, 1), (3, 4)), **ring((4, 3))},  # both are named, not the first alone
            "supersedes cycle: ADR-0001, ADR-0002, ADR-0001", "supersedes cycle: ADR-0003, ADR-0004, ADR-0003")
    load({"ADR-0001.md": node("ADR-0001", links="depends-on ADR-0002"),  # only supersedes may not loop
          "ADR-0002.md": node("ADR-0002", links="constrains ADR-0001")})


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
