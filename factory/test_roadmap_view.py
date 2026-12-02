"""Checks the rank, readiness and generated views of `factory roadmap`: `sync` stores each item's rank
and readiness in roadmap.status.json and writes ROADMAP.md; `view` prints ROADMAP.md and `view --table`
prints the snapshot table, with no network.

Run from anywhere: python factory/test_roadmap_view.py
Needs Python only. `gh` is a stand-in; no GitHub access and no model calls.
"""

import json
import os
import random
import subprocess
import sys
import time

from test_roadmap_sync import FACTORY, GREEN, Home, entry, issue, item, job, pr, roadmap


def it(id, **fields):
    return {**item(id), **fields}


def staged(*items, current="R2"):
    return {**roadmap(*items), "stages": ["R1", "R2", "R3"], "current_stage": current}


def ranked(doc):
    """The item IDs in rank order, after a sync."""
    out = Home(doc).sync()[1]
    return [i["id"] for i in sorted(out["items"], key=lambda i: i["rank"])]


def run_bytes(h, *args):
    """`factory roadmap project-alpha <args>`, its stdout as bytes."""
    full = {**os.environ, "FACTORY_HOME": str(h.root), "PYTHONDONTWRITEBYTECODE": "1",
            "FACTORY_GH": f"{sys.executable} {(h.stand / 'fake_gh.py').as_posix()}"}
    full.pop("FACTORY_PROJECT", None)
    return subprocess.run([sys.executable, str(FACTORY), "roadmap", "project-alpha", *args],
                          env=full, capture_output=True, timeout=60)


def view(h, *flags):
    res = run_bytes(h, "view", *flags)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    return res.stdout


# Rank, one test per step of the order
def test_rank_pinned_first():
    assert ranked(roadmap(it("R1.1", value=5), it("R1.2", value=1, pinned=True), it("R1.3", value=4, blocker=True))) \
        == ["R1.2", "R1.3", "R1.1"]


def test_rank_blockers_next():
    assert ranked(roadmap(it("R1.1", value=5), it("R1.2", value=1, blocker=True))) == ["R1.2", "R1.1"]


def test_rank_current_and_earlier_stages_are_one_group():
    doc = staged(it("R1.1", stage="R1", value=2), it("R1.2", stage="R2", value=4), it("R1.3", stage="R3", value=5),
                 it("R1.4", stage="R2", value=1))
    assert ranked(doc) == ["R1.2", "R1.1", "R1.4", "R1.3"]


def test_rank_later_stages_in_order_then_no_stage():
    doc = staged(it("R1.1", value=5), it("R1.2", stage="R3", value=4), it("R1.3", stage="R2", value=1),
                 it("R1.4", stage="R1", value=1), current="R1")
    assert ranked(doc) == ["R1.4", "R1.3", "R1.2", "R1.1"]


def test_rank_score_highest_first():
    assert ranked(roadmap(it("R1.1", value=2), it("R1.2", value=4), it("R1.3", value=3, confidence=0.5))) \
        == ["R1.2", "R1.1", "R1.3"]


def test_rank_tie_lower_effort_first():
    # Both score 1: 2 x 1 / 2 and 1 x 1 / 1.
    assert ranked(roadmap(it("R1.1", value=2, effort=2), it("R1.2", value=1, effort=1))) == ["R1.2", "R1.1"]


def test_rank_tie_then_id():
    assert ranked(roadmap(it("R1.3"), it("R1.1"), it("R1.2"))) == ["R1.1", "R1.2", "R1.3"]
    assert ranked(roadmap(it("R1.10"), it("R1.9"), it("R2.1"))) == ["R1.9", "R1.10", "R2.1"]  # numbers, not text


# Score
def weighted(value=1, confidence=1, effort=1, *items):
    return {**roadmap(*items), "scoring": {"value": value, "confidence": confidence, "effort": effort}}


def test_score_weights():
    a, b = it("R1.1", value=4, effort=2), it("R1.2", value=2, effort=1)  # 2 and 2 by default, then effort
    assert ranked(weighted(1, 1, 1, a, b)) == ["R1.2", "R1.1"]
    assert ranked(weighted(2, 1, 1, a, b)) == ["R1.1", "R1.2"]  # 8 against 4
    assert ranked(weighted(1, 1, 0.5, a, b)) == ["R1.1", "R1.2"]


