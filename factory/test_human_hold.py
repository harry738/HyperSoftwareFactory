"""RM-002: once a job is handed to a person (the approver's ESCALATE, or a stop), no later APPROVE merges it unattended
before that person answers, and the hand-off itself is finished, not paid for again.

Run from anywhere: python factory/test_human_hold.py
Drives the real factory/bin/job and factory/bin/run in this process, on real files in a temporary factory home. The
stand-ins are the approver's CLI process, gh and git (with the clone, evidence and always-stop steps built on them).
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

HOME = Path(tempfile.mkdtemp(prefix="factory-human-hold-test-"))
(HOME / "projects" / "demo").mkdir(parents=True)
CONFIG = {**json.loads((ROOT / "factory" / "config.json").read_text(encoding="utf-8")),
          "unattended_merge": True, "evidence_gate": True, "retry_waits_seconds": [0, 0]}
(HOME / "projects" / "demo" / "config.json").write_text(json.dumps(CONFIG))
(HOME / "config.json").write_text('{"runner": "docker"}')
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="demo", FACTORY_GH="gh", FACTORY_CLAUDE="python")
proc.guard_gh = lambda *a, **k: None
proc.one_merge_base = lambda *a: None  # there is no clone here; factory/test_clean_copy.py tests it


def load(name):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


job, run = load("job"), load("run")
job_save = job.save
ID = "001-x"
D = job.JOBS / ID
W = SimpleNamespace()  # GitHub and the approver's script, set by fresh()


def sha():
    return f"{W.head:040x}"


def gh_and_git(cmd, cwd=None, check=True):
    done = lambda out="", code=0, err="": SimpleNamespace(returncode=code, stdout=out, stderr=err)  # noqa: E731
    if cmd[0] == "git":
        return done(sha() + "\n" if cmd[1] == "rev-parse" else "1\n" if cmd[1] == "rev-list" else "")
    assert not any("\0" in a or len(a.encode()) > 131000 for a in cmd), "the system refuses this argument"
    what = " ".join(cmd[1:3])
    if what == W.gh_fails:
        W.gh_fails = None
        raise job.Refused(f"`gh {what}` failed: HTTP 502")
    if what == "pr comment":
        W.posted.append(cmd[-1])
    if what == "pr view":
        return done(json.dumps({"state": "OPEN", "isDraft": False, "headRefOid": sha(), "baseRefName": job.BASE,
                                "mergeable": "CONFLICTING" if W.conflict else "MERGEABLE", "reviews": [], "files": [],
                                "comments": W.comments}))
    if what == "pr checks":
        return done(json.dumps([{"name": "test", "bucket": "fail" if W.ci_red else "pass", "link": ""}]))
    return done("[]" if cmd[1] == "api" else "{}")


job.run, job._operator, job._policy = gh_and_git, "op", "p"
job.always_stop = lambda j: []
job.write_evidence, job.post_evidence = lambda j: None, lambda j, written=None: None
job.import_commits = job.tip_of = lambda j: sha()
job.sync_clone = lambda j, merge=False: (0, "")
job.held_by_red_base = lambda j: True  # the real `job merge` stops right after it moved the job to merging


def time_passes():
    """What the job has on disk is now older than what comes next. The engine tells a new answer from an old
    one by file times, and two writes in one tick of the clock would tie."""
    for folder in (D, job.JOBS.parent / "runs" / ID):
        for f in folder.rglob("*"):
            at = f.stat().st_mtime - 2
            os.utime(f, (at, at))


def job_cmd(*args, stdin=""):
    """run.job in this process: (ok, output)."""
    time_passes()
    out, old, ok = io.StringIO(), sys.stdin, True
    sys.stdin = io.StringIO(stdin)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            job.main(list(args))
    except SystemExit as e:
        ok = not e.code
        out.write(e.code if isinstance(e.code, str) else "")
    finally:
        sys.stdin = old
        for f in job._locks.values():  # as when the process exits
            f.close()
        job._locks.clear()
    return ok, out.getvalue()


class Kill(BaseException):
    """The process dies here."""


def kill(*_):
    raise Kill


def approver_cli(job_id, cmd, cwd, env, stage, **_):
    """The CLI process: what this attempt leaves in /out (bytes are the whole file), what happens before the factory
    copies that, and how it ends."""
    W.asked += 1
    verdict, (how, result), *then = W.script.pop(0)
    if verdict is not None:
        text = f"{verdict}\n\n## Why\nthe approver says {verdict}\n".encode() if isinstance(verdict, str) else verdict
        (job.JOBS.parent / "runs" / ID / stage / "out" / "decision.md").write_bytes(text)
    for act in then:
        act()
    return how, {"session_id": "s", "total_cost_usd": 0.1, **result}, [], True


run.job, run.watch = job_cmd, approver_cli
OK = ("ok", {"subtype": "success", "result": "done"})
TIMEOUT = ("timeout", {})
ERROR = ("failed", {"is_error": True, "result": "boom"})
LOST = ("lost", {})
QUOTA = ("failed", {"is_error": True, "result": "API Error: 429 the usage limit is reached"})
PASSING = ("failed", {"is_error": True, "result": "API Error: 529 overloaded"})


def reviewed(n):
    """The files of a round that passed its gate and its review."""
    (D / f"round-{n}").mkdir(exist_ok=True)
    (D / f"round-{n}" / "checks.md").write_text(f"GATE: PASS\nCOMMIT: {sha()}\n\n")
    (D / f"round-{n}" / "review-code.md").write_text(f"VERDICT: PASS\nCOMMIT: {sha()}\n\n## Acceptance\n- AC-1: PASS\n\n"
                                                  "## Evidence\n- a.py:1\n")


def fresh(unattended=True):
    """A job in approve, round 1 of 3, with an open PR. Being in merging stands for merged: nothing after it asks a person."""
    shutil.rmtree(D, ignore_errors=True)
    shutil.rmtree(job.JOBS.parent / "runs", ignore_errors=True)
    W.__dict__.update(head=1, ci_red=False, conflict=False, comments=[], posted=[], gh_fails=None, asked=0, script=[])
    job.CONFIG["unattended_merge"] = run.CONFIG["unattended_merge"] = unattended
    assert (proc.merge_problem(job.CONFIG, job.CENTRAL) is None) == unattended
    D.mkdir(parents=True)
    reviewed(1)
    (D / "spec.md").write_text("## Acceptance criteria\n1. AC-1: works\n")
    (D / "job.json").write_text(json.dumps({
        "id": ID, "issue": 1, "title": "x", "stage": "approve", "round": 1, "round_limit": 3, "pr": 7, "pr_url": "u",
        "branch": "factory/001-x", "worktree": str(HOME / "none"), "started": "2026-01-01T00:00:00Z", "ended": None,
        "intake": {"risk": "medium", "surfaces": []}, "agents": {"builder": "sonnet", "reviewers": {"code": "sonnet"}},
        "reviews": {"code": "PASS"}, "gate": "PASS", "always_stop": [], "budget_usd": 15}))


def record():
    return json.loads((D / "job.json").read_text())


def step(*attempts):
    """One step of the run, with what each attempt of the approver writes and how it ends."""
    W.script = list(attempts)
    time_passes()
    with contextlib.redirect_stdout(io.StringIO()):
        run.step(record())
    return record()["stage"]


def ok(*args, stdin=""):
    done, said = job_cmd(*args, stdin=stdin)
    assert done, (args, said)
    return said


def retry():
    ok("retry", ID, ok("retry", ID).split()[-1])


def rebuild():
    """The new round builds, passes its gate and its review, and is back in approve."""
    assert record()["stage"] == "build", record()
    W.head, W.ci_red, W.conflict = W.head + 1, False, False
    (D / "build.md").write_text("STATUS: READY\n")
    ok("advance", ID, "gate")
    reviewed(record()["round"])
    ok("advance", ID, "review")
    ok("advance", ID, "approve")


def waits(stage):
    assert stage == "needs-human", f"nobody answered the ESCALATE, and the job is in {stage}"


# ---- A: a round nobody asked for keeps the hold --------------------------------


def test_a_ci_round_after_an_escalate_ends_with_a_person():
    fresh()
    waits(step(("ESCALATE", OK)))
    W.ci_red = True
    assert "round 2" in ok("pr-feedback", ID)
    assert record()["held"]
    rebuild()
    waits(step(("APPROVE", OK)))


def test_a_ci_round_after_a_stop_ends_with_a_person():
    fresh()
    waits(step((None, TIMEOUT)))
    W.ci_red = True
    ok("pr-feedback", ID)
    assert record()["held"]
    rebuild()
    waits(step(("APPROVE", OK)))


def test_a_round_that_began_before_the_hold_was_recorded_ends_with_a_person():
    """Automatic rounds that were under way when this version was installed: no `held` in job.json."""
    for start in ("pr-feedback", "policy-round"):
        fresh()
        waits(step(("ESCALATE", OK)))
        W.ci_red = True
        ok(start, ID, stdin="one more look")
        (D / "job.json").write_text(json.dumps({k: v for k, v in record().items() if k != "held"}))
        (D / "feedback-2.md").write_text("# Feedback 2\n\nFrom the factory: the pull request conflicts with main.\n")
        rebuild()
        waits(step(("APPROVE", OK)))


def test_a_policy_round_after_an_escalate_ends_with_a_person():
    fresh()
    waits(step(("ESCALATE", OK)))
    assert "round 2" in ok("policy-round", ID, stdin="one more look")
    assert record()["held"]
    rebuild()
    waits(step(("APPROVE", OK)))


# ---- B: a hand-off that was cut off is finished, and no second approver is asked ----


def test_an_escalate_whose_hand_off_failed_is_handed_over_by_the_next_run():
    for end, gh_fails in ((OK, "issue edit"), (ERROR, None)):
        fresh()
        W.gh_fails = gh_fails
        step(("ESCALATE", end))
        waits(step(("APPROVE", OK)))
        assert W.asked == 1, "a second approver was paid for"
        assert (D / "decision.md").read_text().startswith("ESCALATE")


def test_an_escalate_is_seen_whatever_the_file_times_say():
    """A coarse clock, or a file of the round written or touched after the decision."""
    fresh()
    W.gh_fails = "issue edit"
    step(("ESCALATE", OK))
    at = (D / "decision.md").stat().st_mtime
    for later in (0, 60):
        os.utime(D / "round-1" / "checks.md", (at + later, at + later))
        W.gh_fails = "issue edit"
        step(("APPROVE", OK))
        assert W.asked == 1 and record()["stage"] == "approve", (later, record()["stage"])
    waits(step(("APPROVE", OK)))


def test_an_answered_escalate_does_not_stop_the_next_round():
    fresh()
    waits(step(("ESCALATE", OK)))
    ok("feedback", ID, stdin="the refund limit is fine")
    rebuild()
    assert step(("APPROVE", OK)) == "merging" and W.asked == 2
    assert (D / "round-2" / "previous-decision.md").exists(), "the new approver can still read it"


def test_an_escalate_that_was_never_copied_out_is_handed_over():
    """The factory is killed after the approver wrote its answer and before it copied the file."""
    for path in ("decision.md", "job/decision.md"):
        fresh()
        out = job.JOBS.parent / "runs" / ID / "approver" / "out"
        with contextlib.suppress(Kill):
            step(("ESCALATE", OK, lambda: move(out, path), kill))
        assert record()["stage"] == "approve" and not (D / "decision.md").exists()
        waits(step(("APPROVE", OK)))
        assert W.asked == 1 and "the approver says ESCALATE" in (D / "decision.md").read_text(), path
        ok("feedback", ID, stdin="go on")  # answered: the copy still in the output folder is not this round's
        rebuild()
        assert step(("APPROVE", OK)) == "merging"
    fresh()
    with contextlib.suppress(Kill):
        step(("ESCALATE", OK, kill))
    ok("stop", ID, stdin="stopped by hand")
    retry()
    waits(step(("APPROVE", OK)))


def move(out, path):
    (out / path).parent.mkdir(exist_ok=True)
    (out / "decision.md").replace(out / path)


def test_an_approve_that_was_never_copied_out_is_asked_again():
    fresh()
    with contextlib.suppress(Kill):
        step(("APPROVE", OK, kill))
    assert step(("APPROVE", OK)) == "merging" and W.asked == 2


def test_a_run_that_lost_its_claim_leaves_the_escalate_to_the_next_run():
    fresh()
    assert step(("ESCALATE", LOST)) == "approve", "another run may hold the job"
    waits(step(("APPROVE", OK)))
    assert W.asked == 1


def test_an_escalate_before_the_usage_limit_is_handed_over():
    fresh()
    W.halted = False
    try:
        step(("ESCALATE", QUOTA))
    except run.Halt:
        W.halted = True
    assert W.halted and record()["stage"] == "approve"
    waits(step(("APPROVE", OK)))
    assert W.asked == 1


def test_an_old_escalate_does_not_finish_another_stage():
    fresh()
    waits(step(("ESCALATE", OK)))
    ok("feedback", ID, stdin="go on")
    for agent in ("builder", "reviewer-code"):
        W.script = [(None, ERROR)]
        with contextlib.redirect_stdout(io.StringIO()):
            assert not run.run_agent(record(), agent, "x"), f"the {agent}'s run failed"


# ---- An answer that is not exactly APPROVE is a person's -------------------------


def test_only_an_exact_approve_merges():
    for text in ("ESCALATE: payments", "escalate", "**ESCALATE**", "\nESCALATE", "\ufeffESCALATE", "# ESCALATE",
                 "ESCALATE.", "APPROVE, but look at the refunds"):
        fresh()
        said = f"{text}\n\n## Why\nthe refunds\n"
        waits(step((said.encode(), OK), ("APPROVE", OK)))
        assert W.asked == 1, text
        assert "needs a human" in W.posted[-1] and text.strip() in W.posted[-1], W.posted


def test_an_answer_that_cannot_be_posted_as_it_is_still_reaches_a_person():
    for text in (b"ESCALATE\n\n## Why\n\xff\xfe refunds\n", b"ESCALATE\n\n## Why\n\0 refunds\n", b"ESCALATE", b"",
                 b"ESCALATE\n\n" + "\u20ac".encode() * 200000):
        fresh()
        W.gh_fails = "issue edit"
        step((text, OK))
        waits(step(("APPROVE", OK)))
        assert W.asked == 1, text[:40]
        job.kaizen._decision_why(job.JOBS, ID)  # the journal reads it too
        fresh()
        W.gh_fails = "issue edit"
        step((text, OK))
        ok("stop", ID, stdin="stopped by hand")
        retry()
        waits(step(("APPROVE", OK)))
    fresh()
    assert step((b"APPROVE\n\n## Why\n\xff\n", OK)) == "merging"


# ---- C: a held job's APPROVE goes to the person ---------------------------------


def test_a_held_job_that_is_approved_goes_to_the_person_once():
    fresh()
    waits(step(("ESCALATE", OK)))
    W.conflict = True
    assert "merge-main round 2" in ok("merge-main", ID)
    rebuild()
    W.gh_fails = "issue edit"
    assert step(("APPROVE", OK)) == "approve"
    done, said = job_cmd("advance", ID, "merging")
    assert not done and "has not answered" in said, said
    waits(step(("APPROVE", OK)))
    assert W.asked == 2, "an approver was paid for again"


def test_an_approve_nobody_holds_cannot_be_sent_to_a_person():
    fresh()
    (D / "decision.md").write_text("APPROVE\n\n## Why\nok\n")
    done, said = job_cmd("advance", ID, "needs-human")
    assert not done and "not ESCALATE" in said, said


# ---- D: a limit does not replace the approver's ESCALATE -------------------------


def test_an_escalate_from_a_run_that_hit_its_limit_is_the_decision():
    for end in (TIMEOUT, ("stall", {}), ("failed", {"subtype": "error_max_turns"})):
        fresh()
        waits(step(("ESCALATE", end)))
        if record().get("stopped_in"):  # the person is shown only the limit, and approves a retry of it
            retry()
            waits(step(("APPROVE", OK)))
        assert "the approver says ESCALATE" in (D / "decision.md").read_text(), "the person never sees the ESCALATE"
        assert not record().get("stopped_in") and not job_cmd("retry", ID)[0], "a retry would ask another approver"


def test_a_stop_over_an_unseen_escalate_keeps_the_hold_through_a_retry():
    fresh()
    W.gh_fails = "issue edit"
    step(("ESCALATE", OK))
    ok("stop", ID, stdin="stopped by hand")
    shutil.rmtree(job.JOBS.parent / "runs")  # the hold is in job.json: it does not need the approver's own copy
    retry()
    waits(step(("APPROVE", OK)))


def late_escalate():
    (job.JOBS.parent / "runs" / ID / "approver" / "out" / "decision.md").write_bytes(
        b"ESCALATE\n\n## Why\nthe approver says ESCALATE\n")


def test_a_stop_while_the_approver_runs_does_not_lose_its_escalate():
    fresh()
    waits(step((None, OK, lambda: ok("stop", ID, stdin="stopped by hand"), late_escalate)))
    assert not record().get("held")
    assert "the approver says ESCALATE" in (D / "decision.md").read_text()
    retry()
    assert "the approver says ESCALATE" in (D / "round-1" / "previous-decision.md").read_text()
    waits(step(("APPROVE", OK)))


def test_a_stop_and_a_retry_while_the_approver_runs_do_not_lose_its_escalate():
    fresh()

    def stop_and_retry():
        ok("stop", ID, stdin="stopped by hand")
        retry()

    waits(step((None, OK, stop_and_retry, late_escalate)))


def test_a_second_stop_over_the_approvers_escalate_keeps_the_hold():
    """The first stop's hand-off fails, and then the approver's ESCALATE is copied over the stop's text."""
    fresh()

    def failed_stop():
        W.gh_fails = "issue edit"
        assert not job_cmd("stop", ID, stdin="stopped by hand")[0]
        W.gh_fails = "issue edit"

    assert step(("ESCALATE", OK, failed_stop)) == "approve"
    ok("stop", ID, stdin="stopped by hand")
    retry()
    waits(step(("APPROVE", OK)))


