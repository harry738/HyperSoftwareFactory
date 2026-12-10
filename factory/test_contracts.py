"""RM-100: every events.jsonl and usage.jsonl row the demo writes matches docs/contracts/{events,usage}-v1.md.

Run from anywhere: python factory/test_contracts.py
Needs git and bash. No GitHub access and no model calls (`factory test-drive --demo`, stand-ins only, throwaway home).
"""

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory" / "bin"))
import proc  # noqa: E402

TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict,
         "null": type(None)}
ROW = re.compile(r"^\| `(\w+)` \| ([a-z/]+) \| (yes|no) \|", re.M)


def contract(name):
    """{kind: {field: (types, required)}} from the doc's `## Kind` sections and their tables."""
    text = (ROOT / "docs" / "contracts" / name).read_text(encoding="utf-8")
    assert re.search(r"^Contract: \w+ v1 ", text, re.M), name
    return {kind: {f: (t.split("/"), req == "yes") for f, t, req in ROW.findall(body)}
            for kind, body in re.findall(r"^## Kind `([\w-]+)`\n(.*?)(?=^## |\Z)", text, re.M | re.S)}


def kind_of(row):
    return row.get("type") or ("approval" if "approval" in row else "stage")


def problems(row, kinds, kind):
    if kind not in kinds:
        return [f"undocumented kind {kind}"]
    fields = kinds[kind]
    out = [f"undocumented key {k}" for k in row if k not in fields]
    out += [f"missing {f}" for f, (_, req) in fields.items() if req and f not in row]
    for f, (types, _) in fields.items():
        v = row.get(f)
        if f in row and not any(isinstance(v, TYPES[t]) and not (t in ("integer", "number") and isinstance(v, bool))
                                for t in types):
            out.append(f"{f} is {type(v).__name__}, not {'/'.join(types)}")
    return out


def test_the_docs_parse_and_the_checker_refuses_bad_rows():
    events, usage = contract("events-v1.md"), contract("usage-v1.md")
    assert set(events) == {"stage", "approval", "cleanup", "archive-rm", "pr-policy", "mcp", "acceptance",
                           "pr-max-open", "claim-reclaimed", "claim-recovered", "post-merge-red", "disposition"}, events
    assert set(usage) == {"usage"} and all(TYPES.keys() >= set(t) for k in (*events.values(), *usage.values())
                                           for t, _ in k.values())
    good = {"at": "t", "approval": "retry", "target": "001-x", "hash": "ab", "ok": True, "hsf": "0.1.0+abc"}
    assert problems(good, events, kind_of(good)) == []
    assert problems({**good, "extra": 1}, events, "approval") == ["undocumented key extra"]
    assert problems({k: v for k, v in good.items() if k != "hsf"}, events, "approval") == ["missing hsf"]
    assert problems({**good, "ok": 1}, events, "approval") == ["ok is int, not boolean"]
    assert problems({"type": "new-kind"}, events, "new-kind") == ["undocumented kind new-kind"]


