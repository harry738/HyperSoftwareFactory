"""RM-092: factory/bin/dagplan.py checks a plan.json a model wrote: its shape, ownership, order, limits and coverage.

Run from anywhere: python factory/test_dagplan.py. Pure: no network, gh, git or model.
"""

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import dagplan  # noqa: E402


def sample():
    """The design's example (reference/design/rm092-dag.md 4.3): a contract, two children and an integrate node."""
    return {"version": 1, "nodes": [
        {"id": "contract", "kind": "contract", "title": "Add the export interface and contract tests",
         "owns": ["src/export/types.ts", "src/export/contract.test.ts", "changelog.d/contract.md"],
         "acceptance": ["AC-1", "AC-2"], "brief": "The interface, its stubs and tests of its shape."},
        {"id": "csv", "kind": "child", "title": "CSV exporter", "owns": ["src/export/csv/**", "changelog.d/csv.md"],
         "after": ["contract"], "acceptance": ["AC-3"], "brief": "Write the CSV exporter."},
        {"id": "pdf", "kind": "child", "title": "PDF exporter", "owns": ["src/export/pdf/**", "changelog.d/pdf.md"],
         "after": ["contract"], "acceptance": ["AC-4"], "brief": "Write the PDF exporter."},
        {"id": "wire", "kind": "integrate", "title": "Register exporters and update docs",
         "owns": ["src/export/index.ts", "docs/export.md", "changelog.d/wire.md"], "after": ["csv", "pdf"],
         "acceptance": ["AC-5"], "brief": "Register both exporters."}]}


def refused(change, max_nodes=8):
    """The reasons after `change` edits the sample: called with the plan and its four nodes."""
    plan = copy.deepcopy(sample())
    change(plan, *plan["nodes"])
    return " | ".join(dagplan.problems(plan, max_nodes))


def test_the_design_example_passes_and_is_ordered():
    plan = sample()
    assert dagplan.problems(plan, 8) == []
    after = dagplan.edges(plan["nodes"])
    assert dagplan.order(after) == ["contract", "csv", "pdf", "wire"]
    assert dagplan.upstream(after, "wire") == {"contract", "csv", "pdf"} and dagplan.upstream(after, "contract") == set()
    plan["nodes"].reverse()  # the file's order is not the build order
    assert dagplan.problems(plan, 8) == []
    assert dagplan.order(dagplan.edges(plan["nodes"])) == ["contract", "pdf", "csv", "wire"]


def test_parse_reads_bytes_and_refuses_what_is_not_a_plan():
    assert dagplan.parse(json.dumps(sample()).encode()) == sample()
    for data, want in ((b"{", "not valid JSON"), (b"\xff\xfe", "not valid JSON"), (b"[" * 100_000, "not valid JSON"),
                       (b" " * (dagplan.PLAN_LIMIT + 1), "over the limit"), (None, "missing")):
        try:
            dagplan.parse(data)
            assert False, data[:9]
        except ValueError as e:
            assert want in str(e), e


def test_rule_1_version_and_unknown_keys():
    for version in (2, "1", True, None, 1.0):
        assert "plan: version" in refused(lambda p, *n: p.update(version=version)), version
    assert "plan: extra: unknown key" in refused(lambda p, *n: p.update(extra=1))
    assert "node csv: labels: unknown key" in refused(lambda p, a, b, *n: b.update(labels=["factory"]))
    for plan in ([], None, "x", {"version": 1}, {"version": 1, "nodes": {"a": 1}}, {"version": 1, "nodes": ["a", "b"]}):
        assert dagplan.problems(plan, 8), plan


def test_rule_2_ids_and_the_node_count():
    for bad in ("CSV", "1csv", "a" * 33, "a_b", "", "csv\n", None, 7, ["a"]):
        assert "node 2: id" in refused(lambda p, a, b, *n: b.update(id=bad)), bad
    assert "node csv: id: used twice" in refused(lambda p, a, b, c, d: c.update(id="csv"))
    assert "2 to 8 nodes" in refused(lambda p, *n: p.update(nodes=p["nodes"][:1]))
    assert "2 to 3 nodes" in refused(lambda p, *n: None, max_nodes=3)


