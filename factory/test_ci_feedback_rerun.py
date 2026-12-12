"""Issue #479 (RM-003): a failed CI check's feedback names the check, the failing test file (scripts/test.sh's
`test.sh: FAILED <file>` line) and the last 40 lines of its log; a failure only in test files the branch does not
touch is re-run once, with no build round, and recorded in events.jsonl; a second failure on the same head, a
failure in a touched file, or one whose file cannot be named goes to build as before.

Run from anywhere: python factory/test_ci_feedback_rerun.py
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_run as e2e  # noqa: E402


def waiting(n):
    """Issue n's job, waiting for the operator on its PR."""
    e2e.label(n)
    res = e2e.factory("run", "demo")
    assert res.returncode == 0, res.stdout + res.stderr
    j = e2e.job_for_issue(n)
    assert j["stage"] == "needs-human" and j["pr"], j
    return j


def fail_ci(j, run_id, name, log, files, sha):
    """The PR's head is `sha`, touches `files`, and its check `name` failed with `log`, or with no log for None."""
    def change(s):
        pr = next(p for p in s["prs"] if p["number"] == j["pr"])
        pr.update(headRefOid=sha, files=files, checks=[
            {"name": name, "bucket": "fail", "link": f"https://example.test/o/r/actions/runs/{run_id}/job/{run_id}"}])
        if log is not None:
            s.setdefault("logs", {})[str(run_id)] = log
    e2e.gh_state(change)


def log(file, filler=0):
    lines = [f"filler line {k}" for k in range(filler)] + ["Traceback (most recent call last):",
                                                            "PermissionError: [WinError 5] Access is denied"]
    lines += [f"test.sh: FAILED {file} (exit 1)"] if file else []
    return "\n".join(f"test (ubuntu)\tRun tests\t2026-12-12T00:00:00Z {line}" for line in lines)


def feedbacks(j):
    return sorted((e2e.JOBS / j["id"]).glob("feedback-*.md"))


def reruns(j):
    return e2e.gh_state().get("rerun_prs", []).count(j["pr"])


def test_an_untouched_failure_is_rerun_once_then_goes_to_build():
    j = waiting(50)
    fail_ci(j, 911, "tests-a", log("factory/test_other.py", filler=60), ["factory/bin/job"], "sha50")
    said = e2e.job_cmd("pr-feedback", j["id"])
    assert "re-ran it once" in said and "factory/test_other.py" in said and reruns(j) == 1, said
    after = e2e.job_for_issue(50)
    assert after["stage"] == "needs-human" and after["round"] == j["round"] and not feedbacks(j), after
    row = [e for e in e2e.events(50) if e.get("type") == "ci-rerun"]
    assert row and row[-1]["sha"] == "sha50" and row[-1]["files"] == ["factory/test_other.py"], row
    assert "nothing" in e2e.job_cmd("pr-feedback", j["id"]), "the re-run is running: no round meanwhile"
    # The re-run fails too, on the same head: a build round, with the check, the file and the log's tail.
    fail_ci(j, 911, "tests-a", log("factory/test_other.py", filler=60), ["factory/bin/job"], "sha50")
    said = e2e.job_cmd("pr-feedback", j["id"])
    assert "feedback-1.md" in said and reruns(j) == 1, said
    text = feedbacks(j)[-1].read_text()
    assert "- tests-a: https://example.test/o/r/actions/runs/911/job/911" in text, text
    assert "failing test file: factory/test_other.py" in text and "PermissionError" in text, text
    assert "filler line 59" in text and "filler line 20" not in text, "only the last 40 lines"
    assert "\tRun tests\t" not in text, text
    assert e2e.job_for_issue(50)["stage"] == "build"


def test_a_failure_in_a_touched_test_file_goes_to_build():
    j = waiting(51)
    fail_ci(j, 912, "tests-b", log("factory/test_mine.py"), ["factory/test_mine.py"], "sha51")
    said = e2e.job_cmd("pr-feedback", j["id"])
    assert "feedback-1.md" in said and reruns(j) == 0, said
    assert "failing test file: factory/test_mine.py" in feedbacks(j)[-1].read_text()


def test_a_failure_with_no_named_file_goes_to_build():
    for n, run_id, text in ((52, 913, log(None)), (53, 914, None)):  # no FAILED line; no log at all
        j = waiting(n)
        fail_ci(j, run_id, f"tests-{n}", text, ["factory/bin/job"], f"sha{n}")
        said = e2e.job_cmd("pr-feedback", j["id"])
        assert "feedback-1.md" in said and reruns(j) == 0, said
        assert "failing test file" not in feedbacks(j)[-1].read_text()
        assert not [e for e in e2e.events(n) if e.get("type") == "ci-rerun"]


if __name__ == "__main__":
    e2e.set_up()
    e2e.test_onboard_registers_clones_and_reports()
    res = e2e.factory("run", "demo")  # issue 1, labelled by set_up, out of the way first
    assert res.returncode == 0, res.stdout + res.stderr
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
