"""The CLI harness contract (RM-088, slice 1): one call that runs a headless coding CLI and one typed result.

  execute(lab, prompt, cwd, tools, model, limits, cli=None) -> result dict
  claude_command(cli, prompt, tools, model, limits)         the `claude -p` argv, the flags factory/bin/run uses
  read_stream(lines)                                        fold a stream-json event stream into its result event

The result: contract (CONTRACT), lab, ok, exit_class (EXIT_CLASSES), text, cost_usd (None when the CLI
reported none), usage, session, returncode. `limits` needs max_turns and max_budget_usd, and may set
timeout (seconds). Fails closed: an unknown lab runs nothing and is "unsupported", missing limits raise
ValueError, and a run with no result event is "failed". Only the claude adapter exists; factory/bin/run
does not call this yet.
"""

import json
import os
import shlex
import shutil
import subprocess

CONTRACT = "1"
EXIT_CLASSES = ("ok", "limit", "timeout", "failed", "unsupported")


def claude_command(cli, prompt, tools, model, limits):
    if not isinstance(limits.get("max_turns"), int) or not isinstance(limits.get("max_budget_usd"), (int, float)):
        raise ValueError("limits needs max_turns (int) and max_budget_usd (number)")
    exe = shutil.which(cli[0]) or cli[0]
    return [exe, *cli[1:], "-p", prompt, "--model", model, "--output-format", "stream-json", "--verbose",
            "--max-turns", str(limits["max_turns"]), "--max-budget-usd", str(limits["max_budget_usd"]),
            "--permission-mode", "dontAsk", "--tools", *tools, "--allowedTools", *tools]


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
    cmd = claude_command(cli, prompt, list(tools), model, limits)
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=limits.get("timeout"))
    except subprocess.TimeoutExpired:
        return {**out, "exit_class": "timeout"}
    result = read_stream(p.stdout.splitlines())
    cls = ("failed" if not result else "limit" if "max_" in str(result.get("subtype"))
           else "ok" if p.returncode == 0 and not result.get("is_error") else "failed")
    return {**out, "ok": cls == "ok", "exit_class": cls, "text": str(result.get("result") or ""),
            "cost_usd": result.get("total_cost_usd"), "usage": result.get("usage") or {},
            "session": result.get("session_id"), "returncode": p.returncode}
