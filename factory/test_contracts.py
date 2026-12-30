"""RM-100: every events.jsonl and usage.jsonl row the demo writes matches docs/contracts/{events,usage}-v1.md.
RM-110: journal rows.jsonl rows written by kaizen match docs/contracts/journal-v1.md.
RM-100: an evidence-bundle.json written by job's write_evidence() matches docs/contracts/evidence-bundle-v3.md.

Run from anywhere: python factory/test_contracts.py
The demo test needs git and bash. No GitHub access and no model calls (`factory test-drive --demo`, stand-ins only,
throwaway home). The journal test needs no git, bash or demo. The evidence test needs git and ssh-keygen (it is
skipped without ssh-keygen, as the other evidence tests are).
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
    assert re.search(r"^Contract: \w+ v\d+ ", text, re.M), name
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


def stage_of(job_file):
    """A job.json's stage, or None while it cannot be read."""
    try:
        return json.loads(job_file.read_text()).get("stage")
    except (OSError, ValueError):  # Windows: opening it while the demo replaces it is denied; the next poll reads it
        return None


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
            stages = [stage_of(f) for f in (home or ROOT / "-").glob("jobs/*/job.json")]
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


MEANING = re.compile(r"^\| `(\w+)` \| [a-z/]+ \| (?:yes|no) \| (.*) \|$", re.M)


