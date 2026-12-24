"""RM-013 slice 5: with config.json `plan_gate` on, a job stops after its spec until a person approves that exact spec
with `job plan`; `job advance <job> build` refuses it otherwise.

Run from anywhere: python factory/test_plan_gate.py
No model calls, no network: a temporary FACTORY_HOME, real `job` processes, and FACTORY_GH pointed at a stand-in.
"""

import importlib.machinery
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if not sys.flags.utf8_mode:  # as proc.setup() does when run loads: re-exec once, before any files are made
    sys.exit(subprocess.call([sys.executable, "-X", "utf8", *sys.argv]))
ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-plan-gate-"))
HOME, JOBS = TMP / "home", TMP / "home" / "work" / "demo" / "jobs"
CONFIG = HOME / "projects" / "demo" / "config.json"
CONFIG.parent.mkdir(parents=True)
(HOME / "work" / "demo" / "repo").mkdir(parents=True)  # gh runs from the clone
GH = TMP / "gh.py"  # logs every call; any view is an issue whose author is the operator
GH.write_text("""import json, sys
from pathlib import Path
with (Path(sys.argv[0]).parent / "calls.jsonl").open("a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if "--jq" in sys.argv:
    print("operator")
elif "view" in sys.argv:
    print(json.dumps({"number": 5, "title": "t", "body": "## Acceptance\\n- it works\\n", "author": {"login": "operator"},
                      "labels": [], "state": "OPEN", "url": "https://example.invalid/5", "comments": []}))
""")
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="demo", PYTHONUTF8="1",
                  FACTORY_GH=shlex.join([Path(sys.executable).as_posix(), GH.as_posix()]))
