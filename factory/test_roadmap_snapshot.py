"""Checks mismatch 7 of `factory roadmap <project> sync`: the published snapshot of the roadmap table, a
file in the project's repo named by `snapshot` in roadmap.json, read from the engine's clone at
origin/<base> and compared with what `view --table` prints now. The sync never writes to the repo.

Run from anywhere: python factory/test_roadmap_snapshot.py
Needs Python and git. `gh` is a stand-in and the repo is a local one; no GitHub access and no model calls.
"""

import json
import subprocess
import time

from test_roadmap_sync import Home, issue, item, roadmap, snapshot

START, END = "<!-- roadmap snapshot: start -->", "<!-- roadmap snapshot: end -->"
PLAN = "reference/plan.md"


def git(repo, *args):
    res = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    assert res.returncode == 0, (args, res.stdout, res.stderr)
    return res.stdout


class Repo:
    """A Home whose repo folder is a local git repo, with origin/main pointing at its last commit."""

    def __init__(self, doc, **kw):
        self.h = Home(doc, **kw)
        self.repo = self.h.root / "work" / "project-alpha" / "repo"
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "test@example.test")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "core.autocrlf", "false")
        (self.repo / "README.md").write_text("Project alpha.\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "start")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def publish(self, text, path=PLAN):
        """Commit the file and move origin/main to it, as a merged PR would."""
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text.encode("utf-8"))
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "publish")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def table(self):
        """What `view --table` prints now, after a sync."""
        res = self.h.run("view", "--table")
        assert res.returncode == 0, (res.stdout, res.stderr)
        return res.stdout

    def set_snapshot(self, doc, path=PLAN):
        self.h.set_roadmap({**doc, "snapshot": path})


def doc():
    return roadmap(item("R1.1"), item("R1.2", {"as": "done"}))


def page(table, date="Snapshot of 2026-12-01, printed by `factory roadmap view --table`."):
    return f"# Plan\n\nIntro.\n\n{START}\n{date}\n\n{table}{END}\n\nAfter the table.\n"


def published(**kw):
    """A repo whose plan carries the table the sync generates now, with roadmap.json naming it."""
    r = Repo(doc(), **kw)
    r.h.sync()
    r.publish(page(r.table()))
    r.set_snapshot(doc())
    return r


def sevens(out):
    return [m for m in out["mismatches"] if m["kind"] == 7]


def test_equal_table_is_no_mismatch_7():
    r = published(issues=[issue(12, "Thing (R1.1)")])
    res, out = r.h.sync()
    assert sevens(out) == [] and out["mismatch_counts"]["7"] == 0, out
    assert out["mismatch_counts"]["total"] == 0, out


def test_one_changed_row_is_mismatch_7_and_counted():
    r = published()
    r.publish(page(r.table().replace("| R1.1 | Item R1.1 |", "| R1.1 | Item R1.1 renamed |")))
    res, out = r.h.sync()
    assert out["mismatches"] == [{"kind": 7, "file": PLAN, "reason": (
        "is stale: the published table differs from what view --table prints now, from line 5 between "
        "the markers")}], out
    assert out["mismatch_counts"]["7"] == 1 and out["mismatch_counts"]["total"] == 1, out
    assert f"mismatch 7: {PLAN} is stale: the published table differs" in res.stdout, res.stdout
    assert "mismatch 7: " in (r.h.conf / "ROADMAP.md").read_text(encoding="utf-8")
    assert r.h.runs()[-1]["mismatches"]["7"] == 1, r.h.runs()


def test_status_change_makes_the_published_table_stale():
    r = published()
    r.h.set_gh([issue(12, "Thing (R1.1)")])  # R1.1 goes from planned to in progress
    out = r.h.sync()[1]
    assert [m["reason"].split(":")[0] for m in sevens(out)] == ["is stale"], out


def test_missing_file_is_mismatch_7():
    r = Repo(doc())
    r.set_snapshot(doc(), "reference/none.md")
    out = r.h.sync()[1]
    [m] = sevens(out)
    assert m["file"] == "reference/none.md" and m["reason"].startswith("cannot be read at origin/main"), m
    assert out["mismatch_counts"]["7"] == 1, out


