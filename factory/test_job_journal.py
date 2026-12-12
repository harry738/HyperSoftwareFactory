"""RM-110 slice 2 (#386): a job that closes (merged, rejected, needs-human) appends its Worked / Didn't work /
Do better rows to work/<project>/journal/rows.jsonl, built only from its events and usage rows, once each.

Run from anywhere: python factory/test_job_journal.py
Needs git. No network, token, gh or claude: local mode, a local bare origin and a gh stand-in.
"""

import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import kaizen  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-job-journal-"))


def jobs_dir(name):
    jobs = TMP / name / "work" / "p" / "jobs"
    jobs.mkdir(parents=True)
    return jobs


def ev(at, job, to, rnd, frm="build", **kw):
    return {"at": at, "job": job, "issue": 7, "from": frm, "to": to, "round": rnd, **kw}


def write(jobs, events, usage=None, job="001-a"):
    with (jobs / "events.jsonl").open("a", encoding="utf-8") as f:
        for r in events:
            f.write(json.dumps(r) + "\n")
    if usage is not None:
        (jobs / job).mkdir(exist_ok=True)
        (jobs / job / "usage.jsonl").write_text("".join(json.dumps(u) + "\n" for u in usage), encoding="utf-8")


def journal(jobs):
    return kaizen.rows(jobs.parent / "journal" / "rows.jsonl")


def heads(rs, heading):
    return [r for r in rs if r["heading"] == heading]


FIELDS = {"v", "day", "at", "job", "issue", "closed_to", "heading", "kind", "text", "detail", "source", "source_key"}


def test_merged_job_rows_match_daily_report():
    jobs = jobs_dir("merged")
    long_why = ("line one\nline two " + "x" * 500)[:500]
    write(jobs, [ev("2026-12-01T10:00:00Z", "001-a", "spec", 0, frm="intake"),
                 ev("2026-12-01T11:00:00Z", "001-a", "build", 2, frm="gate"),
                 ev("2026-12-01T12:30:00Z", "001-a", "merged", 2, frm="merging", cost_usd=9.0)],
          [{"day": "2026-12-01", "agent": "builder", "round": 1, "run": 3, "ok": False, "class": "transient",
            "why": long_why, "cost_usd": 1.25},
           {"day": "2026-12-01", "agent": "builder", "round": 1, "run": 3, "ok": False, "class": "transient",
            "why": "délai dépassé, ändern", "cost_usd": 0.5},
           {"day": "2026-12-01", "agent": "builder", "round": 2, "ok": True, "cost_usd": 2.0}])
    out = kaizen.job_journal_rows(jobs, "001-a")
    assert out == kaizen.job_journal_rows(jobs, "001-a")  # same inputs, same rows
    assert all(set(r) == FIELDS and r["v"] == 1 and r["closed_to"] == "merged" for r in out), out
    assert [r["heading"] for r in out] == ["worked", "didnt_work", "didnt_work", "do_better", "do_better"], out
    worked = heads(out, "worked")[0]
    daily = kaizen.daily_report(jobs, "2026-12-01")["worked"][0]
    for k in ("rounds", "minutes", "cost_usd"):
        assert worked["detail"][k] == daily[k], (k, worked, daily)
    assert worked["text"] == "merged, rounds 2, 150 min, $3.75" and worked["source"] == "events"
    assert worked["at"] == "2026-12-01T12:30:00Z" and worked["day"] == "2026-12-01" and worked["issue"] == 7
    failed = heads(out, "didnt_work")
    assert len({r["text"] for r in failed}) == 2  # two transient failures in one run stay two rows
    assert all(r["kind"] == "stage-failed" and r["source"] == "usage" and r["at"] is None for r in failed)
    assert all(len(r["text"]) <= 200 and "\n" not in r["text"] for r in failed), failed
    assert failed[0]["text"].startswith("stage builder round 1 run 3 failed, usage line 1: transient: line one line")
    assert failed[0]["text"].endswith("...") and failed[0]["source_key"] == {
        "agent": "builder", "round": 1, "run": 3, "line": 1}
    assert "délai dépassé, ändern" in failed[1]["text"]
    better = heads(out, "do_better")
    assert [(r["kind"], r["detail"]) for r in better] == [
        ("repeat-class", {"class": "transient", "count": 2}), ("multi-round", {"rounds": 2})], better


