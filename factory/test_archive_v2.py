"""RM-109 slice 5: archive manifest v2. Verdicts with the `git cherry` test, sha256 hashes and a job.json copy,
no overwrites (previous/<stamp>/), archive.lock, the secret check, and the two `job summary` status lines.

Run from anywhere: python factory/test_archive_v2.py
Needs git. No network, token, gh or claude: temp repos, local mode, and a gh stand-in that records its calls.
"""

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import archive  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-archive-v2-"))
HOME = TMP / "home"  # override any real home: the tests must not read or write it
(HOME / "projects" / "p").mkdir(parents=True)
(HOME / "projects" / "p" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
WORK = HOME / "work" / "p"
REPO, JOBS, AREA = WORK / "repo", WORK / "jobs", WORK / "worktrees"
GH_CALLS = TMP / "gh-calls.jsonl"
STUB = TMP / "gh_stub.py"
STUB.write_text(f"""import json, sys
a = sys.argv[1:]
open({GH_CALLS.as_posix()!r}, "a").write(json.dumps(a) + chr(10))
print("tester" if a[:2] == ["api", "user"] else json.dumps({{"comments": []}}) if "view" in a else "")
""")
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="p",
                  FACTORY_GH=f"{shlex.quote(Path(sys.executable).as_posix())} {shlex.quote(STUB.as_posix())}",
                  GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test",
                  GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.test")
for name in archive.SECRET_ENV:  # a real token in the environment would make every archive look like a leak
    os.environ.pop(name, None)
STAMP = re.compile(r"^\d{8}T\d{6}Z(-\d+)?$")
FAKE_TOKEN = "ghp_" + "Ab3dEf6hIj9kLm2nOp5q"  # SECRET-shaped, made up


def git(cwd, *args, check=True):
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert res.returncode == 0 or not check, f"git {args} failed: {res.stderr}"
    return res


BARE = TMP / "origin.git"
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(BARE)], check=True)
subprocess.run(["git", "clone", "-q", str(BARE), str(REPO)], check=True, stdout=subprocess.PIPE)
(REPO / "README.md").write_text("init\n")
git(REPO, "add", "README.md")
git(REPO, "commit", "-q", "-m", "init")
git(REPO, "push", "-q", "origin", "HEAD:main")
git(REPO, "fetch", "-q", "origin")
BASE_SHA = git(REPO, "rev-parse", "origin/main").stdout.strip()
JOBS.mkdir(parents=True)
AREA.mkdir(parents=True)


def make_job(job_id, stage="needs-human", pr=None, commits=1):
    """A job with a worktree on its own branch off origin/main, `commits` commits on it, recorded in job.json."""
    wt, branch = AREA / job_id, f"factory/{job_id}"
    git(REPO, "worktree", "add", "-q", "-b", branch, str(wt), "origin/main")
    for i in range(commits):
        (wt / f"f{i}.txt").write_text(f"{job_id} {i}\n")
        git(wt, "add", f"f{i}.txt")
        git(wt, "commit", "-q", "-m", f"c{i}")
    d = JOBS / job_id
    d.mkdir()
    rec = {"id": job_id, "issue": 42, "title": "t", "pr": pr, "pr_url": None, "branch": branch,
           "worktree": wt.as_posix(), "stage": stage, "round": 1, "round_limit": 3, "agents": None,
           "intake": None, "reviews": {}, "gate": None, "cost_usd": 0.0, "started": "2026-12-01T00:00:00Z",
           "ended": None}
    (d / "job.json").write_text(json.dumps(rec, indent=1))
    (d / "usage.jsonl").write_text("")
    return rec, wt, d


def run(d, wt, rec):
    return archive.archive_unmerged(d, REPO, wt, rec["branch"], base="origin/main")


def land(commands):
    """Change origin/main in a scratch clone, then refresh the engine's origin/main."""
    scratch = Path(tempfile.mkdtemp(dir=TMP))
    subprocess.run(["git", "clone", "-q", str(BARE), str(scratch / "c")], check=True, stdout=subprocess.PIPE)
    for c in commands:
        git(scratch / "c", *c)
    git(scratch / "c", "push", "-q", "origin", "HEAD:main")
    git(REPO, "fetch", "-q", "origin")


