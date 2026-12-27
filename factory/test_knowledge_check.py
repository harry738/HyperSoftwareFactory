"""Tests for the knowledge readiness row, the central caps and the runner rule in factory/bin/knowledge.py (RM-018,
slice 2). Run: python factory/test_knowledge_check.py. Needs no Docker, network or model."""

import contextlib
import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

from test_knowledge import BIN, home, knowledge, node

NODES = {"INV-0001.md": node("INV-0001"), "ADR-0001.md": node("ADR-0001", status="retired")}
OFF = {"knowledge": {"enabled": False}}


def row(at):
    found = knowledge.readiness(at, "project-alpha")
    assert found.keys() == {"id", "ok", "what", "fix", "change"} and (found["id"], found["change"]) == ("knowledge", "")
    return found["ok"], found["what"], found["fix"]


def main(at, *args):
    """(exit code, stdout, stderr) of the command in this process."""
    out, err, old = io.StringIO(), io.StringIO(), os.environ.get("FACTORY_HOME")
    os.environ["FACTORY_HOME"] = str(at)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = knowledge.main(list(args))
    finally:
        os.environ.pop("FACTORY_HOME") if old is None else os.environ.update(FACTORY_HOME=old)
    assert str(at) not in out.getvalue() + err.getvalue()
    return code, out.getvalue(), err.getvalue()


def refusal(do):
    try:
        do()
    except knowledge.KnowledgeError as e:
        return e.args
    assert False, "accepted"


def test_the_row_is_off_ok_or_failing():
    for config in ({}, OFF, {"knowledge": {}}):
        with home(NODES, config=config, central={}) as at:  # the local runner is fine while knowledge is off
            assert row(at) == (True, "project knowledge: off", "")
    with home(NODES) as at:
        ok, what, fix = row(at)
        assert ok and what.startswith("project knowledge: 2 nodes") and fix == "", what
    with home({**NODES, "INV-0002.md": "x", "INV-0003.md": node("INV-0003", kind="adr")}) as at:
        assert row(at) == (False, "project knowledge", "nodes/INV-0002.md: no header between two --- lines at the top; "
                           "nodes/INV-0003.md: kind adr does not match id INV-0003")


def test_knowledge_needs_the_docker_runner():
    why = "knowledge needs `runner` \"docker\" in the central config.json, where no stage can write the knowledge folder"
    for central in ({}, {"runner": "local"}, {"runner": "Docker"}, {"runner": None}):
        with home(NODES, central=central) as at:
            assert row(at) == (False, "project knowledge", why)
        assert refusal(lambda: knowledge.enabled(central, {"knowledge": {"enabled": True}})) == (why,)
        for config in ({}, OFF):
            assert knowledge.enabled(central, config) is False
    assert knowledge.enabled({"runner": "docker"}, {"knowledge": {"enabled": True}}) is True
    with home({"INV-0001.md": "x"}, central={}) as at:  # the store's own problems are named in the same go
        assert row(at)[2] == f"{why}; nodes/INV-0001.md: no header between two --- lines at the top"


def test_a_misspelt_switch_is_not_off():
    for bad in (True, "on", ["enabled"], None, {"enable": True}, {"enabled": "true"}, {"enabled": 1}, {"enabled": None},
                {"enabled": True, "max_nodes": 5}):
        config = {"knowledge": bad}
        want = 'knowledge in the project\'s config.json: give it as {"enabled": true} or {"enabled": false}'
        assert refusal(lambda: knowledge.enabled({"runner": "docker"}, config)) == (want,), bad
        with home(NODES, config=config) as at:
            assert row(at) == (False, "project knowledge", want), bad


def test_a_config_that_is_no_object_is_refused():
    for bad in ([], None, "on"):
        assert refusal(lambda: knowledge.enabled({"runner": "docker"}, bad)) == ("the project's config.json is not a JSON object",)
        assert refusal(lambda: knowledge.enabled(bad, {})) == ("the central config.json is not a JSON object",)
        assert knowledge.knowledge_limits_problem(bad, {}) == "the central config.json is not a JSON object"


def test_a_limit_above_the_central_cap_is_refused():
    limits = knowledge.knowledge_limits_problem
    for key in knowledge.DEFAULTS:
        default = knowledge.DEFAULTS[key]
        assert limits({"knowledge": {key: 100}}, {key: 101}) == f"knowledge.json: {key}: 101 is above the central limit of 100"
        assert limits({"knowledge": {key: 100}}, {key: 100}) is None
        assert limits({"knowledge": {key: default - 1}}, {}) \
            == f"knowledge.json: {key}: {default} is above the central limit of {default - 1}"
        assert limits({"knowledge": {key: default}}, {}) is None
    assert limits({}, {"max_nodes": 10 ** 9}) is None and limits({"knowledge": {}}, {"max_nodes": 10 ** 9}) is None
    assert limits({"knowledge": {"max_nodes": 1}}, {"max_pack_bytes": 40000}) \
        == "knowledge.json: max_nodes: 500 is above the central limit of 1"


