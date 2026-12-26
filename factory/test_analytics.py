"""factory/bin/analytics.py (RM-068): the numbers behind the dashboard's Analytics view, from made-up job files and a
made-up GitHub. Run: python factory/test_analytics.py"""

import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import analytics  # noqa: E402

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)  # a Wednesday


def at(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def lines(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + "half a ro", encoding="utf-8")


def review(verdict, *found):
    items = "\n".join(f"{i}. {f}" for i, f in enumerate(found, 1)) or "None."
    return f"VERDICT: {verdict}\n\n## Evidence\n1. a.py:1: read\n\n## Findings\n{items}\n\n## Notes\n1. not a finding\n"


def project():
    jobs = Path(tempfile.mkdtemp(prefix="analytics-")) / "jobs"
    move = lambda job, ago, old, new, rnd, **more: {"at": at(ago), "job": job, "from": old, "to": new, "round": rnd, **more}
    lines(jobs / "events.jsonl", [
        move("1-a", 20, None, "intake", 0), move("1-a", 19, "intake", "build", 1), move("1-a", 18, "build", "gate", 1),
        move("1-a", 17, "gate", "build", 2), move("1-a", 16, "build", "gate", 2), move("1-a", 15, "gate", "review", 2),
        move("1-a", 14, "review", "build", 3), move("1-a", 13, "build", "gate", 3), move("1-a", 12, "gate", "review", 3),
        move("1-a", 11, "review", "approve", 3), move("1-a", 10, "approve", "merged", 3, pr=7, risk="low"),
        move("2-b", 30, None, "intake", 0), move("2-b", 28, "intake", "needs-human", 0, always_stop=["auth"], why="budget spent"),
        move("9-old", 24 * 60, None, "intake", 0), move("9-old", 24 * 50, "review", "merged", 1),
        {"at": at(5), "type": "acceptance", "job": "1-a", "verdicts": {"AC-1": "PASS", "AC-2": "FAIL"}, "missing": ["AC-3"]},
        {"at": at(5), "approval": "retry", "target": "2-b", "hash": "x", "ok": False},
        {"at": at(4), "type": "post-merge-red", "job": "1-a", "pr": 7, "red": ["tests"]}])
    for rnd, files in {1: {"checks": "GATE: FAIL"}, 2: {"checks": "GATE: PASS", "review-code": review("CHANGES", "a.py:1 x", "a.py:2 y")},
                       3: {"checks": "GATE: PASS", "review-code": review("PASS")}}.items():
        (jobs / "1-a" / f"round-{rnd}").mkdir(parents=True)
        for name, text in files.items():
            (jobs / "1-a" / f"round-{rnd}" / f"{name}.md").write_text(text, encoding="utf-8")
    run = lambda **more: {"agent": "builder", "model": "m", "ok": True, "class": "ok", "cost_usd": 1.0, "seconds": 60,
                          "day": at(15)[:10], "mcp": [], "context_sha256": None, **more}
    lines(jobs / "1-a" / "usage.jsonl", [run(), run(context_sha256="h", mcp=["docs"]), run(ok=False, **{"class": "quota"}),
                                         run(day="2026-01-01", cost_usd=99)])
    lines(jobs.parent / "journal" / "rows.jsonl", [
        {"day": at(10)[:10], "heading": "worked", "kind": "merged", "job": "1-a", "text": "t"},
        {"day": at(10)[:10], "ref": "PR-7", "kind": "escape", "at": at(10)}])
    return jobs


def test_statistics_have_no_value_without_samples():
    assert analytics.stats([]) is None
    assert analytics.stats([1, 2, 3, 4]) == {"n": 4, "avg": 2.5, "median": 2.5, "p75": 3.25, "p90": 3.7}


def test_local_numbers_count_only_the_window():
    d = analytics.local(project(), 30, NOW)
    s = d["summary"]
    assert (s["started"], s["merged"], s["stopped"], s["active"]) == (2, 1, 1, 2), s
    assert s["lead"]["median"] == 10 and s["rounds"] == 3 and s["cost_usd"] == 3.0, s
    assert d["checks"]["gate"] == {"FAIL": 1, "PASS": 2} and d["checks"]["gate_pass_rate"] == 0.6667, d["checks"]
    assert d["checks"]["acceptance"] == {"PASS": 1, "FAIL": 1, "MISSING": 1}, d["checks"]
    assert d["stage_time"]["gate"]["n"] == 3 and d["stage_time"]["intake"]["avg"] == 1.5, d["stage_time"]
    assert d["usage"]["runs"] == 3 and d["usage"]["held"] == 1 and d["knowledge"]["context_runs"] == 1, d["usage"]
    assert d["knowledge"]["gaps"][0]["ref"] == "PR-7" and d["security"]["approvals"] == {"ok": 0, "refused": 1}
    assert d["security"]["always_stop"] == {"auth": 1}, d["security"]
    assert {e["kind"] for e in d["errors"]["rows"]} == {"stage run", "job stopped", "red after merge"}, d["errors"]


def test_a_finding_is_addressed_only_by_a_later_pass_of_the_same_reviewer():
    jobs = project()
    q = analytics.local(jobs, 30, NOW)["reviewers"]["code"]
    assert (q["findings"], q["addressed"], q["changes"], q["pass"]) == (2, 2, 1, 1), q
    (jobs / "1-a" / "round-3" / "review-code.md").rename(jobs / "1-a" / "round-3" / "review-security.md")
    assert analytics.local(jobs, 30, NOW)["reviewers"]["code"]["addressed"] == 0, "another reviewer's pass counted"


def test_every_week_is_listed_and_an_empty_project_has_no_made_up_rates():
    d = analytics.local(Path(tempfile.mkdtemp()) / "jobs", 30, NOW)
    assert [w["week"] for w in d["weekly"]] == ["2026-11-23", "2026-11-30", "2026-12-07", "2026-12-14", "2026-12-21"]
    s = d["summary"]
    assert s["merged"] == 0 and s["lead"] is s["addressed_rate"] is s["cost_usd"] is d["checks"]["gate_pass_rate"] is None, s


RABBIT = "<!-- x -->\n\n**<picture><img alt=\"\"></picture> Major** · **Security & Privacy** · **Quick win**\n\nText"


def comment(cid, body, login="coderabbitai[bot]", kind="Bot", **more):
    return {"id": cid, "body": body, "user": {"login": login, "type": kind}, "created_at": at(5), "updated_at": at(5),
            "pull_request_url": "https://api.github.com/repos/o/r/pulls/7", "path": "a.py", **more}


def test_a_property_reads_as_the_ledger_would_state_it():
    jobs = project()
    prop = lambda id, *modes: [{"type": "property", "id": id}, {"type": "result", "id": id, "mode": "head", "result": "pass"},
                               *({"type": "result", "id": id, "mode": m, "result": "fail"} for m in modes)]
    lines(jobs / "1-a" / "properties.jsonl", prop("P1", "invalid") + prop("P2", "revert", "prove-it") + prop("P3")[:1])
    found = analytics.local(jobs, 30, NOW)["knowledge"]["properties"]
    assert found == {"failing": 1, "passing": 1, "unproven": 1}, f"an invalid fail after a pass still read as passing: {found}"


def test_bot_comments_are_read_as_each_bot_writes_them():
    assert analytics.finding(comment(1, RABBIT)) == ("major", "Security & Privacy", False)
    assert analytics.finding(comment(1, RABBIT + "\n\nAddressed in commit abc1234"))[2] is True
    assert analytics.finding(comment(1, "_🎯 Functional Correctness_ | _🟠 Major_\n")) == ("major", "Functional Correctness", False)
    codex = "**<sub><sub>![P1 Badge](https://img.shields.io/badge/P1-orange)</sub></sub>  Fix it**"
    assert analytics.finding(comment(1, codex, "codex[bot]")) == ("major", None, None), "an unreported fix is unknown, not no"
    assert analytics.finding(comment(1, "This is Critical", "other[bot]")) == (None, None, None)


def test_github_numbers():
    pr = {"number": 7, "title": "T", "html_url": "https://github.com/o/r/pull/7", "user": {"login": "op", "type": "User"},
          "state": "closed", "draft": False, "created_at": at(10), "updated_at": at(5), "merged_at": at(6)}
    run = lambda path, end: {"path": path, "status": "completed", "conclusion": end, "created_at": at(5)}
    raw = {"prs": [pr], "comments": [comment(1, RABBIT), comment(2, RABBIT, in_reply_to_id=1), comment(3, "mine", "op", "User"),
                                     comment(4, "a look", "peer", "User")],
           "runs": [run(".github/workflows/t.yml", "failure"), run(".github/workflows/t.yml", "cancelled"), run("dynamic/x", "failure")],
           "truncated": []}
    g = analytics.github(raw, 30, NOW)
    s = g["summary"]
    assert (s["merged"], s["findings"], s["human"], s["ci_failed"], s["ci_runs"]) == (1, 1, 1, 1, 2), s
    assert g["people"][0]["fixed_rate"] == 0 and g["everyone"] == ["op"] and g["weekly"][-1]["reviewed"] == 1, g
    other = analytics.github(raw, 30, NOW, author="peer")
    assert other["summary"]["findings"] == other["summary"]["merged"] == 0 and other["everyone"] == ["op"], other
    assert s["lead"]["median"] == 4 and s["addressed_rate"] == 0 and g["security"]["major"]["posted"] == 1, g
    raw["truncated"] = ["CI runs"]
    assert {w["ci_failed"] for w in analytics.github(raw, 30, NOW)["weekly"]} == {None}, "a week not fully read showed a count"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok {name}")
