"""RM-066, multi-lab design slice 9b: council_report.report() is council.report() with nothing counted for the council
that the records do not show. Each case that must not count is first shown counted by council.report(), then not by
council_report.

Run from anywhere: python factory/test_council_report.py
Fixture job folders only. No factory command, no model, no network.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import council  # noqa: E402
import council_report  # noqa: E402

NOW = "2026-03-30T00:00:00Z"
SEATS = ("architect", "risk", "product")


class Jobs:
    """A project's jobs folder: each job's council records, feedback and rejection files, and events.jsonl, written as
    run and job write them."""

    def __init__(self, tmp):
        self.path, self.rows = Path(tmp), []

    def row(self, at, job, old, new, rnd=1, **extra):
        self.rows.append({"at": at, "job": job, "from": old, "to": new, "round": rnd, **extra})

    def council(self, job, at, positions, rnd=1, record=True):
        """One council that sat at `at` and handed the job on; record False leaves no record.json behind."""
        d = self.path / job / "council" / f"round-{rnd}"
        d.mkdir(parents=True)
        self.rows.append({"at": at, "job": job, "type": "council", "event": "start", "round": rnd})
        counts = {p: positions.count(p) for p in council.POSITIONS}
        top = max(counts, key=counts.get)  # as run tallies: no majority, or a seat without an answer, is ESCALATE
        tally = "ESCALATE" if "INVALID" in positions or counts[top] * 2 <= len(positions) else top
        if record:
            (d / "record.json").write_text(json.dumps({
                "job": job, "round": rnd, "started": at, "skipped": None, "tally": {"position": tally},
                "seats": {s: {"r2": {"position": p}} for s, p in zip(SEATS, positions)}}))
        self.row(at, job, "council", "needs-human", rnd)

    def feedback(self, job, at, rnd=2):
        f = self.path / job / "feedback-1.md"
        f.write_text("# Feedback 1\n\nFrom @operator after the job stopped for a person.\n\nfix it\n")
        os.utime(f, (council._at(at).timestamp(),) * 2)
        self.row(at, job, "needs-human", "build", rnd)

    def reject(self, job, at, by="@operator"):
        if by:
            (self.path / job / "rejection.md").write_text(f"REJECTED\n\nBy {by} while the job was needs-human.\n\nno\n")
        self.row(at, job, "needs-human", "rejected")

    def reports(self, **kw):
        """(council.report's answer, council_report's) for the same folder."""
        (self.path / "events.jsonl").write_text("".join(json.dumps(r) + "\n" for r in self.rows))
        args = {"decision_days": 14, "now": NOW, **kw}
        return council.report(self.path, **args), council_report.report(self.path, **args)


def jobs(test):
    def run():
        with tempfile.TemporaryDirectory() as tmp:
            test(Jobs(tmp))
    run.__name__ = test.__name__
    return run


def outcomes(rep):
    return {(c["job"], c["round"]): c["outcome"] for c in rep["councils"]}


MERGE, REWRITE, ESCALATE = (["MERGE"] * 3, ["REWRITE"] * 3, ["ESCALATE"] * 3)


@jobs
def test_the_design_table_reads_as_before(j):
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    j.row("2026-03-01T02:00:00Z", "a", "needs-human", "merged")
    j.council("b", "2026-03-02T00:00:00Z", REWRITE)  # feedback, then a merge
    j.feedback("b", "2026-03-02T02:00:00Z")
    j.row("2026-03-02T03:00:00Z", "b", "approve", "merged", 2)
    j.council("c", "2026-03-03T00:00:00Z", ESCALATE)
    j.reject("c", "2026-03-03T02:00:00Z")
    j.council("d", "2026-03-04T00:00:00Z", MERGE)  # merged 16 days on: no decision in time
    j.row("2026-03-20T02:00:00Z", "d", "needs-human", "merged")
    old, new = j.reports()
    assert outcomes(new) == outcomes(old) == {("a", 1): "MERGE", ("b", 1): "REWRITE", ("c", 1): "ESCALATE",
                                              ("d", 1): "undecided"}, outcomes(new)
    for key in ("last", "decision_days", "decided", "undecided", "skipped", "tally", "seats"):
        assert new[key] == old[key], (key, new[key], old[key])
    assert new["tally"] == {"agree": 3, "of": 3} and (new["lost"], new["factory"], new["open"]) == (0, 0, 0), new
    assert new["tally_without_closed"] == {"agree": 2, "of": 2}, new  # open question 9, read the other way


@jobs
def test_a_merge_the_factory_made_is_not_the_operators(j):
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    j.row("2026-03-01T02:00:00Z", "a", "merging", "merged", 2)  # after CI feedback, merged unattended
    old, new = j.reports()
    assert outcomes(old) == {("a", 1): "MERGE"} and old["tally"] == {"agree": 1, "of": 1}
    assert outcomes(new) == {("a", 1): "factory"} and new["tally"] == {"agree": 0, "of": 0} and new["factory"] == 1, new


@jobs
def test_a_job_the_factory_closed_is_not_the_operators(j):
    for job, by in (("a", "the factory"), ("b", None)):  # superseded elsewhere; no rejection.md to say who
        j.council(job, "2026-03-01T00:00:00Z", ESCALATE)
        j.reject(job, "2026-03-01T02:00:00Z", by)
    old, new = j.reports()
    assert old["tally"] == {"agree": 2, "of": 2}
    assert set(outcomes(new).values()) == {"factory"} and new["tally"] == {"agree": 0, "of": 0}, new


@jobs
def test_escalate_by_default_agrees_with_nobody(j):
    """run tallies ESCALATE when a seat gives no answer or no position has a majority. A job the operator then closed
    would score a council that said nothing as right."""
    for job, positions in (("invalid", ["MERGE", "MERGE", "INVALID"]), ("tie", ["MERGE", "REWRITE", "ESCALATE"]),
                           ("empty", ["INVALID"] * 3)):
        j.council(job, "2026-03-01T00:00:00Z", positions)
        j.reject(job, "2026-03-01T02:00:00Z")
    j.council("said", "2026-03-02T00:00:00Z", ["ESCALATE", "ESCALATE", "MERGE"])
    j.reject("said", "2026-03-02T02:00:00Z")
    old, new = j.reports()
    assert old["tally"] == {"agree": 4, "of": 4}
    assert new["tally"] == {"agree": 1, "of": 4}, new["tally"]
    assert new["seats"] == old["seats"]


@jobs
def test_a_lost_record_counts_against_the_council(j):
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    j.row("2026-03-01T02:00:00Z", "a", "needs-human", "merged")
    j.council("gone", "2026-03-02T00:00:00Z", MERGE, record=False)
    j.row("2026-03-02T02:00:00Z", "gone", "needs-human", "merged")
    j.council("torn", "2026-03-03T00:00:00Z", MERGE)
    (j.path / "torn" / "council" / "round-1" / "record.json").write_text('{"job": "torn", "round"')
    j.row("2026-03-03T02:00:00Z", "torn", "needs-human", "merged")
    old, new = j.reports()
    assert len(old["councils"]) == 1 and old["tally"] == {"agree": 1, "of": 1}  # as if they had never sat
    assert outcomes(new) == {("a", 1): "MERGE", ("gone", 1): "MERGE", ("torn", 1): "MERGE"}, new
    assert new["lost"] == 2 and new["tally"] == {"agree": 1, "of": 3}, new
    assert [c.get("lost", False) for c in new["councils"]] == [False, True, True]


@jobs
def test_a_row_with_no_readable_time_is_passed_over(j):
    for at in (None, "junk", 5):
        j.rows.append({"at": at, "job": "gone", "type": "council", "event": "start", "round": 1})
    j.council("gone", "2026-03-02T00:00:00Z", MERGE, record=False)
    j.row("2026-03-02T02:00:00Z", "gone", "needs-human", "merged")
    _, new = j.reports()
    assert new["lost"] == 1 and new["tally"] == {"agree": 0, "of": 1}, new


@jobs
def test_what_is_not_a_lost_record(j):
    j.rows.append({"at": "2026-03-01T00:00:00Z", "job": "sitting", "type": "council", "event": "start", "round": 1})
    j.row("2026-02-01T00:00:00Z", "older", "council", "needs-human")  # the slot before RM-066, which held no council
    j.rows.append({"at": "2026-03-01T00:00:00Z", "job": "skip", "type": "council", "event": "skip", "round": 1})
    j.row("2026-03-01T00:00:01Z", "skip", "council", "needs-human")
    _, new = j.reports()
    assert new["councils"] == [] and new["lost"] == 0, new


@jobs
def test_a_council_still_in_its_window_is_open_not_undecided(j):
    j.council("late", "2026-03-10T00:00:00Z", MERGE)
    j.council("new", "2026-03-20T00:00:00Z", MERGE)
    old, new = j.reports()
    assert old["undecided"] == 2
    assert outcomes(new) == {("late", 1): "undecided", ("new", 1): "open"}
    assert (new["undecided"], new["open"], new["decided"]) == (1, 1, 0), new


@jobs
def test_feedback_nobody_signed_is_undecided(j):
    j.council("a", "2026-03-20T00:00:00Z", MERGE)
    j.row("2026-03-20T02:00:00Z", "a", "needs-human", "build", 2)  # no feedback-<k>.md to say whose it was
    j.row("2026-03-20T03:00:00Z", "a", "needs-human", "merged", 2)
    _, new = j.reports()
    assert outcomes(new) == {("a", 1): "undecided"}, new


@jobs
def test_last_n_counts_the_most_recent_and_lost_ones_too(j):
    for day in (1, 2, 3):
        j.council(f"j{day}", f"2026-03-0{day}T00:00:00Z", MERGE, record=day != 3)
        j.row(f"2026-03-0{day}T02:00:00Z", f"j{day}", "needs-human", "merged")
    _, new = j.reports(last=2)
    assert new["decided"] == 2 and new["tally"] == {"agree": 1, "of": 2} and new["seats"]["risk"]["of"] == 1, new


@jobs
def test_an_empty_folder_and_bad_days(j):
    _, new = j.reports()
    assert new["councils"] == [] and new["tally"] == {"agree": 0, "of": 0}
    for days in (0, -1, True, "14", None):
        try:
            council_report.report(j.path, decision_days=days, now=NOW)
        except ValueError:
            continue
        raise AssertionError(f"{days!r} was accepted")


@jobs
def test_the_text_says_what_was_not_counted(j):
    j.council("a", "2026-03-01T00:00:00Z", MERGE, record=False)
    j.row("2026-03-01T02:00:00Z", "a", "needs-human", "merged")
    j.council("b", "2026-03-02T00:00:00Z", MERGE)
    j.row("2026-03-02T02:00:00Z", "b", "merging", "merged")
    text = council_report.text(j.reports()[1])
    assert "tally  0/1 (0%)" in text and "lost 1" in text and "factory 1" in text and "open 0" in text, text
    assert "a round 1  tally -  -> MERGE" in text, text


def command(home, *args):
    env = {**os.environ, "FACTORY_HOME": str(home)}
    return subprocess.run([sys.executable, str(BIN / "council_report.py"), *args], capture_output=True, text=True,
                          env=env, timeout=60)


def test_the_command_reads_only_and_refuses_what_it_does_not_know():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        (home / "projects" / "demo").mkdir(parents=True)
        (home / "config.json").write_text(json.dumps({"council": {"decision_days": 30}}))
        folder = home / "work" / "demo" / "jobs"
        folder.mkdir(parents=True)
        j = Jobs(folder)
        j.council("a", "2026-03-01T00:00:00Z", MERGE)
        j.row("2026-03-20T02:00:00Z", "a", "needs-human", "merged")  # 19 days on: inside the configured 30
        j.reports()
        before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
        res = command(home, "demo", "--last", "5", "--json")
        assert res.returncode == 0 and json.loads(res.stdout)["tally"] == {"agree": 1, "of": 1}, res.stdout + res.stderr
        res = command(home, "demo")
        assert res.returncode == 0 and "tally  1/1 (100%)" in res.stdout, res.stdout + res.stderr
        for args in ((), ("nope",), ("../demo",), ("demo", "--last", "0"), ("demo", "--write")):
            res = command(home, *args)
            assert res.returncode == 1 and res.stderr and not res.stdout, (args, res)
        (home / "config.json").write_text("[]")
        assert command(home, "demo").returncode == 1
        (home / "config.json").write_text(json.dumps({"council": {"decision_days": 30}}))
        assert {p: p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
