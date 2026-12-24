"""Every page of a commit's checks (RM-008, slice 3): a failure past the first page of check runs or commit statuses
still stops the line, and a page that can't be read is never taken for green. A stand-in for `gh`, no network.

Run from anywhere: python factory/test_commit_checks_paging.py
"""

import importlib.machinery
import importlib.util
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
RUNS_URL = "repos/{owner}/{repo}/commits/main/check-runs?per_page=100"
STATUS_URL = "repos/{owner}/{repo}/commits/main/status"
UNREAD = ("(checks not read)", "pending", "pending")


def check_run(name, conclusion="success"):
    return {"name": name, "status": "completed", "conclusion": conclusion}


def status(name, state="success"):
    return {"context": name, "state": state}


class Github:
    """Serves check runs 100 to a page and statuses 30 to a page, and records each URL asked for."""

    def __init__(self, runs=(), statuses=(), broken=None, total=True):
        self.lists = {"check_runs": list(runs), "statuses": list(statuses)}
        self.broken = broken or {}  # (key, page) -> (returncode, stdout) in place of that page
        self.total = total  # True: the real count; None: leave total_count out; a number: that number
        self.urls = []

    def run(self, cmd, cwd=None, check=True):
        if cmd[1:3] == ["pr", "view"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps({"mergeCommit": {"oid": "main"}}), stderr="")
        assert cmd[1] == "api" and len(cmd) == 3, cmd
        url = cmd[2]
        self.urls.append(url)
        key, size = ("check_runs", 100) if "/check-runs" in url else ("statuses", 30)
        page = int((re.search(r"[?&]page=(\d+)", url) or [0, 1])[1])
        code, out = self.broken.get((key, page), (0, None))
        if out is None:
            body = {key: self.lists[key][(page - 1) * size:page * size]}
            if self.total is not None:
                body["total_count"] = len(self.lists[key]) if self.total is True else self.total
            out = json.dumps(body)
        assert not (check and code), "the real run raises here"
        return SimpleNamespace(returncode=code, stdout=out, stderr="")


@contextmanager
def factory(github, recorded=()):
    """factory/bin/job as a module over a throwaway home, its `run` replaced by the stand-in."""
    with tempfile.TemporaryDirectory(prefix="factory-paging-") as td:
        home = Path(td)
        (home / "projects" / "test").mkdir(parents=True)
        (home / "projects" / "test" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
        os.environ.update(FACTORY_HOME=str(home), FACTORY_PROJECT="test")
        sys.path.insert(0, str(BIN))
        loader = importlib.machinery.SourceFileLoader("job_paging", str(BIN / "job"))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("job_paging", loader))
        loader.exec_module(mod)
        mod.JOBS.mkdir(parents=True, exist_ok=True)
        mod.BASE, mod.run = "main", github.run
        if recorded:
            mod.RED_BASE.write_text(json.dumps(list(recorded)))
        try:
            yield mod
        finally:  # Windows: an open job lock would keep the folder from being deleted
            for held in mod._locks.values():
                held.close()


GREEN_RUNS = [check_run(f"run-{n}") for n in range(100)]
GREEN_STATUSES = [status(f"status-{n}") for n in range(30)]


def stops_the_line(github, name):
    with factory(github) as job:
        assert name in [n for n, _, _ in job.commit_checks("main")], "the failure past page 1 is listed"
        red, said = job.base_red()
        assert red == [name] and said.startswith("line stopped: main is red"), (red, said)
        assert json.loads(job.RED_BASE.read_text()) == [name]
        assert job.held_by_red_base({"id": "001-demo"}) is True


def test_a_failing_check_run_on_page_2_stops_the_line():
    github = Github(GREEN_RUNS + [check_run("late", "failure")])
    stops_the_line(github, "late")
    assert github.urls[:3] == [RUNS_URL, RUNS_URL + "&page=2", STATUS_URL], github.urls


def test_a_failing_commit_status_on_page_2_stops_the_line():
    github = Github([check_run("tests")], GREEN_STATUSES + [status("late", "failure")])
    stops_the_line(github, "late")
    assert github.urls[:3] == [RUNS_URL, STATUS_URL, STATUS_URL + "?page=2"], github.urls


