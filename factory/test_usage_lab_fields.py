"""Lab fields on usage rows and reservations, and sessions resumed per lab (RM-088, design slice 2b): watch() reads
the stream through harness.parse_event(), each usage row takes lab, family, contract, cli_version and cost_status
from harness.result() and gains `at`, each reservation names its lab, and a session from another lab's row is never
passed as --resume. Runs `factory run` end to end with the test_run stand-ins: no model calls, no network.

Run from anywhere: python factory/test_usage_lab_fields.py
"""

import json
import re
import sys
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
sys.path.insert(0, str(BIN.parent))
import harness  # noqa: E402

NEW = ("at", "lab", "family", "contract", "cli_version", "cost_status")
OLD = ("agent", "model", "mcp", "round", "ok", "how", "class", "cost_usd", "session", "seconds", "day", "policy_id",
       "hsf", "run", "context_sha256", "agent_sha256")

# Snapshots jobs/reservations.json as each stage starts, then runs the test_run stand-in, stamping its init event
# with a claude_code_version as the real CLI does.
WRAPPER = r'''import json, subprocess, sys, time
from pathlib import Path
held, snaps = Path(sys.argv[2]), Path(sys.argv[3])
if held.exists():
    snaps.mkdir(exist_ok=True)
    (snaps / ("%020d.json" % time.time_ns())).write_text(held.read_text())
p = subprocess.run([sys.executable, sys.argv[1], *sys.argv[4:]], capture_output=True, text=True)
for line in p.stdout.splitlines():
    try:
        e = json.loads(line)
    except ValueError:
        e = None
    if isinstance(e, dict) and e.get("subtype") == "init":
        line = json.dumps({**e, "claude_code_version": "9.9.9"})
    print(line, flush=True)
sys.stderr.write(p.stderr)
sys.exit(p.returncode)
'''


def test_parse_event_kinds():
    init = harness.parse_event(json.dumps({"type": "system", "subtype": "init", "tools": ["Read"],
                                           "mcp_servers": [{"name": "docs", "status": "connected"}],
                                           "claude_code_version": "2.1.0"}))
    assert init == {"kind": "init", "tools": ["Read"], "mcp_servers": [{"name": "docs", "status": "connected"}],
                    "cli_version": "2.1.0"}, init
    bare = harness.parse_event(json.dumps({"type": "system", "subtype": "init"}))
    assert bare == {"kind": "init", "tools": [], "mcp_servers": [], "cli_version": None}, bare
    assert harness.parse_event(json.dumps({"type": "assistant", "message": "hi"}))["kind"] == "turn"
    event = {"type": "result", "subtype": "success", "total_cost_usd": 0.01, "session_id": "s-1"}
    assert harness.parse_event(json.dumps(event) + "\n") == {"kind": "result", "event": event}
    for junk in ("not json", "", "{", "[1, 2]", json.dumps([{"type": "result"}]), "42", "null", '"text"',
                 "[" * 100000):
        assert harness.parse_event(junk) == {"kind": "other"}, junk


def test_result_reported_and_estimated_cost():
    got = harness.result("claude", "sonnet", "ok", {"type": "result", "total_cost_usd": 0.25, "session_id": "s-1",
                                                     "cli_version": "2.1.0"})
    assert got == {"lab": "claude", "family": "anthropic", "model": "sonnet", "contract": harness.CONTRACT,
                   "cli_version": "2.1.0", "cost_usd": 0.25, "cost_status": "reported", "session": "s-1",
                   "retry_not_before": None}, got
    got = harness.result("claude", "opus", "stall", {})
    assert (got["cost_usd"], got["cost_status"], got["session"], got["cli_version"]) == (None, "estimated", None, None)
    cut = {"type": "result", "is_error": True, "session_id": "s-2",
           "result": "API Error: 429 Claude AI usage limit reached|4102444800"}
    assert harness.result("claude", "opus", "failed", cut)["retry_not_before"] is None  # 2100: past the 7-day bound
    soon = int(__import__("time").time()) + 3600
    cut["result"] = f"API Error: 429 Claude AI usage limit reached|{soon}"
    assert harness.result("claude", "opus", "failed", cut)["retry_not_before"] == harness.retry_not_before(cut)
    assert harness.result("claude", "opus", "failed", cut)["retry_not_before"] is not None
    assert harness.result("claude", "opus", "timeout", cut)["retry_not_before"] is None
    assert harness.result("claude", "opus", "failed", {**cut, "subtype": "error_max_turns"})["retry_not_before"] is None


