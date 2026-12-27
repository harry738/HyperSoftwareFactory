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
import threading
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
                          QUOTA_FILE=str(Path(root) / "quota.json"), HSF_REVISION="abc1234",
                          FACTORY_GH="no-gh-in-this-test")  # an alert must never reach the real one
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
        assert "absolute" in ap.autopilot_problem(DRY, central(metrics_dir=str(home.parent / "a\0b")), home)


def test_another_name_of_a_folder_inside_the_home_is_refused_too():
    with factory_home() as conf:
        ap, home, out = load(), conf.parents[1].resolve(), conf.parents[2].resolve() / "points"
        out.mkdir()
        if os.name == "nt":
            share = lambda path: "\\\\localhost\\" + str(path).replace(":", "$", 1)
            spellings = [lambda path: "\\\\?\\" + str(path), lambda path: "\\\\.\\" + str(path)]
            spellings += [share] if os.path.isdir(share(home)) else []  # only an administrator has it
        else:
            (home.parent / "link").symlink_to(home.parent)
            spellings = [lambda path: str(home.parent / "link" / path.relative_to(home.parent))]
        for spell in spellings:
            for bad in (home, home / "projects" / "demo", home / "not" / "there", home.parent):
                got = ap.autopilot_problem(DRY, central(metrics_dir=spell(bad)), home)
                assert got and got.startswith("central autopilot.metrics_dir:"), (spell(bad), got)
            assert ap.autopilot_problem(DRY, central(metrics_dir=spell(out)), home) is None, spell(out)
            # as when resolving does not undo the other name, which no name shows
            assert ap.holds(home, Path(spell(home / "projects"))) and ap.holds(Path(spell(home.parent)), home), spell(home)
            assert not ap.holds(home, Path(spell(out))) and not ap.holds(Path(spell(out)), home), spell(out)


def test_a_metrics_folder_that_cannot_be_looked_up_is_refused_by_name():
    def loop(conf, given=None):
        path = conf.parents[2] / "metrics"  # the default; the collector's, so anything may be there
        path.symlink_to(path)

    nothing = lambda conf: None
    for make, given in ([(nothing, {"metrics_dir": "C:\\a?b"})] if os.name == "nt" else  # a link needs an administrator
                        [(loop, {}), (nothing, {"metrics_dir": "/\ud800"})]):
        with factory_home(DRY, central(**given)) as conf:
            make(conf)
            out, code = said(load().main, ["check"])
            assert code == 1 and "central autopilot.metrics_dir:" in out, (given, out)
            out, code = said(load().main, ["bar"])
            assert code == 0 and "bar: not met" in out, (given, out)
            said(load().step, 0, "ab" * 8, 0)
            row = lines(conf / "autopilot" / "runs.jsonl")[-1]
            assert (row["step"], row["check"]) == ("gate", "config") and "metrics_dir" in row["reason"], row
            if not given:  # nothing looks at the folder while the autopilot is off
                configure(conf, {}, CENTRAL)
                assert said(load().main, ["check"])[1] == 0


def test_a_home_named_metrics_is_refused_only_once_something_would_read_the_default_folder():
    with factory_home() as conf:
        ap, home = load(), conf.parents[2] / "metrics"  # the default, <home>/../metrics, is the home itself
        for project, centre in (({}, {}), ({"autopilot": {}}, {}), ({"autopilot": {"mode": "off"}}, CENTRAL)):
            assert ap.autopilot_problem(project, centre, home) is None, (project, centre)
        assert ap.autopilot_problem(DRY, CENTRAL, home).startswith("central autopilot.metrics_dir:")
        assert ap.autopilot_problem({}, central(metrics_dir=str(home)), home).startswith("central autopilot.metrics_dir:")
        assert ap.autopilot_problem(DRY, central(metrics_dir=str(home.parent / "points")), home) is None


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
                                         (ON, {}, 1, "autopilot.mode:"),
                                         # a project budget that is none is not the autopilot's to refuse while it is off
                                         ({"daily_budget_usd": None}, {}, 0, "autopilot: off"),
                                         ({"daily_budget_usd": "50"}, {}, 0, "autopilot: off"),
                                         ({"daily_budget_usd": float("nan")}, {}, 0, "autopilot: off"),
                                         ({**DRY, "daily_budget_usd": None}, CENTRAL, 1, "autopilot.mode:")):
        with factory_home(project, centre) as conf:
            ap, before = load(), files(conf.parents[2])
            out, got = said(ap.main, ["check"])
            assert got == code and words in out, (got, out)
            assert files(conf.parents[2]) == before, "check only reads"


