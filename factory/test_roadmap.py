"""Checks `factory roadmap <project> check`: a valid roadmap.json passes, and each rule of the format
refuses a file that breaks only that rule, with one line naming the item and the field.

Run from anywhere: python factory/test_roadmap.py
Needs Python only. No GitHub access and no model calls.
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FACTORY = ROOT / "factory" / "bin" / "factory"
WINDOWS = os.name == "nt"

BASE = {
    "version": 1,
    "stages": ["R1", "R2"],
    "current_stage": "R1",
    "scoring": {"value": 1, "confidence": 1, "effort": 1},
    "items": [
        {"id": "R1.1", "title": "First thing", "stage": "R1", "value": 4, "confidence": 0.8, "effort": 5,
         "depends_on": [], "blocker": False, "pinned": False, "never_queue": False, "source": "import",
         "closed": None, "evidence": [], "notes": ""},
        {"id": "R1.2", "title": "Second thing", "stage": "R2", "value": 2, "confidence": 1, "effort": 3,
         "depends_on": ["R1.1"], "blocker": False, "pinned": True, "never_queue": False, "source": "operator",
         "closed": {"as": "done"}, "evidence": [{"level": "release gate met", "ref": "PR 1"}], "notes": "a note"},
    ],
}


def home(doc=None, text=None):
    """A temporary factory home with projects/project-alpha/config.json and, unless both are None, a roadmap.json."""
    root = Path(tempfile.mkdtemp())
    conf = root / "projects" / "project-alpha"
    conf.mkdir(parents=True)
    (conf / "config.json").write_text("{}\n")
    if doc is not None:
        text = json.dumps(doc)
    if text is not None:
        (conf / "roadmap.json").write_text(text, encoding="utf-8")
    return root


def run(root, *args, **env):
    full = {**os.environ, "FACTORY_HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1", **env}
    full.pop("FACTORY_PROJECT", None)
    return subprocess.run([sys.executable, str(FACTORY), "roadmap", *(args or ("project-alpha", "check"))],
                          env=full, capture_output=True, text=True, timeout=60)


def check(doc):
    return run(home(doc))


def broken(change):
    doc = copy.deepcopy(BASE)
    change(doc)
    return doc


def item(doc, n=0):
    return doc["items"][n]


def no_stages(doc):
    del doc["stages"], doc["current_stage"]
    for i in doc["items"]:
        del i["stage"]


def setter(path, value):
    """A change that sets doc[path[0]]...[path[-1]] = value; an int as the first key means items[n]."""
    def change(doc):
        target = doc["items"] if isinstance(path[0], int) else doc
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
    return change


def deleter(path):
    def change(doc):
        target = doc["items"] if isinstance(path[0], int) else doc
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]
    return change


def assert_one_problem(name, res, item_id, field):
    lines = res.stdout.splitlines()
    assert res.returncode == 1, (name, res.returncode, res.stdout, res.stderr)
    assert len(lines) == 1, (name, lines)
    want = f"{item_id}: {field}:" if item_id else f"{field}:"
    assert lines[0].startswith(want), (name, want, lines)


# (case name, change to BASE, item ID or None for the top level, field named in the line)
CASES = [
    ("version missing", deleter(["version"]), None, "version"),
    ("version true", setter(["version"], True), None, "version"),
    ("version 1.0", setter(["version"], 1.0), None, "version"),
    ("version string", setter(["version"], "1"), None, "version"),
    ("stages empty", setter(["stages"], []), None, "stages"),
    ("stages repeated", setter(["stages"], ["R1", "R1", "R2"]), None, "stages"),
    ("stages without current_stage", deleter(["current_stage"]), None, "current_stage"),
    ("current_stage without stages", lambda d: (no_stages(d), d.update(current_stage="R1")), None, "stages"),
    ("current_stage not in stages", setter(["current_stage"], "R9"), None, "current_stage"),
    ("scoring missing", deleter(["scoring"]), None, "scoring"),
    ("scoring not an object", setter(["scoring"], [1, 1, 1]), None, "scoring"),
    ("scoring key missing", deleter(["scoring", "effort"]), None, "scoring.effort"),
    ("scoring extra key", setter(["scoring", "urgency"], 1), None, "scoring.urgency"),
    ("scoring negative", setter(["scoring", "value"], -1), None, "scoring.value"),
    ("scoring boolean", setter(["scoring", "confidence"], True), None, "scoring.confidence"),
    ("items missing", deleter(["items"]), None, "items"),
    ("items not a list", setter(["items"], {}), None, "items"),
    ("snapshot not a string", setter(["snapshot"], 3), None, "snapshot"),
    ("status at the top level", setter(["status"], "planned"), None, "status"),
    ("score at the top level", setter(["score"], 3), None, "score"),
    ("unknown top-level field", setter(["owner"], "someone"), None, "owner"),
    ("id with a disallowed character", setter([1, "id"], "R1_1"), "R1_1", "id"),
    ("id with a lowercase first letter", setter([1, "id"], "r1.1"), "r1.1", "id"),
    ("id with no digit", setter([1, "id"], "Roadmap"), "Roadmap", "id"),
    ("id duplicate", lambda d: (setter([1, "id"], "R1.1")(d), setter([1, "depends_on"], [])(d)), "R1.1", "id"),
    ("title empty", setter([0, "title"], ""), "R1.1", "title"),
    ("title not a string", setter([0, "title"], 5), "R1.1", "title"),
    ("notes not a string", setter([0, "notes"], None), "R1.1", "notes"),
    ("stage not in stages", setter([0, "stage"], "R9"), "R1.1", "stage"),
    ("stage with no stages", lambda d: (no_stages(d), setter([0, "stage"], "R1")(d)), "R1.1", "stage"),
    ("value too high", setter([0, "value"], 6), "R1.1", "value"),
    ("value zero", setter([0, "value"], 0), "R1.1", "value"),
    ("value float", setter([0, "value"], 4.0), "R1.1", "value"),
    ("value boolean", setter([0, "value"], True), "R1.1", "value"),
    ("confidence above 1", setter([0, "confidence"], 1.5), "R1.1", "confidence"),
    ("confidence below 0", setter([0, "confidence"], -0.1), "R1.1", "confidence"),
    ("confidence boolean", setter([0, "confidence"], True), "R1.1", "confidence"),
    ("effort not in the list", setter([0, "effort"], 4), "R1.1", "effort"),
    ("effort float", setter([0, "effort"], 5.0), "R1.1", "effort"),
    ("effort boolean", setter([0, "effort"], True), "R1.1", "effort"),
    ("depends_on unknown ID", setter([1, "depends_on"], ["R9.9"]), "R1.2", "depends_on"),
    ("depends_on not a list", setter([1, "depends_on"], "R1.1"), "R1.2", "depends_on"),
    ("depends_on self", setter([0, "depends_on"], ["R1.1"]), "R1.1", "depends_on"),
    ("depends_on cycle", setter([0, "depends_on"], ["R1.2"]), "R1.1", "depends_on"),  # the search starts at R1.1
    ("blocker 1", setter([0, "blocker"], 1), "R1.1", "blocker"),
    ("blocker 0", setter([0, "blocker"], 0), "R1.1", "blocker"),
    ("pinned 1", setter([0, "pinned"], 1), "R1.1", "pinned"),
    ("pinned string", setter([0, "pinned"], "true"), "R1.1", "pinned"),
    ("never_queue 1", setter([0, "never_queue"], 1), "R1.1", "never_queue"),
    ("never_queue null", setter([0, "never_queue"], None), "R1.1", "never_queue"),
    ("source unknown", setter([0, "source"], "chat"), "R1.1", "source"),
    ("closed not an object", setter([0, "closed"], "done"), "R1.1", "closed"),
    ("closed false", setter([0, "closed"], False), "R1.1", "closed"),
    ("closed unknown as", setter([0, "closed"], {"as": "dropped"}), "R1.1", "closed"),
    ("closed without as", setter([0, "closed"], {}), "R1.1", "closed"),
    ("closed extra key", setter([0, "closed"], {"as": "superseded", "by": "R1.2"}), "R1.1", "closed"),
    ("closed done with a reason", setter([0, "closed"], {"as": "done", "reason": "x"}), "R1.1", "closed"),
    ("closed reason not a string", setter([0, "closed"], {"as": "superseded", "reason": 3}), "R1.1", "closed"),
    ("evidence not a list", setter([0, "evidence"], {}), "R1.1", "evidence"),
    ("evidence unknown level", setter([0, "evidence"], [{"level": "shipped", "ref": "x"}]), "R1.1", "evidence"),
    ("evidence extra key", setter([0, "evidence"], [{"level": "release gate met", "ref": "x", "by": "y"}]),
     "R1.1", "evidence"),
    ("evidence ref not a string", setter([0, "evidence"], [{"level": "release gate met", "ref": 1}]),
     "R1.1", "evidence"),
    ("missing item field", deleter([0, "source"]), "R1.1", "source"),
    ("status on an item", setter([0, "status"], "planned"), "R1.1", "status"),
    ("score on an item", setter([0, "score"], 3), "R1.1", "score"),
    ("misspelt pinned on an item", setter([0, "pined"], True), "R1.1", "pined"),
    ("item with no usable id", setter([1, "id"], 7), "items[1]", "id"),
    ("item not an object", setter([1], "R1.2"), "items[1]", None),
    ("stage_info not an object", setter(["stage_info"], ["R1"]), None, "stage_info"),
    ("stage_info with no stages", lambda d: (no_stages(d), d.update(stage_info={})), None, "stage_info"),
    ("stage_info key not a stage", setter(["stage_info"], {"R9": {"title": "t", "outcome": "o"}}), None,
     "stage_info.R9"),
    ("stage_info value not an object", setter(["stage_info"], {"R1": "Foundations"}), None, "stage_info.R1"),
    ("stage_info title missing", setter(["stage_info"], {"R1": {"outcome": "o"}}), None, "stage_info.R1.title"),
    ("stage_info title empty", setter(["stage_info"], {"R1": {"title": "", "outcome": "o"}}), None,
     "stage_info.R1.title"),
    ("stage_info title not a string", setter(["stage_info"], {"R1": {"title": 1, "outcome": "o"}}), None,
     "stage_info.R1.title"),
    ("stage_info outcome missing", setter(["stage_info"], {"R1": {"title": "t"}}), None, "stage_info.R1.outcome"),
    ("stage_info outcome empty", setter(["stage_info"], {"R1": {"title": "t", "outcome": ""}}), None,
     "stage_info.R1.outcome"),
    ("stage_info outcome not a string", setter(["stage_info"], {"R1": {"title": "t", "outcome": None}}), None,
     "stage_info.R1.outcome"),
    ("stage_info unknown key", setter(["stage_info"], {"R1": {"title": "t", "outcome": "o", "owner": "x"}}), None,
     "stage_info.R1.owner"),
]


def test_valid_file_with_stages():
    root = home(BASE)
    res = run(root)
    assert res.returncode == 0, (res.stdout, res.stderr)
    assert res.stdout == f"ok: {root / 'projects' / 'project-alpha' / 'roadmap.json'}\n", res.stdout


def test_valid_file_without_stages():
    res = check(broken(no_stages))
    assert res.returncode == 0 and res.stdout.startswith("ok: "), (res.stdout, res.stderr)


def test_valid_empty_items_and_snapshot():
    res = check(broken(lambda d: d.update(items=[], snapshot="ROADMAP.md")))
    assert res.returncode == 0 and res.stdout.startswith("ok: "), (res.stdout, res.stderr)


def test_valid_stage_info_for_all_some_or_no_stages():
    both = {"R1": {"title": "Foundations", "outcome": "The loop runs"}, "R2": {"title": "Scale", "outcome": "More"}}
    for info in (both, {"R2": both["R2"]}, {}):
        res = check(broken(setter(["stage_info"], info)))
        assert res.returncode == 0 and res.stdout.startswith("ok: "), (info, res.stdout, res.stderr)


def test_superseded_without_reason_is_valid():
    for closed in ({"as": "superseded"}, {"as": "superseded", "reason": ""}, {"as": "superseded", "reason": "by R1.2"}):
        res = check(broken(setter([0, "closed"], closed)))
        assert res.returncode == 0, (closed, res.stdout, res.stderr)


def test_each_rule_refuses_its_case():
    for name, change, item_id, field in CASES:
        res = check(broken(change))
        if field is None:  # an entry that is not an object names only its index
            assert res.returncode == 1 and res.stdout == f"{item_id}: not an object\n", (name, res.stdout)
        else:
            assert_one_problem(name, res, item_id, field)


def test_two_problems_print_two_lines():
    res = check(broken(lambda d: (d.update(version=2), setter([1, "value"], 9)(d))))
    assert res.returncode == 1, res.stdout
    assert len(res.stdout.splitlines()) == 2, res.stdout
    assert res.stdout.splitlines()[0].startswith("version:"), res.stdout
    assert res.stdout.splitlines()[1].startswith("R1.2: value:"), res.stdout


def test_stages_without_current_stage_still_checks_stages():
    res = check(broken(lambda d: (deleter(["current_stage"])(d), setter([0, "stage"], "R9")(d))))
    lines = res.stdout.splitlines()
    assert res.returncode == 1 and len(lines) == 2, lines
    assert lines[0].startswith("current_stage:") and lines[1].startswith("R1.1: stage:"), lines
    res = check(broken(lambda d: (deleter(["current_stage"])(d), setter(["stages"], [])(d))))
    lines = res.stdout.splitlines()
    assert res.returncode == 1 and [line.split(":")[0] for line in lines] == ["current_stage", "stages"], lines


def test_every_bad_evidence_entry_is_reported():
    res = check(broken(setter([0, "evidence"], [{"level": "shipped", "ref": "x"}, {"level": "release gate met", "ref": 1},
                                                {"level": "shipped", "ref": 2}])))
    lines = res.stdout.splitlines()
    assert res.returncode == 1 and len(lines) == 4, lines
    assert all(line.startswith("R1.1: evidence: entry ") for line in lines), lines


def test_top_level_not_an_object():
    res = check([BASE])
    assert res.returncode == 1 and len(res.stdout.splitlines()) == 1, res.stdout


def test_missing_and_unparsable_file():
    for text, word in ((None, "missing"), ("{not json", "unparsable"), ("\ufeff\ufeff", "unparsable"),
                       ("[" * 100000 + "]" * 100000, "unparsable"), ("[" * 101 + "]" * 101, "unparsable"),
                       ("{\"a\": " * 101 + "1" + "}" * 101, "unparsable"), ('{"version": 1, "version": 1}', "unparsable"),
                       ('{"version": NaN}', "unparsable"), ('{"version": 1, "x": Infinity}', "unparsable")):
        root = home(text=text)
        res = run(root)
        assert res.returncode == 1, (text, res.stdout, res.stderr)
        assert str(root / "projects" / "project-alpha" / "roadmap.json") in res.stdout, (text, res.stdout)
        assert len(res.stdout.splitlines()) == 1 and res.stdout.startswith(f"{word}: "), (text, res.stdout)


def test_deep_dependency_chain():
    # Deeper than Python's recursion limit: each item depends on the next.
    doc = copy.deepcopy(BASE)
    first = doc["items"][0]
    doc["items"] = [{**first, "id": f"R1.{n}", "depends_on": [f"R1.{n + 1}"]} for n in range(1, 3001)]
    doc["items"][-1]["depends_on"] = []
    res = check(doc)
    assert res.returncode == 0, (res.stdout, res.stderr[-500:])
    doc["items"][-1]["depends_on"] = ["R1.1"]  # now one cycle through all of them, found where the search closes it
    res = check(doc)
    assert res.returncode == 1 and res.stdout == "R1.1: depends_on: is part of a dependency cycle\n", \
        (res.stdout[:500], res.stderr[-500:])


def test_unknown_project():
    res = run(home(BASE), "project-beta", "check")
    assert res.returncode == 1 and res.stdout == "", (res.stdout, res.stderr)
    assert "no project 'project-beta'" in res.stderr, res.stderr


def test_other_forms_print_the_usage():
    for args in (("project-alpha", "rank"), ("project-alpha",), ("project-alpha", "check", "--json"),
                 ("project-alpha", "view", "--json"), ("project-alpha", "view", "--html", "--table"),
                 ("project-alpha", "view", "--table", "--html"), ("project-alpha", "view", "--html", "extra"),
                 ("project-alpha", "sync", "--json")):
        res = run(home(broken(setter(["version"], 2))), *args)
        assert res.returncode != 0, (args, res.returncode)
        assert res.stdout == "", (args, res.stdout)
        assert "factory roadmap <project> check" in res.stderr, (args, res.stderr)
        assert "factory roadmap <project> sync" in res.stderr, (args, res.stderr)


def test_script_takes_only_check_sync_and_view():
    root = home(text="{not json")
    env = {**os.environ, "FACTORY_HOME": str(root), "FACTORY_PROJECT": "project-alpha", "PYTHONDONTWRITEBYTECODE": "1"}
    for args in ([], ["rank"], ["check", "extra"], ["sync", "extra"], ["view", "extra"], ["view", "--table", "x"],
                 ["view", "--html", "--table"], ["view", "--table", "--html"], ["view", "--html", "extra"]):
        res = subprocess.run([sys.executable, str(ROOT / "factory" / "bin" / "roadmap"), *args], env=env,
                             capture_output=True, text=True, timeout=60)
        assert res.returncode != 0 and res.stdout == "", (args, res.stdout)
        assert "Usage: roadmap check" in res.stderr, (args, res.stderr)


def test_runs_no_gh_and_no_git():
    stand = Path(tempfile.mkdtemp())
    markers = stand / "markers"
    markers.mkdir()
    for name in ("gh", "git"):
        if WINDOWS:
            (stand / f"{name}.cmd").write_text(f'@echo off\r\necho x> "{markers / name}"\r\nexit /b 3\r\n')
        else:
            (stand / name).write_text(f'#!/bin/sh\necho x > "{markers / name}"\nexit 3\n')
            (stand / name).chmod(0o755)
    gh = str(stand / ("gh.cmd" if WINDOWS else "gh"))
    env = {"FACTORY_GH": gh, "PATH": str(stand) + os.pathsep + os.environ.get("PATH", "")}
    for doc, code in ((BASE, 0), (broken(setter(["version"], 2)), 1)):
        root = home(doc)
        plain, stubbed = run(root), run(root, **env)
        assert (plain.returncode, plain.stdout) == (stubbed.returncode, stubbed.stdout) and stubbed.returncode == code, \
            (plain.stdout, stubbed.stdout, stubbed.stderr)
    assert not any(markers.iterdir()), list(markers.iterdir())


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None for p in root.rglob("*")}


def test_writes_nothing():
    for doc, code in ((BASE, 0), (broken(setter([0, "status"], "planned")), 1)):
        root = home(doc)
        before = snapshot(root)
        assert run(root).returncode == code
        assert snapshot(root) == before, "the check changed the factory home"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print("all passed")
