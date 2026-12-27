"""The checks of a project's `watch` block (RM-062) in factory/bin/deploy_config.py: one case per refusal, each naming its
setting, and the edges of every range. Pure functions, so nothing is run, read or written.

Run from anywhere: python factory/test_deploy_config.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import deploy_config  # noqa: E402

WATCH = {"required_checks": ["test (ubuntu-latest)", "test (windows-latest)"], "ci_minutes": 60}


def refused(why, *parts):
    assert why is not None, f"accepted; wanted a refusal with {parts}"
    for part in parts:
        assert part in why, f"{part!r} not in {why!r}"


def watch(central=None, **change):
    """What watch_problem says of the example block with these settings changed."""
    return deploy_config.watch_problem({"watch": {**WATCH, **change}}, central or {})


def test_no_watch_block_is_valid_and_so_is_the_example():
    assert deploy_config.watch_problem({}, {}) is None
    assert watch() is None


def test_a_watch_block_that_is_not_the_two_settings_is_refused():
    for block in (None, [], "tests", True):
        refused(deploy_config.watch_problem({"watch": block}, {}), "watch: ", "object")
    refused(watch(minutes=5), "watch.minutes", "unknown setting", "required_checks", "ci_minutes")
    for key in WATCH:
        rest = {k: v for k, v in WATCH.items() if k != key}
        refused(deploy_config.watch_problem({"watch": rest}, {}), f"watch.{key}", "not set")


def test_required_checks_name_at_least_one_check_that_can_appear():
    assert watch(required_checks=["x" * 100] + [f"check {n}" for n in range(19)]) is None
    for bad in ([], None, "tests", {"tests": 1}, [""], [7], [None], [["tests"]], ["x" * 101], ["tests", ""],
                [f"check {n}" for n in range(21)]):
        refused(watch(required_checks=bad), "watch.required_checks")
    # GitHub never reports a check under such a name, so every commit would time out, count as red and be reverted
    for never in (" tests", "tests ", "tests\n", "a\tb", "\ud800"):
        refused(watch(required_checks=[never]), "watch.required_checks")


def test_ci_minutes_is_in_range():
    central = {"deploy_limits": {"max_ci_minutes": 240}}
    assert watch(central, ci_minutes=10) is None and watch(central, ci_minutes=240) is None
    for bad in (9, 241, 0, -60, 60.0, "60", True, None, [60], float("nan"), 10 ** 12):
        refused(watch(central, ci_minutes=bad), "watch.ci_minutes", "from 10 to 240")


def test_ci_minutes_may_only_tighten_the_central_limit():
    assert watch(ci_minutes=120) is None
    refused(watch(ci_minutes=121), "watch.ci_minutes", "121", "max_ci_minutes", "120")  # the default when none is set
    central = {"deploy_limits": {"max_ci_minutes": 30}}
    assert watch(central, ci_minutes=30) is None
    refused(watch(central, ci_minutes=31), "watch.ci_minutes", "31", "max_ci_minutes", "30")


def test_a_central_limit_that_is_no_limit_is_refused():
    """With or without a watch block: a typo in a control stops the run, it does not fall back to the default."""
    for project in ({}, {"watch": WATCH}):
        for limits in (None, [], 30, "30"):
            refused(deploy_config.watch_problem(project, {"deploy_limits": limits}), "central deploy_limits: ", "object")
        refused(deploy_config.watch_problem(project, {"deploy_limits": {"max_ci_minute": 30}}),
                "central deploy_limits.max_ci_minute", "unknown setting")
        for bad in (None, "30", True, 30.5, 9, 241, float("inf")):
            refused(deploy_config.watch_problem(project, {"deploy_limits": {"max_ci_minutes": bad}}),
                    "central deploy_limits.max_ci_minutes", "from 10 to 240")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
