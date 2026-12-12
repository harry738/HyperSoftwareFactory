"""RM-074 design slice 7c part 1: `job sync` reads intake's GRADE header into intake.grade, and `job agents` saves only
an `agents` object that proc.agents_problem() accepts as version 1 or version 2. A refusal exits 1, names the field
and leaves job.json byte for byte as it was.

Run from the repo root: python factory/test_agents_v2.py
Uses a temp FACTORY_HOME and runs factory/bin/job as a subprocess: no model, no network, no docker.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

PROJECT = "test"
HOME = Path(tempfile.mkdtemp(prefix="factory-home-"))
(HOME / "projects" / PROJECT).mkdir(parents=True)
(HOME / "projects" / PROJECT / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
JOBS = HOME / "work" / PROJECT / "jobs"
JOBS.mkdir(parents=True)
ENV = {**os.environ, "FACTORY_HOME": str(HOME), "FACTORY_PROJECT": PROJECT}
PROJECT_CONFIG = json.loads((ROOT / "factory" / "config.json").read_text())

CLAUDE = {"family": "anthropic", "models": {"fable": "anthropic", "opus": "anthropic", "sonnet": "anthropic",
                                            "haiku": "anthropic"}, "roles": "*"}
CODEX = {"family": "openai", "models": {"gpt-x": "openai", "gpt-y": "openai"}, "ladder": ["gpt-x", "gpt-y"],
         "roles": ["holdout", "reviewer-code"], "projects": [PROJECT], "credential": "static",
         "max_stages_5h": 20, "max_stages_7d": 200, "max_stages_per_job": 20}
LABS = {"runner": "docker", "labs": {"claude": CLAUDE, "codex": CODEX}}
V2 = {"version": 2, "builder": "sonnet", "holdout": "opus", "reviewers": {"code": "claude:haiku"},
      "grade": "medium", "grade_source": "intake"}
INTAKE = "DECISION: ACCEPT\nRESCOPED: no\nRISK: medium\nSURFACES: ui, security\n"
_n = [0]


def central(conf):
    """Write the central config.json; None removes it."""
    path = HOME / "config.json"
    if conf is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(json.dumps(conf))


def make_job(stage="intake", intake=INTAKE, rnd=0, agents=None):
    """A job folder with job.json in `stage` and intake.md holding `intake` (None: no intake.md). Returns its id."""
    _n[0] += 1
    job_id = f"{_n[0]:03d}-agents"
    d = JOBS / job_id
    d.mkdir()
    (d / "usage.jsonl").write_text("")  # cost from here, never from a real transcripts folder
    if intake is not None:
        (d / "intake.md").write_text(intake + "\nWhy.\n")
    job = {"id": job_id, "issue": _n[0], "title": "t", "issue_url": "", "pr": None, "pr_url": None,
           "branch": f"factory/{job_id}", "worktree": "", "stage": stage, "round": rnd, "round_limit": 3,
           "intake": None, "agents": agents, "gate": None, "reviews": {}, "cost_usd": 0.0,
           "started": "2026-01-01T00:00:00Z", "ended": None, "budget_usd": None, "is_followup": False}
    (d / "job.json").write_text(json.dumps(job, indent=2) + "\n")
    return job_id


def job(*args):
    return subprocess.run([sys.executable, "-X", "utf8", str(BIN / "job"), *args], env=ENV,
                          capture_output=True, text=True)


def saved(job_id):
    return json.loads((JOBS / job_id / "job.json").read_text())


def agents_cmd(job_id, agents):
    """Run `job sync` (to read intake.md) then `job agents`; return the result of `job agents`."""
    assert job("sync", job_id).returncode == 0
    return job("agents", job_id, agents if isinstance(agents, str) else json.dumps(agents))


def refused(agents, expect, stage="intake", intake=INTAKE):
    """`job agents` refuses agents: exit 1, expect on stderr, no traceback, job.json bytes unchanged."""
    job_id = make_job(stage=stage, intake=intake)
    assert job("sync", job_id).returncode == 0
    before = (JOBS / job_id / "job.json").read_bytes()
    r = job("agents", job_id, agents if isinstance(agents, str) else json.dumps(agents))
    assert r.returncode == 1, (r.returncode, r.stderr)
    assert expect in r.stderr, f"expected {expect!r} in {r.stderr!r}"
    assert "Traceback" not in r.stderr, r.stderr
    assert (JOBS / job_id / "job.json").read_bytes() == before


def accepted(agents):
    job_id = make_job()
    r = agents_cmd(job_id, agents)
    assert r.returncode == 0, r.stderr
    assert json.dumps(saved(job_id)["agents"]) == json.dumps(agents)  # exactly as given, in order
    return job_id


def v2(**changes):
    out = copy.deepcopy(V2)
    for k, v in changes.items():
        if v is ...:
            out.pop(k)
        else:
            out[k] = v
    return out


def labs(**codex):
    c = copy.deepcopy(LABS)
    c["labs"]["codex"].update(codex)
    return c


# AC-1: the grade parse.

def grade_of(header):
    job_id = make_job(intake=header)
    r = job("sync", job_id)
    assert r.returncode == 0, r.stderr
    intake = saved(job_id)["intake"]
    assert list(intake) == ["decision", "rescoped", "risk", "surfaces", "grade"], intake
    assert (intake["decision"], intake["rescoped"], intake["risk"], intake["surfaces"]) == \
        ("ACCEPT", False, "medium", ["ui", "security"])
    return intake["grade"]


def test_grade_parsed():
    central(None)
    assert grade_of(INTAKE + "GRADE: easy") == "easy"
    assert grade_of(INTAKE + "GRADE: hard") == "hard"
    assert grade_of(INTAKE + "GRADE: medium") == "medium"


def test_grade_otherwise_null():
    central(None)
    for line in ("GRADE: EASY", "GRADE: trivial", "GRADE:", ""):
        assert grade_of(INTAKE + line) is None, line


# AC-6: feature off, version 1 as route writes it today.

def test_v1_stored_exactly_without_labs():
    central(None)
    agents = {"reviewers": {"code": "sonnet", "security": "opus"}}
    job_id = accepted(agents)
    job_json = saved(job_id)
    assert job_json["agents"] == agents and list(job_json["agents"]) == ["reviewers"]
    assert list(job_json["intake"]) == ["decision", "rescoped", "risk", "surfaces", "grade"]


def test_empty_reviewers_accepted():
    central(None)
    accepted({"reviewers": {}})


# AC-3: a job saved before this change reads as version 1.

def test_saved_v1_job_reads_as_today():
    central(None)
    agents = {"reviewers": {"code": "haiku"}}
    job_id = make_job(stage="review", rnd=1, agents=agents)
    (JOBS / job_id / "round-1").mkdir()
    r = job("sync", job_id)
    assert r.returncode == 0, r.stderr
    job_json = saved(job_id)
    assert job_json["agents"] == agents
    assert list(job_json["reviews"]) == ["code"] and job_json["reviews"]["code"] == "pending"


# AC-8: version 1 with a central labs block.

def test_v1_with_labs():
    central(LABS)
    accepted({"reviewers": {"code": "sonnet"}})
    refused({"reviewers": {"code": "mythos"}}, "reviewers.code")
    refused({"reviewers": {"code": "claude:sonnet"}}, "reviewers.code")
    refused({"reviewers": {"code": "codex:gpt-x"}}, "reviewers.code")


# AC-9: what is not a version 1 object.

def test_v1_malformed():
    central(None)
    refused("not json", "agents: not JSON")
    refused("[]", "agents: give it as a JSON object")
    refused('"x"', "agents: give it as a JSON object")
    refused("2", "agents: give it as a JSON object")
    refused({"reviewers": {"code": "sonnet"}, "builder": "opus"}, "builder: version 1")
    refused({}, "reviewers: missing")
    refused({"reviewers": ["code"]}, "reviewers: give it as an object")
    refused({"reviewers": {"code": ""}}, "reviewers.code")
    refused({"reviewers": {"code": 3}}, "reviewers.code")
    refused({"reviewers": {"code": "a:b"}}, "reviewers.code")


# AC-2, AC-7: version 2.

def test_v2_accepted():
    central(LABS)
    accepted(V2)
    accepted(v2(holdout=None, reviewers={}))


def test_v2_wrong_version():
    central(LABS)
    for version in (1, 3, True, "2", 2.0, None):
        refused(v2(version=version), "version")
    refused({"version": 1, "reviewers": {"code": "sonnet"}}, "version")


def test_v2_missing_and_extra_keys():
    central(LABS)
    refused(v2(holdout=...), "holdout: missing")
    refused(v2(builder=..., grade=...), "builder: missing")
    refused(v2(zeta=1, extra=1), "extra: not a version 2 key")


def test_v2_bad_grade():
    central(LABS)
    for grade in ("EASY", "trivial", None, 1):
        refused(v2(grade=grade), "grade:")


def test_v2_bad_grade_source():
    central(LABS)
    refused(v2(grade_source="operator"), "grade_source:")


def test_v2_unparsable_ref():
    central(LABS)
    refused(v2(builder=":b"), "builder: model ref")
    refused(v2(holdout=3), "holdout: model ref")
    refused(v2(reviewers={"code": "Bad Lab:x"}), "reviewers.code: model ref")
    refused(v2(reviewers=["sonnet"]), "reviewers: give it as an object")


def test_v2_lab_not_enabled():
    central(LABS)
    refused(v2(builder="gemini:g1"), "builder: lab gemini is not in the central labs")


def test_v2_lab_does_not_list_role():
    central(LABS)
    refused(v2(builder="codex:gpt-x"), "builder: central labs.codex.roles: lab codex does not list the role builder")


def test_v2_lab_does_not_list_project():
    central(labs(projects=["project-beta"]))
    refused(v2(holdout="codex:gpt-x"), "holdout: central labs.codex.projects: lab codex does not list the project test")


def test_v2_lab_without_adapter():
    central(LABS)
    refused(v2(holdout="codex:gpt-x"), "holdout: no adapter for lab codex")
    refused(v2(reviewers={"code": "codex:gpt-x"}), "reviewers.code: no adapter for lab codex")


def test_v2_model_not_listed():
    central(LABS)
    refused(v2(builder="mythos"), "builder: lab claude does not list mythos")


def test_v2_needs_labs():
    central(None)
    refused(V2, "builder: lab claude is not in the central labs")


def test_bad_labs_config_refused():
    central({"labs": {"codex": CODEX}})
    refused({"reviewers": {"code": "sonnet"}}, "central labs: add claude")


# The stage check stays first.

def test_agents_outside_intake_refused():
    central(None)
    refused({"reviewers": {"code": "sonnet"}}, "route only an intake job that intake ACCEPTed", stage="spec")
    refused({"reviewers": {"code": "sonnet"}}, "route only an intake job that intake ACCEPTed",
            intake=INTAKE.replace("ACCEPT", "NEEDS-INFO"))
    refused("not json", "route only an intake job", stage="spec")


# AC-10: never raises.

def test_agents_problem_never_raises():
    for agents, conf in ((None, {}), ([], {}), (v2(reviewers=["sonnet"]), LABS), (v2(builder=3), LABS),
                         ({"reviewers": {"code": "sonnet"}}, {"labs": ["claude"]}),
                         (v2(), {"labs": "x"}), ({"reviewers": {"code": ["x"]}}, LABS),
                         (v2(grade=["x"]), LABS), (v2(), {})):
        why = proc.agents_problem(agents, conf, PROJECT_CONFIG, PROJECT)
        assert isinstance(why, str) and why, (agents, conf, why)
    assert proc.agents_problem(V2, LABS, PROJECT_CONFIG, PROJECT) is None
    assert proc.agents_problem({"reviewers": {"code": "sonnet"}}, {}, PROJECT_CONFIG, PROJECT) is None


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print(f"ok {name}")
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
