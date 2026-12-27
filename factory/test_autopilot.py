"""The roadmap autopilot's configuration and switch-on bar (RM-024, slices 1 and 3; reference/design/rm024-autopilot.md
4.2 and 4.3): the `autopilot` block only tightens and is off unless two config files say otherwise, and `on` needs the
three counts on record. Also holds the fixtures the other test_autopilot_*.py files import.

Run from anywhere: python factory/test_autopilot.py
Needs Python only: no network, no GitHub access and no model calls.
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

proc.setup()
proc.setup = lambda: None  # once per process: every load below would otherwise nest another Windows job object

ZERO = {"4": 0, "5": 0, "6": 0, "7": 0, "8": 0, "total": 0}
CENTRAL = {"runner": "docker", "autopilot": {"allowed": True}}
DRY = {"daily_budget_usd": 50, "autopilot": {"mode": "dry-run"}}
ON = {"daily_budget_usd": 50, "autopilot": {"mode": "on"}}


@contextlib.contextmanager
def factory_home(project=DRY, central=CENTRAL):
    """A factory home with one project, `demo`, as the path of its folder; FACTORY_HOME and FACTORY_PROJECT name it."""
    kept = dict(os.environ)
    with tempfile.TemporaryDirectory(prefix="autopilot-test-") as root:
        conf = Path(root) / "home" / "projects" / "demo"
        conf.mkdir(parents=True)
        (Path(root) / "home" / "work" / "demo" / "jobs").mkdir(parents=True)
        (Path(root) / "home" / "work" / "demo" / "repo").mkdir()
        configure(conf, project, central)
        os.environ.update(FACTORY_HOME=str(Path(root) / "home"), FACTORY_PROJECT="demo", FACTORY_POLICY="c0.p0",
                          QUOTA_FILE=str(Path(root) / "quota.json"), HSF_REVISION="abc1234")
        try:
            yield conf
        finally:
            os.environ.clear()
            os.environ.update(kept)


def configure(conf, project=DRY, central=CENTRAL):
    (conf / "config.json").write_text(json.dumps({"base_branch": "main", **project}), encoding="utf-8")
    (conf.parents[1] / "config.json").write_text(json.dumps(central), encoding="utf-8")


def load():
    """factory/bin/autopilot as a module, reading the home FACTORY_HOME names now."""
    loader = importlib.machinery.SourceFileLoader("autopilot_mod", str(BIN / "autopilot"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    proc._hsf = "0.0.0+test"  # the build identity runs git; once is enough
    return mod


def said(fn, *args):
    """(what fn(*args) printed on both streams, its exit code: 0 when it returned)."""
    out, code = io.StringIO(), 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = fn(*args) or 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            if isinstance(e.code, str):
                print(e.code)
    return out.getvalue(), code


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def put(path, *rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def files(folder):
    """Every file under folder with its bytes, to show that a command changed nothing."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


# ---- slice 1: the configuration block --------------------------------------


def block(**keys):
    return {"daily_budget_usd": 50, "autopilot": {"mode": "dry-run", **keys}}


def central(**keys):
    return {"runner": "docker", "autopilot": {"allowed": True, **keys}}


