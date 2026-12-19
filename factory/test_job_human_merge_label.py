"""Issue #547 (RM-082, slice 2): the job's PR gets the human-merge label wherever an always-stop rule applies.

Run from anywhere: python factory/test_job_human_merge_label.py
"""

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from test_i323_always_stop import load_job, make_approved_job

LABEL_CALL = ("pr", "edit", "42", "--add-label", "human-merge")


def saved(mod, j):
    return json.loads((mod.JOBS / j["id"] / "job.json").read_text(encoding="utf-8"))


def review_job(mod, tmp, job_id, issue_labels=(), changed=(), fail_label=False):
    """A job in review whose reviews passed, with stand-ins around the real advance() and always_stop()."""
    j = make_approved_job(mod, tmp, job_id)
    j["stage"], j["reviewed_head"] = "review", None
    mod.save(j)
    calls = []

    def fake_gh(*args, **kwargs):
        calls.append(args)
        if fail_label and args == LABEL_CALL:
            raise mod.Refused("gh: label not found")
        return ""

    def fake_git(job, *args, **kwargs):
        if args and args[0] == "rev-parse":
            return SimpleNamespace(returncode=0, stdout="abc123\n", stderr="")
        if args and args[0] == "diff":
            return SimpleNamespace(returncode=0, stdout="".join(n + "\0" for n in changed), stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    mod.gh = fake_gh
    # #544 turned the evidence gate on in the shared load_job; these tests are about the label, and
    # test_evidence_merge_stop covers the evidence stop, so leave it out of always_stop here.
    mod.CONFIG = {**mod.CONFIG, "evidence_gate": False}
    mod.git = fake_git
    mod.gh_json = lambda *args, **kwargs: {"labels": [{"name": n} for n in issue_labels]}
    mod.check_reviews_done = lambda job: None
    mod.write_evidence = lambda job: (None, "not written in this test")
    mod.post_evidence = lambda job, written=None: None
    mod.file_follow_ups = lambda job: None
    mod.stop_dev_server = lambda job: None
    mod.round_record = SimpleNamespace(read_review=mod.round_record.read_review,
                                       read_gate=lambda p: {"COMMIT": "abc123"})
    return j, calls


def test_review_pass_labels_pr_when_issue_is_labelled():
    with tempfile.TemporaryDirectory(prefix="factory-i547-issue-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        j, calls = review_job(mod, tmp, "547-issue", issue_labels=["human-merge"])
        mod.save(mod.advance(j, "approve"))
        assert LABEL_CALL in calls, calls
        got = saved(mod, j)
        assert got["stage"] == "approve", got
        assert got["always_stop"] == ["the issue is labelled `human-merge`"], got


def test_review_pass_labels_pr_when_sensitive_path_changes():
    with tempfile.TemporaryDirectory(prefix="factory-i547-sensitive-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        mod.CONFIG["sensitive_paths"] = ["factory/bin/*"]
        j, calls = review_job(mod, tmp, "547-sensitive", changed=["factory/bin/job", "README.md"])
        mod.save(mod.advance(j, "approve"))
        assert LABEL_CALL in calls, calls
        got = saved(mod, j)
        assert got["stage"] == "approve", got
        assert got["always_stop"] == ["it changes sensitive paths: factory/bin/job"], got


def test_review_pass_without_stop_adds_no_label():
    with tempfile.TemporaryDirectory(prefix="factory-i547-none-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        mod.CONFIG["sensitive_paths"] = ["factory/bin/*"]
        j, calls = review_job(mod, tmp, "547-none", issue_labels=["bug"], changed=["README.md"])
        mod.save(mod.advance(j, "approve"))
        assert not [c for c in calls if "--add-label" in c and "human-merge" in c], calls
        got = saved(mod, j)
        assert got["stage"] == "approve", got
        assert got["always_stop"] == [], got


def test_review_pass_refuses_move_when_label_call_fails():
    with tempfile.TemporaryDirectory(prefix="factory-i547-refused-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        j, calls = review_job(mod, tmp, "547-refused", issue_labels=["human-merge"], fail_label=True)
        try:
            mod.save(mod.advance(j, "approve"))
        except mod.Refused:
            pass
        else:
            raise AssertionError("advance did not raise Refused")
        assert LABEL_CALL in calls, calls
        assert saved(mod, j)["stage"] == "review"


def merge_stand_ins(mod, stops, fail_label=False):
    """Stand-ins for merge_alone: `stops` gives always_stop()'s answer on each call, in order."""
    calls, pushed, merged, answers = [], [], [], list(stops)

    def fake_gh(*args, **kwargs):
        calls.append(args)
        if fail_label and args == LABEL_CALL:
            raise mod.Refused("gh: label not found")
        return ""

    def fake_git(job, *args, **kwargs):
        if args and args[0] == "push":
            pushed.append(args)
        if args and args[0] == "rev-parse":
            return SimpleNamespace(returncode=0, stdout="abc123\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    mod.cost_usd = lambda job: 0.0
    mod.always_stop = lambda job: answers.pop(0)
    mod.pr_state = lambda job: "OPEN"
    mod.held_by_red_base = lambda job: False
    mod.hand_to_human = lambda job: None
    mod.wait_for_ci = lambda job: None
    mod.file_flake_issue = lambda: None
    mod.merge_when_allowed = lambda job, sha: merged.append(sha)
    mod.subprocess.run = lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr="")
    mod.round_record = SimpleNamespace(read_review=mod.round_record.read_review,
                                       read_gate=lambda p: {"COMMIT": "abc123"})
    mod.git = fake_git
    mod.gh = fake_gh
    mod.gh_json = lambda *args, **kwargs: {"isDraft": False, "baseRefName": "main", "mergeable": "MERGEABLE"}
    return calls, pushed, merged


def test_merge_labels_pr_before_first_escalation():
    with tempfile.TemporaryDirectory(prefix="factory-i547-merge-first-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        j = make_approved_job(mod, tmp, "547-merge-first")
        calls, pushed, merged = merge_stand_ins(mod, [["the issue is labelled `human-merge`"]])
        mod.merge_alone(j)
        assert LABEL_CALL in calls, calls
        assert not pushed and not merged, (pushed, merged)
        assert saved(mod, j)["stage"] == "needs-human"


def test_merge_labels_pr_before_post_ci_escalation():
    with tempfile.TemporaryDirectory(prefix="factory-i547-merge-recheck-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        j = make_approved_job(mod, tmp, "547-merge-recheck")
        calls, pushed, merged = merge_stand_ins(mod, [[], ["the issue is labelled `human-merge`"]])
        mod.merge_alone(j)
        assert calls.count(LABEL_CALL) == 1, calls
        assert pushed, "expected the branch push before the post-CI re-check"
        assert not merged, merged
        got = saved(mod, j)
        assert got["stage"] == "needs-human", got
        assert got["always_stop"] == ["the issue is labelled `human-merge`"], got


def test_merge_escalates_when_label_call_fails():
    with tempfile.TemporaryDirectory(prefix="factory-i547-merge-refused-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        j = make_approved_job(mod, tmp, "547-merge-refused")
        calls, pushed, merged = merge_stand_ins(mod, [["the issue is labelled `human-merge`"]], fail_label=True)
        mod.merge_alone(j)
        assert LABEL_CALL in calls, calls
        assert not pushed, f"git push was called: {pushed}"
        assert not merged, f"merge_when_allowed was called: {merged}"
        got = saved(mod, j)
        assert got["stage"] == "needs-human", got
        assert got["always_stop"] == ["the issue is labelled `human-merge`"], got


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
