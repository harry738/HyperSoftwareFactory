"""Tests for factory/bin/harness.py, the CLI harness contract and its claude adapter (RM-088), with a stand-in claude."""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import harness  # noqa: E402

STAND_IN = r'''import json, os, subprocess, sys, time
a = sys.argv[1:]
prompt = sys.stdin.read()
mode, path = prompt.split()
open(path, "w").write(json.dumps(a + ["STDIN=" + prompt, "GH_TOKEN=" + str(os.environ.get("GH_TOKEN"))]))
print("not json")
print(json.dumps({"type": "system", "subtype": "init", "tools": []}))
if mode == "sleep":  # a tool child that outlives the CLI unless the whole tree is killed
    subprocess.Popen([sys.executable, "-c", f"import time; time.sleep(3); open({path + '.child'!r}, 'w')"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(5)
if mode == "ok": print(json.dumps({"type": "result", "subtype": "success", "result": "done", "total_cost_usd": 0.25,
                                   "usage": {"output_tokens": 7}, "session_id": "s-1"}))
if mode == "limit": print(json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True}))
if mode == "error": print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "bad"}))
'''
LIMITS = {"max_turns": 3, "max_budget_usd": 1.5, "timeout": 30}


def run(mode, lab="claude", limits=LIMITS, path=None):
    tmp = Path(tempfile.mkdtemp())
    (tmp / "claude.py").write_text(STAND_IN, encoding="utf-8")
    argv = path or tmp / "argv.json"
    r = harness.execute(lab, f"{mode} {argv.as_posix()}", tmp, ["Read", "Bash"], "opus", limits,
                        cli=[sys.executable, str(tmp / "claude.py")])
    return r, (json.loads(argv.read_text()) if argv.exists() else None)


def test_ok_result_and_command():
    os.environ["GH_TOKEN"] = "not-for-agents"
    try:
        r, argv = run("ok")
    finally:
        del os.environ["GH_TOKEN"]
    assert argv[-1] == "GH_TOKEN=None", argv  # agents hold no GitHub token
    assert json.loads(argv[argv.index("--settings") + 1]) == {"env": {}} and "--mcp-config" not in argv, argv
    assert r == {"contract": "1", "lab": "claude", "ok": True, "exit_class": "ok", "text": "done", "cost_usd": 0.25,
                 "usage": {"output_tokens": 7}, "session": "s-1", "returncode": 0}, r
    for flag in (["--model", "opus"], ["--output-format", "stream-json"], ["--max-turns", "3"],
                 ["--max-budget-usd", "1.5"], ["--permission-mode", "dontAsk"], ["--tools", "Read", "Bash"],
                 ["--setting-sources", "project", "--strict-mcp-config"]):
        i = argv.index(flag[0])
        assert argv[i:i + len(flag)] == flag, argv


def test_exit_classes_fail_closed():
    assert run("limit")[0]["exit_class"] == "limit"
    assert run("error")[0]["exit_class"] == "failed"
    silent = run("silent")[0]  # no result event: failed, cost unknown
    assert silent["exit_class"] == "failed" and silent["cost_usd"] is None and not silent["ok"]
    r, argv = run("sleep", limits={**LIMITS, "timeout": 1})
    assert r["exit_class"] == "timeout"
    time.sleep(4)  # the stand-in's child would have written its file by now had it survived the timeout
    child = argv[-2].split()[1] + ".child"
    assert not Path(child).exists(), "a timeout must kill the CLI's whole process tree"
    narrowed = harness.claude_command(["claude"], ["Read"], "opus", LIMITS, narrowed=True, mcp_config="m.json")
    assert "--setting-sources=" in narrowed and "project" not in narrowed, narrowed
    assert narrowed[narrowed.index("--mcp-config"):][:2] == ["--mcp-config", "m.json"], narrowed


def test_prompt_goes_on_stdin_never_argv():
    path = Path(tempfile.mkdtemp()) / "flag.json"
    r, argv = run("--add-dir=/", path=path)  # a prompt that would be a flag if it sat in argv
    assert "--add-dir=/" not in argv and "-p" in argv and argv[-2] == "STDIN=--add-dir=/ " + path.as_posix(), argv
    assert r["exit_class"] == "failed", r


def test_unknown_lab_and_missing_limits_run_nothing():
    r, argv = run("ok", lab="codex")
    assert r["exit_class"] == "unsupported" and not r["ok"] and argv is None
    try:
        run("ok", limits={"max_turns": 3})
        assert False, "missing max_budget_usd must raise"
    except ValueError:
        pass
    assert set(harness.EXIT_CLASSES) >= {"ok", "limit", "timeout", "failed", "unsupported"}


def stage_argv(denied):  # one stage as factory/bin/run builds it: narrowed, MCP config and grants, Docker mode
    return harness.claude_command(
        ["claude"], ["Read", "Bash", "Edit"], "opus", {"max_turns": 300, "max_budget_usd": 2.5}, narrowed=True,
        mcp_config="/job/mcp.json", pinned={"BASH_MAX_TIMEOUT_MS": "600000"}, prompt="Job: 7. Build it.",
        system_prompt_file="/job/agent-builder.md", disallowed=denied, allowed=["Read", "Bash"],
        grants=["mcp__docs__search"], add_dirs=["/job", "/out"], resume="s-9", resolve=False)


def test_run_stage_argv_is_pinned():
    # Element for element what factory/bin/run's own list built before the move, with --resume appended.
    expected = ["claude", "-p", "Job: 7. Build it.", "--append-system-prompt-file", "/job/agent-builder.md",
                "--model", "opus", "--output-format", "stream-json", "--verbose", "--setting-sources=",
                "--strict-mcp-config", "--settings", '{"env": {"BASH_MAX_TIMEOUT_MS": "600000"}}',
                "--mcp-config", "/job/mcp.json", "--disallowedTools", "mcp__docs__write", "--max-turns", "300",
                "--max-budget-usd", "2.5", "--permission-mode", "dontAsk", "--tools", "Read", "Bash", "Edit",
                "--allowedTools", "Read", "Bash", "mcp__docs__search", "--add-dir", "/job", "/out",
                "--resume", "s-9"]
    assert stage_argv(["mcp__docs__write"]) == expected, stage_argv(["mcp__docs__write"])
    # The restart after new MCP tools: only the --disallowedTools block grows, still right before --max-turns.
    k = expected.index("--max-turns")
    longer = expected[:k] + ["mcp__docs__new"] + expected[k:]
    assert stage_argv(["mcp__docs__write", "mcp__docs__new"]) == longer
    none = stage_argv([])
    assert "--disallowedTools" not in none and none == expected[:k - 2] + expected[k:], none


def test_run_builds_its_argv_only_through_the_harness():
    text = (BIN / "run").read_text(encoding="utf-8")
    assert '"-p"' not in text and "'-p'" not in text, "factory/bin/run builds a claude argv of its own"
    assert "harness.claude_command" in text


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
