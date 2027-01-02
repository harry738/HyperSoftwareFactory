"""A merge gate that dies before it writes its report says so and keeps its stderr (RM-009).

Run from anywhere: python factory/test_merge_gate_crash.py
"""

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from test_i323_always_stop import load_job, make_approved_job

CRASH = "import sys\nsys.stderr.write('x' * 50000)\nraise RuntimeError('boom in /private/place')\n"


def merge_with(gate, stale=None):
    """Run merge_alone with `gate` as the gate script. Returns decision.md and the round folder's files by name."""
    with tempfile.TemporaryDirectory(prefix="factory-gate-crash-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        job = make_approved_job(mod, tmp, "009-crash")
        rd = mod.JOBS / job["id"] / "round-1"
        if stale:
            (rd / "merge-checks.md").write_text(stale)
        mod.BIN = tmp / "bin"
        mod.BIN.mkdir()
        (mod.BIN / "gate").write_text(gate.replace("ROUND", repr(str(rd))))
        mod.cost_usd = lambda job: 0.0
        mod.always_stop = lambda job: []
        mod.pr_state = lambda job: "OPEN"
        mod.held_by_red_base = lambda job: False
        mod.hand_to_human = lambda job: None
        mod.file_flake_issue = lambda: None
        beyond = []  # a push, a CI wait or a merge: nothing a failed gate may reach
        mod.wait_for_ci = beyond.append
        mod.merge_when_allowed = lambda job, sha: beyond.append(sha)

        def git(job, *args, **kwargs):
            if args[0] == "push":
                beyond.append(args)
            return SimpleNamespace(returncode=0, stdout="abc123\n" if args[0] == "rev-parse" else "", stderr="")

        mod.git = git
        mod.gh = lambda *args, **kwargs: ""
        mod.gh_json = lambda *args, **kwargs: {"isDraft": False, "baseRefName": "main", "mergeable": "MERGEABLE"}
        mod.merge_alone(job)
        assert not beyond, beyond
        assert json.loads((mod.JOBS / job["id"] / "job.json").read_text())["stage"] == "needs-human"
        return ((mod.JOBS / job["id"] / "decision.md").read_text(),
                {p.name: p.read_text(encoding="utf-8") for p in rd.iterdir()})


def check_crash(stale):
    why, files = merge_with(CRASH, stale)
    assert "without writing a report" in why and "round-1/merge-gate-stderr.log" in why, why
    assert "merge-checks.md" not in why, why  # missing, or an earlier cycle's
    # decision.md is posted on the pull request, which can be public
    assert "boom" not in why and "Traceback" not in why and "/private/place" not in why, why
    kept = files["merge-gate-stderr.log"]
    assert kept.rstrip().endswith("RuntimeError: boom in /private/place") and len(kept) <= 20000, len(kept)


def test_a_gate_that_crashes_before_its_report_says_so_and_keeps_its_stderr():
    check_crash(None)


def test_a_report_from_an_earlier_merge_cycle_is_not_taken_for_this_one():
    check_crash("GATE: PASS\nCOMMIT: abc123\n")


def test_a_gate_that_reports_a_failure_still_points_at_its_report():
    why, files = merge_with("import pathlib, sys\n(pathlib.Path(ROUND) / 'merge-checks.md').write_text('GATE: FAIL\\n')\n"
                            "print('GATE: FAIL')\nsys.exit(1)\n", "GATE: PASS\nCOMMIT: abc123\n")
    assert "See round-1/merge-checks.md." in why and "GATE: FAIL" in why, why
    assert "merge-gate-stderr.log" not in files, files


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