def test_a_recorded_red_base_whose_failure_is_on_page_2_is_not_cleared():
    with factory(Github(GREEN_RUNS + [check_run("late", "failure")]), recorded=["late"]) as job:
        assert job.base_red() == (["late"], None)
        assert job.red_recorded() == ["late"]


def test_one_page_costs_the_same_two_calls_with_or_without_a_total():
    for total in (True, None):
        github = Github(GREEN_RUNS, GREEN_STATUSES, total=total)
        with factory(github) as job:
            assert len(job.commit_checks("main")) == 130
            assert github.urls == [RUNS_URL, STATUS_URL], github.urls


BROKEN_PAGES = [(1, "{}"), (0, "not json"), (0, "[]"), (0, '{"total_count": 101, "check_runs": []}'),
                (0, '{"total_count": 101}'), (0, '{"total_count": 101, "check_runs": null}'),
                (0, '{"total_count": 101, "check_runs": 5}'), (0, '{"total_count": 101, "check_runs": {"name": "x"}}'),
                (0, '{"total_count": 101, "check_runs": "late"}'), (0, '{"total_count": 101, "check_runs": ["late"]}'),
                (0, '{"total_count": 101, "check_runs": [null]}')]


def test_an_unreadable_page_2_keeps_the_red_from_page_1():
    for broken in BROKEN_PAGES:
        github = Github([check_run("early", "failure")] + GREEN_RUNS, broken={("check_runs", 2): broken})
        with factory(github) as job:
            checks = job.commit_checks("main")
            assert ("early", "completed", "failure") in checks and checks.count(UNREAD) == 1, broken
            assert job.held_by_red_base({"id": "001-demo"}) is True
            assert job.red_recorded() == ["early"]


def test_an_unreadable_page_2_is_never_green():
    for broken in BROKEN_PAGES:
        github = Github(GREEN_RUNS + [check_run("late")], broken={("check_runs", 2): broken})
        with factory(github, recorded=["tests"]) as job:
            assert UNREAD in job.commit_checks("main"), broken
            assert job.base_red() == (["tests"], None) and job.red_recorded() == ["tests"]
            row = {"id": "001-demo", "issue": 5, "stage": "merged", "round": 1, "pr": 7, "watch": "pending"}
            (job.JOBS / "001-demo").mkdir()
            (job.JOBS / "001-demo" / "job.json").write_text(json.dumps(row))
            job.cmd_watch()
            assert json.loads((job.JOBS / "001-demo" / "job.json").read_text())["watch"] == "pending", broken


def test_an_unreadable_page_2_of_statuses_is_marked_too():
    github = Github([check_run("tests")], GREEN_STATUSES + [status("late")], broken={("statuses", 2): (1, "")})
    with factory(github) as job:
        assert job.commit_checks("main")[-1] == UNREAD


def test_an_unreadable_page_1_is_none_and_the_record_stands():
    for key in ("check_runs", "statuses"):
        for broken in ((1, "{}"), (0, "not json"), (0, "[]"), (0, json.dumps({key: None})), (0, json.dumps({key: [5]}))):
            with factory(Github([check_run("tests")], broken={(key, 1): broken}), recorded=["tests"]) as job:
                assert job.commit_checks("main") is None, (key, broken)
                assert job.base_red() == (None, None) and job.red_recorded() == ["tests"]


def numbered(entries):
    return [{**entry, "id": n} for n, entry in enumerate(entries, 1)]


def page(key, entries, total):
    return 0, json.dumps({"total_count": total, key: entries})


def test_a_list_that_shifts_between_two_pages_is_never_complete():
    for key, make, size in (("check_runs", check_run, 100), ("statuses", status, 30)):
        entries = numbered([make(f"check-{n}") for n in range(2 * size + 1)])
        first, late = entries[:size], entries[size:]
        shifts = {
            # one was added at the front after page 1 was read: page 2 starts with the last entry of page 1 again
            "added": page(key, [first[-1], late[0]], size + 2),
            # one of page 1 was removed: the first entry of page 2 moved to page 1, already read
            "removed": page(key, late[1:], 2 * size),
        }
        for shift, second in shifts.items():
            total = size + 1 if shift == "added" else 2 * size + 1
            github = Github(broken={(key, 1): page(key, first, total), (key, 2): second})  # the other list is empty
            with factory(github, recorded=["tests"]) as job:
                checks = job.commit_checks("main")
                names = [name for name, _, _ in checks]
                assert checks[-1] == UNREAD and len(names) == len(set(names)), (key, shift, len(checks))
                assert job.base_red() == (["tests"], None) and job.red_recorded() == ["tests"], (key, shift)