def test_journal_rows_match_contract():
    import tempfile
    import kaizen

    kinds = contract("journal-v1.md")
    assert set(kinds) == {"journal-row"}, kinds
    assert all(TYPES.keys() >= set(t) for t, _ in kinds["journal-row"].values())
    meaning = dict(MEANING.findall((ROOT / "docs" / "contracts" / "journal-v1.md").read_text(encoding="utf-8")))
    job = "007-demo"
    with tempfile.TemporaryDirectory(prefix="factory-contracts-") as tmp:
        jobs = Path(tmp) / "jobs"
        (jobs / job).mkdir(parents=True)
        moves = [{"at": "2026-12-01T10:00:00+00:00", "job": job, "to": "building", "round": 1, "issue": 7},
                 {"at": "2026-12-01T11:00:00+00:00", "job": job, "to": "needs-human", "round": 1, "issue": 7,
                  "stopped_in": "gate"},  # no decision key: not an APPROVE hand-off
                 {"at": "2026-12-02T09:00:00+00:00", "job": job, "to": "merged", "round": 2, "issue": 7}]
        (jobs / "events.jsonl").write_text("".join(json.dumps(m) + "\n" for m in moves), encoding="utf-8")
        usage = [{"agent": "builder", "round": r, "ok": False, "class": "timeout", "day": "2026-12-01",
                  "run": f"run-{r}", "cost_usd": 1.0} for r in (1, 2)]
        (jobs / job / "usage.jsonl").write_text("".join(json.dumps(u) + "\n" for u in usage), encoding="utf-8")
        kaizen.append_journal_rows(jobs, kaizen.job_journal_rows(jobs, job))
        rows = [json.loads(line) for line in
                (Path(tmp) / "journal" / "rows.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {r["kind"] for r in rows} >= {"merged", "needs-human", "stage-failed", "repeat-class", "multi-round"}, rows
    for r in rows:
        assert problems(r, kinds, "journal-row") == [], (r, problems(r, kinds, "journal-row"))
        assert len(r["text"]) <= 200 and "\n" not in r["text"], r
        for f in ("closed_to", "heading", "kind", "source"):
            assert f"`{r[f]}`" in meaning[f], (f, r[f])
    good = rows[0]
    assert problems({**good, "extra": 1}, kinds, "journal-row") == ["undocumented key extra"]
    assert problems({**good, "issue": "7"}, kinds, "journal-row") == ["issue is str, not integer/null"]


WRITE_EVIDENCE = r"""
import importlib.machinery, importlib.util, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).parent))
loader = importlib.machinery.SourceFileLoader("job", sys.argv[1])
job = importlib.util.module_from_spec(importlib.util.spec_from_loader("job", loader))
loader.exec_module(job)
job.CENTRAL = {**job.CENTRAL, "separation": "shadow", "labs": {
    "claude": {"family": "anthropic", "models": {"opus": "anthropic", "sonnet": "anthropic"}, "roles": "*"},
    "altlab": {"family": "otherco", "models": {"alt-1": "otherco"}, "ladder": ["alt-1"], "projects": ["demo"],
               "roles": ["holdout", "reviewer-code", "reviewer-redteam"], "credential": "static"}}}
digest, why = job.write_evidence(json.loads(Path(sys.argv[2]).read_text()))
assert digest, why
"""


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


def written_bundle(tmp):
    """job's write_evidence() on a stand-in job with every optional entry on: two reviews, shadow separation,
    holdouts, mutation, a CI override, a property ledger, usage rows. (home, job folder, bundle as written)."""
    import hashlib
    import ledger

    home, clone = tmp / "home", tmp / "clone"
    conf, d = home / "projects" / "demo", home / "work" / "demo" / "jobs" / "001-demo"
    (d / "round-1").mkdir(parents=True)
    (d / "holdouts").mkdir()
    conf.mkdir(parents=True)
    (conf / "config.json").write_text(json.dumps({**json.loads((ROOT / "factory" / "config.json").read_text()),
                                                  "repo": clone.as_posix(), "holdouts": True,
                                                  "mutation": {"command": ["x"], "min_score": 80}}))
    clone.mkdir()
    git(clone, "init", "-q", "-b", "job")
    (clone / "t.py").write_text("assert True\n")
    git(clone, "add", "t.py")
    git(clone, "commit", "-q", "-m", "change")
    git(clone, "branch", "main")  # the base the job's commit is compared with
    base = git(clone, "rev-parse", "HEAD")
    git(clone, "commit", "-q", "--allow-empty", "-m", "the job's")
    sha = git(clone, "rev-parse", "HEAD")
    lines = b'{"version": 1, "lines": {}}'
    (d / "round-1" / "checks-mutation-lines.json").write_bytes(lines)
    (d / "holdouts" / "round-1-holdouts.log").write_bytes(b"AC-1 held\n")
    override = {"commit": sha, "files": ["t.py"], "runs": ["1"], "checks": ["test (ubuntu-latest)"]}
    (d / "round-1" / "checks.md").write_text(
        f"GATE: PASS\nCOMMIT: {sha}\nCHECKS_SHA256: {'c' * 64}\nHOLDOUTS: PASS\n"
        f"MUTATION: 85.5 (minimum 80, command exit 0)\nMUTATION_LINES_SHA256: {hashlib.sha256(lines).hexdigest()}\n"
        f"LOCAL_FAIL_OVERRIDDEN_BY_CI: {json.dumps(override)}\n\n")
    (d / "spec.md").write_text("## Acceptance criteria\n\n- AC-1: t.py exists\n")
    for r, session in (("code", "c1"), ("redteam", "r1")):
        (d / "round-1" / f"review-{r}.md").write_text(
            f"VERDICT: PASS\nCOMMIT: {sha}\nSESSION: {session}\n\n## Acceptance\n- AC-1: PASS t.py:1\n")
    usage = [{"stage": a, "agent": a, "round": 1, "ok": True, "session": s, "lab": lab, "family": fam, "cost_usd": 0.1}
             for a, s, lab, fam in (("builder", "b1", "claude", "anthropic"), ("holdout", "h1", "altlab", "otherco"),
                                    ("reviewer-code", "c1", "altlab", "otherco"),
                                    ("reviewer-redteam", "r1", "altlab", "otherco"))]
    (d / "usage.jsonl").write_text("".join(json.dumps(u) + "\n" for u in usage))
    ledger.add(d, clone, sha, "P-1", "python t.py", ["t.py"], ["t.py"], ac="AC-1")
    (tmp / "job.json").write_text(json.dumps({
        "id": "001-demo", "issue": 7, "branch": "job", "pr": 9, "round": 1, "worktree": str(clone),
        "reviews": {"code": "PASS", "redteam": "PASS"},
        "agents": {"version": 2, "builder": "opus", "holdout": "altlab:alt-1",
                   "reviewers": {"code": "altlab:alt-1", "redteam": "altlab:alt-1"}}}))
    env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8"}
    env.pop("FACTORY_RUNNER", None)
    res = subprocess.run([sys.executable, "-X", "utf8", "-c", WRITE_EVIDENCE, str(ROOT / "factory" / "bin" / "job"),
                          str(tmp / "job.json")], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    bundle = json.loads((d / "evidence-bundle.json").read_text(encoding="utf-8"))
    assert (bundle["entries"][0]["commit"], bundle["entries"][0]["base"]) == (sha, base), bundle["entries"][0]
    return home, d, bundle


def test_the_evidence_contract_names_only_real_commands():
    usage = (ROOT / "factory" / "bin" / "factory").read_text(encoding="utf-8").split('"""')[1]
    text = (ROOT / "docs" / "contracts" / "evidence-bundle-v3.md").read_text(encoding="utf-8")
    named = re.findall(r"`factory ([a-z-]+)", text)
    assert named and all(f"  factory {c} " in usage for c in named), named


def test_a_written_evidence_bundle_matches_contract():
    import shutil
    import tempfile
    import evidence

    if not shutil.which("ssh-keygen"):
        print("skip: ssh-keygen is not installed; the evidence bundle contract test needs it")
        return
    kinds = contract("evidence-bundle-v3.md")
    order = ["commit", "spec", "gate", "review", "separation", "criteria", "acceptance", "holdouts", "mutation",
             "properties", "usage", "policy", "policy-hash"]
    assert set(kinds) == {"bundle", "entry", *order}, kinds
    assert all(TYPES.keys() >= set(t) for k in kinds.values() for t, _ in k.values())
    with tempfile.TemporaryDirectory(prefix="factory-contracts-") as tmp:
        home, folder, bundle = written_bundle(Path(tmp))
        assert evidence.verify(home, bundle, folder) is None, "the writer's bundle must verify"
    assert bundle["version"] == evidence.VERSION == 3
    assert problems(bundle, kinds, "bundle") == [], problems(bundle, kinds, "bundle")
    seen = [e["kind"] for e in bundle["entries"]]
    assert list(dict.fromkeys(seen)) == order, seen  # every kind written, in the documented order
    for e in bundle["entries"]:
        fields = {**kinds["entry"], **kinds[e["kind"]]}
        assert problems(e, {"x": fields}, "x") == [], (e, problems(e, {"x": fields}, "x"))
    gate = next(e for e in bundle["entries"] if e["kind"] == "gate")
    assert "local_fail_overridden_by_ci" in gate and gate["required"] == ["holdouts", "mutation"], gate
    assert "holdout" in next(e for e in bundle["entries"] if e["kind"] == "separation")
    entry = {**kinds["entry"], **kinds["commit"]}
    commit = bundle["entries"][0]
    assert problems({**commit, "extra": 1}, {"x": entry}, "x") == ["undocumented key extra"]
    assert problems({**commit, "pr": "9"}, {"x": entry}, "x") == ["pr is str, not integer/null"]
    assert problems({k: v for k, v in commit.items() if k != "prev"}, {"x": entry}, "x") == ["missing prev"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            t = time.monotonic()
            fn()
            print(f"ok {name} ({time.monotonic() - t:.0f}s)")
    print("all passed")