def test_a_config_file_nobody_can_parse_is_one_line_and_not_a_traceback():
    for text in ("{", "[]", '{"a": ' + "[" * 200_000 + "]" * 200_000 + "}"):
        for path in ("config.json", "../../config.json"):
            with factory_home() as conf:
                (conf / path).write_text(text, encoding="utf-8")
                out, code = said(load)
                assert code == 1 and out.startswith("autopilot: ") and "config.json" in out, (path, text[:9], out[:300])


# ---- slice 3: the switch-on bar --------------------------------------------


def at(minute):
    """A time on one fixed day, minute minutes in."""
    return f"2026-01-02T{minute // 60:02}:{minute % 60:02}:00Z"


def revisions(conf, *changes):
    """policy-revisions.jsonl from (time, project config, central config) changes; the last one is also in force."""
    out = []
    for when, project, centre in changes:
        for file, after in (("config.json", centre), ("projects/demo/config.json", {"base_branch": "main", **project})):
            out.append({"rev": len(out) + 1, "time": when, "file": file, "hash": "h", "changed": [], "before": None,
                        "after": after})
    put(conf.parents[1] / "policy-revisions.jsonl", *out)
    configure(conf, *changes[-1][1:])


def history(conf, *runs):
    """One run a minute: each a mode, or (mode, changes to its sync line). A mode of None leaves no gate row."""
    syncs, gates = [], []
    for n, run in enumerate(runs):
        how, fields = run if isinstance(run, tuple) else (run, {})
        nonce = f"{n:016x}"
        syncs.append({"time": at(n), "origin": "run", "outcome": "ok", "mismatches": dict(ZERO), "run": nonce, **fields})
        if how:
            gates.append({"run": nonce, "step": "gate", "mode": how, "outcome": "ok", "time": at(n)})
    put(conf / "roadmap.runs.jsonl", *syncs)
    put(conf / "autopilot" / "runs.jsonl", *gates)


def status_file(conf, count=30, status="planned"):
    items = [{"id": f"RM-{n:03}", "status": status, "evidence": "none", "issues": [], "prs": [], "jobs": [],
              "last_activity": None, "rank": n, "ready": True} for n in range(1, count + 1)]
    (conf / "roadmap.status.json").write_text(json.dumps({"version": 1, "items": items}), encoding="utf-8")


def draft_files(conf, count, passed=True, day="2026-01-02", start=1):
    for n in range(start, start + count):
        name = f"D-{day}-{n:03}"
        path = conf / "autopilot" / "drafts" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"id": name, "item": "RM-001", "slice": n, "title": f"Part {n} (RM-001, slice {n})",
                                    "body": "## Acceptance\n- it works", "review": {"passed": passed}}), encoding="utf-8")


def drawn(conf):
    return [i["id"] for i in json.loads((conf / "autopilot" / "spot-check.json").read_text(encoding="utf-8"))["items"]]


def judge(ap, target, verdict):
    """Judge as the operator does: see it, then approve exactly that."""
    out, code = said(ap.main, ["judge", target, verdict])
    assert code == 0, out
    out, code = said(ap.main, ["judge", target, verdict, out.split()[-1]])
    assert code == 0, out


