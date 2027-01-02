"""RM-066, multi-lab design slice 9b: council_report.report() maps what the operator did as the design's table does
(section 5.6), with nothing counted for the council that the records do not show, and survives a damaged row or record.
Each case that must not count is first shown counted by council.report(), then not by council_report.

Run from anywhere: python factory/test_council_report.py
Fixture job folders only. No factory command, no model, no network.
"""

import json
import os
import re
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
        self.path, self.rows, self.raw = Path(tmp), [], []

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

    def feedback(self, job, at, rnd=2,
                 text="# Feedback 1\n\nFrom @operator after the job stopped for a person.\n\nfix it\n"):
        f = self.path / job / "feedback-1.md"
        f.write_text(text)
        os.utime(f, (council._at(at).timestamp(),) * 2)
        self.row(at, job, "needs-human", "build", rnd)

    def reject(self, job, at, by="@operator", why="no"):
        if by:
            (self.path / job / "rejection.md").write_text(
                f"REJECTED\n\nBy {by} while the job was needs-human.\n\n{why}\n")
        self.row(at, job, "needs-human", "rejected")

    def merged_by_factory(self, job, at, rnd=1):
        """`job merge` notes the merge it made in job.json, for `job watch`."""
        (self.path / job / "job.json").write_text(json.dumps({"id": job, "stage": "merged", "watch": "green"}))
        self.row(at, job, "merging", "merged", rnd)

    def write(self):
        (self.path / "events.jsonl").write_text("".join(ln + "\n" for ln in [*map(json.dumps, self.rows), *self.raw]))

    def reports(self, **kw):
        """(council.report's answer, council_report's) for the same folder."""
        self.write()
        args = {"decision_days": 14, "now": NOW, **kw}
        return council.report(self.path, **args), council_report.report(self.path, **args)


def jobs(test):
    def run():
        with tempfile.TemporaryDirectory() as tmp:
            test(Jobs(tmp))
    run.__name__ = test.__name__
    return run


def closed(how):
    """What `job superseded` writes when it finds the issue closed."""
    return (f"Issue #7 was closed{how}, and this job has no open PR of its own. Its unmerged work, if any, is archived "
            "in the job's archive/ folder.")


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
def test_a_merge_on_github_counts_from_any_stage(j):
    """The table's second row. `job` saves the same row whichever stage it finds the PR merged in."""
    stages = ("needs-human", "build", "gate", "review", "approve", "merging")
    for stage in stages:
        j.council(stage, "2026-03-01T00:00:00Z", MERGE)
        (j.path / stage / "job.json").write_text(json.dumps({"id": stage, "stage": "merged"}))
        j.row("2026-03-01T02:00:00Z", stage, stage, "merged")
    _, new = j.reports()
    assert set(outcomes(new).values()) == {"MERGE"} and new["tally"] == {"agree": len(stages), "of": len(stages)}, new
    assert new["factory"] == 0, new


@jobs
def test_a_merge_the_factory_made_is_not_the_operators(j):
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    j.merged_by_factory("a", "2026-03-01T02:00:00Z", 2)  # after CI feedback, merged unattended
    old, new = j.reports()
    assert outcomes(old) == {("a", 1): "MERGE"} and old["tally"] == {"agree": 1, "of": 1}
    assert outcomes(new) == {("a", 1): "undecided"} and new["tally"] == {"agree": 0, "of": 0}, new
    assert new["factory"] == new["undecided"] == 1 and new["councils"][0]["factory"] is True, new


@jobs
def test_an_issue_closed_by_hand_is_the_operator_turning_the_job_down(j):
    j.council("a", "2026-03-01T00:00:00Z", ESCALATE)
    j.reject("a", "2026-03-01T02:00:00Z", "the factory", closed(" (GitHub reports no closing PR)"))
    _, new = j.reports()
    assert outcomes(new) == {("a", 1): "ESCALATE"} and new["tally"] == {"agree": 1, "of": 1}, new


@jobs
def test_a_job_another_pr_closed_is_not_the_operators(j):
    for job, by, why in (("a", "the factory", closed(" by PR #9")), ("b", None, ""),  # b: no rejection.md to say who
                         ("c", "the factory", "x"), ("d", "somebody", closed(" (GitHub reports no closing PR)"))):
        j.council(job, "2026-03-01T00:00:00Z", ESCALATE)
        j.reject(job, "2026-03-01T02:00:00Z", by, why)
    old, new = j.reports()
    assert old["tally"] == {"agree": 4, "of": 4}
    assert set(outcomes(new).values()) == {"undecided"} and new["tally"] == {"agree": 0, "of": 0}, new
    assert new["factory"] == 4, new