def test_a_limit_that_is_no_whole_number_is_not_within_the_cap():
    limits, cap = knowledge.knowledge_limits_problem, {"knowledge": {"max_nodes": 5}}
    for bad in (float("nan"), float("inf"), float("-inf"), True, False, 1.0, "9", None, [], {}, 0, -1):
        assert limits(cap, {"max_nodes": bad}) == "knowledge.json: max_nodes: give it as a positive whole number", bad
    for bad in (None, 5, "x", [], [("max_nodes", 1)]):
        for central in (cap, {}):
            assert limits(central, bad) == "knowledge.json is not a JSON object", bad


def test_a_capped_store_does_not_load():
    def tried(cap, conf=None):
        with home(NODES, conf={"version": 1, **(conf or {})}, central={"runner": "docker", "knowledge": cap}) as at:
            try:
                knowledge.load(at / "projects" / "project-alpha")
            except knowledge.KnowledgeError as e:
                assert row(at) == (False, "project knowledge", str(e))
                return str(e)
            assert row(at)[0]
    assert tried({"max_pack_bytes": 32000}, {"max_pack_bytes": 40000}) \
        == "knowledge.json: max_pack_bytes: 40000 is above the central limit of 32000"
    assert tried({"max_node_bytes": 2000}) == "knowledge.json: max_node_bytes: 4000 is above the central limit of 2000"
    assert tried({"max_node_bytes": 2000}, {"max_node_bytes": 2000}) is None
    assert tried({}, {"max_pack_bytes": 40000}) is None


def test_a_bad_central_block_is_refused():
    for bad in (True, [], "x", 5, None):
        assert knowledge.knowledge_limits_problem({"knowledge": bad}, {}) == "central knowledge: give it as a JSON object"
    for key in ("max_node", "enabled", "Max_nodes"):
        assert knowledge.knowledge_limits_problem({"knowledge": {key: 1}}, {}) == f"central knowledge: unknown key {key!r}"
    for bad in (0, -1, 1.5, "9", True, None, [9], float("inf"), float("nan")):
        assert knowledge.knowledge_limits_problem({"knowledge": {"max_nodes": bad}}, {}) \
            == "central knowledge.max_nodes: give it as a positive whole number", bad


def test_an_unreadable_config_is_refused_without_its_local_path():
    for file, name in (("config.json", "the central config.json"), ("projects/project-alpha/config.json", "the project's config.json")):
        for bad in (b"{", b"[1]", b"\xff"):
            with home(NODES) as at:
                (at / file).write_bytes(bad)
                assert row(at) == (False, "project knowledge", f"{name} is not a JSON object")
                if name == "the central config.json":  # a cap that cannot be read is not a cap that is not there
                    assert refusal(lambda: knowledge.load(at / "projects" / "project-alpha")) == (f"{name} is not a JSON object",)


def test_the_check_command():
    with home(NODES) as at:
        code, out, err = main(at, "check", "project-alpha")
        assert (code, err) == (0, "") and out.startswith("project knowledge: 2 nodes"), (out, err)
    with home({"INV-0001.md": "x", "INV-0002.md": "y"}) as at:
        code, out, err = main(at, "check", "project-alpha")
        assert code == 1 and [line.split(":")[0] for line in out.splitlines()[1:]] == ["  problem"] * 2, out
    with home({"INV-0001.md": "x"}, config=OFF, central={}) as at:  # checked before the operator turns it on
        code, out, _ = main(at, "check", "project-alpha")
        assert code == 1 and out.splitlines() == ["project knowledge: off",
                                                  "  problem: nodes/INV-0001.md: no header between two --- lines at the top"]
    with home(config=OFF, central={}) as at:
        shutil.rmtree(at / "projects" / "project-alpha" / "knowledge")
        assert main(at, "check", "project-alpha") == (0, "project knowledge: off\n", "")
        (at / "projects" / "project-alpha" / "config.json").write_text('{"knowledge": {"enabled": true}}')
        code, out, _ = main(at, "check", "project-alpha")
        assert code == 1 and "knowledge is missing, a link or not a folder" in out


def test_the_command_names_a_project():
    with home(NODES) as at:
        for bad in ("", "..", "../projects/project-alpha", "a/b", "a\\b", "project-alpha/", ".hidden", "x" * 300 + "/"):
            code, out, err = main(at, "check", bad)
            assert (code, out) == (1, "") and "is not a project name" in err, (bad, err)
        code, out, err = main(at, "check", "project-beta")
        assert (code, out, err) == (1, "", "factory: no project 'project-beta' with a config.json; onboard it first\n")
        for args in ((), ("check",), ("check", "project-alpha", "x"), ("bogus", "project-alpha")):
            code, out, err = main(at, *args)
            assert (code, out) == (2, "") and err.startswith("usage: "), (args, err)


def test_the_script_runs():
    with home({"INV-0001.md": node("INV-0001", title="Café")}) as at:
        env = {**os.environ, "FACTORY_HOME": str(at)}
        done = subprocess.run([sys.executable, str(Path(BIN) / "knowledge.py"), "check", "project-alpha"], env=env,
                              capture_output=True, text=True, timeout=60)
        assert done.returncode == 0 and done.stdout.startswith("project knowledge: 1 node"), (done.stdout, done.stderr)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