REFUSED = [  # project, central, the setting the refusal must name, words it must hold
    ({"autopilot": []}, {}, "autopilot:", "object"),
    ({"autopilot": None}, {}, "autopilot:", "object"),
    ({}, {"autopilot": "on"}, "central autopilot:", "object"),
    (block(max_queue=1), CENTRAL, "autopilot.max_queue:", "unknown"),
    (block(allowed=True), CENTRAL, "autopilot.allowed:", "unknown"),  # only the centre allows
    (block(metrics_dir="/data/metrics"), CENTRAL, "autopilot.metrics_dir:", "unknown"),
    (block(), central(metrics=[]), "central autopilot.metrics:", "unknown"),
    (block(mode="On"), CENTRAL, "autopilot.mode:", "dry-run"),
    (block(mode=True), CENTRAL, "autopilot.mode:", "dry-run"),
    (block(max_queued=11), CENTRAL, "autopilot.max_queued:", "from 0 to 10"),
    (block(max_queued=True), CENTRAL, "autopilot.max_queued:", "whole number"),
    (block(max_queued=1.0), CENTRAL, "autopilot.max_queued:", "whole number"),
    (block(max_new_items_per_day=51), CENTRAL, "autopilot.max_new_items_per_day:", "from 0 to 50"),
    (block(max_slices_per_run=-1), CENTRAL, "autopilot.max_slices_per_run:", "from 0 to 5"),
    (block(daily_budget_usd=0), CENTRAL, "autopilot.daily_budget_usd:", "positive"),
    (block(daily_budget_usd=float("nan")), CENTRAL, "autopilot.daily_budget_usd:", "positive"),
    (block(daily_budget_usd=float("inf")), CENTRAL, "autopilot.daily_budget_usd:", "positive"),
    (block(daily_budget_usd=51), CENTRAL, "autopilot.daily_budget_usd:", "daily_budget_usd of 50"),
    (block(intake_sources=["market"]), CENTRAL, "autopilot.intake_sources:", "operator"),
    (block(intake_sources=["ci", "ci"]), CENTRAL, "autopilot.intake_sources:", "distinct"),
    (block(intake_sources="ci"), CENTRAL, "autopilot.intake_sources:", "list"),
    (block(metrics=[{"name": "../x", "better": "up", "window_days": 7, "items": ["RM-1"]}]), CENTRAL,
     "autopilot.metrics:", "name"),
    (block(metrics=[{"name": "x", "better": "more", "window_days": 7, "items": ["RM-1"]}]), CENTRAL,
     "autopilot.metrics:", "better"),
    (block(metrics=[{"name": "x", "better": "up", "window_days": 0, "items": ["RM-1"]}]), CENTRAL,
     "autopilot.metrics:", "window_days"),
    (block(metrics=[{"name": "x", "better": "up", "window_days": 7, "items": "RM-1"}]), CENTRAL,
     "autopilot.metrics:", "items"),
    (block(metrics=[{"name": "x", "better": "up", "window_days": 7}]), CENTRAL, "autopilot.metrics:", "exactly"),
    (block(metrics=[{"name": "x", "better": "up", "window_days": 7, "items": ["RM-1"]}] * 2), CENTRAL,
     "autopilot.metrics:", "twice"),
    # above a central ceiling
    (block(max_queued=3), central(max_queued=2), "autopilot.max_queued:", "central limit of 2"),
    (block(max_new_items_per_day=5), central(max_new_items_per_day=4), "autopilot.max_new_items_per_day:", "of 4"),
    (block(max_slices_per_run=2), central(max_slices_per_run=0), "autopilot.max_slices_per_run:", "of 0"),
    (block(daily_budget_usd=9), central(daily_budget_usd=8), "autopilot.daily_budget_usd:", "central limit of 8"),
    (block(intake_sources=["ci", "grading"]), central(intake_sources=["ci"]), "autopilot.intake_sources:", "grading"),
    (ON, central(mode="dry-run"), "autopilot.mode:", "central"),
    # a central value that is wrong refuses too, even for a project that is off
    ({}, central(max_queued="3"), "central autopilot.max_queued:", "whole number"),
    ({}, {"autopilot": {"allowed": "yes"}}, "central autopilot.allowed:", "true"),
    ({}, central(metrics_dir="metrics"), "central autopilot.metrics_dir:", "absolute"),
    # any mode but off needs the central allowance, the docker runner and a project budget
    (DRY, {"runner": "docker"}, "autopilot.mode:", "allowed"),
    (DRY, {"runner": "docker", "autopilot": {}}, "autopilot.mode:", "allowed"),
    (DRY, {"runner": "docker", "autopilot": {"allowed": False}}, "autopilot.mode:", "allowed"),
    (DRY, {"runner": "local", "autopilot": {"allowed": True}}, "autopilot.mode:", "docker"),
    (DRY, {"autopilot": {"allowed": True}}, "autopilot.mode:", "docker"),  # a missing runner is local
    ({"autopilot": {"mode": "dry-run"}}, CENTRAL, "autopilot.mode:", "daily_budget_usd"),
    ({"daily_budget_usd": "50", "autopilot": {"mode": "on"}}, CENTRAL, "autopilot.mode:", "daily_budget_usd"),
]