def test_a_stop_killed_at_any_point_can_be_retried():
    for name in ("save", "hand_to_human"):  # before and after it is recorded
        fresh()
        whole = getattr(job, name)
        setattr(job, name, lambda j, whole=whole: kill() if j.get("stopped_in") else whole(j))
        try:
            step((None, TIMEOUT))
            raise AssertionError("not killed")
        except Kill:
            pass
        finally:
            setattr(job, name, whole)
        assert W.asked == 1
        if step(("APPROVE", OK)) == "needs-human":
            retry()
            step(("APPROVE", OK))
        assert record()["stage"] == "merging", name


def test_a_retry_killed_before_it_is_saved_can_be_repeated_or_answered():
    for verdict, answer, end in ((None, retry, "merging"), ("ESCALATE", retry, "needs-human"),
                                 (None, lambda: (ok("feedback", ID, stdin="go on"), rebuild()), "merging")):
        fresh()
        waits(step((None, OK, lambda: ok("stop", ID, stdin="stopped by hand"), late_escalate) if verdict
                   else (None, TIMEOUT)))
        job.save = lambda j: kill() if j["stage"] == "approve" else job_save(j)
        try:
            retry()
            raise AssertionError("not killed")
        except Kill:
            pass
        finally:
            job.save = job_save
        assert record()["stage"] == "needs-human"
        answer()
        assert step(("APPROVE", OK)) == end


