"""RM-074 design slice 7d: `route` picks the builder from intake's GRADE, bounded by risk, when the config sets
`grades`; writes version 2 `agents` and one `route` row. Without `grades` it is today's version 1 route.
`proc.labs_problem()` refuses a bad `grades`, naming the setting.

Run from the repo root: python factory/test_route_grade.py
Uses a temp FACTORY_HOME and runs factory/bin/route and factory/bin/job as subprocesses: no model, no network.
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
PROJECT_CONFIG = json.loads((ROOT / "factory" / "config.json").read_text())
JOBS = HOME / "work" / PROJECT / "jobs"
JOBS.mkdir(parents=True)
ENV = {**os.environ, "FACTORY_HOME": str(HOME), "FACTORY_PROJECT": PROJECT}

CLAUDE = {"family": "anthropic", "models": {m: "anthropic" for m in ("fable", "opus", "sonnet", "haiku")},
          "roles": "*"}
CODEX = {"family": "openai", "models": {"gpt-x": "openai"}, "roles": ["reviewer-code"], "projects": [PROJECT],
         "credential": "static", "max_stages_5h": 20, "max_stages_7d": 200, "max_stages_per_job": 20}
GRADES = {"easy": {"builder": "haiku"}, "medium": {"builder": "sonnet"}, "hard": {"builder": "fable", "holdout": "opus"}}
CENTRAL = {"labs": {"claude": CLAUDE}, "grades": GRADES}
_n = [0]


def configs(central, project=None):
    (HOME / "config.json").write_text(json.dumps(central))
    (HOME / "projects" / PROJECT / "config.json").write_text(json.dumps(project or PROJECT_CONFIG))


def make_job(risk="low", grade=None, surfaces="none"):
    _n[0] += 1
    job_id = f"{_n[0]:03d}-route"
    d = JOBS / job_id
    d.mkdir()
    (d / "usage.jsonl").write_text("")
    header = f"DECISION: ACCEPT\nRESCOPED: no\nRISK: {risk}\nSURFACES: {surfaces}\n"
    (d / "intake.md").write_text(header + (f"GRADE: {grade}\n" if grade else "") + "\nWhy.\n")
    job = {"id": job_id, "issue": _n[0], "title": "t", "issue_url": "", "pr": None, "pr_url": None,
           "branch": f"factory/{job_id}", "worktree": "", "stage": "intake", "round": 0, "round_limit": 3,
           "intake": None, "agents": None, "gate": None, "reviews": {}, "cost_usd": 0.0,
           "started": "2026-01-01T00:00:00Z", "ended": None, "budget_usd": None, "is_followup": False}
    (d / "job.json").write_text(json.dumps(job, indent=2) + "\n")
    return job_id


def run(cmd, *args):
    return subprocess.run([sys.executable, "-X", "utf8", str(BIN / cmd), *args], env=ENV, capture_output=True,
                          text=True)


def saved(job_id):
    return json.loads((JOBS / job_id / "job.json").read_text())


def events():
    path = JOBS / "events.jsonl"
    return path.read_bytes() if path.exists() else b""


def route_rows():
    return [r for r in map(json.loads, events().decode().splitlines()) if r.get("type") == "route"]


def routed(risk, grade):
    job_id = make_job(risk, grade)
    r = run("route", job_id)
    assert r.returncode == 0, r.stderr
    return saved(job_id)["agents"], route_rows()[-1]


def test_risk_by_grade_table():
    configs(CENTRAL)
    want = {
        "high": {"easy": ("hard", "bounded"), "medium": ("hard", "bounded"), "hard": ("hard", "intake"),
                 None: ("hard", "default")},
        "medium": {"easy": ("medium", "bounded"), "medium": ("medium", "intake"), "hard": ("hard", "intake"),
                   None: ("hard", "default")},
        "low": {"easy": ("easy", "intake"), "medium": ("medium", "intake"), "hard": ("hard", "intake"),
                None: ("hard", "default")},
    }
    for risk, row in want.items():
        for written, (grade, source) in row.items():
            agents, ev = routed(risk, written)
            assert (agents["grade"], agents["grade_source"]) == (grade, source), (risk, written, agents)
            assert agents["builder"] == GRADES[grade]["builder"]
            assert agents["holdout"] == GRADES[grade].get("holdout")
            assert (ev["grade"], ev["grade_source"], ev["written_grade"]) == (grade, source, written)
    # an invalid GRADE is null, so the default
    agents, ev = routed("low", "trivial")
    assert (agents["grade"], agents["grade_source"], ev["written_grade"]) == ("hard", "default", None)


def test_injected_easy_on_high_risk_routes_the_hard_builder():
    configs(CENTRAL)
    agents, ev = routed("high", "easy")
    assert agents["builder"] == "fable" and agents["grade"] == "hard" and agents["grade_source"] == "bounded"
    assert ev["builder"] == "fable" and ev["written_grade"] == "easy"


def test_no_grades_is_todays_v1():
    configs({"labs": {"claude": CLAUDE}})
    a, b = make_job("medium", "easy", "ui"), make_job("medium", "easy", "ui")
    before = events()
    r = run("route", a)
    assert r.returncode == 0, r.stderr
    assert r.stdout == f"{a}: reviewers code sonnet, ux sonnet, ui haiku\n", r.stdout
    assert events() == before  # no route row, nothing else logged
    # byte for byte what today's route writes: `job agents` with the version 1 object
    r = run("job", "sync", b)
    assert r.returncode == 0, r.stderr
    v1 = {"reviewers": {"code": "sonnet", "ux": "sonnet", "ui": "haiku"}}
    assert run("job", "agents", b, json.dumps(v1)).returncode == 0
    mine, todays = saved(b), saved(a)
    mine.update(id=a, issue=todays["issue"], branch=todays["branch"])  # the two jobs differ only in these
    assert (JOBS / a / "job.json").read_text() == json.dumps(mine, indent=2) + "\n"
    assert saved(a)["agents"] == v1


def test_route_row_fields():
    configs(CENTRAL)
    job_id = make_job("medium", "medium", "security")
    r = run("route", job_id)
    assert r.returncode == 0, r.stderr
    ev = route_rows()[-1]
    assert list(ev) == ["at", "job", "issue", "type", "grade", "grade_source", "written_grade", "risk", "builder",
                        "holdout", "reviewers", "headroom", "policy_id"], list(ev)
    assert (ev["job"], ev["issue"], ev["risk"]) == (job_id, saved(job_id)["issue"], "medium")
    assert ev["reviewers"] == {"code": "sonnet", "security": "opus"} == saved(job_id)["agents"]["reviewers"]
    assert ev["headroom"] == {} and ev["holdout"] is None and ev["policy_id"]
    assert "builder sonnet (medium, intake)" in r.stdout
    # another enabled lab: its slot counts are recorded, and the builder is still the grade's
    configs({**CENTRAL, "runner": "docker", "labs": {"claude": CLAUDE, "codex": CODEX}})
    agents, ev = routed("low", "easy")
    assert ev["headroom"] == {"codex": {"5h": 0, "7d": 0}}, ev["headroom"]
    assert agents["builder"] == "haiku"
    # a torn ledger: headroom is null for that lab, the route still saves its agents and its row
    (HOME / "labs").mkdir(exist_ok=True)
    (HOME / "labs" / "ledger.jsonl").write_bytes(b"\xff\xfe\n")
    agents, ev = routed("low", "easy")
    assert ev["headroom"] == {"codex": None} and agents["builder"] == "haiku", ev
    (HOME / "labs" / "ledger.jsonl").unlink()


def test_route_after_intake_refused():
    configs(CENTRAL)
    job_id = make_job("low", "easy")
    assert run("route", job_id).returncode == 0
    job = saved(job_id)
    job["stage"] = "spec"
    (JOBS / job_id / "job.json").write_text(json.dumps(job, indent=2) + "\n")
    rows = events()
    r = run("route", job_id)
    assert r.returncode == 1 and "route only an intake job" in r.stderr, r.stderr
    assert saved(job_id)["agents"] == job["agents"] and saved(job_id)["stage"] == "spec" and events() == rows


def test_bad_grades_refused_by_labs_problem():
    def refused(central, project, expect):
        why = proc.labs_problem(central, project, PROJECT)
        assert why and expect in why, (expect, why)

    def g(**grades):
        out = copy.deepcopy(GRADES)
        out.update(grades)
        return out

    assert proc.labs_problem(CENTRAL, PROJECT_CONFIG, PROJECT) is None
    refused({"grades": GRADES}, PROJECT_CONFIG, "grades: needs the central labs block")
    refused({"labs": {"claude": CLAUDE}}, {**PROJECT_CONFIG, "grades": GRADES}, "grades: the central config has no")
    refused({**CENTRAL, "grades": []}, PROJECT_CONFIG, "central grades: give it as an object with exactly")
    refused({**CENTRAL, "grades": {"easy": GRADES["easy"]}}, PROJECT_CONFIG, "central grades: give it as")
    refused({**CENTRAL, "grades": g(trivial={"builder": "haiku"})}, PROJECT_CONFIG, "central grades: give it as")
    refused({**CENTRAL, "grades": g(easy="haiku")}, PROJECT_CONFIG, "central grades.easy: give it as")
    refused({**CENTRAL, "grades": g(easy={"holdout": "opus"})}, PROJECT_CONFIG, "central grades.easy: give it as")
    refused({**CENTRAL, "grades": g(easy={"builder": "haiku", "x": 1})}, PROJECT_CONFIG, "central grades.easy:")
    refused({**CENTRAL, "grades": g(easy={"builder": 3})}, PROJECT_CONFIG, "central grades.easy.builder:")
    refused({**CENTRAL, "grades": g(easy={"builder": "gemini:pro"})}, PROJECT_CONFIG,
            "central grades.easy.builder: lab gemini is not enabled")
    refused({**CENTRAL, "grades": g(easy={"builder": "nano"})}, PROJECT_CONFIG,
            "central grades.easy.builder: lab claude does not list nano")
    two = {**CENTRAL, "runner": "docker", "labs": {"claude": CLAUDE, "codex": CODEX}}
    refused({**two, "grades": g(easy={"builder": "codex:gpt-x"})}, PROJECT_CONFIG,
            "central grades.easy.builder: lab codex does not list the role builder")
    builder = {**CODEX, "roles": ["builder"]}
    refused({**two, "labs": {"claude": CLAUDE, "codex": {**builder, "projects": []}},
             "grades": g(easy={"builder": "codex:gpt-x"})}, PROJECT_CONFIG, "does not list the project test")
    refused({**two, "labs": {"claude": CLAUDE, "codex": builder}, "grades": g(easy={"builder": "codex:gpt-x"})},
            PROJECT_CONFIG, "central grades.easy.builder: no adapter for lab codex")
    # a project's grades: tighten only
    assert proc.labs_problem(CENTRAL, {**PROJECT_CONFIG, "grades": g(easy={"builder": "opus"})}, PROJECT) is None
    refused(CENTRAL, {**PROJECT_CONFIG, "grades": g(medium={"builder": "haiku"})},
            "grades.medium.builder: haiku is not sonnet or a stronger claude model")
    refused(CENTRAL, {**PROJECT_CONFIG, "grades": g(hard={"builder": "fable"})}, "grades.hard: set the same roles")
    # the project cannot reorder the ladder to call a weaker model stronger
    weak = {"easy": {"builder": "haiku"}, "medium": {"builder": "haiku"}, "hard": {"builder": "haiku", "holdout": "haiku"}}
    for ladder in (["haiku", "sonnet", "opus", "fable"], ["haiku", "fable", "opus", "sonnet"]):
        refused(CENTRAL, {**PROJECT_CONFIG, "model_ladder": ladder, "grades": weak},
                "grades.medium.builder: haiku is not sonnet or a stronger claude model")
    refused(CENTRAL, {**PROJECT_CONFIG, "grades": g(easy={"builder": "haiku", "holdout": "opus"})},
            "grades.easy: set the same roles")
    refused(CENTRAL, {**PROJECT_CONFIG, "labs": {"claude": {"roles": ["holdout", "reviewer-code", "reviewer-ux", "reviewer-ui", "reviewer-security"]}}},
            "central grades.easy.builder: lab claude does not list the role builder")
    # a bad grades refuses the route too, and nothing is written
    configs({**CENTRAL, "grades": g(easy={"builder": "nano"})})
    job_id = make_job("low", "easy")
    rows = events()
    r = run("route", job_id)
    assert r.returncode == 1 and "central grades.easy.builder" in r.stderr, r.stderr
    assert saved(job_id)["agents"] is None and events() == rows


def test_refused_agents_stop_route():
    # the project's claude no longer serves the code reviewer: route exits 1 with the reason and writes nothing
    # ponytail: labs_problem() catches this before `job agents` (which runs the same check) gets the v2 object
    configs(CENTRAL, {**PROJECT_CONFIG, "labs": {"claude": {"roles": ["builder", "holdout"]}}})
    job_id = make_job("low", "easy")
    rows = events()
    r = run("route", job_id)
    assert r.returncode == 1 and "reviewer-code" in r.stderr, r.stderr
    assert saved(job_id)["agents"] is None and events() == rows


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print(f"ok {name}")
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