def test_job_still_writes_what_is_read_here():
    """The marks that tell the operator's decision from the factory's own are job's words, not this module's."""
    source = (BIN / "job").read_text(encoding="utf-8")
    for mark in ('job["watch"] = "pending"', "REJECTED\\n\\nBy @{operator()} while",
                 "REJECTED\\n\\nBy the factory while", "was closed", "(GitHub reports no closing PR)",
                 'save(advance(sync(job), "merged"))', "\\n\\nFrom {who or '@' + operator()} after the job stopped",
                 "\\n\\nFrom the factory: the pull request"):
        assert mark in source, mark
    signed = {f"From {who}" for who in re.findall(r'\bwho="([^"]*)"', source)}
    assert signed == {"From a review on the pull request", *council_report.FACTORY[:2]}, signed  # nobody else signs


@jobs
def test_a_merge_whose_maker_cannot_be_read_is_undecided(j):
    """job.json is the only evidence of who merged a job in `merging`: without it nobody is taken for the operator."""
    texts = (None, '{"id": "a", "watch": "gre', "", "[]", "5", '"watch"', "null", "{}",
             '{"id": "a", "stage": "merging"}', "[" * 100000)
    for i, text in enumerate(texts):
        j.council(f"j{i}", "2026-03-01T00:00:00Z", MERGE)
        if text is not None:
            (j.path / f"j{i}" / "job.json").write_text(text)
        j.row("2026-03-01T02:00:00Z", f"j{i}", "merging", "merged", 2)
    j.council("folder", "2026-03-01T00:00:00Z", MERGE)
    (j.path / "folder" / "job.json").mkdir()
    j.row("2026-03-01T02:00:00Z", "folder", "merging", "merged", 2)
    for i, old in enumerate((None, 5, ["merging"])):  # nor is a stage that cannot be read one a merge on GitHub was in
        j.council(f"from{i}", "2026-03-01T00:00:00Z", MERGE)
        j.row("2026-03-01T02:00:00Z", f"from{i}", old, "merged")
    _, new = j.reports()
    assert set(outcomes(new).values()) == {"undecided"} and new["tally"] == {"agree": 0, "of": 0}, new
    assert new["factory"] == 0, new  # not known to be the factory's either


@jobs
def test_feedback_whose_signature_cannot_be_read_is_undecided(j):
    """Passed over as CI's, a later merge would count as MERGE; were it a person's, the design's table says REWRITE."""
    unread = ("", "\n\n", "# Feedback 1\n\nplease fix the login\n", "# Feedback 1\n\nfrom @operator after\n",
              "# Feedback 1\n\nFrom somebody after the job stopped for a person.\n",
              "# Feedback 1\n\nFrom CI on the pu")
    known = {"From a review on the pull request after the job stopped for a person.": "REWRITE",
             "From CI on the pull request after the job stopped for a person.": "MERGE",
             "From the PR policy after the job stopped for a person.": "MERGE",
             "From the factory: the pull request conflicts with main.": "MERGE"}
    want = {}
    for i, (text, outcome) in enumerate([*((t, "undecided") for t in unread),
                                         *((f"# Feedback 1\n\n{line}\n\nfix it\n", o) for line, o in known.items())]):
        job = f"j{i}"
        j.council(job, "2026-03-01T00:00:00Z", MERGE)
        j.feedback(job, "2026-03-01T02:00:00Z", text=text)
        j.row("2026-03-01T03:00:00Z", job, "review", "merged", 2)
        want[job, 1] = outcome
    _, new = j.reports()
    assert outcomes(new) == want, new
    assert new["tally"] == {"agree": 3, "of": 4} and new["factory"] == 0, new


@jobs
def test_a_decision_made_before_a_council_is_not_its_outcome(j):
    j.council("a", "2026-03-01T00:00:00Z", REWRITE)
    j.feedback("a", "2026-03-01T02:00:00Z")
    j.council("a", "2026-03-02T00:00:00Z", MERGE, 2)
    j.row("2026-03-02T02:00:00Z", "a", "needs-human", "merged", 2)
    _, new = j.reports()
    assert outcomes(new) == {("a", 1): "REWRITE", ("a", 2): "MERGE"} and new["tally"] == {"agree": 2, "of": 2}, new