def test_an_answer_after_a_cut_off_stop_is_not_the_stops():
    """A stop killed before it wrote its reason: the next approver's ESCALATE needs an answer, not a retry."""
    fresh()
    job.escalate, whole = kill, job.escalate
    try:
        step((None, TIMEOUT))
    except Kill:
        pass
    finally:
        job.escalate = whole
    waits(step(("ESCALATE", OK)))
    assert not record().get("stopped_in") and not job_cmd("retry", ID)[0]


def test_a_limit_with_no_verdict_can_still_be_retried():
    fresh()
    waits(step((None, TIMEOUT)))
    assert record()["stopped_in"] == "approve"
    retry()
    assert record()["stage"] == "approve"
    assert step(("APPROVE", OK)) == "merging", "the person answered the stop"
    fresh()
    ok("stop", ID, stdin="stopped by hand\r\nfor a look\r\n")
    retry()
    assert step(("APPROVE", OK)) == "merging", "the stop's own text was taken for the approver's"


def test_a_limit_whose_hand_off_failed_can_still_be_retried():
    fresh()
    W.gh_fails = "issue edit"
    with contextlib.suppress(run.Halt):
        step(("APPROVE", TIMEOUT))  # an APPROVE from a run that hit its limit does not undo the stop
    assert record()["stage"] == "approve"
    waits(step(("APPROVE", OK)))
    assert W.asked == 1
    retry()
    assert step(("APPROVE", OK)) == "merging"