def test_every_config_rule_refuses_and_names_its_setting():
    with factory_home() as conf:
        ap = load()
        for project, centre, setting, words in REFUSED:
            got = ap.autopilot_problem(project, centre, conf.parents[1])
            assert got and got.startswith(setting) and words in got, (project, centre, got)


def test_valid_blocks_pass_and_no_block_changes_nothing():
    with factory_home() as conf:
        ap = load()
        metric = {"name": "checkout_conversion", "better": "up", "window_days": 7, "items": ["RM-040", "RM-041"]}
        for project, centre in (({}, {}), ({"autopilot": {}}, {}), ({"autopilot": {"mode": "off"}}, {}), (DRY, CENTRAL),
                                (ON, CENTRAL), (block(max_queued=0, metrics=[metric]), central(max_queued=0)),
                                (block(daily_budget_usd=50), CENTRAL), (block(mode="dry-run"), central(mode="on"))):
            assert ap.autopilot_problem(project, centre, conf.parents[1]) is None, (project, centre)


def test_a_metrics_folder_inside_the_factory_home_or_around_it_is_refused():
    with factory_home() as conf:
        ap, home = load(), conf.parents[1]
        for bad in (home, home / "metrics", home / "projects" / "demo", home / ".." / "home" / "m", home.parent):
            got = ap.autopilot_problem(DRY, central(metrics_dir=str(bad)), home)
            assert got and got.startswith("central autopilot.metrics_dir:") and "factory home" in got, (bad, got)
        assert ap.autopilot_problem(DRY, central(metrics_dir=str(home.parent / "metrics")), home) is None


def test_defaults_never_pass_a_ceiling():
    with factory_home() as conf:
        ap, home = load(), conf.parents[1]
        got = ap.settings(DRY, CENTRAL, home)
        assert {k: got[k] for k in ("mode", "max_queued", "max_new_items_per_day", "max_slices_per_run",
                                    "daily_budget_usd", "metrics")} == {
            "mode": "dry-run", "max_queued": 3, "max_new_items_per_day": 10, "max_slices_per_run": 2,
            "daily_budget_usd": 10, "metrics": []}, got
        assert got["intake_sources"] == ["operator", "review-followup", "failed-job", "ci", "grading"], got
        assert got["metrics_dir"] == home.resolve().parent / "metrics", got
        assert ap.settings({"daily_budget_usd": 4, "autopilot": {"mode": "on"}}, CENTRAL, home)["daily_budget_usd"] == 4
        low = ap.settings(DRY, central(max_queued=1, daily_budget_usd=2, intake_sources=["ci"]), home)
        assert (low["max_queued"], low["daily_budget_usd"], low["intake_sources"]) == (1, 2, ["ci"]), low
        assert ap.settings({}, {}, home)["mode"] == "off"


def test_check_prints_the_problem_or_the_settings_and_writes_nothing():
    for project, centre, code, words in (({}, {}, 0, "autopilot: off"), (DRY, CENTRAL, 0, "autopilot: dry-run"),
                                         (ON, {}, 1, "autopilot.mode:")):
        with factory_home(project, centre) as conf:
            ap, before = load(), files(conf.parents[2])
            out, got = said(ap.main, ["check"])
            assert got == code and words in out, (got, out)
            assert files(conf.parents[2]) == before, "check only reads"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