def sha256(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def snapshot(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_a_squash_merged_branch_is_superseded():
    rec, wt, d = make_job("001-squash", stage="merged", pr=5, commits=2)
    git(wt, "push", "-q", "origin", rec["branch"])
    land([("merge", "-q", "--squash", f"origin/{rec['branch']}"), ("commit", "-q", "-m", "squash")])
    assert git(REPO, "rev-list", "--count", f"origin/main..{rec['branch']}").stdout.strip() == "2"
    out = run(d, wt, rec)
    m = json.loads((out / "manifest.json").read_text())
    assert m["verdict"] == "superseded" and m["version"] == 2 and m["pr"] == 5, m


def test_a_rebase_merged_branch_archives_nothing():
    rec, wt, d = make_job("002-rebase", stage="merged", pr=6, commits=2)
    git(wt, "push", "-q", "origin", rec["branch"])
    land([("commit", "-q", "--allow-empty", "-m", "base moved on"),
          ("cherry-pick", f"origin/{rec['branch']}~1", f"origin/{rec['branch']}")])
    assert git(REPO, "rev-list", "--count", f"origin/main..{rec['branch']}").stdout.strip() == "2"
    assert run(d, wt, rec) is None
    assert not (d / "archive").exists()


def test_manifest_v2_hashes_and_a_job_json_copy():
    rec, wt, d = make_job("003-v2")
    (wt / "f0.txt").write_text("dirty\n")
    (wt / "sub").mkdir()
    (wt / "sub" / "u.txt").write_text("untracked\n")
    out = run(d, wt, rec)
    m = json.loads((out / "manifest.json").read_text())
    assert m["version"] == 2 and m["verdict"] == "dirty" and (m["issue"], m["stage"]) == (42, "needs-human"), m
    assert set(m["files"]) == {"bundle.bundle", "changes.patch", "job.json", "untracked/sub/u.txt"}, m["files"]
    for rel, digest in m["files"].items():
        assert sha256(out / rel) == digest, rel
    assert (out / "job.json").read_bytes() == (d / "job.json").read_bytes()


def test_an_unchanged_retry_leaves_the_archive_alone():
    rec, wt, d = make_job("004-retry")
    out = run(d, wt, rec)
    before = snapshot(out)
    assert run(d, wt, rec) == out
    assert snapshot(out) == before and not (out / "previous").exists()


def test_a_changed_archive_moves_the_old_one_to_previous_with_a_suffix_in_the_same_second():
    rec, wt, d = make_job("005-change")
    out = run(d, wt, rec)
    first = snapshot(out)
    saved = archive._stamp
    archive._stamp = lambda: "20261210T120000Z"
    try:
        (wt / "new.txt").write_text("one\n")
        run(d, wt, rec)
        (wt / "new.txt").write_text("two\n")
        run(d, wt, rec)
    finally:
        archive._stamp = saved
    names = sorted(p.name for p in (out / "previous").iterdir())
    assert names == ["20261210T120000Z", "20261210T120000Z-1"] and all(STAMP.match(n) for n in names), names
    assert snapshot(out / "previous" / names[0]) == first
    assert (out / "previous" / names[1] / "untracked" / "new.txt").read_text() == "one\n"
    assert (out / "untracked" / "new.txt").read_text() == "two\n"


def test_leftovers_without_a_manifest_count_as_different():
    rec, wt, d = make_job("006-leftover")
    (d / "archive").mkdir()
    (d / "archive" / "stale.bin").write_bytes(b"from a crash")
    out = run(d, wt, rec)
    (prev,) = (out / "previous").iterdir()
    assert STAMP.match(prev.name) and (prev / "stale.bin").read_bytes() == b"from a crash"
    assert (out / "manifest.json").exists() and not (out / "stale.bin").exists()


def refused(d, wt, rec, token):
    try:
        run(d, wt, rec)
    except RuntimeError as e:
        assert str(e) == "archive holds a likely secret" and token not in str(e), e
    else:
        raise AssertionError("the secret was archived")
    assert not [p for p in d.iterdir() if p.name.startswith(".archive-")]


def test_an_untracked_token_is_refused_and_nothing_moves():
    rec, wt, d = make_job("007-untracked")
    out = run(d, wt, rec)
    before = snapshot(out)
    (wt / "creds.txt").write_bytes(b"\x00\xff binary " + FAKE_TOKEN.encode() + b"\n")
    refused(d, wt, rec, FAKE_TOKEN)
    assert snapshot(out) == before and not (out / "previous").exists()


def test_an_env_token_in_the_patch_is_refused():
    rec, wt, d = make_job("008-env")
    value = "plain-value-no-pattern-1234"
    assert not archive.SECRET.search(value)
    (wt / "f0.txt").write_text(f"token={value}\n")
    os.environ["GH_TOKEN"] = value
    try:
        refused(d, wt, rec, value)
    finally:
        del os.environ["GH_TOKEN"]
    assert not (d / "archive").exists()


def test_a_linked_archive_lock_is_refused_and_its_target_kept():
    rec, wt, d = make_job("009-lock")
    target = TMP / "precious.txt"
    target.write_text("keep me\n")
    try:
        os.symlink(target, d / "archive.lock")
    except OSError:
        print("skip: no symlinks here")
        return
    try:
        run(d, wt, rec)
        raise AssertionError("a linked archive.lock was used")
    except ValueError as e:
        assert "archive.lock" in str(e), e
    assert target.read_text() == "keep me\n" and not (d / "archive").exists()


def test_job_shares_the_secret_pattern():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("job", str(BIN / "job"))
    job = importlib.util.module_from_spec(importlib.util.spec_from_loader("job", loader))
    loader.exec_module(job)
    assert job.SECRET is archive.SECRET and job.SECRET_ENV is archive.SECRET_ENV


def test_a_retried_reject_after_a_bad_sha_records_one_disposition():
    rec, wt, d = make_job("010-retry", pr=11)
    head = git(wt, "rev-parse", "HEAD").stdout.strip()
    job = lambda *a: subprocess.run([sys.executable, str(BIN / "job"), *a], input="r", capture_output=True, text=True)
    res = job("reject", rec["id"], "--disposition", "archived", "--sha", BASE_SHA)
    assert res.returncode != 0 and (d / "archive" / "manifest.json").exists(), res.stderr
    res = job("reject", rec["id"], "--disposition", "archived", "--sha", head)
    assert res.returncode == 0, res.stdout + res.stderr
    rows = [json.loads(x) for x in (JOBS / "events.jsonl").read_text().splitlines()]
    assert len([r for r in rows if r.get("job") == rec["id"] and r.get("type") == "disposition"]) == 1


def test_summary_prints_refused_cleanups_and_archive_use():
    kept, kept_wt, _ = make_job("011-kept", commits=0)
    gone, gone_wt, _ = make_job("012-gone", commits=0)
    git(REPO, "worktree", "remove", "--force", str(gone_wt))
    with (JOBS / "events.jsonl").open("a") as f:
        for j in (kept, gone):
            f.write(json.dumps({"type": "cleanup", "job": j["id"], "result": "refused", "why": "archive failed:\n  x"}))
            f.write("\nnot json\n")
    try:
        os.symlink(TMP / "origin.git", JOBS / "011-kept" / "archive", target_is_directory=True)
    except OSError:
        pass  # no symlinks here: the skip is not tested
    GH_CALLS.write_text("")
    res = subprocess.run([sys.executable, str(BIN / "job"), "summary"], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    lines = res.stdout.splitlines()
    assert "cleanup refused: 011-kept archive failed: x" in lines, res.stdout
    assert not [x for x in lines if x.startswith("cleanup refused: 012-gone")], res.stdout
    n = sum(1 for p in JOBS.iterdir() if (p / "archive").is_dir() and not archive._link(p / "archive"))
    size = sum(f.stat().st_size for p in JOBS.iterdir() if (p / "archive").is_dir() and not archive._link(p / "archive")
               for f in (p / "archive").rglob("*") if f.is_file())
    assert lines[-1] == f"archives: {n} jobs, {size / 1048576:.1f} MB" and n > 0, (lines[-1], n, size)
    assert GH_CALLS.read_text() == "", GH_CALLS.read_text()  # no gh call


def test_a_merge_commit_with_its_own_edits_is_not_landed():
    rec, wt, d = make_job("013-evil-merge", commits=1)
    side = f"{rec['branch']}-side"
    git(wt, "branch", side, "HEAD~1")
    side_wt = AREA / "013-side"
    git(REPO, "worktree", "add", "-q", str(side_wt), side)
    (side_wt / "side.txt").write_text("side\n")
    git(side_wt, "add", "side.txt")
    git(side_wt, "commit", "-q", "-m", "side")
    git(wt, "push", "-q", "origin", rec["branch"], side)
    land([("commit", "-q", "--allow-empty", "-m", "base moved on"),  # else a same-second pick is the same sha
          ("cherry-pick", f"origin/{rec['branch']}", f"origin/{side}")])  # both plain commits land by rebase
    git(wt, "merge", "-q", "--no-ff", "--no-commit", side)
    (wt / "only-in-merge.txt").write_text("work\n")  # this work exists only in the merge commit
    git(wt, "add", "only-in-merge.txt")
    git(wt, "commit", "-q", "-m", "merge side with extra work")
    assert len(git(REPO, "cherry", "origin/main", rec["branch"]).stdout.splitlines()) == 2
    out = run(d, wt, rec)
    assert out is not None, "the merge commit's work was counted as landed"
    m = json.loads((out / "manifest.json").read_text())
    assert m["verdict"] == "unmerged" and m["unmerged_commits"] == 3, m


def test_a_corrupt_old_bundle_with_a_good_header_is_replaced():
    rec, wt, d = make_job("014-corrupt")
    out = run(d, wt, rec)
    m = json.loads((out / "manifest.json").read_text())
    for k in ("version", "files"):  # a version 1 manifest: no digests to catch it, only `git bundle verify`
        del m[k]
    (out / "manifest.json").write_text(json.dumps(m))
    data = (out / "bundle.bundle").read_bytes()
    cut = data.index(b"\n\n") + 2 + 12  # header kept, pack truncated
    (out / "bundle.bundle").write_bytes(data[:cut])
    assert run(d, wt, rec) == out
    (prev,) = (out / "previous").iterdir()
    assert (prev / "bundle.bundle").read_bytes() == data[:cut]
    assert git(REPO, "bundle", "verify", "-q", str(out / "bundle.bundle"), check=False).returncode == 0
    good = (out / "bundle.bundle").read_bytes()
    (out / "bundle.bundle").write_bytes(good[:good.index(b"\n\n") + 14])  # version 2: its digest no longer matches
    run(d, wt, rec)
    assert len(list((out / "previous").iterdir())) == 2
    assert git(REPO, "bundle", "verify", "-q", str(out / "bundle.bundle"), check=False).returncode == 0


def test_a_sparse_tar_member_is_refused_quickly():
    import io
    import tarfile
    import time
    d = JOBS / "015-sparse"
    d.mkdir()
    tmp = Path(tempfile.mkdtemp(dir=d))
    with tarfile.open(tmp / "untracked.tar", "w", format=tarfile.PAX_FORMAT) as tf:
        ti = tarfile.TarInfo("big.bin")
        ti.pax_headers = {"GNU.sparse.map": "0,0", "GNU.sparse.size": str(10**15)}
        tf.addfile(ti, io.BytesIO(b""))
    t0 = time.monotonic()
    try:
        archive._store(d / "archive", tmp, {"head_sha": "", "status": [], "untracked": []}, None, REPO)
        raise AssertionError("a sparse member was scanned")
    except RuntimeError as e:
        assert "sparse" in str(e), e
    assert time.monotonic() - t0 < 10 and not (d / "archive").exists()


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn()
                print(f"ok  {name}")
        print("all passed")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