def test_rule_3_one_contract_first_and_one_integrate_last():
    assert "exactly one contract" in refused(lambda p, a, *n: a.update(kind="child"))
    assert "exactly one contract" in refused(lambda p, a, b, *n: b.update(kind="contract"))
    assert "node csv: kind" in refused(lambda p, a, b, *n: b.update(kind="other"))
    assert "node csv: kind" in refused(lambda p, a, b, *n: b.update(kind=["child"]))
    assert "node csv: after: must come after the contract" in refused(lambda p, a, b, *n: b.update(after=[]))
    assert "node csv: after: must come after the contract" in refused(lambda p, a, b, *n: b.pop("after"))
    assert "node contract: after" in refused(lambda p, a, b, c, d: (a.update(after=["csv"]), b.update(after=[])))
    assert "node wire: after: must come after pdf" in refused(lambda p, a, b, c, d: d.update(after=["csv"]))
    assert "at most one integrate" in refused(lambda p, a, b, c, d: c.update(kind="integrate"))
    # through another node counts: pdf after csv, wire after pdf only
    assert not refused(lambda p, a, b, c, d: (c.update(after=["csv"]), d.update(after=["pdf"])))


def test_rule_4_edges_name_nodes_and_have_no_cycle():
    assert "node csv: after: nobody is not another node" in refused(lambda p, a, b, *n: b.update(after=["nobody"]))
    assert "node csv: after: csv is not another node" in refused(lambda p, a, b, *n: b.update(after=["contract", "csv"]))
    assert "node csv: after" in refused(lambda p, a, b, *n: b.update(after="contract"))
    assert "node csv: after" in refused(lambda p, a, b, *n: b.update(after=[["contract"]]))
    assert "node wire: after: csv is listed twice" in refused(lambda p, a, b, c, d: d.update(after=["csv", "pdf", "csv"]))
    cycle = refused(lambda p, a, b, c, d: (b.update(after=["contract", "pdf"]), c.update(after=["csv"])))
    assert "nodes csv, pdf, wire: after: the edges form a cycle" in cycle, cycle


def test_rule_5_path_grammar():
    for path in ("src/*/x.ts", "src/x?.ts", "src/[ab].ts", "**", "/**", "src/**/x", "src/**/**", "src/*",  # globs
                 "/etc/passwd", "../x", "src/../x", "src/./x", "./x", "src//x", "src/", "", ".", "src/..",
                 "src\\x.ts", "C:/x", "src/x.ts:stream", "src/x.ts.", "src/x /y", " src/x",  # Windows reads these as others
                 "src/\x00x", "src/x\n", "src/\x1b[2Jx", "src/\u202ex", "src/\ud800x", None, 7, ["a"]):
        why = refused(lambda p, a, b, *n: b.update(owns=[path]))
        assert "node csv: owns" in why, (path, why)
    for path in ("src/x.ts", "a", ".env.example", "src/a b/c.ts", "docs/r\u00e9sum\u00e9.md", "src/x/**", "a..b/c"):
        assert not refused(lambda p, a, b, *n: b.update(owns=[path])), path
    for owns in ([], "src/x", None, {}, [f"src/{i}" for i in range(dagplan.OWNS_LIMIT + 1)]):
        assert "node csv: owns" in refused(lambda p, a, b, *n: b.update(owns=owns)), owns


def test_rule_6_no_two_nodes_own_the_same_path():
    def both(one, two):
        return refused(lambda p, a, b, c, d: (b.update(owns=[one]), c.update(owns=[two])))
    for one, two in (("a/**", "a/b.ts"), ("Src/x", "src/x"), ("a/**", "a/**"), ("a/b/**", "A/**"), ("a/b.ts", "a/b.ts"),
                     ("a", "a/b.ts"), ("a", "a/**"),  # a file and a folder cannot both be `a`
                     ("stra\u00dfe/x", "STRASSE/x"), ("caf\u00e9/x", "cafe\u0301/x")):  # one path on some checkouts
        for x, y in ((one, two), (two, one)):
            why = both(x, y)
            assert f"node pdf: owns: {y} overlaps {x} of node csv" in why, (x, y, why)
    for one, two in (("a/**", "ab/c.ts"), ("a/b.ts", "a/b.tsx"), ("a/b/**", "a/c/**")):
        assert not both(one, two), (one, two)


def test_rule_9_title_and_brief():
    for title in ("", "  ", "x" * 121, "two\nlines", "bell\x07", "\u202eevil", "\ud800", None, 5):
        assert "node csv: title" in refused(lambda p, a, b, *n: b.update(title=title)), title
    for brief in ("", " \n", "x" * 4001, "esc\x1b[2J", "\u2066hidden", None, 5):
        assert "node csv: brief" in refused(lambda p, a, b, *n: b.update(brief=brief)), brief
    assert not refused(lambda p, a, b, *n: b.update(title="x" * 120, brief="a\n\tb\n" + "x" * 3990))


def test_every_reason_is_given_at_once():
    why = refused(lambda p, a, b, c, d: (b.update(title=""), c.update(owns=[]), d.pop("brief")))
    assert all(w in why for w in ("node csv: title", "node pdf: owns", "node wire: brief")), why


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