for name in ("GH_TOKEN", "GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
    os.environ.pop(name, None)

ISSUE = "# Issue #5: t\n\n## Body\n\n> ## Acceptance\n> - it works\n"
SPEC = "## Acceptance criteria\n1. AC-1: it works. Check: ls\n"
NARROWED = "## Acceptance criteria\n1. AC-1: it runs. Check: ls\n\nNARROWED: AC-1: too vague\n"
D = JOBS / "job-5"
OFF = object()


def setup(gate="medium", stage="needs-human", risk="medium", spec=SPEC, central=None, **extra):
    """A job after its spec; by default one that the plan gate stopped."""
    (TMP / "calls.jsonl").unlink(missing_ok=True)
    shutil.rmtree(JOBS, ignore_errors=True)
    D.mkdir(parents=True)
    config = json.loads((ROOT / "factory" / "config.json").read_text())
    CONFIG.write_text(json.dumps({**config, "holdouts": True, **({} if gate is OFF else {"plan_gate": gate})}))
    (HOME / "config.json").write_text(json.dumps(central or {}))
    (D / "intake.md").write_text(f"DECISION: ACCEPT\nRISK: {risk}\n\nok\n")
    (D / "issue.md").write_text(ISSUE)
    (D / "spec.md").write_text(spec)
    (D / "decision.md").write_text("ESCALATE\n\n## Why\nx\n")
    save({"id": "job-5", "issue": 5, "title": "t", "stage": stage, "round": 0, "round_limit": 3, "pr": None,
          "branch": "factory/job-5", "worktree": str(TMP / "none"), "gate": None, "reviews": {},
          "intake": {"decision": "ACCEPT", "rescoped": False, "risk": risk, "surfaces": [], "grade": None},
          "agents": {"reviewers": {"code": "haiku"}}, "ended": None,
          **({"stopped_in": "spec", "plan_stop": proc.file_sha256(D / "spec.md")} if stage == "needs-human" else {}),
          **extra})


def save(j):
    (D / "job.json").write_text(json.dumps(j))


def load():
    return json.loads((D / "job.json").read_text())


def job(*args, stdin=""):
    res = subprocess.run([sys.executable, str(BIN / "job"), *args], capture_output=True, text=True, input=stdin)
    return res.returncode, res.stdout + res.stderr


def approvals():
    path = JOBS / "events.jsonl"
    return [r for r in map(json.loads, path.read_text().splitlines() if path.exists() else []) if "approval" in r]


def calls():
    path = TMP / "calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def refused(*args, why):
    before = load()
    code, out = job(*args)
    assert code == 1 and why in out and "Traceback" not in out, (args, out)
    assert load() == before and not calls(), (out, calls())
    return out


def test_plan_gate_needs():
    for config in ({}, {"plan_gate": None}, {"plan_gate": False}):
        assert not any(proc.plan_gate_needs(config, r) for r in ("low", "medium", "high", None)), config
    held = lambda v: [r for r in ("low", "medium", "high", None, "odd") if proc.plan_gate_needs({"plan_gate": v}, r)]
    assert held("high") == ["high", None, "odd"], held("high")
    assert held("medium") == ["medium", "high", None, "odd"], held("medium")
    for v in (True, "low", "hihg", 0, "", []):
        assert held(v) == ["low", "medium", "high", None, "odd"], (v, held(v))


def test_advance_refuses_build_without_a_matching_approval():
    for plan in ({}, {"plan": {"spec_sha256": "0" * 64}}, {"plan": {"spec_sha256": None}}):
        setup(stage="spec", **plan)
        refused("advance", "job-5", "build", why="job plan job-5")
    for stopped in ("spec", "intake"):  # a feedback file written by hand is no way round it, wherever the job stopped
        setup(stopped_in=stopped)
        os.utime(D / "decision.md", (1, 1))
        (D / "feedback-1.md").write_text("go\n")
        refused("advance", "job-5", "build", why="job plan job-5")
        for name in ("spec.md", "intake.md"):  # no spec and no approval do not match each other
            (D / name).unlink()
        save({**load(), "intake": None})
        refused("advance", "job-5", "build", why="job plan job-5")
    for kw in ({"gate": OFF}, {"gate": None}, {"gate": False}, {"gate": "high"}, {"gate": "medium", "risk": "low"}):
        setup(stage="spec", **kw)
        code, out = job("advance", "job-5", "build")
        assert code == 0 and load()["stage"] == "build" and load()["round"] == 1, (kw, out)


def test_a_lower_risk_in_intake_md_does_not_release_the_job():
    def rate(risk):
        (D / "intake.md").write_text(f"DECISION: ACCEPT\nRISK: {risk}\n\nok\n")
        code, out = job("sync", "job-5")
        assert code == 0, out
        return load()["intake"]["risk"]
    for gate, was in (("medium", "high"), ("medium", "medium"), ("high", "odd")):
        setup(gate=gate, stage="spec", risk=was)
        assert rate("low") == was and rate("low") == was, (gate, was)
        refused("advance", "job-5", "build", why="job plan job-5")
        stop("--plan")  # and the gate's own stop with a feedback file written by hand
        os.utime(D / "decision.md", (1, 1))
        (D / "feedback-1.md").write_text("go\n")
        refused("advance", "job-5", "build", why="job plan job-5")
        assert job("plan", "job-5")[0] == 0
    for was in ("medium", "low"):  # raising it still counts
        setup(stage="spec", risk=was)
        assert rate("high") == "high"
        refused("advance", "job-5", "build", why="job plan job-5")
    for kw in ({"stage": "intake"}, {"stage": "spec", "gate": OFF}, {"stage": "spec", "gate": "high"}):
        setup(**kw)  # intake is still rating it, or the gate does not hold it: the file is read as ever
        assert rate("low") == "low", kw
    setup(stage="spec", intake=None)  # no rating yet
    assert rate("low") == "low"


def test_the_gate_holds_only_the_first_build():
    setup(round=1, stopped_in=None, plan_stop=None)  # past its spec when plan_gate was turned on
    os.utime(D / "decision.md", (1, 1))
    (D / "feedback-1.md").write_text("go\n")
    code, out = job("advance", "job-5", "build")
    assert code == 0 and (load()["stage"], load()["round"]) == ("build", 2), out


def test_the_gate_holds_no_move_but_the_one_to_build():
    setup(stage="intake")
    (D / "intake.md").write_text("DECISION: NEEDS-INFO\nRISK: medium\n\nwhich one?\n")
    code, out = job("advance", "job-5", "needs-info")
    assert code == 0 and load()["stage"] == "needs-info", out


def test_the_refusal_names_steps_that_work():
    """The gate turned on while a run was in spec: the run's advance is refused, and the text says how to go on."""
    setup(stage="spec")
    out = refused("advance", "job-5", "build", why="`job stop job-5 --plan`")
    stop("--plan")
    assert "`job plan job-5`" in out and job("plan", "job-5")[0] == 0, out


def start_stops(stage):
    """`job start` refuses, and hands the job to a person, so it does not hold a slot."""
    code, out = job("start", "job-5")
    j = load()
    assert code == 1 and "not the one `job plan` approved" in out and "Traceback" not in out, out
    assert (j["stage"], j["stopped_in"]) == ("needs-human", stage) and "plan" in j, j
    assert "approved-spec.md" in (D / "decision.md").read_text() and any("--add-label" in c for c in calls()), calls()


def test_a_changed_spec_can_be_put_back_after_the_stop():
    setup()
    job("plan", "job-5", job("plan", "job-5")[1].split()[-1])
    (D / "spec.md").write_text(SPEC + "\n")
    start_stops("build")
    for back, ok in ((False, False), (True, True)):  # a retry alone does not approve the changed one
        if back:
            shutil.copyfile(D / "approved-spec.md", D / "spec.md")
        assert job("retry", "job-5", job("retry", "job-5")[1].split()[-1])[0] == 0 and load()["stage"] == "build"
        if ok:
            assert job("start", "job-5")[0] == 0 and load()["stage"] == "build"
        else:
            start_stops("build")


def test_start_refuses_a_spec_edited_after_its_approval():
    for stage in ("build", "review"):
        for gate, edit, ok in (("medium", False, True), ("medium", True, False), (OFF, True, True)):
            setup(gate=gate, stage=stage, round=1)
            save({**load(), "plan": {"spec_sha256": proc.file_sha256(D / "spec.md")}})
            if edit:
                (D / "spec.md").write_text(SPEC + "2. AC-2: one more. Check: ls\n")
            if ok:
                assert job("start", "job-5")[0] == 0, (stage, gate)
            else:
                start_stops(stage)
    setup(stage="build", round=1, risk="low", plan={"spec_sha256": "0" * 64})  # whatever the rating is by now
    start_stops("build")
    setup(stage="build", round=1)  # past its spec when plan_gate was turned on: there is no approval to hold it to
    assert job("start", "job-5")[0] == 0


def test_preview_then_approve_moves_to_build_round_1():
    setup()
    before = load()
    code, out = job("plan", "job-5")
    assert code == 0 and load() == before and not calls() and not approvals(), out
    assert str(D / "spec.md") in out and proc.file_sha256(D / "spec.md") in out, out
    given = out.split()[-1]
    assert out.rstrip().endswith(f"job plan job-5 {given}"), out
    code, out = job("plan", "job-5", given)
    j = load()
    assert code == 0 and (j["stage"], j["round"], j["ended"]) == ("build", 1, None) and "stopped_in" not in j, (out, j)
    assert "job-5: plan approved, build (round 1)" in out, out
    assert j["plan"]["spec_sha256"] == proc.file_sha256(D / "spec.md") and j["plan"]["approval"] == given, j["plan"]
    assert any("--remove-label" in c and "factory:needs-human" in c for c in calls()), calls()
    assert [(r["approval"], r["target"], r["hash"], r["ok"]) for r in approvals()] == [("plan", "job-5", given, True)]
    refused_again = job("plan", "job-5", given)
    assert refused_again[0] == 1 and load() == j, refused_again


def test_changed_spec_or_issue_refuses_the_approval():
    for name in ("spec.md", "issue.md"):
        setup()
        given = job("plan", "job-5")[1].split()[-1]
        with (D / name).open("a") as f:
            f.write("\n## Notes\nmore\n")
        refused("plan", "job-5", given, why="is not what approval")
        assert [(r["approval"], r["ok"]) for r in approvals()] == [("plan", False)], approvals()


def test_approval_is_bound_to_the_branch_head():
    wt = TMP / "wt"
    git = lambda *args: subprocess.run(["git", "-C", str(wt), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                                       check=True, capture_output=True)
    wt.mkdir()
    git("init", "-q", "-b", "factory/job-5")
    git("commit", "-q", "--allow-empty", "-m", "one")
    setup(worktree=str(wt))
    given = job("plan", "job-5")[1].split()[-1]
    git("commit", "-q", "--allow-empty", "-m", "two")
    refused("plan", "job-5", given, why="is not what approval")


def test_plan_needs_a_slot_reads_rescoped_and_leaves_other_commands_alone():
    setup()
    given = job("plan", "job-5")[1].split()[-1]
    (JOBS / "job-6").mkdir()
    (JOBS / "job-6" / "job.json").write_text(json.dumps({**load(), "id": "job-6", "issue": 6, "stage": "build"}))
    refused("plan", "job-5", given, why="concurrency 1 reached")
    assert [(r["hash"], r["ok"]) for r in approvals()] == [(given, False)], approvals()  # it started nothing
    refused("stop", "job-5", "--plna", why="bad arguments")
    refused("stop", why="bad arguments")
    refused("plan", "job-5", "a", "b", why="bad arguments")
    assert job("merge-main", "job-5") == (0, "job-5: nothing\n")
    setup(spec=SPEC.replace("it works.", "it works. Out of scope."))  # only an issue intake rescoped may say so
    refused("plan", "job-5", why="did not rescope")
    save({**load(), "intake": {**load()["intake"], "rescoped": True}})
    assert job("plan", "job-5")[0] == 0


def test_plan_refuses_wrong_stage_status_spec_broken_contract_and_narrowed():
    for kw, why in (({"stopped_in": "build"}, "not waiting for"), ({"stage": "spec", "stopped_in": "spec", "plan_stop": "x"}, "not waiting for"),
                    ({"gate": OFF}, "not waiting for"), ({"risk": "low"}, "not waiting for"),
                    ({"spec": "STATUS: BLOCKED\n\nno\n"}, "STATUS: BLOCKED"),
                    ({"spec": SPEC.replace("it works", "it runs")}, "AC-1 must carry"),
                    ({"spec": NARROWED}, "is narrowed: too vague")):
        setup(**kw)
        for args in ((), ("0" * 16,)):
            refused("plan", "job-5", *args, why=why)
        assert not approvals(), kw
    for name in ("spec.md", "issue.md"):
        setup()
        (D / name).unlink()
        refused("plan", "job-5", why="has no spec.md or no issue.md")


def test_retry_clears_the_plan():
    setup(plan_stop=None)  # stopped before the spec writer wrote anything
    (D / "spec.md").unlink()
    code, out = job("retry", "job-5", job("retry", "job-5")[1].split()[-1])
    assert code == 0 and load()["stage"] == "intake", out
    setup(plan={"spec_sha256": proc.file_sha256(D / "spec.md")})
    code, out = job("retry", "job-5", job("retry", "job-5")[1].split()[-1])
    assert code == 0 and load()["stage"] == "intake" and "plan" not in load(), (out, load())


def retry():
    """The operator's retry, up to where the spec writer has written the next spec."""
    code, out = job("retry", "job-5", job("retry", "job-5")[1].split()[-1])
    assert code == 0 and load()["stage"] == "intake", out
    intake = {"decision": "ACCEPT", "rescoped": False, "risk": "medium", "surfaces": [], "grade": None}
    save({**load(), "stage": "spec", "intake": intake, "agents": {"reviewers": {"code": "haiku"}}})
    (D / "intake.md").write_text("DECISION: ACCEPT\nRISK: medium\n\nok\n")
    (D / "spec.md").write_text(SPEC)
    (TMP / "calls.jsonl").unlink()


def stop(*flags):
    code, out = job("stop", "job-5", *flags, stdin="a reason\n")
    assert code == 0 and (load()["stage"], load()["stopped_in"]) == ("needs-human", "spec"), out
    (TMP / "calls.jsonl").unlink(missing_ok=True)


def test_plan_refuses_a_spec_the_gate_did_not_stop():
    setup(stage="spec")
    stop("--plan")
    assert load()["plan_stop"] == proc.file_sha256(D / "spec.md"), load()
    assert job("plan", "job-5")[0] == 0
    given = job("plan", "job-5")[1].split()[-1]
    retry()
    assert "plan_stop" not in load() and (D / "spec-1.md").read_text() == SPEC, load()
    stop()  # a time limit, say, with the very spec the gate stopped before still, or again, in the folder
    for args in ((), (given,)):
        refused("plan", "job-5", *args, why="not waiting for")
    # and the marker of an earlier gate stop does not outlive a later stop, retry or not
    setup(stage="spec", plan_stop=proc.file_sha256(D / "spec.md"))
    stop()
    assert "plan_stop" not in load(), load()
    refused("plan", "job-5", why="not waiting for")
    setup(stage="build")  # the plan gate stops only the spec stage
    refused("stop", "job-5", "--plan", why="not in spec")
    code, out = job("stop", "job-5", stdin="a reason\n")  # any other stop still works there
    assert code == 0 and (load()["stopped_in"], "plan_stop" in load()) == ("build", False), out


def test_plan_refuses_a_spec_edited_after_the_gate_stop():
    setup(stage="spec")
    stop("--plan")
    with (D / "spec.md").open("a") as f:
        f.write("\n## Notes\nmore\n")
    refused("plan", "job-5", why="not the spec.md the plan gate stopped on")
    j = load()  # with the approval for the edited spec worked out by hand too
    shown = {"issue": 5, "risk": "medium", "spec.md": proc.file_sha256(D / "spec.md"),
             "issue.md": proc.file_sha256(D / "issue.md"), "head": None}
    refused("plan", "job-5", proc.approval("plan", "job-5", shown), why="not the spec.md the plan gate stopped on")
    assert [r["ok"] for r in approvals()] == [False], approvals()
    assert j["plan_stop"] != shown["spec.md"]


def test_a_second_gate_stop_does_not_say_nothing_changed():
    nothing = "Nothing changed since the last stop"
    for flags, says in ((("--plan",), False), ((), True)):
        setup(stage="spec")
        stop(*flags)
        assert nothing not in job("retry", "job-5")[1], flags
        retry()
        stop(*flags)
        said, shown = (D / "decision.md").read_text(), job("retry", "job-5")[1]
        assert (nothing in said, nothing in shown) == (says, says), (flags, said, shown)
        assert "approve exactly this" in shown, shown


def test_run_spec_step_stops_before_any_builder():
    spec = importlib.util.spec_from_loader("run_mod", importlib.machinery.SourceFileLoader("run_mod", str(BIN / "run")))
    run = importlib.util.module_from_spec(spec)
    setup()
    spec.loader.exec_module(run)
    ran, writes = [], SPEC.replace("it works", "it runs")

    def agent(j, name, *a, **k):
        ran.append(name)
        (D / "spec.md").write_text(writes)
        return True
    run.run_agent = agent
    setup(stage="spec")  # a spec the contract refuses goes back to the spec writer, never to the gate's own stop
    run.CONFIG = json.loads(CONFIG.read_text())
    run.step(load())
    assert ran == ["spec-writer"] * 2 and load()["stage"] == "needs-human" and "plan_stop" not in load(), (ran, load())
    writes = SPEC
    shadow = {"council": {"mode": "shadow"}}
    assert proc.council_mode(shadow, {}) == "shadow"
    for gate, risk, stops in (("medium", "medium", True), (True, "low", True), ("high", "odd", True),
                              ("high", "medium", False), (OFF, "high", False), (None, "high", False), (False, "high", False)):
        ran.clear()
        setup(gate=gate, risk=risk, stage="spec", central=shadow)
        run.CONFIG = json.loads(CONFIG.read_text())
        assert run.step(load()) is (not stops), (gate, risk)
        j = load()
        assert ran == ["spec-writer"], ran
        if stops:
            assert (j["stage"], j["stopped_in"], j["round"]) == ("needs-human", "spec", 0), j
            said = (D / "decision.md").read_text()
            assert "spec.md" in said and "`job plan job-5`" in said and "`job retry job-5`" in said, said
            assert str(TMP) not in said, said  # it is posted to the issue
            code, out = job("plan", "job-5")  # run told job that this is the gate's stop
            assert code == 0 and "approve exactly this" in out, out
        else:
            assert (j["stage"], j["round"]) == ("build", 1), (gate, risk, j)
    ran.clear()
    setup(stage="build", round=1, plan={"spec_sha256": "0" * 64})  # a changed spec: a person's turn, and no agent runs
    run.CONFIG = json.loads(CONFIG.read_text())
    assert run.step(load()) is False and load()["stage"] == "needs-human" and not ran, (ran, load())


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn()
                print("ok", name, flush=True)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
