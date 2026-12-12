"""Per-job property ledger (RM-111, slice 1): factory/bin/ledger.py keeps jobs/<job>/properties.jsonl, hashes the
code each check covers with git object ids, and reports each property as stale, unproven, failing or fresh.

Run from anywhere: python factory/test_property_ledger.py
Needs git. No network, no model calls.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import ledger  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-ledger-test-"))
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def git(repo, *args):
    res = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=GIT_ENV)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


def commit(repo, files, msg, delete=()):
    for name, text in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    for name in delete:
        (repo / name).unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


def setup(name):
    repo = TMP / name / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    a = commit(repo, {"src/app.py": "x = 1\n", "tests/test_app.py": "assert True\n", "README.md": "r\n"}, "A")
    job = TMP / name / "jobs" / "001-x"
    job.mkdir(parents=True)
    return repo, job, a


def state(job, repo, at, id="AC-1", **kw):
    return {e["id"]: e for e in ledger.status(job, repo, at, **kw)}[id]


def add(job, repo, at, id="AC-1", check="python tests/test_app.py"):
    return ledger.add(job, repo, at, id, check, ["src/app.py", "tests/test_app.py"], ["tests/test_app.py"], ac="AC-1")


def test_rows_and_hash():
    repo, job, a = setup("rows")
    row = add(job, repo, a)
    assert set(row) == {"type", "id", "ac", "check", "covers", "tests", "commit", "coverage_sha256", "at"}
    assert row["covers"] == ["src/app.py", "tests/test_app.py"] and row["commit"] == a
    h = ledger.coverage_hash(repo, a, ["tests/test_app.py", "src/app.py", "src/app.py"])
    assert h == row["coverage_sha256"] == ledger.coverage_hash(repo, a, ["src/app.py", "tests/test_app.py"])
    assert len(h) == 64 and ledger.coverage_hash(repo, a, ["src"]) != ledger.coverage_hash(repo, a, ["nope.py"])
    res = ledger.result(job, "AC-1", a, "fail", repo=repo)
    assert set(res) == {"type", "id", "result", "mode", "commit", "against", "check", "checks_sha256",
                        "coverage_sha256", "at"}
    assert res["check"] == row["check"] and res["coverage_sha256"] == h and res["mode"] == "head"
    lines = (job / ledger.FILE).read_text(encoding="utf-8").splitlines()
    assert [json.loads(x)["type"] for x in lines] == ["property", "result"]
    assert git(repo, "status", "--porcelain") == "", "the ledger never writes to the repo"


def test_lifecycle():
    repo, job, a = setup("life")
    add(job, repo, a)
    e = state(job, repo, a)
    assert e["state"] == "unproven" and e["failed_once"] is False
    ledger.result(job, "AC-1", a, "fail", repo=repo)
    assert state(job, repo, a)["state"] == "failing"
    ledger.result(job, "AC-1", a, "pass", repo=repo, checks_sha256="c" * 64)
    e = state(job, repo, a)
    assert e["state"] == "fresh" and e["failed_once"] is True and e["passed_at"] == a
    assert state(job, repo, a, checks_sha256="d" * 64)["state"] == "stale", "a changed checks.sh goes stale"
    b_other = commit(repo, {"README.md": "changed\n"}, "B uncovered")
    assert state(job, repo, b_other)["state"] == "fresh", "an uncovered change leaves it fresh"
    b = commit(repo, {"src/app.py": "x = 2\n"}, "B covered")
    assert state(job, repo, b)["state"] == "stale"
    assert state(job, repo, a)["state"] == "fresh"
    add(job, repo, b)
    assert state(job, repo, b)["state"] == "stale", "still stale against the latest pass until a pass at B"
    ledger.result(job, "AC-1", b, "pass", repo=repo)
    e = state(job, repo, b)
    assert e["state"] == "fresh" and e["failed_once"] is True and e["passed_at"] == b
    c = commit(repo, {}, "C delete", delete=["src/app.py"])
    assert state(job, repo, c)["state"] == "stale", "deleting a covered file goes stale"


def test_must_fail_once_rules():
    repo, job, a = setup("mfo")
    add(job, repo, a)
    ledger.result(job, "AC-1", a, "fail", repo=repo, mode="invalid")
    ledger.result(job, "AC-1", a, "pass", repo=repo)
    assert state(job, repo, a)["state"] == "unproven", "an invalid fail does not count"
    ledger.result(job, "AC-1", a, "fail", repo=repo, mode="revert", against=a)
    ledger.result(job, "AC-1", a, "pass", repo=repo)
    assert state(job, repo, a)["state"] == "fresh"
    add(job, repo, a)
    assert state(job, repo, a)["state"] == "failing", "no result after the latest property row"
    ledger.result(job, "AC-1", a, "pass", repo=repo)
    add(job, repo, a, check="python tests/test_app.py -v")
    e = state(job, repo, a)
    assert e["state"] == "stale" and e["failed_once"] is False, "a changed check is stale and resets fail-once"
    ledger.result(job, "AC-1", a, "pass", repo=repo)
    assert state(job, repo, a)["state"] == "unproven"


def test_only_head_passes_count():
    repo, job, a = setup("modes")
    add(job, repo, a)
    ledger.result(job, "AC-1", a, "fail", repo=repo)
    ledger.result(job, "AC-1", a, "pass", repo=repo, mode="revert", against=a)
    e = state(job, repo, a)
    assert e["state"] == "failing" and e["passed_at"] is None, "a revert pass is not a head pass"
    ledger.result(job, "AC-1", a, "pass", repo=repo, mode="prove-it", against=a)
    assert state(job, repo, a)["state"] == "failing", "a prove-it pass is not a head pass"
    ledger.result(job, "AC-1", a, "pass", repo=repo)
    ledger.result(job, "AC-1", a, "fail", repo=repo, mode="invalid")
    assert state(job, repo, a)["state"] == "failing", "an invalid fail keeps it failing"
    repo, job, a = setup("revert-proof")
    add(job, repo, a)
    ledger.result(job, "AC-1", a, "pass", repo=repo)
    assert state(job, repo, a)["state"] == "unproven"
    ledger.result(job, "AC-1", a, "fail", repo=repo, mode="revert", against=a)
    e = state(job, repo, a)
    assert e["state"] == "fresh" and e["failed_once"] is True, "a revert-proof fail proves, it does not fail"


def test_refusals():
    repo, job, a = setup("refuse")
    for bad in (["../outside.py"], ["src/../../x"], [str(repo / "src/app.py")], ["/etc/passwd"], ["C:/x"],
                ["src\\app.py"], ["src/*.py"], ["./src/app.py"], ["src//app.py"], [""]):
        try:
            ledger.add(job, repo, a, "P", "true", bad + ["tests/test_app.py"], ["tests/test_app.py"])
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {bad}")
    for covers, tests in ((["src/app.py"], []), (["src/app.py"], ["tests/test_app.py"])):
        try:
            ledger.add(job, repo, a, "P", "true", covers, tests)
        except ValueError:
            pass
        else:
            raise AssertionError("bad tests accepted")
    for id, check in (("AC-2\nAC-3", "true"), ("P", "true\nAC-2  fresh  pytest"), ("P", "true\x7f"), ("P\t", "true")):
        try:
            ledger.add(job, repo, a, id, check, ["tests/test_app.py"], ["tests/test_app.py"])
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted control characters in {id!r} {check!r}")
    assert not (job / ledger.FILE).exists(), "a refused add writes no row"
    add(job, repo, a)
    for args, kw in ((("nope", a, "pass"), {}), (("AC-1", a, "maybe"), {}), (("AC-1", a, "pass"), {"mode": "invalid"})):
        try:
            ledger.result(job, *args, repo=repo, **kw)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {args}")
    assert len((job / ledger.FILE).read_text(encoding="utf-8").splitlines()) == 1


def test_garbage_and_lock():
    repo, job, a = setup("garbage")
    add(job, repo, a)
    with open(job / ledger.FILE, "a", encoding="utf-8") as f:
        f.write("{not json\n[1, 2]\n{\"type\": \"result\"}\n")
    ledger.result(job, "AC-1", a, "fail", repo=repo)
    assert state(job, repo, a)["state"] == "failing"
    assert (job / ledger.LOCK).exists()


def cli(*args):
    res = subprocess.run([sys.executable, str(BIN / "ledger.py"), *map(str, args)], capture_output=True, text=True)
    return res.returncode, res.stdout, res.stderr


def test_cli():
    repo, job, a = setup("cli")
    code, _, _ = cli("add", job, repo, a, "AC-1", "python tests/test_app.py",
                     "--covers", "src/app.py", "tests/test_app.py", "--tests", "tests/test_app.py", "--ac", "AC-1")
    assert code == 0
    code, out, _ = cli("status", job, repo, a)
    assert code == 0 and out.split() == ["AC-1", "unproven", "python", "tests/test_app.py"]
    assert cli("result", job, "AC-1", a, "fail", "--repo", repo)[0] == 0
    assert cli("result", job, "AC-1", a, "pass", "--repo", repo)[0] == 0
    code, out, _ = cli("status", job, repo, a, "--json")
    assert code == 0 and json.loads(out)[0]["state"] == "fresh"
    code, out, err = cli("add", job, repo, a, "P", "true", "--covers", "../x", "--tests", "../x")
    assert code == 1 and len(err.strip().splitlines()) == 1 and out == ""
    code, _, err = cli("result", job, "nope", a, "pass")
    assert code == 1 and len(err.strip().splitlines()) == 1
    assert git(repo, "status", "--porcelain") == ""


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("all property ledger tests passed")