def test_the_sync_count_needs_twenty_clean_dry_runs_right_before_the_switch():
    dry, on = ["dry-run"], ["on"]
    unclean = ("dry-run", {"mismatches": {**ZERO, "4": 1, "total": 1}})
    manual = (None, {"origin": "manual", "outcome": "halted"})
    drifted = {"mismatches": {**ZERO, "4": 1, "total": 1}}
    for runs, switched, want in (
            # after the switch only what ran in mode `on` is left out, clean or not: that is for the gate to stop
            (dry * 20 + [("on", drifted)] + on, 20, 20),
            (dry * 20 + [None] + on, 20, 20),  # clean, and its run ended before the autopilot: it says nothing
            (dry * 20 + [unclean], 20, 0), (dry * 20 + [unclean] + on * 3, 20, 0),  # a dry run the switch overtook
            (dry * 21 + on, 20, 0), (dry * 20 + [(None, drifted)] + on, 20, 0),
            (dry * 20, 20, 20), (dry * 19, 19, 19), (dry * 25, 25, 25),
            (dry * 20 + on * 5, 20, 20),  # `on` runs come after the switch and add nothing
            (dry * 19 + on * 5, 19, 19),
            (dry * 10 + [None] + dry * 12, 23, 12),  # no gate row: off, skipped on the lock, or before the autopilot
            (dry * 10 + [unclean] + dry * 12, 23, 12), (dry * 22 + [unclean], 23, 0),
            (dry * 10 + [("dry-run", {"outcome": "halted", "mismatches": None})] + dry * 5, 16, 5),
            (dry * 12 + [manual] + dry * 8, 21, 20),  # a manual sync neither counts nor breaks it
            (dry * 25 + on * 3 + dry * 6, 34, 6),  # evidence from before an earlier `on` period never counts again
            (dry * 5 + [("dry-run", {"run": None})] + dry * 5, 11, 5)):
        with factory_home() as conf:
            history(conf, *runs)
            revisions(conf, ("2026-01-01T00:00:00Z", DRY, CENTRAL), (at(switched), ON, CENTRAL))
            got = load().bar()
            assert got["syncs"] == want, (len(runs), switched, want, got)
            assert any("dry-run syncs" in w for w in got["why"]) is (want < 20), got


def test_a_sync_line_from_a_clock_that_ran_ahead_is_looked_at_too():
    for switch in (False, True):
        with factory_home() as conf:
            history(conf, *["dry-run"] * 20, ("dry-run", {"time": "2099-01-01T00:00:00Z", "mismatches": {**ZERO, "total": 1}}))
            if switch:
                revisions(conf, (at(0), DRY, CENTRAL), (at(20), ON, CENTRAL))
            assert load().bar()["syncs"] == 0, switch


def test_a_flip_off_and_on_again_counts_only_the_new_evidence():
    with factory_home() as conf:
        history(conf, *["dry-run"] * 20, *["on"] * 4, *["dry-run"] * 7, *["on"] * 2)
        revisions(conf, (at(0), DRY, CENTRAL), (at(20), ON, CENTRAL), (at(24), DRY, CENTRAL), (at(31), ON, CENTRAL))
        assert load().bar()["syncs"] == 7


def test_the_central_allowance_and_other_settings_decide_the_switch_too():
    off = {"runner": "docker", "autopilot": {"allowed": False}}
    tight = {"runner": "docker", "autopilot": {"allowed": True, "max_queued": 1}}
    with factory_home() as conf:
        history(conf, *["dry-run"] * 20, *["on"] * 4)
        revisions(conf, (at(0), DRY, CENTRAL), (at(20), ON, off), (at(21), ON, CENTRAL))
        assert load().bar()["syncs"] == 0, "it was not on until the centre allowed it, and an on-mode run is in the way"
        # tightening both files at once is no switch: the evidence stays
        revisions(conf, (at(0), DRY, CENTRAL), (at(20), {**ON, "autopilot": {"mode": "on", "max_queued": 3}}, CENTRAL),
                  (at(22), {**ON, "autopilot": {"mode": "on", "max_queued": 1}}, tight))
        assert load().bar()["syncs"] == 20


def test_a_dry_run_that_the_rules_refused_is_no_evidence():
    # config: dry-run in the file, off in effect. The others: the sync itself failed, or the autopilot did nothing.
    for check in ("config", "policy", "stop-file", "state", "stopped", "sync", "mismatch"):
        with factory_home() as conf:
            history(conf, *["dry-run"] * 25)
            ledger = conf / "autopilot" / "runs.jsonl"
            rows = lines(ledger)
            rows[14].update(outcome="refused", check=check)
            # dry runs like any other: the sync is what counts, and the gate had looked at it before these two
            rows[20].update(outcome="refused", check="budget")
            rows[22].update(outcome="refused", check="quota")
            put(ledger, *rows)
            assert load().bar()["syncs"] == 10, check