@jobs
def test_a_retry_is_not_feedback(j):
    """`job retry` goes back to build in the same round, and `job feedback` starts the next one."""
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    j.row("2026-03-01T02:00:00Z", "a", "needs-human", "build", 1)
    j.row("2026-03-01T03:00:00Z", "a", "needs-human", "merged", 1)
    _, new = j.reports()
    assert outcomes(new) == {("a", 1): "MERGE"} and new["tally"] == {"agree": 1, "of": 1}, new


@jobs
def test_feedback_then_the_factorys_own_merge_is_rewrite(j):
    j.council("a", "2026-03-01T00:00:00Z", REWRITE)
    j.feedback("a", "2026-03-01T02:00:00Z")
    j.merged_by_factory("a", "2026-03-01T03:00:00Z", 2)
    _, new = j.reports()
    assert outcomes(new) == {("a", 1): "REWRITE"} and new["tally"] == {"agree": 1, "of": 1}, new
    assert new["factory"] == 0, new


@jobs
def test_a_skipped_council_is_never_scored(j):
    d = j.path / "a" / "council" / "round-1"
    d.mkdir(parents=True)
    (d / "record.json").write_text(json.dumps({"job": "a", "round": 1, "started": "2026-03-01T00:00:00Z", "seats": {},
                                               "skipped": "the daily budget is spent", "tally": None}))
    j.row("2026-03-01T00:00:00Z", "a", "council", "needs-human")
    j.row("2026-03-01T02:00:00Z", "a", "needs-human", "merged")
    _, new = j.reports()
    assert outcomes(new) == {("a", 1): "skipped"} and new["tally"] == {"agree": 0, "of": 0}, new
    assert (new["skipped"], new["lost"]) == (1, 0), new


@jobs
def test_a_majority_the_tally_did_not_give_does_not_agree(j):
    """Two seats said MERGE and one gave no answer, so run tallied ESCALATE: the council did not say MERGE."""
    j.council("a", "2026-03-01T00:00:00Z", ["MERGE", "MERGE", "INVALID"])
    j.row("2026-03-01T02:00:00Z", "a", "needs-human", "merged")
    _, new = j.reports()
    assert outcomes(new) == {("a", 1): "MERGE"} and new["tally"] == {"agree": 0, "of": 1}, new
    assert new["seats"]["architect"]["agree"] == 1 and new["seats"]["product"]["invalid"] == 1, new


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
def test_one_council_is_counted_once_whatever_its_record_says_of_itself(j):
    for job, changes in (("none", {"round": None}), ("text", {"round": "1"}), ("list", {"round": [1]}),
                         ("other", {"round": 7, "job": "elsewhere"}), ("jobs", {"job": ["jobs"]})):
        j.council(job, "2026-03-01T00:00:00Z", MERGE)
        f = j.path / job / "council" / "round-1" / "record.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), **changes}))
        j.row("2026-03-01T02:00:00Z", job, "needs-human", "merged")
    j.write()
    new = council_report.report(j.path, now=NOW)
    assert outcomes(new) == {(job, 1): "MERGE" for job in ("none", "text", "list", "other", "jobs")}, new
    assert len(new["councils"]) == new["decided"] == 5 and new["tally"] == {"agree": 5, "of": 5}, new
    assert new["lost"] == 0, new


@jobs
def test_only_the_folder_run_writes_is_a_council(j):
    """int() takes every one of these names, so a copy of the record would be a second council of the job."""
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    j.row("2026-03-01T02:00:00Z", "a", "needs-human", "merged")
    record = (j.path / "a" / "council" / "round-1" / "record.json").read_text()
    for name in ("round-01", "round-+1", "round- 1", "round-\uff11", "round-1_0", "round--1", "round-0", "round-x",
                 "round-1.bak", "round-\u00b9"):
        d = j.path / "a" / "council" / name
        d.mkdir()
        (d / "record.json").write_text(record)
    j.council("moved", "2026-03-02T00:00:00Z", MERGE)  # and it does not stand in for the one that is lost
    (j.path / "moved" / "council" / "round-1").rename(j.path / "moved" / "council" / "round-01")
    j.row("2026-03-02T02:00:00Z", "moved", "needs-human", "merged")
    j.council("ten", "2026-03-03T00:00:00Z", MERGE, 10)
    j.row("2026-03-03T02:00:00Z", "ten", "needs-human", "merged", 10)
    j.write()
    new = council_report.report(j.path, now=NOW)
    assert [(c["job"], c["round"], c.get("lost", False)) for c in new["councils"]] == \
        [("a", 1, False), ("moved", 1, True), ("ten", 10, False)], new
    assert new["tally"] == {"agree": 2, "of": 3}, new


