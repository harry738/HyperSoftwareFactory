"""`factory archive <project> rm <job> [<approval>] [--lost-work]` (RM-109, slice 6): approval-bound archive removal.

Run from anywhere: python factory/test_archive_rm.py
Hand-written archive folders in a throwaway FACTORY_HOME: no git, network, gh or model calls.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import archive  # noqa: E402

HOME = Path(tempfile.mkdtemp(prefix="factory-archive-rm-test-")) / "home"


def project(name):
    (HOME / "projects" / name).mkdir(parents=True, exist_ok=True)
    (HOME / "projects" / name / "config.json").write_text(json.dumps({"repo": "your-org/project-alpha"}))
    return HOME / "work" / name / "jobs"


def make_job(jobs, job, verdicts, issue=7):
    """jobs/<job>/ with job.json, archive.lock and archive/: verdicts[0] for archive/, the rest for previous/ copies.
    A verdict of ... writes a version 1 manifest with no verdict key."""
    jd = jobs / job
    a = jd / "archive"
    a.mkdir(parents=True)
    (jd / "job.json").write_text(json.dumps({"id": job, "issue": issue}))
    (jd / "archive.lock").write_text("")
    for i, v in enumerate(verdicts):
        copy = a if i == 0 else a / "previous" / f"20261201T00000{i}Z"
        copy.mkdir(parents=True, exist_ok=True)
        (copy / "changes.patch").write_text(f"patch {i}\n")
        (copy / "manifest.json").write_text(json.dumps({"job": job} if v is ... else {"version": 2, "verdict": v}))
    return jd


def factory(*args):
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_POLICY"}
    env.update(FACTORY_HOME=str(HOME), PYTHONUTF8="1")
    return subprocess.run([sys.executable, str(BIN / "factory"), *args], env=env, capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL)


def rows(jobs):
    f = jobs / "events.jsonl"
    return [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def approval_of(res):
    m = re.search(r"^factory archive \S+ rm \S+ ([0-9a-f]{16})$", res.stdout, re.M)
    assert res.returncode == 0 and m, res.stdout + res.stderr
    return m.group(1)


def test_preview_shows_the_approval_and_deletes_nothing():
    jobs = project("alpha")
    jd = make_job(jobs, "001-preview", ["superseded", "superseded"])
    res = factory("archive", "alpha", "rm", "001-preview")
    approval_of(res)
    assert "job 001-preview" in res.stdout and '"previous/20261201T000001Z"  "superseded"' in res.stdout, res.stdout
    assert "MB" in res.stdout and "lost work" not in res.stdout, res.stdout
    make_job(jobs, "002-escape", [chr(27) + "[2Jsuperseded"])  # archive text must not reach the terminal raw
    res = factory("archive", "alpha", "rm", "002-escape")
    assert chr(27) not in res.stdout and r'"\u001b[2Jsuperseded"' in res.stdout, res.stdout
    assert (jd / "archive" / "manifest.json").exists() and not any(r.get("type") == "archive-rm" for r in rows(jobs))


def test_superseded_archive_is_removed_with_its_approval():
    jobs = project("alpha")
    jd = make_job(jobs, "002-gone", ["superseded", "superseded"], issue=42)
    before = len(rows(jobs))
    res = factory("archive", "alpha", "rm", "002-gone", approval_of(factory("archive", "alpha", "rm", "002-gone")))
    assert res.returncode == 0, res.stdout + res.stderr
    assert not os.path.lexists(jd / "archive") and (jd / "job.json").exists() and (jd / "archive.lock").exists()
    new = rows(jobs)[before:]
    assert [r.get("approval") or r.get("type") for r in new] == ["archive-rm", "archive-rm"], new
    assert new[0]["ok"] is True and new[0]["target"] == "alpha/002-gone", new
    rm = new[1]
    assert rm["result"] == "removed" and rm["issue"] == 42 and rm["policy_id"] is None and rm["bytes"] > 0, rm
    assert rm["verdicts"] == {".": "superseded", "previous/20261201T000001Z": "superseded"}, rm


def test_lost_work_needs_the_flag():
    jobs = project("alpha")
    for job, verdicts in [("003-unmerged", ["superseded", "unmerged"]), ("004-v1", [...]),
                          ("005-landed", ["landed"]), ("006-number", [5])]:
        jd = make_job(jobs, job, verdicts)
        preview = factory("archive", "alpha", "rm", job)
        given = approval_of(preview)
        assert "holds lost work: add --lost-work to remove it" in preview.stdout, preview.stdout
        before = len(rows(jobs))
        res = factory("archive", "alpha", "rm", job, given)
        assert res.returncode != 0 and "add --lost-work" in res.stderr, (job, res.stdout, res.stderr)
        assert (jd / "archive").is_dir() and rows(jobs)[before:] == [], job
        res = factory("archive", "alpha", "rm", job, given, "--lost-work")
        assert res.returncode == 0 and not os.path.lexists(jd / "archive"), (job, res.stdout, res.stderr)
        assert rows(jobs)[-1]["type"] == "archive-rm" and rows(jobs)[-1]["result"] == "removed", job


def test_stale_approval_is_refused():
    jobs = project("alpha")
    jd = make_job(jobs, "007-stale", ["superseded", "superseded"])
    given = approval_of(factory("archive", "alpha", "rm", "007-stale"))
    (jd / "archive" / "previous" / "20261201T000001Z" / "changes.patch").write_text("changed\n")
    res = factory("archive", "alpha", "rm", "007-stale", given)
    assert res.returncode != 0 and f"not what approval {given} was for" in res.stderr, res.stdout + res.stderr
    last = rows(jobs)[-1]
    assert last.get("approval") == "archive-rm" and last["ok"] is False, last
    assert (jd / "archive" / "manifest.json").exists()


def test_cross_project_replay_is_refused():
    a, b = project("alpha"), project("beta")
    make_job(a, "008-same", ["superseded"])
    jb = make_job(b, "008-same", ["superseded"])
    given = approval_of(factory("archive", "alpha", "rm", "008-same"))
    res = factory("archive", "beta", "rm", "008-same", given)
    assert res.returncode != 0 and "not what approval" in res.stderr, res.stdout + res.stderr
    assert (jb / "archive" / "manifest.json").exists() and (a / "008-same" / "archive").is_dir()
    assert not any(r.get("type") == "archive-rm" for r in rows(b))


def link_dir(target, link):
    """A folder link, or False where the OS cannot make one (a junction on Windows without symlink rights)."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return True
    except (ImportError, OSError):
        return False