def test_cleanup_and_new_event_kinds_match_contract():
    import tempfile
    import capacity
    import claim
    import cleanup

    events = contract("events-v1.md")
    with tempfile.TemporaryDirectory(prefix="factory-contracts-") as tmp:
        jobs = Path(tmp) / "jobs"
        jobs.mkdir()

        # Real cleanup row (carries policy_id and hsf)
        cleanup._event(jobs, {"id": "001-demo", "issue": 1}, "refused", Path(tmp) / "wt", "not inside worktrees")

        # Real claim-reclaimed and claim-recovered rows
        (jobs / "claims").mkdir()
        (jobs / "claims" / "002-demo.json").write_text(
            json.dumps({"job": "002-demo", "owner": "run-1", "at": 1.0, "expires_at": 2.0}) + "\n",
            encoding="utf-8",
        )
        ok, reclaimed = claim.claim(jobs, "002-demo", "run-2", 60)
        assert ok and reclaimed, (ok, reclaimed)
        (jobs / "claims" / "003-demo.json").write_text(
            json.dumps({"job": "003-demo", "owner": "run-1", "at": 1.0, "expires_at": 2.0}) + "\n",
            encoding="utf-8",
        )
        recovered = claim.recover(jobs, "run-2", lambda j: "build")
        assert len(recovered) == 1, recovered

        # Real pr-max-open row via capacity.held() when gh fails closed
        repo = Path(tmp) / "repo"
        repo.mkdir()
        old_gh = capacity.GH
        capacity.GH = [sys.executable, "-c", "import sys; sys.exit(1)"]
        try:
            why = capacity.held({"pr": {"max_open": 2}}, repo, jobs, 42)
            assert why, why
        finally:
            capacity.GH = old_gh

        # Real post-merge-red row shape (as job.cmd_watch writes)
        post_merge_row = {
            "at": "2026-12-07T00:00:00Z", "job": "004-demo", "issue": 4, "pr": 10,
            "type": "post-merge-red", "merge_sha": "abc1234", "red": ["test"],
            "revert_pr": None, "policy_id": "p1", "hsf": "0.1.0+abc1234",
        }

        # Real approval and archive-rm rows from archive.remove (FACTORY_POLICY unset, as under factory/bin/factory)
        import archive
        a = jobs / "005-demo" / "archive"
        a.mkdir(parents=True)
        (a / "manifest.json").write_text(json.dumps({"version": 2, "verdict": "superseded"}), encoding="utf-8")
        (jobs / "005-demo" / "job.json").write_text(json.dumps({"issue": 5}), encoding="utf-8")
        policy = os.environ.pop("FACTORY_POLICY", None)
        try:
            shown = archive.removal(jobs / "005-demo")
            row = archive.remove(jobs, "demo", "005-demo", proc.approval("archive-rm", "demo/005-demo", shown), False)
        finally:
            if policy is not None:
                os.environ["FACTORY_POLICY"] = policy
        assert row["result"] == "removed" and row["policy_id"] is None, row

        written = [json.loads(line) for line in (jobs / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        written.append(post_merge_row)
        assert {kind_of(r) for r in written} == {"cleanup", "claim-reclaimed", "claim-recovered", "pr-max-open",
                                                 "post-merge-red", "approval", "archive-rm"}
        for r in written:
            k = kind_of(r)
            assert problems(r, events, k) == [], (k, r, problems(r, events, k))
            assert problems({**r, "undocumented_extra": 1}, events, k) == ["undocumented key undocumented_extra"], k


def demo_rows():
    """Run the demo until its six jobs settle, stop it, and return {file name: [rows]} from its throwaway home."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_HOME"}
    demo = subprocess.Popen([sys.executable, str(ROOT / "factory" / "bin" / "factory"), "test-drive", "--demo",
                             "--pace", "0", "--port", str(port)], env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", start_new_session=True)
    lines = []
    threading.Thread(target=lambda: lines.extend(demo.stdout), daemon=True).start()
    try:
        deadline, home = time.monotonic() + 1200, None
        while time.monotonic() < deadline:
            time.sleep(2)
            assert demo.poll() is None, "".join(lines)
            found = re.search(r"throwaway home in (.+?) \(kept", "".join(lines))
            home = found and Path(found.group(1)) / "home" / "work" / "demo"
            stages = [json.loads(f.read_text()).get("stage") for f in (home or ROOT / "-").glob("jobs/*/job.json")]
            if len(stages) == 6 and all(s in ("merged", "needs-human") for s in stages):
                break
        else:
            raise AssertionError("the demo did not finish\n" + "".join(lines))
        (home / "stop").write_text("")
        assert demo.wait(timeout=300) == 0, "".join(lines)
    finally:
        if demo.poll() is None:
            proc.kill_tree(demo.pid)
    return {name: [json.loads(line) for f in home.rglob(name) for line in f.read_text().splitlines() if line.strip()]
            for name in ("events.jsonl", "usage.jsonl")}


def test_every_demo_row_matches_its_contract():
    rows = demo_rows()
    events, usage = contract("events-v1.md"), contract("usage-v1.md")
    assert {kind_of(r) for r in rows["events.jsonl"]} >= {"stage", "acceptance"}, rows["events.jsonl"]
    assert rows["usage.jsonl"], "the demo wrote no usage rows"
    bad = [(r, p) for r in rows["events.jsonl"] if (p := problems(r, events, kind_of(r)))]
    bad += [(r, p) for r in rows["usage.jsonl"] if (p := problems(r, usage, "usage"))]
    assert not bad, bad[:5]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            t = time.monotonic()
            fn()
            print(f"ok {name} ({time.monotonic() - t:.0f}s)")
    print("all passed")