def test_a_person_sees_the_escalate_before_an_answer_counts():
    """A stop writes over the approver's ESCALATE, or is posted before it: `job feedback` answers what was posted."""
    fresh()
    with contextlib.suppress(Kill):
        step(("ESCALATE", OK, kill))
    ok("stop", ID, stdin="stopped by hand")
    assert "stopped by hand" in W.posted[-1] and "the approver says ESCALATE" in W.posted[-1], W.posted
    ok("feedback", ID, stdin="go on")
    rebuild()
    assert step(("APPROVE", OK)) == "merging", "the person answered both"
    for answer in ("feedback", "comment"):
        fresh()
        ok("stop", ID, stdin="stopped by hand")
        (job.JOBS.parent / "runs" / ID / "approver" / "out").mkdir(parents=True)
        late_escalate()
        W.comments = [{"createdAt": "2998-01-01T00:00:00Z", "body": "/factory go on", "author": {"login": "op"}}]
        done, said = job_cmd(*(("feedback", ID) if answer == "feedback" else ("pr-feedback", ID)), stdin="go on")
        assert "after the job stopped" in said and not done, said
        assert record()["stage"] == "needs-human" and "the approver says ESCALATE" in W.posted[-1], W.posted
        ok("feedback", ID, stdin="go on")
        rebuild()
        assert step(("APPROVE", OK)) == "merging", answer