def test_zero_weight_removes_effort():
    a, b = it("R1.1", value=5, effort=13), it("R1.2", value=4, effort=1)
    assert ranked(weighted(1, 1, 1, a, b)) == ["R1.2", "R1.1"]
    assert ranked(weighted(1, 1, 0, a, b)) == ["R1.1", "R1.2"]


def test_zero_weight_removes_confidence():
    a, b = it("R1.1", value=5, confidence=0), it("R1.2", value=1, confidence=1)
    assert ranked(weighted(1, 1, 1, a, b)) == ["R1.2", "R1.1"]
    assert ranked(weighted(1, 0, 1, a, b)) == ["R1.1", "R1.2"]


def test_zero_weight_removes_value():
    a, b = it("R1.1", value=5, confidence=0.5), it("R1.2", value=1, confidence=1)
    assert ranked(weighted(1, 1, 1, a, b)) == ["R1.1", "R1.2"]
    assert ranked(weighted(0, 1, 1, a, b)) == ["R1.2", "R1.1"]


def test_no_score_is_stored():
    h = Home(roadmap(it("R1.1"), it("R1.2", value=5)))
    before = (h.conf / "roadmap.json").read_bytes()
    out = h.sync()[1]
    assert (h.conf / "roadmap.json").read_bytes() == before
    assert all("score" not in e for e in out["items"]), out
    assert [(e["id"], e["rank"]) for e in out["items"]] == [("R1.1", 2), ("R1.2", 1)], out


# Ready
def test_ready():
    doc = roadmap(it("D1", closed={"as": "done"}), it("D2"),
                  it("D3", closed={"as": "done"}, evidence=[{"level": "real-project verified", "ref": "x"}]),
                  it("D4", closed={"as": "superseded", "reason": "by D1"}),
                  it("A1", depends_on=["D1", "D3"]), it("A2", depends_on=["D1", "D2"]), it("A3", never_queue=True),
                  it("A4", depends_on=["D4"]))
    out = Home(doc).sync()[1]
    assert {e["id"]: e["ready"] for e in out["items"]} == {
        "D1": False, "D2": True, "D3": False, "D4": False, "A1": True, "A2": False, "A3": False, "A4": False}, out


def test_roadmap_md_lists_ready_items_first():
    h = Home(roadmap(it("R1.1", pinned=True, never_queue=True), it("R1.2", value=1)))
    out = h.sync()[1]
    assert entry(out, "R1.1")["rank"] == 1 and not entry(out, "R1.1")["ready"], out
    text = (h.conf / "ROADMAP.md").read_text(encoding="utf-8")
    assert text.index("## Ready") < text.index("| 2 | R1.2 |") < text.index("## Not ready") < text.index("| 1 | R1.1 |"), text
    table = view(h, "--table").decode("utf-8")
    assert table.index("| 2 | R1.2 |") < table.index("| 1 | R1.1 |"), table


# Determinism
def shuffled_home(seed):
    issues = [issue(12, "Thing (R1.1) é"), issue(14, "Tidy | up"), issue(15, "Odd (R9.9)"), issue(16, "More (R1.2)"),
              issue(17, "Also (R1.1)", "CLOSED"), issue(18, "Note (follow-up)")]
    prs = [pr(30, "MERGED", closes=[12], checks=GREEN), pr(31, closes=[16]), pr(32, "CLOSED", closes=[17])]
    rng = random.Random(seed)
    rng.shuffle(issues), rng.shuffle(prs)
    doc = staged(it("R1.1", stage="R1"), it("R1.2", stage="R3", closed={"as": "done"}), it("R1.3", depends_on=["R1.2"]),
                 current="R1")
    return Home(doc, issues, prs, jobs=[job("004-thing", 12, pr_number=30), job("005-more", 16, pr_number=31)])


def test_same_inputs_give_the_same_bytes_whatever_the_row_order():
    a, b = shuffled_home(1), shuffled_home(2)
    assert json.loads((a.stand / "gh-state.json").read_text()) != json.loads((b.stand / "gh-state.json").read_text())
    a.sync()
    time.sleep(1.1)
    b.sync()
    for name in ("roadmap.status.json", "ROADMAP.md"):
        first = (a.conf / name).read_bytes()
        assert first == (b.conf / name).read_bytes(), name
        assert b"\r" not in first and first.endswith(b"\n"), name
    assert view(a) == view(b) == (a.conf / "ROADMAP.md").read_bytes()
    assert view(a, "--table") == view(b, "--table")
    assert b"\r" not in view(a, "--table")


