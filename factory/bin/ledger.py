"""Per-job property ledger (RM-111, slice 1): reference/design/rm110-111-journal-ratchet.md section 5.2.

jobs/<job>/properties.jsonl is append-only, written under jobs/<job>/properties.lock (proc.lock). Two row types:

  property  {"type", "id", "ac", "check", "covers", "tests", "commit", "coverage_sha256", "at"}
  result    {"type", "id", "result", "mode", "commit", "against", "check", "checks_sha256", "coverage_sha256", "at"}

  coverage_hash(repo, commit, paths) -> str     sha256 over sorted "<path>\\t<object id or missing>\\n" lines
  add(job_dir, repo, commit, id, check, covers, tests, ac=None)       append a property row
  result(job_dir, id, commit, result, repo=None, mode=..., ...)       append a result row
  status(job_dir, repo, commit, checks_sha256=None) -> list           one entry per property id

State, first that applies: stale (the head differs from the latest pass in coverage hash, check or CHECKS_SHA256),
unproven (no head or revert fail under the current check), failing (latest head or invalid result is fail, or none
after the latest property row), fresh. Only a head pass is a pass: a revert, prove-it or invalid row never makes a
property fresh. Reads the repo with `git rev-parse` only: no checkout, no writes. Unparseable rows are
skipped, never fatal.

  python factory/bin/ledger.py add <job-dir> <repo> <commit> <id> <check> --covers P.. --tests P.. [--ac AC-n]
  python factory/bin/ledger.py result <job-dir> <id> <commit> pass|fail [--repo R] [--mode M] [--against C]
                                      [--checks-sha256 H]
  python factory/bin/ledger.py status <job-dir> <repo> <commit> [--checks-sha256 H] [--json]
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import proc  # noqa: E402

FILE = "properties.jsonl"
LOCK = "properties.lock"
RESULTS = ("pass", "fail")
MODES = ("head", "revert", "prove-it", "invalid")
PROVING = ("head", "revert")  # only these fails count for must-fail-once; an invalid or prove-it fail does not
LATEST = ("head", "invalid")  # only these decide failing/fresh; revert and prove-it rows never act as the latest result
MISSING = "missing"
DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8")


def _commit(repo, commit):
    """The full sha of commit in repo; ValueError when it is not a commit there."""
    if not isinstance(commit, str) or not commit or commit.startswith("-"):
        raise ValueError(f"bad commit: {commit!r}")
    res = _git(repo, "rev-parse", "--verify", "--quiet", commit + "^{commit}")
    if res.returncode != 0:
        raise ValueError(f"not a commit in the repo: {commit}")
    return res.stdout.strip()


def check_paths(repo, paths):
    """Sorted, de-duplicated repo-relative paths, or ValueError for any that is absolute, has a drive letter, a
    backslash, an empty, . or .. segment, a glob character, or resolves outside the repo."""
    if isinstance(paths, str) or not isinstance(paths, (list, tuple)):
        raise ValueError("paths must be a list")
    root = Path(repo).resolve()
    for p in paths:
        if not isinstance(p, str) or not p or p.startswith("/") or DRIVE_RE.match(p) or "\\" in p \
                or any(c in p for c in "*?[") or any(s in ("", ".", "..") for s in p.split("/")):
            raise ValueError(f"bad path: {p!r} (repo-relative, / separators, no . or .. segments, no globs)")
        try:
            (root / p).resolve().relative_to(root)
        except ValueError:
            raise ValueError(f"path resolves outside the repo: {p}") from None
    return sorted(set(paths), key=lambda p: p.encode("utf-8"))


def coverage_hash(repo, commit, paths):
    """Hex sha256 of "<path>\\t<id>\\n" per sorted path, where id is the git object id of path at commit (a blob,
    or a tree for a directory) or the literal "missing". Reads with rev-parse only."""
    paths = check_paths(repo, paths)
    commit = _commit(repo, commit)
    h = hashlib.sha256()
    for p in paths:
        res = _git(repo, "rev-parse", "--verify", "--quiet", f"{commit}:{p}")
        h.update(f"{p}\t{res.stdout.strip() if res.returncode == 0 else MISSING}\n".encode("utf-8"))
    return h.hexdigest()


def rows(job_dir):
    """The ledger's rows in file order; a line that is not a JSON object with a known type is skipped."""
    path = Path(job_dir) / FILE
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") in ("property", "result") and isinstance(row.get("id"), str):
            out.append(row)
    return out


def _append(job_dir, row):
    job_dir = Path(job_dir)
    if not job_dir.is_dir():
        raise ValueError(f"no job folder: {job_dir}")
    line = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    with open(job_dir / LOCK, "a+") as lk:
        proc.lock(lk)
        with open(job_dir / FILE, "a", encoding="utf-8", newline="\n") as f:
            f.write(line)


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _latest_property(job_dir, id):
    props = [r for r in rows(job_dir) if r["type"] == "property" and r["id"] == id]
    return props[-1] if props else None