def test_feedback_is_refused_only_for_an_answer_that_came_after_the_stop():
    fresh()
    waits(step(("ESCALATE", OK)))
    ok("feedback", ID, stdin="go on")
    ok("stop", ID, stdin="stopped in build")  # round 1's answered ESCALATE is still in the output folder
    ok("feedback", ID, stdin="go on")
    rebuild()
    assert step(("APPROVE", OK)) == "merging"
    fresh()
    waits(step((None, TIMEOUT)))
    late_escalate()
    W.ci_red = True
    ok("pr-feedback", ID)  # nobody answered, so CI may start its round, and the hold stays
    rebuild()
    waits(step(("APPROVE", OK)))


def test_an_answer_the_factory_cannot_read_goes_to_a_person():
    for text, end in ((b"ESCALATE\n" + b"x" * (proc.OUTPUT_LIMIT + 1), "file"), (b"ESCALATE\n", "folder")):
        fresh()
        out = job.JOBS.parent / "runs" / ID / "approver" / "out" / "decision.md"
        W.script = [(text, OK, lambda out=out, end=end: end == "folder" and (out.unlink(), out.mkdir()))]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with contextlib.suppress(run.Halt):
                run.step(record())
        if record()["stage"] == "approve":
            step(("APPROVE", OK))
        waits(record()["stage"])
        assert W.asked == 1 and "could not be read" in W.posted[-1], (end, W.asked, W.posted)
        ok("feedback", ID, stdin="go on")
        rebuild()
        assert step(("APPROVE", OK)) == "merging", "the old answer was taken for this round's"