@jobs
def test_a_row_naming_no_job_there_can_be_never_ends_the_report(j):
    """A name longer than any folder's makes the look for its feedback raise."""
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    j.row("2026-03-01T02:00:00Z", "a", "needs-human", "merged")
    names = ("j" * 300, "j" * 5000, "j" * 40000, "a" + "." * 300, "\u4e2d" * 200, "j" * 256, "a b", "..", 5, None)
    for name in names:
        j.row("2026-03-02T00:00:00Z", name, "council", "needs-human")
        j.row("2026-03-02T00:00:00Z", name, "needs-human", "build", 2)
        j.rows.append({"at": "2026-03-02T00:00:00Z", "job": name, "type": "council", "event": "start", "round": 1})
        j.rows.append({"at": "2026-03-02T00:00:00Z", "job": name, "type": "other"})  # typed rows need not name a job
    j.row("2026-03-02T00:00:00Z", "j" * 255, "needs-human", "build", 2)
    j.write()
    new = council_report.report(j.path, now=NOW)
    assert outcomes(new) == {("a", 1): "MERGE"} and new["tally"] == {"agree": 1, "of": 1}, new
    assert new["damaged"] == 3 * len(names), new["damaged"]


@jobs
def test_a_job_folder_that_cannot_be_listed_leaves_its_feedback_undecided(j):
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    j.feedback("a", "2026-03-01T02:00:00Z")
    j.row("2026-03-01T03:00:00Z", "a", "review", "merged", 2)
    j.write()
    sent = council._sent
    try:
        for error in (OSError(5, "Input/output error"), ValueError("scandir: path too long for Windows")):
            def fails(*args, error=error):
                raise error
            council._sent = fails
            new = council_report.report(j.path, now=NOW)
            assert outcomes(new) == {("a", 1): "undecided"}, new
    finally:
        council._sent = sent


@jobs
def test_a_damaged_row_or_record_never_ends_the_report(j):
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    j.row("2026-03-01T02:00:00Z", "a", "needs-human", "merged")
    at = "2026-03-02T00:00:00Z"
    for rnd in ([2], {"n": 1}, "2", None, True):
        j.row(at, "b", "council", "needs-human", rnd)
        j.row(at, "b", "needs-human", "build", 1)
        j.row(at, "b", "needs-human", "build", rnd)
        j.rows.append({"at": at, "job": "b", "type": "council", "event": "start", "round": rnd})
    for job in (["a"], {}, None, 5, "", "..", "../a", "a\x00b"):
        j.row(at, job, "needs-human", "build", 2)
        j.row(at, job, "needs-human", "rejected", 2)
    j.raw = ["[" * 100000, "null", "5", '"x"', "[1]", "{", "{}"]
    for i, record in enumerate(("[" * 100000, "[1]", '"x"', "null", '{"started": 5}', '{"started": "junk"}')):
        j.council(f"r{i}", at, MERGE)
        (j.path / f"r{i}" / "council" / "round-1" / "record.json").write_text(record)
    for i, part in enumerate(({"seats": ["x"]}, {"seats": {s: "MERGE" for s in SEATS}}, {"tally": "MERGE"},
                              {"seats": {s: {"r2": "MERGE"} for s in SEATS}}, {"tally": {"position": ["MERGE"]}},
                              {"seats": {s: {"r2": {"position": ["MERGE"]}} for s in SEATS}})):
        j.council(f"p{i}", at, MERGE)  # what is left of it agrees with nothing
        f = j.path / f"p{i}" / "council" / "round-1" / "record.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), **part}))
    for job in [f"r{i}" for i in range(6)] + [f"p{i}" for i in range(6)]:
        j.row("2026-03-02T02:00:00Z", job, "needs-human", "merged")
    j.write()
    with (j.path / "events.jsonl").open("ab") as f:
        f.write(b'{"job": "\xff\xfe\n')
    new = council_report.report(j.path, now=NOW)
    assert new["lost"] == 6 and new["decided"] == 13 and new["tally"] == {"agree": 1, "of": 13}, new
    assert all(o == "MERGE" for o in outcomes(new).values()), outcomes(new)
    assert new["damaged"] == 8 + 2 * 8, new["damaged"]  # the lines, and the two rows of each name no job can have
    assert "24 lines of events.jsonl cannot be read" in council_report.text(new), council_report.text(new)
    (j.path / "events.jsonl").write_bytes(b"\xff\xfe\n\n")
    assert council_report.report(j.path, now=NOW)["damaged"] == 1


