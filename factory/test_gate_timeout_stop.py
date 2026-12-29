"""Issue #551 (RM-004): a gate whose only failure is checks.sh stopped at stage_timeout_minutes writes a TIMEOUT header
line, and `job advance` stops the job for a person, stopped in gate, instead of starting a build round. A failed test,
a fail then a timeout, a changed protected path or a damaged TIMEOUT value is an ordinary failed gate, and `job retry`
runs the gate again with no build round.

Run from anywhere: python factory/test_gate_timeout_stop.py
"""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "bin"))
import round_record  # noqa: E402  # the reader job advance uses, factory/bin/round_record.py
import test_run as e2e  # noqa: E402

LIMIT = 0.25  # minutes: 15 s, and the sleeping checks.sh sleeps 120 s


def checks_for(n, body):
    """A checks.sh that passes as the demo's does, and for the gate's runs of issue n's branch runs `body` with $k,
    the number of that gate run (kept outside the checkout)."""
    return ('#!/usr/bin/env bash\ntest -f feature.txt || exit 1\n'
            f'n="{e2e.TMP.as_posix()}/timeout-runs-$(git rev-parse --abbrev-ref HEAD | tr / -)"\n'
            f'if [ "$FACTORY_GATE" = 1 ] && [[ "$n" == *-{n} ]]; then echo x >> "$n"; k=$(wc -l < "$n"); {body}; fi\n')


def run(n, body, **fake):
    """Issue n through `factory run`, with checks_for(n, body) and the short limit; both put back after."""
    checks, before = (e2e.CONF / "checks.sh").read_text(), e2e.config()
    (e2e.CONF / "checks.sh").write_text(checks_for(n, body))
    e2e.config(stage_timeout_minutes=LIMIT)
    e2e.label(n)
    try:
        res = e2e.factory("run", "demo", **fake)
    finally:
        (e2e.CONF / "checks.sh").write_text(checks)
        (e2e.CONF / "config.json").write_text(json.dumps(before))
    assert res.returncode == 0, res.stdout + res.stderr
    return e2e.job_for_issue(n)


def folder(n):
    return e2e.JOBS / e2e.job_for_issue(n)["id"]


def checks_md(n, r=1):
    return (folder(n) / f"round-{r}" / "checks.md").read_text()


def header(n, r=1):
    return round_record.read_gate(folder(n) / f"round-{r}" / "checks.md")


def usage(n):
    return [r["agent"] for r in map(json.loads, (folder(n) / "usage.jsonl").read_text().splitlines())]


def timed_out(n):
    """Issue n's job, stopped by a gate whose first checks.sh run slept past the limit."""
    j = run(n, "sleep 120")
    assert j["stage"] == "needs-human" and j.get("stopped_in") == "gate", j
    return j


def test_a_timeout_only_gate_stops_the_job_for_a_person_with_no_build_round():
    j = timed_out(81)
    d = folder(81)
    assert j["round"] == 1 and j["gate"] == "FAIL", j
    assert not (d / "round-2").exists(), "a build round was started"
    assert e2e.stages_run(81).count("builder") == 1 and usage(81)[-1] == "builder", (e2e.stages_run(81), usage(81))
    h = header(81)
    assert h["GATE"] == "FAIL", h
    marker = json.loads(h["TIMEOUT"])
    assert marker["limit_minutes"] == LIMIT and isinstance(marker["seconds"], int) and marker["seconds"] >= 15, marker
    assert "exit 124" in checks_md(81).split("\n\n", 1)[1], checks_md(81)
    decision = (d / "decision.md").read_text()
    assert decision.startswith("ESCALATE") and "timed out" in decision, decision
    assert f"{LIMIT:g} minute limit" in decision and f"after {marker['seconds']}s" in decision, decision
    assert "round-1/checks.md" in decision and "job retry" in decision and "stage_timeout_minutes" in decision, decision
    pr = next(p for p in e2e.gh_state()["prs"] if p["number"] == j["pr"])
    assert "timed out" in pr["comments"][-1]["body"], pr["comments"]


def test_a_retry_runs_the_gate_again_with_no_build_round():
    j = e2e.job_for_issue(81)
    assert "back in gate (round 1)" in e2e.retry(j["id"])
    j = e2e.job_for_issue(81)
    assert j["stage"] == "gate" and j["round"] == 1 and "stopped_in" not in j, j
    res = e2e.factory("run", "demo")  # the demo's own checks.sh now: it passes in time
    assert res.returncode == 0, res.stdout + res.stderr
    j = e2e.job_for_issue(81)
    assert j["gate"] == "PASS" and j["round"] == 1 and "stopped_in" not in j, j
    assert "TIMEOUT" not in header(81), header(81)
    assert e2e.stages_run(81).count("builder") == 1, e2e.stages_run(81)
    assert "reviewer-code" in e2e.stages_run(81), e2e.stages_run(81)


