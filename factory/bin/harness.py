"""The CLI harness contract (RM-088, slice 1): one call that runs a headless coding CLI and one typed result.

  execute(lab, prompt, cwd, tools, model, limits, cli=None) -> result dict
  claude_command(cli, tools, model, limits, narrowed=False, mcp_config=None, pinned=None, prompt=None,
                 system_prompt_file=None, disallowed=(), allowed=None, grants=(), add_dirs=(), resume=None,
                 resolve=True)                              the `claude -p` argv, with factory/bin/run's flags
  read_stream(lines)                                        fold a stream-json event stream into its result event

claude_command is the only builder of a `claude -p` argv: factory/bin/run builds its stage argv through it.
`prompt` goes right after -p, `system_prompt_file` as --append-system-prompt-file, `disallowed` as
--disallowedTools (none when empty), `allowed` replaces `tools` under --allowedTools and `grants` follow it,
`add_dirs` as --add-dir, `resume` as the last pair, and resolve=False skips the `which` lookup of cli[0].

The result: contract (CONTRACT), lab, ok, exit_class (EXIT_CLASSES), text, cost_usd (None when the CLI
reported none), usage, session, returncode. `limits` needs max_turns and max_budget_usd, and may set
timeout (seconds). execute puts the prompt on stdin, never in argv, so no prompt text can be parsed as
a CLI flag; run still puts its prompt in argv. Isolated as in run: project settings only (none when narrowed), no MCP server but
mcp_config's, pinned env over the project's, no GitHub token in the environment, and a timeout kills the
CLI's whole process tree. Fails closed: an unknown lab runs nothing and is "unsupported", missing limits raise
ValueError, and a run with no result event is "failed". Only the claude adapter exists.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import proc  # noqa: E402

CONTRACT = "1"
EXIT_CLASSES = ("ok", "limit", "timeout", "failed", "unsupported")
TOKENS = {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"}  # as in factory/bin/run: agents hold no GitHub token


def claude_command(cli, tools, model, limits, narrowed=False, mcp_config=None, pinned=None, prompt=None,
                   system_prompt_file=None, disallowed=(), allowed=None, grants=(), add_dirs=(), resume=None,
                   resolve=True):
    if not isinstance(limits.get("max_turns"), int) or not isinstance(limits.get("max_budget_usd"), (int, float)):
        raise ValueError("limits needs max_turns (int) and max_budget_usd (number)")
    exe = (shutil.which(cli[0]) or cli[0]) if resolve else cli[0]
    return [exe, *cli[1:], "-p", *([prompt] if prompt is not None else []),
            *(["--append-system-prompt-file", system_prompt_file] if system_prompt_file else []),
            "--model", model, "--output-format", "stream-json", "--verbose",
            *(["--setting-sources="] if narrowed else ["--setting-sources", "project"]), "--strict-mcp-config",
            "--settings", json.dumps({"env": pinned or {}}), *(["--mcp-config", mcp_config] if mcp_config else []),
            *(["--disallowedTools", *disallowed] if disallowed else []),
            "--max-turns", str(limits["max_turns"]), "--max-budget-usd", str(limits["max_budget_usd"]),
            "--permission-mode", "dontAsk", "--tools", *tools,
            "--allowedTools", *(tools if allowed is None else allowed), *grants,
            *(["--add-dir", *add_dirs] if add_dirs else []), *(["--resume", resume] if resume else [])]


def read_stream(lines):
    result = {}
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            result = event
    return result


def execute(lab, prompt, cwd, tools, model, limits, cli=None):
    out = {"contract": CONTRACT, "lab": lab, "ok": False, "exit_class": "unsupported", "text": "",
           "cost_usd": None, "usage": {}, "session": None, "returncode": None}
    if lab != "claude":
        return out
    cli = cli or shlex.split(os.environ.get("FACTORY_CLAUDE", "claude"))
    cmd = claude_command(cli, list(tools), model, limits)
    env = {k: v for k, v in os.environ.items() if k not in TOKENS}
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                         start_new_session=not proc.WINDOWS)
    try:
        stdout, _ = p.communicate(input=prompt, timeout=limits.get("timeout"))
    except subprocess.TimeoutExpired:
        proc.kill_tree(p.pid)  # the claude.cmd shim's node and its tool children too, not only the direct child
        p.communicate()
        return {**out, "exit_class": "timeout"}
    result = read_stream(stdout.splitlines())
    cls = ("failed" if not result else "limit" if "max_" in str(result.get("subtype"))
           else "ok" if p.returncode == 0 and not result.get("is_error") else "failed")
    return {**out, "ok": cls == "ok", "exit_class": cls, "text": str(result.get("result") or ""),
            "cost_usd": result.get("total_cost_usd"), "usage": result.get("usage") or {},
            "session": result.get("session_id"), "returncode": p.returncode}
