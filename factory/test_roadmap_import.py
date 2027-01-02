"""Checks `factory roadmap <project> import <markdown file>`: the first table under `## Feature register` becomes a new
roadmap.json, written once through the edit path with one roadmap.edits.jsonl line, and each refusal writes nothing.

Run from anywhere: python factory/test_roadmap_import.py
Needs Python only. `gh` is a stand-in that is never called; no GitHub access and no model calls.
"""

import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_roadmap_edit import KEYS, NO_REPLACE, edits  # noqa: E402
from test_roadmap_sync import Home  # noqa: E402

TABLE = """\
| RM | Old ID | Phase | Feature | Status | Evidence |
|---|---|---|---|---|---|
"""

# One row per status and per evidence value, and the row shapes the real register has. RM-TBD is on line 16.
FIXTURE = """\
# Build plan

Some prose.

## Feature register

Statuses: planned, proposed, in progress, blocked, implemented, verified, released, unscheduled.

""" + TABLE + """\
| RM-001 | R1.1 | P1 | Plain planned | Planned | — |
| RM-002 | — | P2 | Proposed thing | Proposed | documented |
| **RM-003** | — | **P3** | In flight | In progress (slices 1 to 2) | stand-in tested (fixture) |
| RM-004 | R2.4 | P1/P2 | Spans two phases | Blocked | — |
| RM-005 | — | P1 | [Linked](https://example.test/a) `code` **bold** | Implemented (by hand) | real-project verified |
| RM-TBD | — | Later | No number yet | Proposed | — |
| RM-006 | — | P4 | Verified one | VERIFIED | release gate met (v1.0 tag) |
| RM-007 | — | P5 | Released one | released | release gate met |
| RM-008 | | P2 | Unscheduled one | Unscheduled | — |

## Next section
"""

EXPECTED = """\
{
  "version": 1,
  "stages": [
    "P1",
    "P2",
    "P3",
    "P4",
    "P5"
  ],
  "current_stage": "P1",
  "scoring": {
    "value": 1,
    "confidence": 1,
    "effort": 1
  },
  "items": [
    {
      "id": "RM-001",
      "title": "Plain planned",
      "stage": "P1",
      "value": 3,
      "confidence": 0.5,
      "effort": 5,
      "depends_on": [],
      "blocker": false,
      "pinned": false,
      "never_queue": false,
      "source": "import",
      "closed": null,
      "evidence": [],
      "notes": "old id: R1.1"
    },
    {
      "id": "RM-002",
      "title": "Proposed thing",
      "stage": "P2",
      "value": 3,
      "confidence": 0.5,
      "effort": 5,
      "depends_on": [],
      "blocker": false,
      "pinned": false,
      "never_queue": false,
      "source": "import",
      "closed": null,
      "evidence": [],
      "notes": ""
    },
    {
      "id": "RM-003",
      "title": "In flight",
      "stage": "P3",
      "value": 3,
      "confidence": 0.5,
      "effort": 5,
      "depends_on": [],
      "blocker": false,
      "pinned": false,
      "never_queue": false,
      "source": "import",
      "closed": null,
      "evidence": [],
      "notes": ""
    },
    {
      "id": "RM-004",
      "title": "Spans two phases",
      "stage": "P1",
      "value": 3,
      "confidence": 0.5,
      "effort": 5,
      "depends_on": [],
      "blocker": false,
      "pinned": false,
      "never_queue": false,
      "source": "import",
      "closed": null,
      "evidence": [],
      "notes": "old id: R2.4"
    },
    {
      "id": "RM-005",
      "title": "[Linked](https://example.test/a) `code` **bold**",
      "stage": "P1",
      "value": 3,
      "confidence": 0.5,
      "effort": 5,
      "depends_on": [],
      "blocker": false,
      "pinned": false,
      "never_queue": false,
      "source": "import",
      "closed": {
        "as": "done"
      },
      "evidence": [
        {
          "level": "real-project verified",
          "ref": "build-plan register"
        }
      ],
      "notes": ""
    },
    {
      "id": "RM-006",
      "title": "Verified one",
      "stage": "P4",
      "value": 3,
      "confidence": 0.5,
      "effort": 5,
      "depends_on": [],
      "blocker": false,
      "pinned": false,
      "never_queue": false,
      "source": "import",
      "closed": {
        "as": "done"
      },
      "evidence": [
        {
          "level": "release gate met",
          "ref": "build-plan register"
        }
      ],
      "notes": ""
    },
    {
      "id": "RM-007",
      "title": "Released one",
      "stage": "P5",
      "value": 3,
      "confidence": 0.5,
      "effort": 5,
      "depends_on": [],
      "blocker": false,
      "pinned": false,
      "never_queue": false,
      "source": "import",
      "closed": {
        "as": "done"
      },
      "evidence": [
        {
          "level": "release gate met",
          "ref": "build-plan register"
        }
      ],
      "notes": ""
    },
    {
      "id": "RM-008",
      "title": "Unscheduled one",
      "stage": "P2",
      "value": 3,
      "confidence": 0.5,
      "effort": 5,
      "depends_on": [],
      "blocker": false,
      "pinned": false,
      "never_queue": false,
      "source": "import",
      "closed": null,
      "evidence": [],
      "notes": ""
    }
  ],
  "snapshot": "reference/build-plan.md"
}
"""