# ROADMAP.md contents
def test_roadmap_md_contents():
    doc = staged(it("R1.1", title="First | thing", stage="R1"),
                 it("R1.2", title="Second", closed={"as": "done"},
                    evidence=[{"level": "real-project verified", "ref": "your-org/project-alpha#9"}]),
                 current="R1")
    h = Home(doc, issues=[issue(12, "Do it (R1.1)"), issue(13, "Done (R1.2)", "CLOSED"), issue(14, "Tidy up"),
                          issue(15, "Odd (R9.9)")],
             prs=[pr(30, closes=[12]), pr(31, "MERGED", closes=[13], checks=GREEN)])
    h.sync()
    assert (h.conf / "ROADMAP.md").read_text(encoding="utf-8") == """\
# Roadmap

Generated by `factory roadmap sync` from roadmap.json and roadmap.status.json. Do not edit it.

## Ready

| Rank | ID | Title | Stage | Status | Evidence | Issues | PRs |
|---|---|---|---|---|---|---|---|
| 1 | R1.1 | First \\| thing | R1 | in progress | none | #12 | #30 |

## Not ready

| Rank | ID | Title | Stage | Status | Evidence | Issues | PRs |
|---|---|---|---|---|---|---|---|
| 2 | R1.2 | Second | - | verified | stand-in tested, real-project verified | #13 | #31 |

## Unmapped issues

- #14 (OPEN) Tidy up

## Mismatches

- mismatch 4: issue #15 cites R9.9, which is not in the roadmap
"""
    assert view(h, "--table").decode("utf-8") == """\
| Rank | ID | Title | Stage | Status | Evidence | Ready |
|---|---|---|---|---|---|---|
| 1 | R1.1 | First \\| thing | R1 | in progress | none | yes |
| 2 | R1.2 | Second | - | verified | stand-in tested, real-project verified | no |
"""


def test_unmapped_titles_render_as_plain_text():
    # Anyone can open an issue, so its title must not add a link, an image, a tag or a terminal escape.
    h = Home(roadmap(it("R1.1")), issues=[issue(14, "See [here](https://x.test) <img src=x> `c` \x1b[31m*b*")])
    h.sync()
    text = (h.conf / "ROADMAP.md").read_text(encoding="utf-8")
    line = next(l for l in text.splitlines() if l.startswith("- #14"))
    assert line == "- #14 (OPEN) See \\[here\\](https://x.test) \\<img src=x\\> \\`c\\`  \\[31m\\*b\\*", line


def test_roadmap_md_empty_sections():
    h = Home(roadmap(it("R1.1", closed={"as": "done"})))
    h.sync()
    text = (h.conf / "ROADMAP.md").read_text(encoding="utf-8")
    assert "## Ready\n\nNone.\n\n## Not ready\n\n| Rank |" in text, text
    assert text.endswith("## Unmapped issues\n\nNone.\n\n## Mismatches\n\nNone.\n"), text


# view
def test_view_uses_no_network():
    h = Home(roadmap(it("R1.1")), issues=[issue(12, "Thing (R1.1)")])
    h.sync()
    before = len(h.calls())
    view(h), view(h, "--table")
    assert len(h.calls()) == before, h.calls()


def test_view_before_any_sync():
    h = Home(roadmap(it("R1.1")))
    for flags in ((), ("--table",)):
        res = run_bytes(h, "view", *flags)
        assert res.returncode == 1 and b"sync" in res.stdout, (flags, res.returncode, res.stdout, res.stderr)
    assert h.calls() == []


def test_view_table_refuses_a_status_file_behind_the_roadmap():
    h = Home(roadmap(it("R1.1")))
    h.sync()
    h.set_roadmap(roadmap(it("R1.1"), it("R1.2")))
    res = run_bytes(h, "view", "--table")
    assert res.returncode == 1 and b"sync" in res.stdout, (res.returncode, res.stdout)


# No writes on GitHub
def test_no_gh_call_writes():
    h = shuffled_home(3)
    h.sync()
    view(h), view(h, "--table")
    calls = h.calls()
    assert calls and all(c[:2] in (["issue", "list"], ["pr", "list"]) for c in calls), calls


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print("all passed")
