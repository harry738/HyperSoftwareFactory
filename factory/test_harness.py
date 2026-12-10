"""Tests for factory/bin/harness.py, the CLI harness contract and its claude adapter (RM-088), with a stand-in claude."""

import json
import os
import shutil
import subprocess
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
                 "usage": {"output_tokens": 7}, "session": "s-1", "returncode": 0,
                 "retry_not_before": None}, r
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


ENV_STAND_IN = r"""import sys
mode, marker = sys.argv[1], sys.argv[2]
open(marker, "w").write(" ".join(sys.argv[3:]))
if sys.argv[3:] == ["--version"] and mode == "version":
    print("9.9.9 (Claude Code)")
"""
KEY = "sk-ant-not-a-real-key-123"


def env_stand_in(mode):
    tmp = Path(tempfile.mkdtemp())
    (tmp / "claude.py").write_text(ENV_STAND_IN, encoding="utf-8")
    marker = tmp / "ran"
    return f"{Path(sys.executable).as_posix()} {(tmp / 'claude.py').as_posix()} {mode} {marker.as_posix()}", marker


def lab_rows(lab, cli, key=None):
    saved = {k: os.environ.get(k) for k in ("FACTORY_CLAUDE", "ANTHROPIC_API_KEY")}
    os.environ["FACTORY_CLAUDE"] = cli
    os.environ.pop("ANTHROPIC_API_KEY", None)
    if key is not None:
        os.environ["ANTHROPIC_API_KEY"] = key
    try:
        rows = harness.test_environment(lab)
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    assert all(set(r) == {"id", "status", "what"} and r["status"] in ("pass", "warn", "fail")
               and isinstance(r["id"], str) and isinstance(r["what"], str) for r in rows), rows
    return rows


def test_environment_claude_found_with_a_version():
    rows = lab_rows("claude", env_stand_in("version")[0])
    assert [r["id"] for r in rows] == ["claude", "claude-version", "claude-api-key"], rows
    assert rows[0] == {"id": "claude", "status": "pass", "what": "Claude Code installed"}, rows
    assert rows[1] == {"id": "claude-version", "status": "pass", "what": "Claude Code version 9.9.9 (Claude Code)"}, rows
    assert rows[2] == {"id": "claude-api-key", "status": "pass", "what": "no ANTHROPIC_API_KEY in the environment"}, rows
    assert lab_rows("claude", env_stand_in("version")[0], key="")[2]["status"] == "pass"  # empty is not set


def test_environment_claude_missing_or_silent():
    cli, marker = env_stand_in("version")
    rows = lab_rows("claude", "no-such-claude-cli-xyz " + cli)
    assert rows[0]["status"] == "fail" and rows[1] == {"id": "claude-version", "status": "warn", "what": "Claude Code version"}, rows
    rows = lab_rows("claude", env_stand_in("silent")[0])
    assert rows[0]["status"] == "pass" and rows[1]["status"] == "warn", rows


def test_environment_api_key_fails_without_showing_it():
    rows = lab_rows("claude", env_stand_in("version")[0], key=KEY)
    key = rows[2]
    assert key["id"] == "claude-api-key" and key["status"] == "fail", rows
    assert "ANTHROPIC_API_KEY" in key["what"] and "subscription login" in key["what"], key
    assert KEY not in json.dumps(rows), rows


def test_environment_unknown_lab_runs_nothing():
    cli, marker = env_stand_in("version")
    rows = lab_rows("codex", cli)
    assert len(rows) == 1 and rows[0]["id"] == "unsupported" and rows[0]["status"] == "fail" and "codex" in rows[0]["what"], rows
    assert not marker.exists(), "an unknown lab started the CLI"
    lab_rows("claude", cli)
    assert marker.exists(), "the stand-in writes its marker when run"


def test_factory_check_shows_the_lab_rows():
    home = Path(tempfile.mkdtemp(prefix="factory-harness-check-"))
    conf = home / "projects" / "alpha"
    conf.mkdir(parents=True)
    shutil.copy(BIN.parent / "config.json", conf / "config.json")
    (conf / "checks.sh").write_text("exit 0\n", encoding="utf-8")
    (home / "work" / "alpha" / "repo").mkdir(parents=True)
    fail = f"{Path(sys.executable).as_posix()} -c \"import sys; sys.exit(1)\""

    def check(mode, *extra, key=None):
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        env.update({"FACTORY_HOME": str(home), "FACTORY_GH": fail, "FACTORY_CLAUDE": env_stand_in(mode)[0]})
        if key:
            env["ANTHROPIC_API_KEY"] = key
        res = subprocess.run([sys.executable, "-X", "utf8", str(BIN / "factory"), "check", "alpha", *extra],
                             capture_output=True, text=True, env=env)
        assert res.returncode == 0, res.stdout + res.stderr
        return res.stdout

    rows = json.loads(check("version", "--json"))
    ids = [r["id"] for r in rows]
    lab = {r["id"]: r for r in rows if r["id"] in ("claude", "claude-version", "claude-api-key")}
    assert all(ids.count(i) == 1 for i in ("claude", "claude-version", "claude-api-key", "claude-auth")), ids
    assert all(set(r) == {"id", "ok", "what", "fix", "change", "status"} and r["ok"] is (r["status"] == "pass")
               and r["change"] == "" and r["fix"] for r in lab.values()), lab
    assert lab["claude-version"]["what"] == "Claude Code version 9.9.9 (Claude Code)" and lab["claude-api-key"]["ok"], lab
    assert not any("status" in r for r in rows if r["id"] not in lab), rows

    keyed = {r["id"]: r for r in json.loads(check("version", "--json", key=KEY))}["claude-api-key"]
    assert keyed["ok"] is False and keyed["status"] == "fail", keyed
    out = check("version", key=KEY)
    assert KEY not in out, out
    assert any(l.startswith("  NO   ") and "ANTHROPIC_API_KEY" in l for l in out.splitlines()), out
    assert "  yes  Claude Code installed" in out and "  yes  Claude Code version 9.9.9 (Claude Code)" in out, out
    out = check("silent")
    assert any(l.startswith("  warn Claude Code version: ") for l in out.splitlines()), out


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
