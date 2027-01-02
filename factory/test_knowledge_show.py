"""Tests for one node with its links and history, in factory/bin/knowledge.py (RM-098, slice 10).
Run: python factory/test_knowledge_show.py. Uses git in one test; needs no Docker, network or model."""

import re

from test_knowledge import home, knowledge, node
from test_knowledge_check import main
from test_knowledge_inbox import propose
from test_knowledge_repo import CONF, commit, load
from test_knowledge_revisions import ALPHA, BETA, add_beta, edit, folder, record, refused, rows

GRAPH = {
    "INV-0007.md": node("INV-0007", "Never merge without the gate.\n\n- not once", roles="builder, reviewer-code", paths="factory/bin/*, docs",
                        links="constrains ADR-0002, learned-from INC-0004"),
    "ADR-0002.md": node("ADR-0002", status="superseded"),
    "ADR-0003.md": node("ADR-0003", supersedes="ADR-0002", links="supersedes ADR-0002"),
    "INC-0004.md": node("INC-0004", status="retired"),
    "DEP-0001.md": node("DEP-0001", links="depends-on INV-0007, implements ADR-0003"),
    "CON-0001.md": node("CON-0001", links="implements INV-0007"),
}


def show(at, id):
    code, out, err = main(at, "show", ALPHA, id)
    assert (code, err) == (0, ""), err
    return re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", "TIME", out)


def stats(at):
    return {str(p): (p.stat().st_mtime_ns, p.stat().st_size) for p in at.rglob("*")}


def test_a_node_with_its_links_and_history():
    with home(GRAPH) as at:
        record(at)
        edit(at, "ADR-0003.md", node("ADR-0003", "Another node.", supersedes="ADR-0002"))
        record(at)
        edit(at, "INV-0007.md", GRAPH["INV-0007.md"].replace("- not once", "- never"))
        record(at)
        before = stats(at)
        assert show(at, "INV-0007") == """\
INV-0007 | invariant | accepted | Title of INV-0007
file: nodes/INV-0007.md
source: operator
roles: builder, reviewer-code
paths: factory/bin/*, docs

links to:
  constrains ADR-0002 (superseded): Title of ADR-0002
  learned-from INC-0004 (retired): Title of INC-0004
linked from:
  CON-0001 (accepted) implements it: Title of CON-0001
  DEP-0001 (accepted) depends-on it: Title of DEP-0001
history:
  revision 1, TIME, hand-edit: added
  revision 3, TIME, hand-edit: changed

Never merge without the gate.

- never
"""
        assert stats(at) == before  # read-only: no file is made, written or touched


def test_a_superseded_node_names_its_successor_once():
    with home(GRAPH) as at:
        text = show(at, "ADR-0002")
        assert text.count("ADR-0003 (accepted) supersedes it") == 1  # said twice there, by the field and by a link
        assert "\nlinks to: none\nlinked from:\n  ADR-0003 (accepted) supersedes it: Title of ADR-0003\n" \
               "  INV-0007 (accepted) constrains it: Title of INV-0007\nhistory:\n  not recorded yet\n" in text
        assert "\npaths: any\n" in text
        assert show(at, "ADR-0003").count("supersedes ADR-0002 (superseded)") == 1
        for said in ({"supersedes": "ADR-0002"}, {"links": "supersedes ADR-0002"}):
            edit(at, "ADR-0003.md", node("ADR-0003", **said))
            assert "\n  ADR-0003 (accepted) supersedes it: " in show(at, "ADR-0002"), said
            assert "\nlinks to:\n  supersedes ADR-0002 (superseded): Title of ADR-0002\n" in show(at, "ADR-0003"), said
        assert not (at / "knowledge-revisions.lock").exists() and not (folder(at) / ".history").exists()


def test_history_says_what_a_rollback_did():
    with home(GRAPH) as at:
        record(at)
        edit(at, "DEP-0001.md", node("DEP-0001", "Changed."))
        record(at)
        (folder(at) / "nodes" / "DEP-0001.md").unlink()
        record(at)
        code, _, err = main(at, "show", ALPHA, "DEP-0001")
        assert (code, err) == (1, "factory: project-alpha has no knowledge node 'DEP-0001'\n")
        knowledge.rollback(at, ALPHA, 1)
        edit(at, "DEP-0001.md", node("DEP-0001", "By hand."))
        history = show(at, "DEP-0001").split("history:\n")[1].split("\n\n")[0]
        assert history == ("  revision 1, TIME, hand-edit: added\n  revision 2, TIME, hand-edit: changed\n"
                           "  revision 3, TIME, hand-edit: removed\n  revision 4, TIME, operator, rollback to 1: added\n"
                           "  not recorded yet: changed")


def test_another_projects_rows_are_not_its_history():
    with home(GRAPH) as at:
        add_beta(at)
        record(at, BETA)
        record(at)
        assert "history:\n  revision 2, TIME, hand-edit: added\n\n" in show(at, "INC-0004")