def test_file_not_on_the_base_branch_is_mismatch_7():
    r = Repo(doc())
    r.h.sync()
    (r.repo / PLAN).parent.mkdir(parents=True)
    (r.repo / PLAN).write_text(page(r.table()))  # in the working tree only, not on origin/main
    r.set_snapshot(doc())
    [m] = sevens(r.h.sync()[1])
    assert m["reason"].startswith("cannot be read at origin/main"), m


def test_marker_problems_are_mismatch_7_with_the_reason():
    r = published()
    table = r.table()
    cases = [
        (f"# Plan\n\n{table}", "has no snapshot markers"),
        (f"{START}\nSnapshot of 2026-12-01.\n\n{table}", "does not have a start marker followed by an end marker"),
        (f"{END}\nSnapshot of 2026-12-01.\n\n{table}{START}\n",
         "does not have a start marker followed by an end marker"),
        (page(table) + page(table), "has more than one pair of snapshot markers"),
        (page(table) + f"{START}\n", "has more than one pair of snapshot markers"),
    ]
    for text, reason in cases:
        r.publish(text)
        out = r.h.sync()[1]
        assert out["mismatches"] == [{"kind": 7, "file": PLAN, "reason": reason}], (text, out)
        assert out["mismatch_counts"]["7"] == 1, out


def test_the_date_line_is_ignored_and_nothing_else():
    r = published()
    table = r.table()
    r.publish(page(table, date="Snapshot of 2027-03-04, printed by hand."))
    assert sevens(r.h.sync()[1]) == []
    stale = [
        page(table).replace(f"Intro.\n\n{START}\n", f"Intro.\n\n{START}\n\n"),  # an extra empty line
        page(table).replace(".\n\n|", ".\n|"),  # no empty line after the date line
        page(table).replace(f"{END}", f"\n{END}"),  # an empty line after the table
        page(table).replace("| R1.2 |", "|  R1.2 |"),  # one space
        page(table).replace("| yes |", "| no |", 1),  # one cell
        page(""),  # no table at all
    ]
    for text in stale:
        assert text != page(table)
        r.publish(text)
        assert [m["reason"].split(":")[0] for m in sevens(r.h.sync()[1])] == ["is stale"], text
    r.publish(page(table))  # the text outside the markers is not compared
    r.publish(page(table).replace("Intro.", "Another intro.").replace("After the table.", "Other text."))
    assert sevens(r.h.sync()[1]) == []


def test_no_snapshot_field_reads_nothing_from_the_repo():
    r = Repo(doc())
    r.h.sync()
    r.publish(page("| stale |\n"))  # a published table that would be stale
    out = r.h.sync()[1]
    assert sevens(out) == [] and out["mismatch_counts"]["7"] == 0, out
    git(r.repo, "update-ref", "-d", "refs/remotes/origin/main")
    (r.repo / ".git" / "HEAD").write_text("not a ref\n")  # any git read in this folder now fails
    out = r.h.sync()[1]
    assert sevens(out) == [] and out["mismatch_counts"]["total"] == 0, out


def test_the_sync_never_writes_to_the_repo():
    for stale in (False, True):
        r = published()
        if stale:
            r.publish(page("| stale |\n"))
        status = git(r.repo, "status", "--porcelain")  # may refresh the index, so before the snapshot
        before = snapshot(r.repo)
        out = r.h.sync()[1]
        assert len(sevens(out)) == int(stale), out
        assert snapshot(r.repo) == before, stale
        assert git(r.repo, "status", "--porcelain") == status


def test_reads_the_base_branch_from_config():
    r = published()
    (r.h.conf / "config.json").write_text(json.dumps({"base_branch": "trunk"}))
    [m] = sevens(r.h.sync()[1])
    assert m["reason"].startswith("cannot be read at origin/trunk"), m
    git(r.repo, "update-ref", "refs/remotes/origin/trunk", "HEAD")
    assert sevens(r.h.sync()[1]) == []


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print("all passed")