def test_a_run_whose_step_was_refused_ends_the_count_of_dry_runs():
    def stop_file(conf):
        return conf.parents[1] / "work" / "demo" / "stop", ""
    for args, make in (((1, 0), None), ((0, 3), None), ((0, 0), stop_file),
                       ((0, 0), lambda conf: (conf / "autopilot" / "stopped.json", "{}")),
                       ((0, 0), lambda conf: (conf / "autopilot" / "judgements.jsonl", "not json\n"))):
        with factory_home() as conf:
            history(conf, *["dry-run"] * 19)
            for n, (sync_exit, policy_exit) in enumerate((args, (0, 0)), 19):
                line = {"time": at(n), "origin": "run", "outcome": "ok", "mismatches": dict(ZERO), "run": f"{n:016x}"}
                put(conf / "roadmap.runs.jsonl", *lines(conf / "roadmap.runs.jsonl"), line)
                path, text = make(conf) if make and n == 19 else (None, None)
                if path:
                    path.write_text(text, encoding="utf-8")
                said(load().step, sync_exit, line["run"], policy_exit)
                if path:
                    path.unlink()
            last = [r for r in lines(conf / "autopilot" / "runs.jsonl") if r["step"] == "gate"][-2:]
            assert [r["outcome"] for r in last] == ["refused", "ok"], last
            assert load().bar()["syncs"] == 1, last[0]


def test_the_same_run_nonce_counts_once():
    with factory_home() as conf:
        history(conf, *["dry-run"] * 3)
        syncs = lines(conf / "roadmap.runs.jsonl")
        put(conf / "roadmap.runs.jsonl", *syncs, *[syncs[-1]] * 30)
        assert load().bar()["syncs"] == 3


def test_an_unreadable_history_does_not_meet_the_bar():
    with factory_home() as conf:
        history(conf, *["dry-run"] * 25)
        ap = load()
        assert ap.bar()["syncs"] == 25
        with (conf / "roadmap.runs.jsonl").open("a", encoding="utf-8") as f:
            f.write('{"origin": "run", "outco')
        assert ap.bar()["syncs"] == 0
        history(conf, *["dry-run"] * 25)
        (conf.parents[1] / "policy-revisions.jsonl").write_text("not json\n", encoding="utf-8")
        configure(conf, ON)
        got = load().bar()
        assert got["syncs"] == 0 and any("policy-revisions" in w for w in got["why"]), got


def test_the_script_draws_the_same_twenty_items_from_the_same_status_file():
    draws = []
    for count in (30, 30, 31):
        with factory_home() as conf:
            status_file(conf, count)
            out, code = said(load().main, ["spot-check"])
            assert code == 0 and len(set(drawn(conf))) == 20 and all(i in out for i in drawn(conf)), out
            draws.append(drawn(conf))
    assert draws[0] == draws[1] != draws[2], draws
    with factory_home() as conf:
        status_file(conf, 19)
        out, code = said(load().main, ["spot-check"])
        assert code == 1 and "20" in out and not (conf / "autopilot" / "spot-check.json").exists(), out


def test_every_drawn_status_must_be_judged_accurate():
    with factory_home() as conf:
        status_file(conf)
        ap = load()
        said(ap.main, ["spot-check"])
        ids = drawn(conf)
        for i in ids[:-1]:
            judge(ap, i, "accurate")
        assert ap.bar()["accurate"] == 19 and any("statuses" in w for w in ap.bar()["why"])
        judge(ap, ids[-1], "accurate")
        assert ap.bar()["accurate"] == 20 and not any("statuses" in w for w in ap.bar()["why"])
        judge(ap, ids[0], "inaccurate")
        judge(ap, ids[0], "accurate")
        assert ap.bar()["accurate"] == 19, "one inaccurate fails this draw, whatever is said later"
        said(ap.main, ["spot-check"])
        assert ap.bar()["accurate"] == 0, "a new draw needs twenty new judgements, even of the same status file"