def add(job_dir, repo, commit, id, check, covers, tests, ac=None):
    """Append a property row with its coverage hash at commit. ValueError, and no row, for a bad path, an empty
    tests list or one not inside covers, an empty id or check, or a commit the repo does not have."""
    if not isinstance(id, str) or not id.strip():
        raise ValueError("id must be a non-empty string")
    if not isinstance(check, str) or not check.strip():
        raise ValueError("check must be a non-empty command")
    if any(ord(c) < 32 or ord(c) == 127 for c in id + check):
        raise ValueError("id and check must not contain control characters")
    if ac is not None and not (isinstance(ac, str) and re.fullmatch(r"AC-[1-9][0-9]*", ac)):
        raise ValueError(f"ac must be an AC-<n> id or None: {ac!r}")
    covers = check_paths(repo, covers)
    tests = check_paths(repo, tests)
    if not tests:
        raise ValueError("tests must not be empty")
    if not set(tests) <= set(covers):
        raise ValueError("tests must be a subset of covers")
    commit = _commit(repo, commit)
    row = {"type": "property", "id": id, "ac": ac, "check": check, "covers": covers, "tests": tests,
           "commit": commit, "coverage_sha256": coverage_hash(repo, commit, covers), "at": _now()}
    _append(job_dir, row)
    return row


def result(job_dir, id, commit, result, repo=None, mode="head", against=None, checks_sha256=None):
    """Append a result row for a known id. With repo, the row carries the covers' hash at commit; without it the
    hash is null, so a pass recorded that way is stale (fail closed). ValueError for an unknown id, a result other
    than pass or fail, an unknown mode, or an invalid pass (invalid rows are fails only)."""
    if result not in RESULTS:
        raise ValueError(f"result must be pass or fail: {result!r}")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}: {mode!r}")
    if mode == "invalid" and result == "pass":
        raise ValueError("an invalid result can only be a fail")
    prop = _latest_property(job_dir, id)
    if prop is None:
        raise ValueError(f"unknown property id: {id!r}")
    if not isinstance(commit, str) or not commit or commit.startswith("-"):
        raise ValueError(f"bad commit: {commit!r}")
    cov = None
    if repo is not None:
        commit = _commit(repo, commit)
        cov = coverage_hash(repo, commit, prop.get("covers") or [])
    row = {"type": "result", "id": id, "result": result, "mode": mode, "commit": commit,
           "against": against if mode in ("revert", "prove-it") else None, "check": prop.get("check"),
           "checks_sha256": checks_sha256, "coverage_sha256": cov, "at": _now()}
    _append(job_dir, row)
    return row


def status(job_dir, repo, commit, checks_sha256=None):
    """One entry per property id, in first-seen order: id, ac, command, covers, coverage_sha256 (at commit),
    failed_once, passed_at, state. A covers list that cannot be hashed makes the entry stale (fail closed)."""
    all_rows = rows(job_dir)
    ids = list(dict.fromkeys(r["id"] for r in all_rows if r["type"] == "property"))
    out = []
    for id in ids:
        last_prop = max(i for i, r in enumerate(all_rows) if r["type"] == "property" and r["id"] == id)
        prop = all_rows[last_prop]
        results = [(i, r) for i, r in enumerate(all_rows) if r["type"] == "result" and r["id"] == id]
        passes = [r for _, r in results if r.get("result") == "pass" and r.get("mode") == "head"]
        latest = [(i, r) for i, r in results if r.get("mode") in LATEST]
        last_pass = passes[-1] if passes else None
        failed_once = any(r.get("result") == "fail" and r.get("mode") in PROVING and r.get("check") == prop.get("check")
                          for _, r in results)
        try:
            cov = coverage_hash(repo, commit, prop.get("covers") or [])
        except ValueError:
            cov = None
        if cov is None:
            state = "stale"
        elif last_pass is not None and (cov != last_pass.get("coverage_sha256") or prop.get("check") != last_pass.get("check")
                                        or (checks_sha256 is not None and checks_sha256 != last_pass.get("checks_sha256"))):
            state = "stale"
        elif not failed_once:
            state = "unproven"
        elif not latest or latest[-1][1].get("result") != "pass" or latest[-1][0] < last_prop:
            state = "failing"
        else:
            state = "fresh"
        out.append({"id": id, "ac": prop.get("ac"), "command": prop.get("check"), "covers": prop.get("covers"),
                    "coverage_sha256": cov, "failed_once": failed_once,
                    "passed_at": last_pass.get("commit") if last_pass else None, "state": state})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ledger.py", description="Per-job property ledger (RM-111).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    for name in ("job_dir", "repo", "commit", "id", "check"):
        a.add_argument(name)
    a.add_argument("--covers", nargs="+", required=True)
    a.add_argument("--tests", nargs="+", required=True)
    a.add_argument("--ac")
    r = sub.add_parser("result")
    for name in ("job_dir", "id", "commit"):
        r.add_argument(name)
    r.add_argument("result")
    r.add_argument("--repo")
    r.add_argument("--mode", default="head")
    r.add_argument("--against")
    r.add_argument("--checks-sha256")
    s = sub.add_parser("status")
    for name in ("job_dir", "repo", "commit"):
        s.add_argument(name)
    s.add_argument("--checks-sha256")
    s.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "add":
            add(args.job_dir, args.repo, args.commit, args.id, args.check, args.covers, args.tests, ac=args.ac)
        elif args.cmd == "result":
            result(args.job_dir, args.id, args.commit, args.result, repo=args.repo, mode=args.mode,
                   against=args.against, checks_sha256=args.checks_sha256)
        else:
            entries = status(args.job_dir, args.repo, args.commit, checks_sha256=args.checks_sha256)
            if args.json:
                print(json.dumps(entries, indent=2, ensure_ascii=False))
            else:
                for e in entries:
                    print(f"{e['id']}  {e['state']}  {e['command']}")
    except ValueError as exc:
        print(f"ledger: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