def test_a_rescued_approve_never_stands_for_the_next_approver():
    for text in (b"APPROVE\rignored", b"APPROVE\r\nok", b" APPROVE \nok"):
        fresh()
        with contextlib.suppress(Kill):
            step((text, OK, kill))
        with contextlib.redirect_stderr(io.StringIO()), contextlib.suppress(run.Halt):
            step((None, OK))
        assert W.asked == 2 and record()["stage"] == "approve", text


def test_a_stop_from_before_the_update_can_still_be_retried():
    """Its hand-off failed under the version before this one, which kept no `stopped_why`."""
    fresh()
    (D / "decision.md").write_text("ESCALATE\n\n## Why\nstopped: a limit\n")
    (D / "job.json").write_text(json.dumps({**record(), "stopped_in": "approve"}))
    waits(step(("APPROVE", OK)))
    assert record()["stopped_in"] == "approve"
    retry()


# ---- E: a second attempt does not replace the ESCALATE ----------------------------


def test_an_escalate_before_a_passing_error_is_not_asked_again():
    fresh()
    waits(step(("ESCALATE", PASSING), ("APPROVE", OK)))
    assert W.asked == 1, "the approver was asked again after its ESCALATE"


# ---- What must stay as it was ----------------------------------------------------


def test_a_persons_answer_clears_the_hold():
    for answer in ("feedback", "comment"):
        fresh()
        waits(step(("ESCALATE", OK)))
        W.ci_red = True
        ok("pr-feedback", ID)
        rebuild()
        waits(step(("APPROVE", OK)))
        if answer == "feedback":
            ok("feedback", ID, stdin="go on")
        else:
            W.comments = [{"createdAt": "2999-01-01T00:00:00Z", "body": "/factory go on", "author": {"login": "op"}}]
            ok("pr-feedback", ID)
        assert not record().get("held"), answer
        rebuild()
        assert step(("APPROVE", OK)) == "merging", answer


def test_supervised_mode_still_hands_every_verdict_to_a_person():
    for verdict in ("APPROVE", "ESCALATE"):
        fresh(unattended=False)
        waits(step((verdict, OK)))
        assert (D / "decision.md").read_text().startswith(verdict)
        W.ci_red = True
        ok("pr-feedback", ID)
        rebuild()
        waits(step(("APPROVE", OK)))


if __name__ == "__main__":
    failed = 0
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                try:
                    fn()
                    print("ok", name)
                except Exception as e:  # noqa: BLE001 - a crash of the code under test is a failure too
                    failed += 1
                    print("FAILED", name, "-", type(e).__name__, str(e)[:300])
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
    sys.exit(1 if failed else 0)