def markdown(text):
    path = Path(tempfile.mkdtemp()) / "plan.md"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def nothing_written(h):
    names = {p.name for p in h.conf.iterdir()}
    assert names <= {"config.json", "roadmap.lock"}, names


def imported(h, text):
    """Import text as a Markdown file: it must succeed and pass check. Returns the result and the items."""
    res = h.run("import", str(markdown(text)))
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    check = h.run("check")
    assert check.returncode == 0 and check.stdout == f"ok: {h.conf / 'roadmap.json'}\n", check.stdout
    return res, json.loads((h.conf / "roadmap.json").read_text(encoding="utf-8"))["items"]


def test_the_fixture_imports_byte_for_byte():
    h = Home()
    res, _ = imported(h, FIXTURE)
    path = h.conf / "roadmap.json"
    assert path.read_bytes() == EXPECTED.encode("utf-8"), path.read_text(encoding="utf-8")
    assert res.stdout == ("skipped: line 16: RM-TBD has no number yet\n"
                          f"imported: {path}: 8 items\n"), res.stdout


def test_the_real_register_passes_check():
    h = Home()
    plan = HERE.parent / "reference" / "build-plan.md"
    res = h.run("import", str(plan))
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    check = h.run("check")
    assert check.returncode == 0 and check.stdout == f"ok: {h.conf / 'roadmap.json'}\n", check.stdout
    lines = plan.read_text(encoding="utf-8").splitlines()
    start = lines.index("## Feature register")
    rows = []
    for line in lines[start + 1:]:
        if rows and not line.startswith("|"):
            break
        if line.startswith("|"):
            rows.append(line)
    rows = rows[2:]
    tbd = [r for r in rows if r.split("|")[1].strip().replace("**", "") == "RM-TBD"]
    items = json.loads((h.conf / "roadmap.json").read_text(encoding="utf-8"))["items"]
    assert len(items) == len(rows) - len(tbd), (len(items), len(rows), len(tbd))
    found = {i["id"]: i for i in items}
    assert "RM-084" in found and found["RM-077"]["stage"] == "P1"


def test_a_second_import_refuses_and_changes_nothing():
    h = Home()
    imported(h, FIXTURE)
    path, log = h.conf / "roadmap.json", h.conf / "roadmap.edits.jsonl"
    before, logged = path.read_bytes(), log.read_bytes()
    res = h.run("import", str(markdown(FIXTURE)))
    assert res.returncode == 1, (res.returncode, res.stdout, res.stderr)
    assert res.stdout == f"roadmap: {path} exists; import runs once per project\n", res.stdout
    assert path.read_bytes() == before and log.read_bytes() == logged
    assert not (h.conf / "roadmap.runs.jsonl").exists()
    assert not [p for p in h.conf.iterdir() if p.name.endswith(".tmp")]


def test_the_fixture_shows_each_row_rule():
    _, items = imported(Home(), FIXTURE)
    found = {i["id"]: i for i in items}
    assert "RM-TBD" not in found and len(items) == 8
    assert found["RM-003"]["stage"] == "P3" and found["RM-004"]["stage"] == "P1"
    assert found["RM-005"]["closed"] == {"as": "done"} and found["RM-006"]["closed"] == {"as": "done"}
    assert found["RM-006"]["evidence"] == [{"level": "release gate met", "ref": "build-plan register"}]
    assert found["RM-001"]["notes"] == "old id: R1.1" and found["RM-002"]["notes"] == ""
    assert found["RM-005"]["title"] == "[Linked](https://example.test/a) `code` **bold**"
    assert all(i["closed"] is None for i in items if i["id"] in ("RM-001", "RM-002", "RM-003", "RM-004", "RM-008"))