def test_eight_of_the_first_ten_reviewed_drafts_must_be_acceptable():
    with factory_home() as conf:
        ap = load()
        draft_files(conf, 2, passed=False)  # these failed review: never judged, never counted
        draft_files(conf, 12, start=3)
        ids = [f"D-2026-01-02-{n:03}" for n in range(3, 15)]
        for i in ids[:7]:
            judge(ap, i, "acceptable")
        for i in ids[7:9]:
            judge(ap, i, "unacceptable")
        got = ap.bar()
        assert (got["acceptable"], got["judged"]) == (7, 9) and any("drafts" in w for w in got["why"]), got
        judge(ap, ids[7], "acceptable")  # the operator corrects one: 8 of 9, and the unjudged tenth still blocks
        assert ap.bar()["acceptable"] == 8 and any("drafts" in w for w in ap.bar()["why"]), ap.bar()
        judge(ap, ids[9], "unacceptable")
        assert not any("drafts" in w for w in ap.bar()["why"]), ap.bar()
        judge(ap, ids[7], "unacceptable")
        assert any("drafts" in w for w in ap.bar()["why"]), "7 of 10"
        path = conf / "autopilot" / "drafts" / f"{ids[0]}.json"
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        assert ap.bar()["judged"] == 9, "a draft that changed since it was judged is unjudged again"
        path.write_text("{", encoding="utf-8")
        assert any("drafts" in w for w in ap.bar()["why"])


def test_judge_takes_only_what_the_script_picked_and_only_with_the_right_approval():
    with factory_home() as conf:
        ap, ledger = load(), conf / "autopilot" / "judgements.jsonl"
        status_file(conf)
        said(ap.main, ["spot-check"])
        draft_files(conf, 11)
        inside, other = sorted(drawn(conf))[:2]
        outside = next(f"RM-{n:03}" for n in range(1, 31) if f"RM-{n:03}" not in drawn(conf))
        for target, verdict in ((outside, "accurate"), ("D-2026-01-02-011", "acceptable"), (inside, "acceptable"),
                                ("D-2026-01-02-001", "accurate"), (inside, "fine"), ("nope", "accurate")):
            out, code = said(ap.main, ["judge", target, verdict])
            assert code == 1, (target, verdict, out)
        before = files(conf.parents[2])
        out, code = said(ap.main, ["judge", inside, "accurate"])
        assert code == 0 and inside in out and files(conf.parents[2]) == before, "without an approval it only shows"
        given = out.split()[-1]
        for target, verdict, approval in ((inside, "inaccurate", given), (inside, "accurate", "0" * 16),
                                          (other, "accurate", given)):
            out, code = said(ap.main, ["judge", target, verdict, approval])
            assert code == 1 and not ledger.exists(), (target, verdict, out)
        assert said(ap.main, ["judge", inside, "accurate", given])[1] == 0
        row = lines(ledger)[0]
        assert (row["kind"], row["target"], row["verdict"], row["approval"]) == ("status", inside, "accurate", given), row
        events = lines(conf.parents[1] / "work" / "demo" / "jobs" / "events.jsonl")
        assert [e["ok"] for e in events] == [False, False, False, True], events


def test_judge_before_anything_was_drawn_or_drafted_refuses_and_writes_nothing():
    with factory_home() as conf:
        ap, before = load(), files(conf.parents[2])
        for args in (("RM-001", "accurate"), ("RM-001", "accurate", "0" * 16), ("D-2026-01-02-001", "acceptable", "0" * 16)):
            out, code = said(ap.main, ["judge", *args])
            assert code == 1 and "not one of" in out and files(conf.parents[2]) == before, (args, out)


def test_the_operators_commands_name_a_policy_history_they_cannot_read():
    with factory_home() as conf:
        del os.environ["FACTORY_POLICY"]
        status_file(conf)
        ap = load()
        assert said(ap.main, ["spot-check"])[1] == 0
        target = drawn(conf)[0]
        given = said(ap.main, ["judge", target, "accurate"])[0].split()[-1]
        (conf.parents[1] / "policy-revisions.jsonl").write_text("{", encoding="utf-8")
        for args in (["spot-check"], ["judge", target, "accurate", given]):
            out, code = said(load().main, args)
            assert code == 1 and "policy-revisions.jsonl" in out, (args, out)
        assert drawn(conf)[0] == target and not (conf / "autopilot" / "judgements.jsonl").exists()