@jobs
def test_a_signature_is_read_past_bytes_that_are_not_utf8(j):
    """job writes these files in the host's own encoding, so a dash in the text need not be UTF-8."""
    j.council("a", "2026-03-01T00:00:00Z", ESCALATE)
    j.reject("a", "2026-03-01T02:00:00Z")
    f = j.path / "a" / "rejection.md"
    f.write_bytes(f.read_bytes() + b"not now \x97 later\n")
    j.council("b", "2026-03-02T00:00:00Z", REWRITE)
    j.feedback("b", "2026-03-02T02:00:00Z")
    f = j.path / "b" / "feedback-1.md"
    f.write_bytes(f.read_bytes() + b"again \x97 please\n")
    os.utime(f, (council._at("2026-03-02T02:00:00Z").timestamp(),) * 2)
    j.write()
    new = council_report.report(j.path, now=NOW)
    assert outcomes(new) == {("a", 1): "ESCALATE", ("b", 1): "REWRITE"} and new["tally"] == {"agree": 2, "of": 2}, new


@jobs
def test_feedback_whose_round_is_damaged_is_not_passed_over(j):
    """Taken for a retry, it would leave the later merge to count for the council."""
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    j.feedback("a", "2026-03-01T02:00:00Z", rnd="2")
    j.row("2026-03-01T03:00:00Z", "a", "needs-human", "merged", 2)
    j.write()
    assert outcomes(council_report.report(j.path, now=NOW)) == {("a", 1): "REWRITE"}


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
    for days in (0, -1, True, "14", None, float("nan"), float("inf"), 10 ** 400):
        try:
            council_report.report(j.path, decision_days=days, now=NOW)
        except ValueError:
            continue
        raise AssertionError(f"{days!r} was accepted")
    j.council("a", "2026-03-01T00:00:00Z", MERGE)
    assert outcomes(council_report.report(j.path, decision_days=4_000_000, now=NOW)) == {("a", 1): "open"}


@jobs
def test_the_text_says_what_was_not_counted(j):
    j.council("a", "2026-03-01T00:00:00Z", MERGE, record=False)
    j.row("2026-03-01T02:00:00Z", "a", "needs-human", "merged")
    j.council("b", "2026-03-02T00:00:00Z", MERGE)
    j.merged_by_factory("b", "2026-03-02T02:00:00Z")
    text = council_report.text(j.reports()[1])
    assert "tally  0/1 (0%)" in text and "lost 1" in text and "open 0" in text, text
    assert "undecided 1 (1 ended by the factory)" in text, text
    assert "a round 1  tally -  -> MERGE" in text and "cannot be read" not in text, text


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
        f = folder / "a" / "council" / "round-1" / "record.json"
        sound = f.read_text()
        f.write_text(sound.replace('"architect"', '"\\ud800\\u4e2d"'))  # a damaged seat name no output can encode
        res = command(home, "demo")
        assert res.returncode == 0 and "tally  1/1 (100%)" in res.stdout, res.stdout + res.stderr
        f.write_text(sound)

        def refused(*args):
            res = command(home, *args)
            assert res.returncode == 1 and not res.stdout and len(res.stderr.splitlines()) == 1, (args, res)
            assert res.stderr.startswith(("usage: ", "council-report: ")), (args, res)
        for args in ((), ("nope",), ("../demo",), ("demo", "--last", "0"), ("demo", "--write"),
                     ("demo", "--last", "\u00b2")):
            refused(*args)
        for conf in ("[]", "[" * 100000, '{"council": {"decision_days": Infinity}}',
                     '{"council": {"decision_days": "x"}}'):
            (home / "config.json").write_text(conf)
            refused("demo")
        (home / "config.json").write_text(json.dumps({"council": {"decision_days": 30}}))
        assert {p: p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