def test_rejected_and_needs_human_jobs_have_no_worked_row():
    jobs = jobs_dir("rejected")
    write(jobs, [ev("2026-12-02T09:00:00Z", "001-a", "needs-human", 1, stopped_in="gate", stop_reason="limit"),
                 ev("2026-12-02T10:00:00Z", "001-a", "rejected", 1, frm="needs-human")], [])
    out = kaizen.job_journal_rows(jobs, "001-a")
    assert not heads(out, "worked") and not heads(out, "do_better"), out
    assert [(r["kind"], r["text"]) for r in out] == [
        ("needs-human", "gate -> needs-human, round 1, at 2026-12-02T09:00:00Z: limit"),
        ("rejected", "needs-human -> rejected, round 1, at 2026-12-02T10:00:00Z: rejected")], out
    assert all(r["closed_to"] == "rejected" and r["source_key"]["at"] == r["at"] for r in out)

    jobs = jobs_dir("needs-human")
    write(jobs, [ev("2026-12-02T09:00:00Z", "001-a", "needs-human", 1, decision="ESCALATE")])
    out = kaizen.job_journal_rows(jobs, "001-a")
    assert [(r["heading"], r["closed_to"]) for r in out] == [("didnt_work", "needs-human")], out
    assert out[0]["text"].endswith(": ESCALATE")

    jobs = jobs_dir("open")  # not closed: nothing
    write(jobs, [ev("2026-12-02T09:00:00Z", "001-a", "gate", 1)])
    assert kaizen.job_journal_rows(jobs, "001-a") == []


def test_approve_handoff_gives_no_move_row_but_keeps_failed_stages():
    jobs = jobs_dir("approve")
    write(jobs, [ev("2026-12-03T09:00:00Z", "001-a", "needs-human", 1, frm="approve", decision="APPROVE")],
          [{"day": "2026-12-03", "agent": "review-code", "round": 1, "ok": False, "class": "timeout"}])
    out = kaizen.job_journal_rows(jobs, "001-a")
    assert [r["kind"] for r in out] == ["stage-failed"], out
    assert out[0]["text"] == "stage review-code round 1 failed, usage line 1: timeout"


def test_two_stops_in_one_round_and_a_later_merge_dedupe_right():
    jobs = jobs_dir("closes")
    write(jobs, [ev("2026-12-04T09:00:00Z", "001-a", "needs-human", 2, decision="ESCALATE"),
                 ev("2026-12-04T09:30:00Z", "001-a", "build", 2, frm="needs-human"),
                 ev("2026-12-04T10:00:00Z", "001-a", "needs-human", 2, decision="ESCALATE")], [])
    assert kaizen.append_journal_rows(jobs, kaizen.job_journal_rows(jobs, "001-a")) == 3
    rs = journal(jobs)
    assert len(heads(rs, "didnt_work")) == 2 and len(heads(rs, "do_better")) == 1, rs
    assert kaizen.append_journal_rows(jobs, kaizen.job_journal_rows(jobs, "001-a")) == 0  # twice adds nothing
    write(jobs, [ev("2026-12-04T11:00:00Z", "001-a", "build", 3, frm="needs-human"),
                 ev("2026-12-04T12:00:00Z", "001-a", "merged", 3, frm="merging")])
    assert kaizen.append_journal_rows(jobs, kaizen.job_journal_rows(jobs, "001-a")) == 1  # only the worked row
    rs = journal(jobs)
    assert [r["kind"] for r in rs] == ["needs-human", "needs-human", "multi-round", "merged"], rs
    assert rs[2]["detail"] == {"rounds": 2}  # written once, with the count at the first close that showed it
    raw = (jobs.parent / "journal" / "rows.jsonl").read_bytes()
    assert b"\r" not in raw and raw.decode("utf-8").splitlines()[0] == json.dumps(
        rs[0], sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def test_long_multiline_parts_stay_one_capped_line():
    jobs = jobs_dir("long")
    long = "y" * 300 + "\nX"
    write(jobs, [ev("2026-12-06T09:00:00Z", "001-a", "needs-human", 1, stopped_in=long, decision="ESCALATE")],
          [{"day": "2026-12-06", "agent": "builder", "round": 1, "ok": False, "class": long},
           {"day": "2026-12-06", "agent": long, "round": 1, "run": long, "ok": False, "class": long, "why": long}])
    rs = kaizen.job_journal_rows(jobs, "001-a")
    assert sorted(r["kind"] for r in rs) == ["needs-human", "repeat-class", "stage-failed", "stage-failed"], rs
    for r in rs:
        assert len(r["text"]) <= kaizen.TEXT_MAX and "\n" not in r["text"], r["text"]
    assert rs[0]["text"].split(", at ")[1].startswith("2026-12-06T09:00:00Z")  # the `at` part is never cut


# ---- `job reject` drives save() ---------------------------------------------

HOME = TMP / "home"
(HOME / "projects" / "p").mkdir(parents=True)
(HOME / "projects" / "p" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
WORK = HOME / "work" / "p"
REPO, JOBS, AREA = WORK / "repo", WORK / "jobs", WORK / "worktrees"
STUB = TMP / "gh_stub.py"
STUB.write_text('import json, sys\na = sys.argv[1:]\n'
                'print("tester" if a[:2] == ["api", "user"] else json.dumps({"comments": []}) if "view" in a else "")\n')
ENV = {**os.environ, "FACTORY_HOME": str(HOME), "FACTORY_PROJECT": "p",
       "FACTORY_GH": f"{shlex.quote(Path(sys.executable).as_posix())} {shlex.quote(STUB.as_posix())}",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test"}
ENV.pop("FACTORY_RUNNER", None)


def git(cwd, *args):
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=ENV)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res


def setup_repo():
    bare = TMP / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(REPO)], check=True, stdout=subprocess.PIPE)
    (REPO / "README.md").write_text("init\n")
    git(REPO, "add", "README.md")
    git(REPO, "commit", "-q", "-m", "init")
    git(REPO, "push", "-q", "origin", "HEAD:main")
    git(REPO, "fetch", "-q", "origin")
    JOBS.mkdir(parents=True)
    AREA.mkdir(parents=True)