def test_a_fast_failing_gate_goes_back_to_build():
    j = run(82, "true", FAKE_GATE_FAIL="1")  # round 1 commits without feature.txt: checks.sh fails at once
    assert j["round"] == 2 and "stopped_in" not in j, j
    assert e2e.stages_run(82).count("builder") == 2, e2e.stages_run(82)
    assert header(82)["GATE"] == "FAIL" and "TIMEOUT" not in header(82), checks_md(82)


def test_a_fail_then_a_timeout_goes_back_to_build():
    j = run(83, 'if [ "$k" = 1 ]; then echo failed; exit 3; elif [ "$k" = 2 ]; then sleep 120; fi')
    assert j["round"] == 2 and "stopped_in" not in j, j
    assert e2e.stages_run(83).count("builder") == 2, e2e.stages_run(83)
    assert "exit 124" in checks_md(83), checks_md(83)  # the retry was stopped at the limit
    assert header(83)["GATE"] == "FAIL" and "TIMEOUT" not in header(83), checks_md(83)


def test_a_timeout_with_a_protected_path_changed_is_an_ordinary_failed_gate():
    j = run(84, 'if [ "$k" = 1 ]; then sleep 120; fi', FAKE_TOUCH="CLAUDE.md")
    assert "stopped_in" not in j and j["round"] == j["round_limit"] > 1, j
    assert "exit 124" in checks_md(84) and "CLAUDE.md" in checks_md(84), checks_md(84)
    assert header(84)["GATE"] == "FAIL" and "TIMEOUT" not in header(84), checks_md(84)
    assert "The gate failed in round" in (folder(84) / "decision.md").read_text()


def test_a_damaged_timeout_value_fails_closed_to_a_build_round():
    j = timed_out(85)
    assert "back in gate" in e2e.retry(j["id"])
    checks = folder(85) / "round-1" / "checks.md"
    text = checks.read_text()
    line = next(l for l in text.splitlines() if l.startswith("TIMEOUT: "))
    checks.write_text(text.replace(line, 'TIMEOUT: {"limit_minutes": "0.25", "seconds": 15}'))
    e2e.job_cmd("advance", j["id"], "build")
    j = e2e.job_for_issue(85)
    assert j["stage"] == "build" and j["round"] == 2 and "stopped_in" not in j, j


CHECK_MARKERS = r'''
import importlib.machinery, importlib.util, os, sys
sys.path.insert(0, os.path.dirname(sys.argv[1]))
loader = importlib.machinery.SourceFileLoader("job", sys.argv[1])
job = importlib.util.module_from_spec(importlib.util.spec_from_loader("job", loader))
loader.exec_module(job)
ok = {"GATE": "FAIL", "TIMEOUT": '{"limit_minutes": 0.25, "seconds": 16}'}
assert job.gate_timeout(ok) == {"limit_minutes": 0.25, "seconds": 16}
for bad in ["not json", "[1, 2]", '{"seconds": 16}', '{"limit_minutes": true, "seconds": 16}',
            '{"limit_minutes": 1, "seconds": NaN}', '{"limit_minutes": 1, "seconds": Infinity}',
            '{"limit_minutes": 1, "seconds": -1}', '{"limit_minutes": 1, "seconds": "16"}', ""]:
    assert job.gate_timeout({**ok, "TIMEOUT": bad}) is None, bad
assert job.gate_timeout({**ok, "GATE": "UNREADABLE"}) is None
assert job.gate_timeout({**ok, "GATE": "PASS"}) is None
assert job.gate_timeout({"GATE": "FAIL"}) is None
# with property_ledger on, the stop offers a merge only when every property is fresh
bad = "1 failing (AC-1), 1 missing (AC-2)"
for on, props, merge in ((True, bad, False), (True, "unreadable (ValueError: no AC ids)", False), (True, "2 fresh", True),
                         (True, None, False), (False, bad, True), (False, None, True)):
    job.CONFIG = {**job.CONFIG, "property_ledger": on}
    h = {**ok, "PROPERTIES": props} if props else ok
    text = job.timeout_reason({"id": "001-x", "round": 1}, h, job.gate_timeout(ok))
    assert ("merge the PR once" in text) is merge and ("no other failure" in text) is merge, (on, props, text)
    assert ("property_ledger" in text) is not merge and "job retry" in text, (on, props, text)
    assert "ValueError" not in text, text  # it is posted to the PR
print("markers ok")
'''


def test_job_reads_only_a_well_formed_timeout_and_words_the_stop():
    res = subprocess.run([sys.executable, "-c", CHECK_MARKERS, str(e2e.BIN / "job")],
                         env=e2e.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
    assert res.returncode == 0 and "markers ok" in res.stdout, res.stdout + res.stderr


if __name__ == "__main__":
    e2e.set_up()
    e2e.test_onboard_registers_clones_and_reports()
    e2e.config(stage_budget_usd=1)  # a failed stage is charged the stage budget: keep inside the job's
    res = e2e.factory("run", "demo")  # issue 1, labelled by set_up, out of the way first
    assert res.returncode == 0, res.stdout + res.stderr
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
