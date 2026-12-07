"""Hardening for factory/bin/grade (RM-063, #324):
1. Eligibility, search bound, 14-day window, and merged_at use GitHub's mergedAt, not events.jsonl m["at"].
2. Cross-repo references (other-org/other-repo#N or /other-org/other-repo/pull/N) are ignored; #N and same-repo URLs count.
3. Fixes with negative elapsed time (merged before the target PR) do not count (0 <= elapsed <= WINDOW).
4. Read, query, and append run under a per-project exclusive lock (jobs/grade.lock), preventing duplicate rows.

Run from anywhere: python factory/test_i324_grade.py
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402


def iso(days_ago, hours_offset=0):
    dt = datetime.now(timezone.utc) - timedelta(days=days_ago) + timedelta(hours=hours_offset)
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def setup_project(tmp, repo="your-org/project-alpha", prs=None, view=None, events=None):
    home = tmp / "home"
    conf = home / "projects" / "demo"
    jobs = home / "work" / "demo" / "jobs"
    conf.mkdir(parents=True)
    jobs.mkdir(parents=True)
    (jobs.parent / "repo").mkdir()
    (conf / "config.json").write_text(json.dumps({"repo": repo}), encoding="utf-8")
    (tmp / "prs.json").write_text(json.dumps(prs or {}), encoding="utf-8")
    (tmp / "view.json").write_text(json.dumps(view or {}), encoding="utf-8")
    (jobs / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in (events or [])), encoding="utf-8")
    stub = tmp / "gh.py"
    stub.write_text(
        f"import json, sys\n"
        f"args = sys.argv[1:]\n"
        f"if args[:2] == ['pr', 'view']:\n"
        f"    view = json.load(open({str(tmp / 'view.json')!r}))\n"
        f"    n = args[2]\n"
        f"    if n not in view:\n"
        f"        sys.exit('gh: not found')\n"
        f"    print(json.dumps({{'mergedAt': view[n]}}))\n"
        f"elif args[:2] == ['pr', 'list']:\n"
        f"    prs = json.load(open({str(tmp / 'prs.json')!r}))\n"
        f"    q = args[args.index('--search') + 1]\n"
        f"    open({str(tmp / 'q.log')!r}, 'a').write(q + '\\n')\n"
        f"    n = q.split()[0]\n"
        f"    print(json.dumps(prs.get(n, [])))\n",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "FACTORY_HOME": str(home),
        "FACTORY_PROJECT": "demo",
        "FACTORY_GH": f'"{sys.executable}" "{stub}"',
    }
    return home, jobs, env


def merge_event(pr, days_ago):
    return {
        "at": iso(days_ago), "job": f"0{pr}-x", "from": "merging", "to": "merged", "pr": pr,
        "decision": "APPROVE", "reviews": {"code": "PASS"}, "policy_id": "p1", "risk": "low",
    }


def read_grades(jobs):
    out = jobs / "grading.jsonl"
    return [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []


def test_merged_at_drives_eligibility_search_bound_window_and_row():
    with tempfile.TemporaryDirectory(prefix="i324-merged-") as d:
        tmp = Path(d)
        # Event "at" is 20 days ago, but GitHub mergedAt for PR 10 is only 5 days ago (ineligible).
        # Event "at" for PR 11 is 15 days ago, but GitHub mergedAt is 20 days ago (eligible, and search bound uses 20d ago).
        # Fix PR 21 merged 18 days ago: within 14d of mergedAt (20d ago), even though before event "at" (15d ago).
        m10_gh = iso(5)
        m11_gh = iso(20)
        _, jobs, env = setup_project(
            tmp,
            view={"10": m10_gh, "11": m11_gh},
            prs={"11": [{"number": 21, "title": "Fix #11", "body": "", "mergedAt": iso(18)}]},
            events=[merge_event(10, 20), merge_event(11, 15)],
        )
        res = subprocess.run([sys.executable, str(BIN / "grade")], env=env, capture_output=True, text=True)
        assert res.returncode == 0, res.stdout + res.stderr
        got = {r["pr"]: r for r in read_grades(jobs)}
        assert list(got) == [11], f"PR 10 (mergedAt 5d ago) must not be graded yet: {got}"
        assert got[11]["merged_at"] == m11_gh, got[11]
        assert got[11]["grade"] == "hot-fixed" and got[11]["by"] == [21], got[11]
        queries = (tmp / "q.log").read_text(encoding="utf-8").splitlines()
        assert f"11 merged:>={m11_gh[:10]}" in queries, queries


def test_cross_repo_citations_ignored_same_repo_and_unqualified_count():
    with tempfile.TemporaryDirectory(prefix="i324-repo-") as d:
        tmp = Path(d)
        m_ts = iso(20)
        _, jobs, env = setup_project(
            tmp,
            repo="your-org/project-alpha",
            view={"10": m_ts, "11": m_ts, "12": m_ts},
            prs={
                "10": [
                    {"number": 20, "title": "Fix other-org/other-repo#10", "body": "", "mergedAt": iso(19)},
                    {"number": 21, "title": "Fix", "body": "See https://github.com/other-org/other-repo/pull/10", "mergedAt": iso(19)},
                ],
                "11": [{"number": 22, "title": "Fix", "body": "Fixes https://github.com/your-org/project-alpha/pull/11", "mergedAt": iso(19)}],
                "12": [{"number": 23, "title": "Fix #12", "body": "", "mergedAt": iso(19)}],
            },
            events=[merge_event(10, 20), merge_event(11, 20), merge_event(12, 20)],
        )
        res = subprocess.run([sys.executable, str(BIN / "grade")], env=env, capture_output=True, text=True)
        assert res.returncode == 0, res.stdout + res.stderr
        got = {r["pr"]: r for r in read_grades(jobs)}
        assert got[10]["grade"] == "clean" and got[10]["by"] == [], got[10]
        assert got[11]["grade"] == "hot-fixed" and got[11]["by"] == [22], got[11]
        assert got[12]["grade"] == "hot-fixed" and got[12]["by"] == [23], got[12]


def test_earlier_fixes_with_negative_elapsed_time_are_ignored():
    with tempfile.TemporaryDirectory(prefix="i324-neg-") as d:
        tmp = Path(d)
        m_ts = iso(20, hours_offset=0)
        earlier_fix = iso(20, hours_offset=-3)  # merged 3 hours BEFORE target PR on the same date
        _, jobs, env = setup_project(
            tmp,
            view={"10": m_ts},
            prs={"10": [{"number": 20, "title": "Fix #10", "body": "", "mergedAt": earlier_fix}]},
            events=[merge_event(10, 20)],
        )
        res = subprocess.run([sys.executable, str(BIN / "grade")], env=env, capture_output=True, text=True)
        assert res.returncode == 0, res.stdout + res.stderr
        got = {r["pr"]: r for r in read_grades(jobs)}
        assert got[10]["grade"] == "clean" and got[10]["by"] == [], got[10]


def test_per_project_lock_prevents_duplicate_rows_across_overlapping_runs():
    with tempfile.TemporaryDirectory(prefix="i324-lock-") as d:
        tmp = Path(d)
        m_ts = iso(20)
        _, jobs, env = setup_project(
            tmp,
            view={"10": m_ts},
            prs={"10": []},
            events=[merge_event(10, 20)],
        )
        with (jobs / "grade.lock").open("w") as held:
            proc.lock(held)
            p = subprocess.Popen([sys.executable, str(BIN / "grade")], env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            time.sleep(0.5)
            assert p.poll() is None, "grade must wait on jobs/grade.lock before reading/appending"
            # Simulate an overlapping run that already graded PR 10 before releasing the lock.
            (jobs / "grading.jsonl").write_text(json.dumps({"pr": 10, "grade": "clean"}) + "\n", encoding="utf-8")
        out, err = p.communicate(timeout=30)
        assert p.returncode == 0, out + err
        rows = read_grades(jobs)
        assert len(rows) == 1, f"overlapping run appended duplicate row: {rows}"


def test_same_repo_url_in_config_matches_owner_repo_and_pull_url():
    for repo_url in (
        "https://github.com/Your-Org/Project-Alpha.git",
        "git@github.com:your-org/project-alpha.git/",
    ):
        with tempfile.TemporaryDirectory(prefix="i324-url-") as d:
            tmp = Path(d)
            m_ts = iso(20)
            _, jobs, env = setup_project(
                tmp,
                repo=repo_url,
                view={"10": m_ts, "11": m_ts, "12": m_ts},
                prs={
                    "10": [{"number": 20, "title": "Fix your-org/project-alpha#10", "body": "", "mergedAt": iso(19)}],
                    "11": [{"number": 21, "title": "Fix", "body": "See https://github.com/your-org/project-alpha/pull/11", "mergedAt": iso(19)}],
                    "12": [{"number": 22, "title": "Fix other-org/other-repo#12", "body": "", "mergedAt": iso(19)}],
                },
                events=[merge_event(10, 20), merge_event(11, 20), merge_event(12, 20)],
            )
            res = subprocess.run([sys.executable, str(BIN / "grade")], env=env, capture_output=True, text=True)
            assert res.returncode == 0, res.stdout + res.stderr
            got = {r["pr"]: r for r in read_grades(jobs)}
            assert got[10]["grade"] == "hot-fixed" and got[10]["by"] == [20], (repo_url, got[10])
            assert got[11]["grade"] == "hot-fixed" and got[11]["by"] == [21], (repo_url, got[11])
            assert got[12]["grade"] == "clean" and got[12]["by"] == [], (repo_url, got[12])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}", flush=True)
    print("all passed")
