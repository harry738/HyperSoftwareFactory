"""Checks that the engine copies a job's route label from its issue to the PR it opens, only when the project lists
the label in config.json's pr.route_labels (RM-082), and that an invalid list is refused.

Run from anywhere: python factory/test_route_label.py
Uses the harness of factory/test_run.py: stand-ins for gh and claude, a local bare repo as origin.
Needs git and bash. No GitHub access and no model calls.
"""

import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent / "bin")]
import test_run as t  # noqa: E402
import proc  # noqa: E402


def pr_labels(n):
    return next(p for p in t.gh_state()["prs"] if p["number"] == t.job(n)["pr"]).get("labels", [])


def run(n, *labels):
    t.label(n, *labels)
    res = t.factory("run", "demo")
    assert res.returncode == 0, res.stdout + res.stderr


def test_default_off_copies_no_label():
    run(2, "route:F")
    assert t.job(2)["pr"] and pr_labels(2) == [], pr_labels(2)


def test_a_listed_label_is_copied_and_nothing_else():
    t.config(pr={"rules": [], "route_labels": ["route:F", "route:G"]})
    run(3, "route:F", "unlisted")
    assert pr_labels(3) == ["route:F"], pr_labels(3)


def test_an_invalid_list_is_refused():
    for bad in ("route:F", [""], ["a,b"], [" route:F"], ["route:F", "route:F"], [1], [["route:F"]]):
        assert proc.pr_rules_problem({"route_labels": bad}).startswith("pr.route_labels: "), bad
    assert proc.pr_rules_problem({"route_labels": []}) is None


if __name__ == "__main__":
    began = time.monotonic()
    t.set_up()
    t.test_onboard_registers_clones_and_reports()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print(f"total  {time.monotonic() - began:.0f}s")
    print("all passed")