def test_an_accepted_proposal_shows_where_it_came_from():
    with home(GRAPH) as at:
        record(at)
        knowledge.accept(at, ALPHA, propose(at), "INC-0009", "builder")
        text = show(at, "INC-0009")
        assert "\nsource: inbox:PROP-012-fix-lock-001\n" in text and "\n  revision 2, TIME, operator: added\n" in text
        assert "\nFrom round-1/review-code.md of job 012-fix-lock, quoted as it was written:\n\n```text\n" in text


def test_a_node_in_the_repo():
    with home({"INV-0001.md": node("INV-0001", links="constrains ADR-0002")}, conf=CONF) as at:
        base = commit(at, {"docs/adr/2.md": node("ADR-0002")})
        knowledge.record(at, ALPHA, load(at, base))
        moved = commit(at, {"docs/adr/2.md": node("ADR-0002", "Moved.")})
        knowledge.record(at, ALPHA, load(at, moved))
        text = show(at, "ADR-0002")
        assert f"\nfile: repo:docs/adr/2.md\nsource: repo:docs/adr/2.md@{moved}\n" in text and text.endswith("\n\nMoved.\n")
        assert "\n  INV-0001 (accepted) constrains it: Title of INV-0001\n" in text
        assert "history:\n  revision 1, TIME, hand-edit: added\n  revision 2, TIME, run: changed\n\n" in text


def history(at, id):
    return show(at, id).split("history:\n")[1].split("\n\n")[0].splitlines()


def test_a_repo_nodes_history_follows_its_id():
    with home(conf=CONF) as at:
        def record_at(files):
            base = commit(at, files)
            return base, knowledge.record(at, ALPHA, load(at, base))
        record_at({"docs/adr/2.md": node("ADR-0001"), "docs/adr/3.md": node("ADR-0003")})
        record_at({"docs/adr/2.md": node("ADR-0002"), "docs/adr/1.md": node("ADR-0001")})  # another node has the file name now
        assert history(at, "ADR-0002") == ["  revision 2, TIME, run: added"]
        assert history(at, "ADR-0001") == ["  revision 1, TIME, hand-edit: added"]  # and this one another name
        record_at({"docs/adr/2.md": None, "docs/adr/new name.md": node("ADR-0002")})
        assert history(at, "ADR-0002") == ["  revision 2, TIME, run: added"]
        record_at({"docs/adr/3.md": None})
        edit(at, "ADR-0003.md", node("ADR-0003", "In nodes/ now."))
        knowledge.record(at, ALPHA, load(at, commit(at, {"x": "1"})))
        assert history(at, "ADR-0003") == ["  revision 1, TIME, hand-edit: added", "  revision 4, TIME, run: removed",
                                           "  revision 5, TIME, hand-edit: added"]


def test_a_history_that_cannot_be_read_says_so():
    with home(conf=CONF) as at:
        base = commit(at, {"docs/adr/2.md": node("ADR-0002")})
        knowledge.record(at, ALPHA, load(at, base))
        moved = commit(at, {"docs/adr/2.md": node("ADR-0002", "Moved.")})
        knowledge.record(at, ALPHA, load(at, moved))
        log = at / "knowledge-revisions.jsonl"
        log.write_text(log.read_text(encoding="utf-8").replace(base, "0123456789" * 4), encoding="utf-8")
        assert history(at, "ADR-0002") == ["  revision 2, TIME, run: added",
                                           "  not complete: the repo files of 1 revision cannot be read in the project's clone"]


def test_every_node_that_links_to_it_is_listed():
    with home({"ADR-0002.md": node("ADR-0002"), "INC-0004.md": node("INC-0004", status="retired", links="learned-from ADR-0002")}) as at:
        assert "\nlinked from:\n  INC-0004 (retired) learned-from it: Title of INC-0004\n" in show(at, "ADR-0002")


def test_what_is_no_id():
    with home(GRAPH) as at:
        for bad in ([], None, 7):
            assert refused(lambda: knowledge.show(at, ALPHA, bad), "") == f"project-alpha has no knowledge node {bad!r}"


def test_hidden_text_is_shown():
    with home({"INV-0001.md": node("INV-0001", "a\u202eb\x1b[2Jc\ttab caf\u00e9")}) as at:
        assert show(at, "INV-0001").endswith("\n\na\\u202eb\\x1b[2Jc\ttab caf\u00e9\n")


def test_what_cannot_be_shown():
    with home(GRAPH) as at:
        for id in ("INV-0009", "inv-0007", "../INV-0007", "", "x\x1b[2J"):
            assert main(at, "show", ALPHA, id) == (1, "", f"factory: project-alpha has no knowledge node {id!r}\n")
        edit(at, "INV-0008.md", "x")
        code, out, err = main(at, "show", ALPHA, "INV-0007")
        assert (code, out) == (1, "") and err.startswith("factory: nodes/INV-0008.md: no header")
        for args in (("show", ALPHA), ("show", ALPHA, "INV-0007", "x"), ("show",)):
            assert main(at, *args)[0] == 2
        assert not rows(at)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