def make_job(job_id):
    """A PR-less job waiting in needs-human, with one earlier stop and one failed stage run on record."""
    wt, branch = AREA / job_id, f"factory/{job_id}"
    git(REPO, "worktree", "add", "-q", "-b", branch, str(wt), "origin/main")
    (wt / "work.txt").write_text("built\n")
    git(wt, "add", "work.txt")
    git(wt, "commit", "-q", "-m", "built")
    git(wt, "push", "-q", "origin", branch)
    d = JOBS / job_id
    d.mkdir()
    rec = {"id": job_id, "issue": 42, "title": "t", "pr": None, "pr_url": None, "branch": branch,
           "worktree": wt.as_posix(), "stage": "needs-human", "round": 1, "round_limit": 3, "agents": None,
           "intake": None, "reviews": {}, "gate": None}
    (d / "job.json").write_text(json.dumps(rec))
    write(JOBS, [ev("2026-12-05T09:00:00Z", job_id, "needs-human", 1, stopped_in="build", decision="ESCALATE")],
          [{"day": "2026-12-05", "agent": "builder", "round": 1, "ok": False, "class": "error", "why": "ünïcode"}],
          job=job_id)
    return d


def reject(job_id):
    return subprocess.run([sys.executable, str(BIN / "job"), "reject", job_id], input="not needed",
                          capture_output=True, text=True, encoding="utf-8", env=ENV)


def test_job_reject_appends_once():
    setup_repo()
    d = make_job("001-rej")
    res = reject("001-rej")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "journal not written" not in res.stderr, res.stderr
    rs = [r for r in journal(JOBS) if r["job"] == "001-rej"]
    # the needs-human stop, the rejection and the failed stage run, once each; the same-stage disposition save adds none
    assert sorted(r["kind"] for r in rs) == ["needs-human", "rejected", "stage-failed"], rs
    assert all(r["closed_to"] == "rejected" for r in rs)
    assert [r for r in kaizen.rows(JOBS / "events.jsonl") if r.get("type") == "disposition"], "no same-stage save ran"
    assert "ünïcode" in [r for r in rs if r["kind"] == "stage-failed"][0]["text"]
    assert kaizen.append_journal_rows(JOBS, kaizen.job_journal_rows(JOBS, "001-rej")) == 0
    assert len(journal(JOBS)) == 3
    assert json.loads((d / "job.json").read_text())["stage"] == "rejected"


def test_unwritable_journal_warns_and_the_stage_stands():
    d = make_job("002-nojournal")
    folder = JOBS.parent / "journal"
    saved = (folder / "rows.jsonl").read_bytes()
    for f in folder.iterdir():
        f.unlink()
    folder.rmdir()
    folder.write_text("not a folder\n")  # Windows: chmod cannot make a folder unwritable, a file in its place can
    try:
        res = reject("002-nojournal")
    finally:
        folder.unlink()
        folder.mkdir()
        (folder / "rows.jsonl").write_bytes(saved)
    assert res.returncode == 0, res.stdout + res.stderr
    warnings = [x for x in res.stderr.splitlines() if "journal not written" in x]
    assert len(warnings) == 1 and warnings[0].startswith("job: warning: journal not written: "), res.stderr
    assert res.stdout.strip() == "002-nojournal: rejected", res.stdout
    assert json.loads((d / "job.json").read_text())["stage"] == "rejected"
    events = [r for r in kaizen.rows(JOBS / "events.jsonl") if r.get("job") == "002-nojournal" and "type" not in r]
    assert events[-1]["to"] == "rejected", events


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
