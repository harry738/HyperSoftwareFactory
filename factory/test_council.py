"""Issue #448 (RM-066, design slice 9a part 1): `job advance` enters the council stage only when the effective council
mode is shadow, the central `council.mode` tightened by the project; a stop still goes straight to needs-human, and a
job's council/ folder is an engine record no stage sees.

Run from anywhere: python factory/test_council.py
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "bin"))
import proc  # noqa: E402
import test_run as tr  # noqa: E402

CENTRAL = tr.HOME / "config.json"
# A central shadow council with the seats and numbers _modes_problem() asks of it.
SHADOW = {"mode": "shadow", "seats": {"architect": "fable", "risk": "opus", "product": "sonnet"},
          "max_jobs_per_day": 10, "daily_budget_usd": 5, "seat_budget_usd": 0.5, "decision_days": 14}


def settings(central=None, project=None):
    """Start a case clean: the central council as given (none for None), the project council as given (no key for
    None), and the low-risk paths that send a job through the approver."""
    if central is None:
        CENTRAL.unlink(missing_ok=True)
    else:
        CENTRAL.write_text(json.dumps({"council": central}))
    c = json.loads((tr.CONF / "config.json").read_text())
    c.pop("council", None)
    if project is not None:
        c["council"] = project
    c["risk_paths"] = {"low": ["*.txt"], "high": []}
    (tr.CONF / "config.json").write_text(json.dumps(c))


def to(n):
    return [e["to"] for e in tr.events(n) if "to" in e]


def handed_off(n):
    """Run issue n to its hand-off and return the stages its events moved to."""
    tr.label(n)
    res = tr.factory("run", "demo")
    assert res.returncode == 0, res.stdout + res.stderr
    assert tr.job_for_issue(n)["stage"] == "needs-human", tr.job_for_issue(n)
    return to(n)


def test_the_effective_mode_is_shadow_only_when_both_files_allow_it():
    for central in ({}, {"council": {"mode": "off"}}, {"council": {}}, {"council": "shadow"}, {"council": None}):
        for project in ({}, {"council": {}}, {"council": "yes"}):
            assert proc.council_mode(central, project) == "off", (central, project)
    shadow = {"council": {"mode": "shadow"}}
    for project in ({}, {"council": {}}):
        assert proc.council_mode(shadow, project) == "shadow", project
    for project in ({"council": {"mode": "off"}}, {"council": "yes"}, {"council": None}):
        assert proc.council_mode(shadow, project) == "off", project


def test_a_project_council_key_with_no_central_mode_skips_the_council():
    settings(project={})
    try:
        assert "council" not in handed_off(80)
    finally:
        settings()


def test_a_project_council_key_with_the_central_mode_off_skips_the_council():
    settings(central={"mode": "off"}, project={})
    try:
        assert "council" not in handed_off(81)
    finally:
        settings()


def test_a_project_set_off_skips_a_central_shadow_council():
    settings(central=SHADOW, project={"mode": "off"})
    try:
        assert "council" not in handed_off(82)
    finally:
        settings()


def test_a_central_shadow_council_is_entered_before_needs_human():
    settings(central=SHADOW)
    try:
        assert handed_off(83)[-3:] == ["approve", "council", "needs-human"], to(83)
    finally:
        settings()


def test_a_stop_goes_straight_to_needs_human_in_shadow_mode():
    settings(central=SHADOW)
    try:
        tr.label(84)
        res = tr.factory("run", "demo", FAKE_FAIL="builder")
        assert res.returncode == 1 and tr.job_for_issue(84)["stage"] == "build", res.stdout + res.stderr
        stop = subprocess.run([sys.executable, str(tr.BIN / "job"), "stop", tr.job_for_issue(84)["id"]],
                              input="stopped for the council test\n", env=tr.env(FACTORY_PROJECT="demo"),
                              capture_output=True, text=True)
        assert stop.returncode == 0, stop.stdout + stop.stderr
        j = tr.job_for_issue(84)
        assert j["stage"] == "needs-human" and j["stopped_in"] == "build", j
        assert "council" not in to(84), to(84)
    finally:
        settings()


def test_the_council_folder_never_reaches_a_stage():
    assert "council" in proc.ENGINE_RECORDS
    work = Path(tempfile.mkdtemp()) / "work" / "demo"
    job_folder = work / "jobs" / "001-demo"
    (job_folder / "council").mkdir(parents=True)
    (job_folder / "council" / "record.json").write_text("{}")
    (job_folder / "spec.md").write_text("# Spec\n")
    inputs, _ = proc.stage_folders(job_folder, "reviewer-code")
    names = {p.name for p in inputs.iterdir()}
    assert "spec.md" in names and "council" not in names, names


if __name__ == "__main__":
    tr.set_up()
    tr.test_onboard_registers_clones_and_reports()
    res = tr.factory("run", "demo")  # issue 1, labelled by set_up, out of the way first
    assert res.returncode == 0, res.stdout + res.stderr
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