def test_spot_check_waits_for_a_running_step():
    with factory_home() as conf:
        ap = load()
        status_file(conf)
        (conf / "autopilot").mkdir()
        with open(conf / "autopilot" / "autopilot.lock", "w") as held:
            assert ap.proc.try_lock(held)
            t = threading.Thread(target=said, args=(ap.cmd_spot_check,))
            t.start()
            t.join(0.6)
            assert t.is_alive() and not (conf / "autopilot" / "spot-check.json").exists()
        t.join(30)
        assert len(drawn(conf)) == 20


def test_judge_waits_for_a_running_step():
    with factory_home() as conf:
        ap = load()
        status_file(conf)
        said(ap.main, ["spot-check"])
        target = drawn(conf)[0]
        given = said(ap.main, ["judge", target, "accurate"])[0].split()[-1]
        with open(conf / "autopilot" / "autopilot.lock", "w") as held:
            assert ap.proc.try_lock(held)
            t = threading.Thread(target=ap.judge, args=(target, "accurate", given))
            t.start()
            t.join(0.6)
            assert t.is_alive() and not (conf / "autopilot" / "judgements.jsonl").exists()
        t.join(30)
        assert len(lines(conf / "autopilot" / "judgements.jsonl")) == 1


def test_control_characters_in_a_draft_do_not_reach_the_terminal():
    with factory_home() as conf:
        draft_files(conf, 1)
        path = conf / "autopilot" / "drafts" / "D-2026-01-02-001.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**doc, "body": "fine\x1b[2J\x1b]0;title\x07\r\nsecond line"}), encoding="utf-8")
        out, code = said(load().main, ["judge", "D-2026-01-02-001", "acceptable"])
        assert code == 0 and "second line" in out and not set(out).intersection("\x1b\x07\r"), repr(out)


def meet_the_bar(conf, *before):
    """Those runs, twenty dry runs, a full spot-check and ten judged drafts, and then mode `on`."""
    status_file(conf)
    draft_files(conf, 10)
    ap = load()
    said(ap.main, ["spot-check"])
    for i in drawn(conf):
        judge(ap, i, "accurate")
    for n in range(1, 11):
        judge(ap, f"D-2026-01-02-{n:03}", "acceptable")
    history(conf, *before, *["dry-run"] * 20)
    revisions(conf, (at(0), DRY, CENTRAL), (at(len(before) + 20), ON, CENTRAL))


def test_a_sync_that_drifted_stops_a_later_run_when_its_own_could_not():
    def run(conf, n, clean=True, sync_exit=0, policy_exit=0, ap=None):
        """Run n: its sync line and its step. Returns the step's last gate row."""
        line = {"time": at(20 + n), "origin": "run", "outcome": "ok", "run": f"{n:x}" * 16,
                "mismatches": dict(ZERO) if clean else {**ZERO, "4": 1, "total": 1}}
        put(conf / "roadmap.runs.jsonl", *lines(conf / "roadmap.runs.jsonl"), line)
        said((ap or load()).step, sync_exit, line["run"], policy_exit)
        return [r for r in lines(conf / "autopilot" / "runs.jsonl") if r["step"] in ("gate", "lock")][-1]

    def lock_held(conf, **sync):
        ap = load()
        with open(conf / "autopilot" / "autopilot.lock", "w") as held:
            assert ap.proc.try_lock(held)
            assert run(conf, 1, ap=ap, **sync)["reason"] == "locked"

    def dies(error):
        def make(conf):
            ap = load()

            def stop(*a):
                raise error
            ap.stop = stop
            with contextlib.suppress(KeyboardInterrupt):
                run(conf, 1, clean=False, ap=ap)
        return make

    stop_path = lambda conf: conf / "autopilot" / "stopped.json"
    for missed, by_hand in ((lambda conf: lock_held(conf, clean=False), False),
                            (lambda conf: lock_held(conf, sync_exit=1), True),
                            (dies(KeyboardInterrupt), False), (dies(OSError("disk full")), True),
                            (lambda conf: run(conf, 1, clean=False, policy_exit=2), False)):
        with factory_home() as conf:
            meet_the_bar(conf)
            missed(conf)
            assert not stop_path(conf).exists()
            row = run(conf, 2)
            assert (row["outcome"], row["check"]) == ("refused", "drift") and "1" * 16 in row["reason"], row
            assert "sync" in json.loads(stop_path(conf).read_text(encoding="utf-8"))["reason"]
            run(conf, 3, clean=False)  # still drifting while it is stopped
            if by_hand:
                stop_path(conf).unlink()
            else:
                out, code = said(load().main, ["resume"])
                assert code == 0 and "2 roadmap sync(s)" in out and "3" * 16 in out, out
                assert said(load().main, ["resume", out.split()[-1]])[1] == 0
            for n in (4, 5):
                assert run(conf, n)["outcome"] == "ok", "a resume covers the two before it"
            assert run(conf, 6, clean=False)["check"] == "mismatch" and stop_path(conf).exists()