def test_an_import_logs_exactly_one_edit_line():
    h = Home()
    res, items = imported(h, FIXTURE)
    path = h.conf / "roadmap.json"
    lines = edits(h)
    assert len(lines) == 1 and list(lines[0]) == KEYS, lines
    assert lines[0]["origin"] == "import" and lines[0]["command"] == "import" and lines[0]["id"] is None
    assert lines[0]["before_sha256"] == hashlib.sha256(b"").hexdigest()
    assert lines[0]["after_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert time.strptime(lines[0]["time"], "%Y-%m-%dT%H:%M:%SZ")
    assert res.stdout.endswith(f"imported: {path}: {len(items)} items\n"), res.stdout


def test_an_import_runs_no_gh_and_writes_no_other_file():
    h = Home()
    imported(h, FIXTURE)
    assert not (h.stand / "gh-calls.jsonl").exists()
    names = {p.name for p in h.conf.iterdir()}
    assert names == {"config.json", "roadmap.json", "roadmap.lock", "roadmap.edits.jsonl"}, names


def test_a_register_check_refuses_writes_nothing():
    h = Home()
    text = ("## Feature register\n\n" + TABLE + "| RM-001 | — | P1 | Good | Planned | — |\n"
            "| RMX | — | P1 | No digit | Planned | — |\n| RM-003 | — | P9 | Bad phase | Planned | — |\n")
    res = h.run("import", str(markdown(text)))
    assert res.returncode == 1, (res.returncode, res.stdout, res.stderr)
    lines = res.stdout.splitlines()
    assert len(lines) == 2 and lines[0].startswith("RMX: id:") and lines[1].startswith("RM-003: stage:"), lines
    nothing_written(h)


def refused(text=None, path=None):
    h = Home()
    res = h.run("import", str(path or markdown(text)))
    assert res.returncode == 1, (res.returncode, res.stdout, res.stderr)
    nothing_written(h)
    return res.stdout.splitlines()


def test_a_file_that_cannot_be_parsed_writes_nothing():
    missing = Path(tempfile.mkdtemp()) / "none.md"
    assert refused(path=missing) == [f"{missing}: cannot be read ({missing_error(missing)})"]
    path = markdown("# Plan\n\n" + TABLE + "| RM-001 | — | P1 | A | Planned | — |\n")
    assert refused(path=path) == [f"{path}: no ## Feature register heading"]
    path = markdown("## Feature register\n\nNo table yet.\n\n## Next\n\n" + TABLE)
    assert refused(path=path) == [f"{path}: no table under ## Feature register"]
    header, row = TABLE.splitlines()[0], "| RM-00{} | — | P1 | A | Planned | — |\n"
    for under in (row.format(1) + row.format(2), "|---|---|\n" + row.format(1), ""):  # no separator, a short one, nothing
        path = markdown(f"## Feature register\n\n{header}\n{under}")
        assert f"{path}: line 4: no separator row (|---|) under the header" in refused(path=path), under
    path = markdown("## Feature register\n\n| RM | Old ID | Feature | Status | Evidence |\n|---|---|---|---|---|\n"
                    "| RM-001 | — | A | Planned | — |\n")
    assert refused(path=path) == [f"{path}: line 3: the header has no Phase column"]
    path = markdown("## Feature register\n\n" + TABLE + "| RM-001 | — | P1 | A | Planned |\n"
                    "| RM-002 | — | P1 | B | Planned | — |\n| RM-003 | — | P1 | C | Planned | — | extra |\n")
    assert refused(path=path) == [f"{path}: line 5: 5 cells, the header has 6",
                                  f"{path}: line 7: 7 cells, the header has 6"]


def missing_error(path):
    try:
        path.read_text(encoding="utf-8")
    except OSError as e:
        return e


def test_only_the_first_table_under_the_heading_is_read():
    row = "| {} | — | P1 | Row | Planned | — |\n"
    text = (TABLE + row.format("RM-100") + "\n## Feature register\n\n" + TABLE + row.format("RM-001")
            + row.format("RM-002") + "\nMore prose.\n\n" + TABLE + row.format("RM-200") + "\n## Later\n\n" + TABLE
            + row.format("RM-300"))
    _, items = imported(Home(), text)
    assert [i["id"] for i in items] == ["RM-001", "RM-002"], items


def test_a_wrong_argument_list_prints_the_usage():
    for args in (("import",), ("import", "a.md", "b.md")):
        h = Home()
        res = h.run(*args)
        assert res.returncode == 1 and "Usage: roadmap check" in res.stderr, (res.returncode, res.stdout, res.stderr)
        assert {p.name for p in h.conf.iterdir()} == {"config.json"}


def test_an_import_that_cannot_write_the_roadmap_leaves_nothing():
    h = Home()
    (h.stand / "sitecustomize.py").write_text(NO_REPLACE, encoding="utf-8")
    res = h.run("import", str(markdown(FIXTURE)), PYTHONPATH=str(h.stand))
    assert res.returncode == 3 and "in use" in res.stderr, (res.returncode, res.stdout, res.stderr)
    assert "roadmap: unexpected error: PermissionError" in res.stderr, res.stderr
    assert not (h.conf / "roadmap.json").exists()
    assert (h.conf / "roadmap.edits.jsonl").read_bytes() == b""
    assert not [p for p in h.conf.iterdir() if p.name.endswith(".tmp")]


def test_an_edit_after_an_import_chains_its_log_line():
    h = Home()
    imported(h, FIXTURE)
    res = h.run("pin", "RM-001")
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    lines = edits(h)
    assert len(lines) == 2 and lines[1]["command"] == "pin", lines
    assert lines[1]["before_sha256"] == lines[0]["after_sha256"]


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok {name} ({time.monotonic() - start:.1f}s)")