def test_a_status_posted_again_between_two_pages_does_not_hide_a_failure():
    # GitHub lists statuses oldest post first, one per context: posting check-0 again moves it to the end of page 2
    # with a new id, and the failure at the front of page 2 moves to page 1, already read. The total stays the same.
    entries = numbered([status(f"check-{n}") for n in range(30)] + [status("late", "failure")])
    again = page("statuses", [{**entries[0], "id": 32}], 31)
    github = Github(broken={("statuses", 1): page("statuses", entries[:30], 31), ("statuses", 2): again})
    with factory(github, recorded=["late"]) as job:
        assert job.commit_checks("main")[-1] == UNREAD
        assert job.base_red() == (["late"], None) and job.red_recorded() == ["late"]


def test_pages_of_two_commits_are_never_a_complete_list():
    # the branch moves from commit a to commit b between two pages: a failure may be unread
    def on(sha, key, entries, total):
        if key == "check_runs":
            return page(key, [{**entry, "head_sha": sha} for entry in entries], total)
        return 0, json.dumps({"sha": sha, "total_count": total, key: entries})

    for key, make, size in (("check_runs", check_run, 100), ("statuses", status, 30)):
        entries = numbered([make(f"check-{n}") for n in range(2 * size)] + [make("late")])
        failing = [{**entries[-1], **make("late", "failure")}]
        for shas, last, red in (("aab", entries[-1:], ["tests"]), ("abb", entries[-1:], ["tests"]),
                                ("abb", failing, ["late"]), ("aaa", entries[-1:], [])):
            pages = (entries[:size], entries[size:2 * size], last)
            github = Github(broken={(key, n): on(sha, key, part, 2 * size + 1)
                                    for n, (sha, part) in enumerate(zip(shas, pages), 1)})
            with factory(github, recorded=["tests"]) as job:
                assert (UNREAD in job.commit_checks("main")) == (shas != "aaa"), (key, shas)
                assert job.base_red()[0] == red and job.red_recorded() == red, (key, shas, red)


def test_an_empty_page_ends_the_reading_and_is_not_complete():
    github = Github(GREEN_RUNS, total=150)  # GitHub counts more than it lists
    with factory(github) as job:
        assert job.commit_checks("main")[-1] == UNREAD
        assert github.urls[:3] == [RUNS_URL, RUNS_URL + "&page=2", STATUS_URL], github.urls


def test_only_a_pending_commit_status_is_unfinished():
    with factory(Github(statuses=[status("a", "pending"), status("b"), status("c", "failure")])) as job:
        assert job.commit_checks("main") == [("a", "pending", "pending"), ("b", "completed", "success"),
                                             ("c", "completed", "failure")]


def test_every_entry_counts_with_or_without_an_id():
    same = [check_run("same") for _ in range(101)]  # nothing tells these apart, and all 101 are there
    for runs in (same, numbered(same), numbered(same[:50]) + same[50:], [{**r, "id": None} for r in same]):
        github = Github(runs)
        with factory(github) as job:
            assert job.commit_checks("main") == [("same", "completed", "success")] * 101
            assert github.urls == [RUNS_URL, RUNS_URL + "&page=2", STATUS_URL], github.urls


def test_reading_stops_after_10_pages():
    github = Github([check_run(f"run-{n}") for n in range(1100)])
    with factory(github) as job:
        checks = job.commit_checks("main")
        assert len(checks) == 1001 and checks[-1] == UNREAD, len(checks)
        assert github.urls == [RUNS_URL] + [f"{RUNS_URL}&page={n}" for n in range(2, 11)] + [STATUS_URL], github.urls


if __name__ == "__main__":
    failed = 0
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            try:
                test()
                print(f"ok  {name}", flush=True)
            except Exception as e:
                failed += 1
                print(f"FAIL  {name}: {e!r}"[:300], flush=True)
    print(f"{failed} failed" if failed else "all passed")
    sys.exit(bool(failed))