def test_a_sync_that_drifted_before_the_switch_stops_nothing():
    unclean = {"mismatches": {**ZERO, "4": 1, "total": 1}}
    with factory_home() as conf:
        meet_the_bar(conf, ("dry-run", unclean), ("on", unclean))
        line = {"time": at(22), "origin": "run", "outcome": "ok", "mismatches": dict(ZERO), "run": "a" * 16}
        put(conf / "roadmap.runs.jsonl", *lines(conf / "roadmap.runs.jsonl"), line)
        said(load().step, 0, "a" * 16, 0)
        assert lines(conf / "autopilot" / "runs.jsonl")[-1]["step"] == "grade", lines(conf / "autopilot" / "runs.jsonl")[-1]


def test_a_run_that_synced_twice_goes_by_its_last_line():
    with factory_home() as conf:
        meet_the_bar(conf)
        for n in (1, 2):
            both = [{"time": at(20 + n), "origin": "run", "outcome": "ok", "run": f"{n:x}" * 16, "mismatches": m}
                    for m in ({**ZERO, "total": 1}, dict(ZERO))]
            put(conf / "roadmap.runs.jsonl", *lines(conf / "roadmap.runs.jsonl"), *both)
            said(load().step, 0, f"{n:x}" * 16, 0)
            row = [r for r in lines(conf / "autopilot" / "runs.jsonl") if r["step"] == "gate"][-1]
            assert row["outcome"] == "ok", row


def test_bar_only_reads_and_the_gate_opens_once_it_is_met():
    with factory_home() as conf:
        meet_the_bar(conf)
        ap, before = load(), files(conf.parents[2])
        out, code = said(ap.main, ["bar"])
        assert code == 0 and "bar: met" in out and files(conf.parents[2]) == before, out
        mine = {"time": at(21), "origin": "run", "outcome": "ok", "mismatches": dict(ZERO), "run": "f" * 16}
        put(conf / "roadmap.runs.jsonl", *lines(conf / "roadmap.runs.jsonl"), mine)
        said(ap.step, 0, "f" * 16, 0)
        assert lines(conf / "autopilot" / "runs.jsonl")[-1]["outcome"] == "ok"
        drifted = {**mine, "time": at(22), "mismatches": {**ZERO, "total": 1}, "run": "e" * 16}
        put(conf / "roadmap.runs.jsonl", *lines(conf / "roadmap.runs.jsonl"), drifted)
        said(ap.step, 0, "e" * 16, 0)  # its own unclean sync is drift, which stops it, and not a bar that is not met
        row = next(r for r in lines(conf / "autopilot" / "runs.jsonl") if r["run"] == "e" * 16)
        assert row["check"] == "mismatch" and (conf / "autopilot" / "stopped.json").exists(), row
        (conf / "autopilot" / "stopped.json").unlink()
        put(conf / "roadmap.runs.jsonl", *lines(conf / "roadmap.runs.jsonl")[1:-1])
        said(ap.step, 0, "f" * 16, 0)
        row = lines(conf / "autopilot" / "runs.jsonl")[-1]
        assert (row["outcome"], row["check"]) == ("refused", "bar") and "19 of 20" in row["reason"], row


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
