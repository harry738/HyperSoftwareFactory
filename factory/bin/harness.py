"""The CLI harness contract (RM-088, slice 1): one call that runs a headless coding CLI and one typed result.

  execute(lab, prompt, cwd, tools, model, limits, cli=None) -> result dict
  claude_command(cli, tools, model, limits, narrowed=False, mcp_config=None, pinned=None, prompt=None,
                 system_prompt_file=None, disallowed=(), allowed=None, grants=(), add_dirs=(), resume=None,
                 resolve=True)                              the `claude -p` argv, with factory/bin/run's flags
  read_stream(lines)                                        fold a stream-json event stream into its result event
  parse_event(line) -> {"kind": init|turn|tool|result|other} one stream line, for run's watch(); never raises
  result(lab, model, how, event) -> dict                    one attempt's usage-row fields (slice 2b)
  retry_not_before(event) -> str|None                       the usage-limit reset time a CLI result event reports
  reset_at(text) -> datetime|None                           a stored reset, checked again on read (format, 7-day bound)
  test_environment(lab) -> [{"id", "status", "what"}]        read-only readiness rows, status pass, warn or fail

claude_command is the only builder of a `claude -p` argv: factory/bin/run builds its stage argv through it.
`prompt` goes right after -p, `system_prompt_file` as --append-system-prompt-file, `disallowed` as
--disallowedTools (none when empty), `allowed` replaces `tools` under --allowedTools and `grants` follow it,
`add_dirs` as --add-dir, `resume` as the last pair, and resolve=False skips the `which` lookup of cli[0].

The result: contract (CONTRACT), lab, ok, exit_class (EXIT_CLASSES), text, cost_usd (None when the CLI
reported none), usage, session, returncode, retry_not_before. exit_class "limit" is the CLI's own turn or cost cap;
"quota" is the subscription's usage limit (an error result whose text matches QUOTA), and only a quota result
carries a retry_not_before, else None. QUOTA is the CLI's 429 that names the usage limit, or a text that starts with
its plain "You've hit your weekly limit" (no 429); one model's own limit ("your Fable limit") is not. A result that is
not an error is never a quota stop here; run's failure_class sees no is_error, so there only that start anchor guards.

retry_not_before (slice 5) reads only the result event's `result` text, never other output (the output carries text
from the code under build), and only when is_error is true and QUOTA matches. It takes a 10-digit Unix epoch after
`|` or an explicit ISO-8601 UTC time, and returns it as %Y-%m-%dT%H:%M:%SZ; a past time is returned as reported.
From the plain weekly text it takes "resets 7am (Europe/London)" as the next such time in that zone, or the one that
passed in the last RESET_JUST_PASSED. Anything else (no time, a dated or other local time, an unknown zone or no
time-zone database, a time that will not parse, or one more than 7 days ahead, the longest window) is None: a bogus
far-future reset must not hold every job.

`limits` needs max_turns and max_budget_usd, and may set timeout (seconds). execute puts the prompt on stdin,
never in argv, so no prompt text can be parsed as a CLI flag; run still puts its prompt in argv. Isolated as in run: project settings only (none when narrowed), no MCP server but
mcp_config's, pinned env over the project's, no GitHub token in the environment, and a timeout kills the
CLI's whole process tree. Fails closed: an unknown lab runs nothing and is "unsupported", missing limits raise
ValueError, and a run with no result event is "failed". Only the claude adapter exists.

parse_event: `init` carries tools, mcp_servers and cli_version (the event's claude_code_version, or None), `turn` is
an assistant event, `tool` a user (tool result) event, `result` carries the result event as `event`; a line that is
not a JSON object is `other`. result() gives lab, family (FAMILIES), model, contract, cli_version, cost_usd,
cost_status ("reported" when the event has total_cost_usd, else "estimated"), session and retry_not_before (only
for an error the CLI itself ended, as execute() sets it). `how` is how watch() saw the stage end.

test_environment (slice 3) reads only: no model call, no prompt, no file written. For claude it returns three
rows in order: `claude` (the CLI is found on PATH, else fail), `claude-version` (`--version` printed something,
else warn; warn without starting a process when the CLI is not found) and `claude-api-key` (fail when
ANTHROPIC_API_KEY is set and not empty: the subscription login is mandatory; the value is never shown). Any
other lab gets one fail row, `unsupported`, and nothing is looked up or run. `factory check` shows these rows.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import proc  # noqa: E402

CONTRACT = "1"
EXIT_CLASSES = ("ok", "limit", "quota", "timeout", "failed", "unsupported")
FAMILIES = {"claude": "anthropic"}
TOKENS = {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"}  # as in factory/bin/run: agents hold no GitHub token
# The subscription's 5-hour or 7-day window is full: the CLI's own API error, a 429 that names the usage limit, not a
# passing rate limit, or its plain weekly-limit text, only at the start. Weekly is the one window seen in that form.
# Matched on the CLI's result only: the output tail carries text from the code under build.
WEEKLY = r"\A\s*You['\u2019]ve hit your weekly limit\b"
QUOTA = re.compile(r"API Error: 429\b.{0,300}?(usage limit|hit your .{0,40}limit)|" + WEEKLY, re.I | re.S)
RESET_EPOCH = re.compile(r"\|(\d{10})(?!\d)")
RESET_ISO = re.compile(r"\b(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|\+00:00)")
RESET_LOCAL = re.compile(WEEKLY + r"\W+resets (1[0-2]|[1-9])(?::([0-5]\d))?([ap]m) \(([\w+/-]+)\)\s*(?:\u00b7|\Z)", re.I)
RESET_JUST_PASSED = timedelta(minutes=15)  # a local time this recent is the reset itself, not tomorrow's
RESET_AHEAD = timedelta(days=7)  # the longest window: a reset further out than this is not believed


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


def parse_event(line):
    try:
        event = json.loads(line)
    except (ValueError, TypeError, RecursionError):
        return {"kind": "other"}
    if not isinstance(event, dict):
        return {"kind": "other"}
    if event.get("type") == "result":
        return {"kind": "result", "event": event}
    if event.get("type") == "assistant":
        return {"kind": "turn", "event": event}
    if event.get("subtype") == "init":
        return {"kind": "init", "tools": event.get("tools") or [], "mcp_servers": event.get("mcp_servers") or [],
                "cli_version": event.get("claude_code_version")}
    return {"kind": "tool", "event": event} if event.get("type") == "user" else {"kind": "other"}


def result(lab, model, how, event):
    cost = event.get("total_cost_usd")
    cut = how not in ("ok", "timeout", "stall", "lost", "restart") and "max_" not in str(event.get("subtype"))
    return {"lab": lab, "family": FAMILIES.get(lab), "model": model, "contract": CONTRACT,
            "cli_version": event.get("cli_version"), "cost_usd": cost,
            "cost_status": "estimated" if cost is None else "reported", "session": event.get("session_id"),
            "retry_not_before": retry_not_before(event) if cut else None}


def retry_not_before(event):
    text = str(event.get("result") or "") if isinstance(event, dict) else ""
    if not (isinstance(event, dict) and event.get("is_error") is True and QUOTA.search(text)):
        return None
    try:
        if m := RESET_EPOCH.search(text):
            at = datetime.fromtimestamp(int(m.group(1)), timezone.utc)
        elif m := RESET_ISO.search(text):
            at = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        elif m := RESET_LOCAL.search(text):
            at = next_local(int(m[1]) % 12 + 12 * (m[3].lower() == "pm"), int(m[2] or 0), ZoneInfo(m[4]))
        else:
            return None
    except (ValueError, OverflowError, OSError, KeyError):  # KeyError: ZoneInfoNotFoundError
        return None
    return None if at - datetime.now(timezone.utc) > RESET_AHEAD else at.strftime("%Y-%m-%dT%H:%M:%SZ")


def next_local(hour, minute, zone):
    """The next hour:minute in `zone` as a UTC datetime, or the last one when it only just passed."""
    now = datetime.now(timezone.utc)
    day = now.astimezone(zone).replace(hour=hour, minute=minute, second=0, microsecond=0)
    # Yesterday too: 11:55pm may have just passed at midnight. Each day in UTC, so a clock change between is counted.
    # Both folds: when the clocks go back a time comes twice. For a time they skip, fold 0 is the later and comes first.
    days = [(day + timedelta(days=n)).replace(fold=f).astimezone(timezone.utc) for n in (-1, 0, 1) for f in (0, 1)]
    return next(at for at in days if at > now - RESET_JUST_PASSED)


def reset_at(text):
    """A stored retry_not_before as a datetime, or None when it is malformed or past the 7-day bound."""
    try:
        at = datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return None if at - datetime.now(timezone.utc) > RESET_AHEAD else at


def execute(lab, prompt, cwd, tools, model, limits, cli=None):
    out = {"contract": CONTRACT, "lab": lab, "ok": False, "exit_class": "unsupported", "text": "",
           "cost_usd": None, "usage": {}, "session": None, "returncode": None,
           "retry_not_before": None}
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
           else "ok" if p.returncode == 0 and not result.get("is_error")
           else "quota" if result.get("is_error") is True and QUOTA.search(str(result.get("result") or ""))
           else "failed")
    return {**out, "ok": cls == "ok", "exit_class": cls, "text": str(result.get("result") or ""),
            "cost_usd": result.get("total_cost_usd"), "usage": result.get("usage") or {},
            "session": result.get("session_id"), "returncode": p.returncode,
            "retry_not_before": retry_not_before(result) if cls == "quota" else None}


def test_environment(lab):
    if lab != "claude":
        return [{"id": "unsupported", "status": "fail", "what": f"no harness adapter for lab {lab!r}"}]
    cli = shlex.split(os.environ.get("FACTORY_CLAUDE", "claude"))
    exe = shutil.which(cli[0])
    version = ""
    if exe:
        try:
            version = subprocess.run([exe, *cli[1:], "--version"], capture_output=True, text=True,
                                     timeout=60).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return [{"id": "claude", "status": "pass" if exe else "fail", "what": "Claude Code installed"},
            {"id": "claude-version", "status": "pass" if version else "warn",
             "what": f"Claude Code version {version}" if version else "Claude Code version"},
            {"id": "claude-api-key", "status": "fail" if os.environ.get("ANTHROPIC_API_KEY") else "pass",
             "what": "ANTHROPIC_API_KEY is set; the subscription login is mandatory"
             if os.environ.get("ANTHROPIC_API_KEY") else "no ANTHROPIC_API_KEY in the environment"}]