def test_links_are_refused():
    jobs = project("alpha")
    outside = HOME / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep\n")
    jd = make_job(jobs, "009-filelink", ["superseded"])
    try:
        os.symlink(outside / "keep.txt", jd / "archive" / "evil.txt")
    except (OSError, NotImplementedError):  # Windows without symlink rights: a junction inside archive/ instead
        evil = jd / "archive" / "previous" / "evil"
        evil.parent.mkdir()
        if not link_dir(outside, evil):
            print("skip: this OS cannot make a link inside archive/")
        else:
            res = factory("archive", "alpha", "rm", "009-filelink")
            assert res.returncode != 0 and "archive holds a link at" in res.stderr and "evil" in res.stderr, res.stderr
            assert (jd / "archive" / "manifest.json").exists() and (outside / "keep.txt").read_text() == "keep\n"
    else:
        res = factory("archive", "alpha", "rm", "009-filelink")
        assert res.returncode != 0 and "archive holds a link at" in res.stderr and "evil.txt" in res.stderr, res.stderr
        assert (jd / "archive" / "manifest.json").exists() and (outside / "keep.txt").read_text() == "keep\n"
    jd = jobs / "010-dirlink"
    jd.mkdir()
    (outside / "manifest.json").write_text(json.dumps({"verdict": "superseded"}))
    if not link_dir(outside, jd / "archive"):
        print("skip: this OS cannot make a folder link")
        return
    shown = archive.removal  # the approval cannot even be computed: removal raises first
    try:
        shown(jd)
        raise AssertionError("removal followed a link")
    except ValueError as e:
        assert "archive holds a link at" in str(e), e
    for args in [("010-dirlink",), ("010-dirlink", "0123456789abcdef", "--lost-work")]:
        res = factory("archive", "alpha", "rm", *args)
        assert res.returncode != 0 and "archive holds a link at" in res.stderr and "010-dirlink" in res.stderr, \
            res.stderr
    assert sorted(p.name for p in outside.iterdir()) == ["keep.txt", "manifest.json"]
    assert not (jd / "archive.lock").exists() and not (outside / "archive.lock").exists()


def test_bad_job_names_are_refused():
    jobs = project("alpha")
    make_job(jobs, "011-kept", ["superseded"])
    # A real archive where "../x" points, so only the allowlist can refuse it (not a missing archive).
    make_job(jobs.parent, "x", ["superseded"])
    for job in [".", "", "../x", "-x", "a/b", "a\\b", "C:x", "x:stream", "x."]:
        res = factory("archive", "alpha", "rm", job)
        refused = res.returncode != 0 and res.stdout == "" and "not a job name" in res.stderr
        assert refused, (job, res.stdout, res.stderr)
    res = factory("archive", "alpha", "rm", "../x", "0123456789abcdef", "--lost-work")
    assert res.returncode != 0 and "not a job name" in res.stderr, res.stdout + res.stderr
    assert (jobs.parent / "x" / "archive" / "manifest.json").exists()
    res = factory("archive", "alpha", "rm", "012-none")
    assert res.returncode != 0 and "no archive for 012-none" in res.stderr, res.stderr
    for args in [("archive", "nope", "rm", "011-kept"), ("archive", "alpha", "rm"), ("archive", "alpha", "ls", "x"),
                 ("archive", "alpha", "rm", "011-kept", "h", "x"), ("archive", "alpha", "rm", "011-kept",
                                                                   "--lost-work", "--lost-work")]:
        res = factory(*args)
        assert res.returncode != 0 and res.stdout == "", (args, res.stdout, res.stderr)
    assert (jobs / "011-kept" / "archive" / "manifest.json").exists()


def test_removal_waits_for_archive_lock():
    jobs = project("alpha")
    jd = make_job(jobs, "013-locked", ["superseded"])
    given = approval_of(factory("archive", "alpha", "rm", "013-locked"))
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_POLICY"}
    env.update(FACTORY_HOME=str(HOME), PYTHONUTF8="1")
    with archive._locked(jd):
        p = subprocess.Popen([sys.executable, str(BIN / "factory"), "archive", "alpha", "rm", "013-locked", given],
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             stdin=subprocess.DEVNULL)
        time.sleep(3)
        assert p.poll() is None and (jd / "archive" / "manifest.json").exists(), p.communicate()
    out, err = p.communicate(timeout=60)
    assert p.returncode == 0 and not os.path.lexists(jd / "archive"), out + err


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