def rows(d):
    return [json.loads(line) for line in (d / "usage.jsonl").read_text().splitlines()]


def builder_args(tr, n):
    return [c["args"] for c in tr.calls() if c["agent"] == "builder" and f"Issue: #{n}." in c["args"][c["args"].index("-p") + 1]][-1]


def test_factory_run_end_to_end():
    import test_run as tr  # the stand-in project, gh and claude, in a home of this test's own
    tr.set_up()
    tr.test_onboard_registers_clones_and_reports()
    (tr.TMP / "wrapper.py").write_text(WRAPPER)
    snaps = tr.TMP / "reservations-seen"
    claude = " ".join(p.as_posix() for p in (Path(tr.PY), tr.TMP / "wrapper.py", tr.TMP / "fake_claude.py",
                                             tr.JOBS / "reservations.json", snaps))
    seeded = set()

    def run(code=0, **extra):
        res = tr.factory("run", "demo", FACTORY_CLAUDE=claude, **extra)
        assert res.returncode == code, res.stdout + res.stderr
        return res

    def seed(n, **row):
        line = json.dumps({"agent": "builder", "lab": "codex", "ok": True, "class": "ok", "cost_usd": 0, **row})
        seeded.add(line)
        with (tr.folder(n) / "usage.jsonl").open("a") as f:
            f.write(line + "\n")

    def comment(text):
        tr.gh_state(lambda s: s["prs"][0]["comments"].append(
            {"author": {"login": "operator"}, "body": text, "createdAt": tr.now()}))

    # Every new row carries the lab fields, with every field it had before.
    run()
    assert tr.job(1)["stage"] == "needs-human", tr.job(1)
    made = rows(tr.folder(1))
    assert [r["agent"] for r in made] == ["intake", "spec-writer", "builder", "reviewer-code", "approver"], made
    for r in made:
        assert all(k in r for k in OLD + NEW + ("retry_not_before",)), sorted(set(OLD + NEW) - set(r))
        assert (r["lab"], r["family"], r["contract"], r["cli_version"], r["cost_status"]) == \
            ("claude", "anthropic", harness.CONTRACT, "9.9.9", "reported"), r
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", r["at"]) and r["at"][:10] == r["day"], r
        assert "estimated" not in r and r["session"] == "s-" + r["agent"], r
    held = [v for f in sorted(snaps.glob("*.json")) for v in json.loads(f.read_text()).values()]
    assert held and all(v["lab"] == "claude" for v in held), held
    assert json.loads((tr.JOBS / "reservations.json").read_text()) == {}, "a reservation was not settled"

    # A stage that reports no cost is charged its reservation, estimated.
    tr.label(2)
    run(1, FAKE_FAIL="intake")  # a failed stage fails the run
    cut = rows(tr.folder(2))[-1]
    assert (cut["class"], cut["cost_status"], cut.get("estimated"), cut["lab"]) == ("failed", "estimated", True, "claude"), cut
    assert cut["cost_usd"] == 5, cut  # the stage budget it reserved

    # Round 2: another lab's later builder session is never resumed.
    seed(1, round=1, session="S-OTHER")
    comment("/factory please also mention the change in the file")
    run()
    assert tr.job(1)["round"] == 2, tr.job(1)
    again = builder_args(tr, 1)
    assert again[again.index("--resume") + 1] == "s-builder" and "S-OTHER" not in again, again

    # Round 3: another lab's quota cut in this round is not resumed either.
    seed(1, round=3, ok=False, **{"class": "quota"}, session="S-QUOTA")
    comment("/factory and once more")
    run()
    assert tr.job(1)["round"] == 3, tr.job(1)
    again = builder_args(tr, 1)
    assert again[again.index("--resume") + 1] == "s-builder" and "S-QUOTA" not in again, again

    # No new row in any job lacks lab or at; the seeded rows are left as written.
    for usage in tr.JOBS.glob("*/usage.jsonl"):
        for line in usage.read_text().splitlines():
            if line not in seeded:
                r = json.loads(line)
                assert r.get("lab") == "claude" and r.get("at"), (usage, r)
    assert seeded <= set((tr.folder(1) / "usage.jsonl").read_text().splitlines())


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name, flush=True)
