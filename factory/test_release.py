"""Release records (RM-062, slice 2): `release open` writes one record per commit on the base, however often it is asked,
only the moves in the design's table are allowed, and a write that dies half way leaves the last good record. A real git
origin and a stand-in for `gh`. The other test_release_*.py files use the fixture here.

Run from anywhere: python factory/test_release.py
"""

import functools
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from testgit import run_git

BIN = Path(__file__).resolve().parent / "bin"
FAKE_GH = r'''
import json, sys, time
from pathlib import Path
here, a = Path(__file__).parent, sys.argv[1:]
s = json.loads((here / "gh.json").read_text())
with (here / "gh.log").open("a") as f:
    f.write(json.dumps(a) + "\n")
if s["hang"]:
    time.sleep(60)
if a[:2] == ["api", "user"]:
    if "user" in s["down"]:
        sys.exit("gh: HTTP 502")
    print("octo-operator")
elif a[0] == "api":
    path = a[1].removeprefix("repos/{owner}/{repo}/").split("/")
    if path[0] in s["down"]:
        sys.exit("gh: HTTP 502")
    if path[0] == "commits":
        print(json.dumps([p for p in s["pulls"] if path[1] in p["shas"]]))
    else:
        print(json.dumps(next(p for p in s["pulls"] if str(p["number"]) == path[1])))
elif a[:2] == ["pr", "list"]:
    print(json.dumps(s["open"]))
elif a[:2] == ["pr", "create"]:
    if "create" in s["down"]:
        sys.exit("gh: HTTP 502")
    made = [x for x in (here / "gh.log").read_text().splitlines() if json.loads(x)[:2] == a[:2]]
    print(f"https://example.test/your-org/project-alpha/pull/{99 + (len(made) - 1 if s['count'] else 0)}")
else:
    sys.exit("fake gh: unhandled " + " ".join(a))
'''


def load():
    """factory/bin/release as a module. Importing it does nothing but define things."""
    sys.path.insert(0, str(BIN))
    loader = importlib.machinery.SourceFileLoader("release", str(BIN / "release"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("release", loader))
    loader.exec_module(module)
    return module


def patient(fn, *args, **kwargs):
    """fn's result, asked again when Windows kept a file from git: something can hold one git just made open for a
    moment (RM-006). Any other failure is raised."""
    for tries_left in (3, 2, 1, 0):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            if not (tries_left and re.search("Permission denied|unable to write", str(e))):
                raise
            time.sleep(0.5)


def fixture_git(*args, cwd=None):
    """A git call that sets up a test, never one the tests judge."""
    return patient(run_git, ["git", *args], cwd=cwd).stdout.strip()


@functools.cache
def template():
    """A bare origin and its clone, whose `main` has one commit. Made once per process and copied for each test:
    starting git is slow on Windows. (the folder, which goes when the process ends, and the commit)"""
    made = tempfile.TemporaryDirectory(prefix="factory-release-test-")
    origin, repo = Path(made.name) / "origin.git", Path(made.name) / "repo"
    fixture_git("init", "-q", "--bare", "-b", "main", origin)
    fixture_git("clone", "-q", origin, repo)
    fixture_git("checkout", "-q", "-B", "main", cwd=repo)
    (repo / "a.txt").write_text("a.txt\n", encoding="utf-8")
    fixture_git("add", "a.txt", cwd=repo)
    fixture_git("commit", "-q", "-m", "change a.txt", cwd=repo)
    fixture_git("push", "-q", "-u", "origin", "main", cwd=repo)
    return made, fixture_git("rev-parse", "HEAD", cwd=repo)


@contextmanager
def factory():
    """A project whose base `main` has one commit, pushed. Yields its folders and helpers."""
    with tempfile.TemporaryDirectory(prefix="factory-release-test-") as t:
        tmp = Path(t)
        home, conf, work = tmp / "home", tmp / "home" / "projects" / "demo", tmp / "home" / "work" / "demo"
        conf.mkdir(parents=True)
        (conf / "config.json").write_text((BIN.parent / "config.json").read_text(encoding="utf-8"), encoding="utf-8")
        (work / "jobs").mkdir(parents=True)
        (tmp / "gh.py").write_text(FAKE_GH, encoding="utf-8")
        os.environ.update(FACTORY_HOME=str(home), FACTORY_PROJECT="demo",
                          FACTORY_GH=f'"{sys.executable}" "{tmp / "gh.py"}"', GIT_AUTHOR_NAME="t",
                          GIT_COMMITTER_NAME="t", GIT_AUTHOR_EMAIL="t@example.test",
                          GIT_COMMITTER_EMAIL="t@example.test")
        repo, origin = work / "repo", tmp / "origin.git"
        made, first = template()
        shutil.copytree(Path(made.name) / "origin.git", origin)
        shutil.copytree(Path(made.name) / "repo", repo)
        fixture_git("remote", "set-url", "origin", origin, cwd=repo)

        def git(*args, cwd=repo):
            return fixture_git(*args, cwd=cwd)

        def commit(name, text=None):
            """Commit a file on the current branch. Its sha."""
            (repo / name).write_text(text or name + "\n", encoding="utf-8")
            git("add", name)
            git("commit", "-q", "-m", f"change {name}")
            return git("rev-parse", "HEAD")

        def github(**state):
            """What the stand-in `gh` knows: pulls, open (what `pr list` prints), down (what fails), hang, and count:
            whether each pull request it makes gets the next number from 99 on, not 99."""
            (tmp / "gh.json").write_text(json.dumps({"pulls": [], "open": [], "down": [], "hang": False, "count": False,
                                                     **state}))

        def calls():
            log = tmp / "gh.log"
            return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

        github()
        yield SimpleNamespace(tmp=tmp, home=home, repo=repo, origin=origin, jobs=work / "jobs", first=first,
                              folder=work / "releases", git=git, commit=commit, github=github, calls=calls)


def pull(number, *shas, title="Add dark mode", commits=1, base="main", merged="2026-12-06T02:00:00Z"):
    """A merged pull request as GitHub's API lists it. Its last sha is the one its merge left on the base."""
    return {"number": number, "title": title, "commits": commits, "merged_at": merged, "base": {"ref": base},
            "merge_commit_sha": shas[-1], "shas": list(shas)}


def process(*args):
    return subprocess.run([sys.executable, str(BIN / "release"), *args], capture_output=True, text=True, timeout=120)


def cli(*args, stdin=""):
    """The same command in this process: starting one per call is slow on Windows."""
    out, err, code = io.StringIO(), io.StringIO(), 0
    with redirect_stdout(out), redirect_stderr(err), swapped(sys, stdin=io.StringIO(stdin)):
        try:
            load().main(list(args))
        except SystemExit as e:
            code = e.code
    return SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())


def record(f, sha):
    return next(f.folder.glob(f"*-{sha[:12]}/release.json"))


def rows(f):
    """The rows of releases.jsonl that are about a release: a start of the watch leaves one that is not."""
    path = f.folder / "releases.jsonl"
    found = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return [x for x in found if x["release"]]


def refused(fn, *args, **kwargs):
    """The message fn is refused with; fails when it goes through."""
    try:
        fn(*args, **kwargs)
    except Exception as e:
        assert type(e).__name__ == "Refused", repr(e)
        return str(e)
    raise AssertionError(f"{fn.__name__} was not refused")


@contextmanager
def swapped(module, **stand_ins):
    """The module with these names replaced, and put back after."""
    real = {name: getattr(module, name) for name in stand_ins}
    vars(module).update(stand_ins)
    try:
        yield real
    finally:
        vars(module).update(real)


@contextmanager
def no_answer(release, *words, nth=1, code=124):
    """The nth command starting with these words is not run and ends with this code, 124 for one that had no answer in
    time. Yields the commands that matched."""
    asked, real = [], release.call

    def call(cmd, cwd):
        if tuple(cmd[:len(words)]) == words:
            asked.append(cmd)
            if len(asked) == nth:
                return subprocess.CompletedProcess(cmd, code, "", "no answer within 60 seconds")
        return real(cmd, cwd)

    with swapped(release, call=call):
        yield asked


def disk_full(release, *names):
    """A stand-in for release.write that has no room for the files of these names."""
    real = release.write

    def write(path, data):
        if path.name in names:
            raise OSError("disk full")
        real(path, data)

    return write


def test_opening_a_commit_twice_writes_one_release():
    with factory() as f:
        f.github(pulls=[pull(7, f.first)])
        (f.jobs / "004-dark-mode").mkdir()
        (f.jobs / "004-dark-mode" / "job.json").write_text(json.dumps({"id": "004-dark-mode", "pr": 7}))
        res = process("open", f.first)
        assert res.returncode == 0, res.stdout + res.stderr
        path = record(f, f.first)
        r, written = json.loads(path.read_text()), path.read_bytes()
        assert r["id"] == path.parent.name and r["id"] in res.stdout, (r, res.stdout)
        assert (r["schema_version"], r["kind"], r["merge_sha"], r["base"], r["state"]) == (
            1, "release", f.first, "main", "watching-ci"), r
        assert (r["pr"], r["job"], r["revert_pr"], r["reason"]) == (7, "004-dark-mode", None, None), r
        assert set(r) == {"schema_version", "id", "kind", "merge_sha", "pr", "job", "base", "state", "env",
                          "dispatched_at", "artifact", "previous", "deadline", "health", "infra_since", "revert_pr",
                          "reason", "policy_id", "hsf", "opened", "updated"}, r  # the design's schema_version 1
        assert set(rows(f)[0]) == {"at", "release", "kind", "job", "pr", "from", "to", "env", "merge_sha", "artifact",
                                   "reason", "policy_id", "hsf"}, rows(f)
        assert (rows(f)[0]["from"], rows(f)[0]["to"], rows(f)[0]["release"]) == (None, "watching-ci", r["id"])
        again = cli("open", f.first)
        assert again.returncode == 0 and r["id"] in again.stdout, again.stdout + again.stderr
        assert len(list(f.folder.glob("*/release.json"))) == 1 and path.read_bytes() == written and len(rows(f)) == 1


def test_opens_at_the_same_moment_write_one_release():
    with factory() as f:
        cmd = [sys.executable, str(BIN / "release"), "open", f.first]
        running = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for _ in range(3)]
        outs = [p.communicate(timeout=120)[0] for p in running]
        assert [p.returncode for p in running] == [0, 0, 0], outs
        assert len(list(f.folder.glob("*/release.json"))) == 1 and len(rows(f)) == 1, outs


def test_a_commit_github_cannot_place_still_opens():
    with factory() as f:
        for state in ({"down": ["commits"]}, {}, {"pulls": [pull(7, f.first, base="other")]},
                      {"pulls": [pull(7, f.first, merged=None)]}, {"pulls": [pull(7, f.first), pull(8, f.first)]}):
            sha = f.commit("b.txt", json.dumps(state) + "\n")
            f.git("push", "-q", "origin", "main")
            f.github(**json.loads(json.dumps(state).replace(f.first, sha)))
            res = cli("open", sha)
            assert res.returncode == 0, res.stdout + res.stderr
            r = json.loads(record(f, sha).read_text())
            assert (r["pr"], r["job"]) == (None, None), (state, r)


def test_a_gh_that_cannot_be_started_is_no_answer():
    with factory() as f:
        os.environ["FACTORY_GH"] = "gh-that-is-not-installed"
        res = process("open", f.first)
        assert res.returncode == 0, res.stdout + res.stderr
        assert json.loads(record(f, f.first).read_text())["pr"] is None and not (f.folder / "hold.json").exists()


def test_an_answer_from_github_in_another_shape_names_no_pull_request():
    release = load()
    with factory() as f:
        p, good = release.project(), pull(7, f.first)
        for answer, found in ((json.dumps([good]), (7, None)), (json.dumps([{**good, "base": "main"}]), (None, None)),
                              (json.dumps([{**good, "base": ["main"]}]), (None, None)),
                              (json.dumps([{**good, "number": True}]), (None, None)),
                              (json.dumps([{**good, "number": "7"}]), (None, None)), ("[7]", (None, None)),
                              (json.dumps([{**good, "number": 0}]), (None, None)),
                              (json.dumps([{**good, "number": -3}]), (None, None)),
                              ("{}", (None, None)), ("null", (None, None)), ("", (None, None)),
                              ("[" * 200_000, (None, None))):
            with swapped(release, gh=lambda p, *args: answer):
                assert release.origin_of(p, f.first) == found, answer[:200]


def test_only_a_job_that_names_the_pull_request_by_its_number_is_its_job():
    release = load()
    with factory() as f:
        p = release.project()
        for name, pr in (("001-a", True), ("002-b", 1.0), ("003-c", "1"), ("004-d", None)):
            (f.jobs / name).mkdir()
            (f.jobs / name / "job.json").write_text(json.dumps({"id": name, "pr": pr}))
        assert release.job_of(p, 1) is None
        (f.jobs / "004-d" / "job.json").write_text(json.dumps({"id": "004-d", "pr": 1}))
        assert release.job_of(p, 1) == "004-d"


def test_only_a_full_sha_on_the_base_opens():
    with factory() as f:
        f.git("tag", "-a", "v1", "-m", "x", f.first)
        f.git("checkout", "-q", "-b", "side")
        merged = f.commit("merged.txt")
        f.git("checkout", "-q", "main")
        f.git("merge", "-q", "--no-ff", "-m", "Merge pull request", "side")
        f.git("push", "-q", "origin", "main")
        f.git("checkout", "-q", "side")
        side = f.commit("side.txt")
        f.git("checkout", "-q", "main")
        hold = f.folder / "hold.json"
        for bad in (f.first[:12], f.first.upper(), "main", "HEAD", f.first + "\n", "--help" + "0" * 34):
            res = cli("open", bad)
            assert res.returncode == 1 and res.stderr.startswith("release: "), (bad, res.stdout, res.stderr)
            assert not hold.exists(), (bad, "what is no sha names no commit that could not be opened")
        # design 4.6: a sha that is not on the base is an open that failed, which holds everything for a person
        for bad in ("0" * 40, side, f.git("rev-parse", "v1"), merged):  # v1: a tag's own sha; merged: inside a merge
            res = cli("open", bad)
            assert res.returncode == 1 and res.stderr.startswith("release: "), (bad, res.stdout, res.stderr)
            held = json.loads(hold.read_text())
            assert (held["why"], held["operator_only"]) == ("open-failed", True) and bad in held["reason"], held
            hold.unlink()
        assert not list(f.folder.glob("*/release.json")) and not rows(f)
        f.git("update-ref", "-d", "refs/remotes/origin/main")
        assert cli("open", side).returncode == 1 and not hold.exists(), "a base git can't read says nothing about a sha"
        for bad in (["open"], ["open", f.first, "x"], ["advance", "x", "healthy"], ["start"], ["step"]):
            assert cli(*bad).returncode == 1, bad


def test_a_commit_that_is_not_fetched_yet_opens_and_holds_nothing():
    release = load()
    with factory() as f:
        f.git("clone", "-q", f.origin, f.tmp / "other")
        (f.tmp / "other" / "z.txt").write_text("z\n", encoding="utf-8")
        f.git("add", "z.txt", cwd=f.tmp / "other")
        f.git("commit", "-q", "-m", "merged on GitHub", cwd=f.tmp / "other")
        f.git("push", "-q", "origin", "HEAD:main", cwd=f.tmp / "other")
        sha, hold = f.git("rev-parse", "HEAD", cwd=f.tmp / "other"), f.folder / "hold.json"
        with no_answer(release, "git", "fetch"):
            assert "git fetch" in refused(release.open_release, release.project(), sha)
        assert not hold.exists() and not rows(f), "a base that can't be fetched says nothing about a sha"
        res = cli("open", sha)
        assert res.returncode == 0 and not hold.exists(), res.stderr
        assert json.loads(record(f, sha).read_text())["merge_sha"] == sha


def test_an_open_that_cannot_be_written_is_held_for_a_person():
    release = load()
    with factory() as f:
        p = release.project()
        with swapped(release, write=disk_full(release, "release.json")):
            assert "disk full" in refused(release.cmd_open, p, f.first)
        held = json.loads((f.folder / "hold.json").read_text())
        assert (held["why"], held["operator_only"]) == ("open-failed", True) and f.first in held["reason"], held


ALLOWED = {
    "watching-ci": {"watched", "deploying-staging", "ci-red", "superseded"},
    "deploying-staging": {"verifying-staging", "rolling-back", "abandoned"},
    "deploying-canary": {"verifying-canary", "rolling-back", "abandoned"},
    "verifying-staging": {"deploying-canary", "healthy", "rolling-back"},
    "verifying-canary": {"healthy", "rolling-back"},
    "rolling-back": {"rolled-back", "rollback-failed"},
    "ci-red": {"reverted", "abandoned"},
}
TERMINAL = {"watched", "superseded", "healthy", "rolled-back", "rollback-failed", "reverted", "abandoned", "rehearsed",
            "rehearsal-failed"}


def test_only_the_moves_in_the_table_are_allowed():
    release = load()
    assert release.TRANSITIONS == ALLOWED and release.TERMINAL == TERMINAL
    with factory() as f:
        p = release.project()
        r = release.open_release(p, f.first)
        path = record(f, f.first)
        for state in [*ALLOWED, *TERMINAL]:
            release.write(path, {**r, "state": state})
            before = path.read_bytes()
            for to in {*ALLOWED, *TERMINAL, "deployed"} - ALLOWED.get(state, set()):
                why = refused(release.advance, p, release.releases(p)[0], to)
                assert state in why and to in why, why
                assert path.read_bytes() == before and len(rows(f)) == 1, (state, to)
        release.write(path, r)
        moved = release.advance(p, r, "ci-red", reason="ci: tests failure")
        assert json.loads(path.read_text()) == moved and (moved["state"], moved["reason"]) == ("ci-red", "ci: tests failure")
        assert (rows(f)[-1]["from"], rows(f)[-1]["to"], rows(f)[-1]["reason"]) == ("watching-ci", "ci-red", "ci: tests failure")


def test_a_write_that_dies_half_way_leaves_the_last_good_record():
    release = load()
    with factory() as f:
        p = release.project()
        r = release.open_release(p, f.first)
        path = record(f, f.first)
        before, real = path.read_bytes(), Path.replace

        def dies(self, target):
            self.write_text('{"id": "half')
            raise KeyboardInterrupt

        Path.replace = dies
        try:
            release.advance(p, r, "watched")
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError("the write went through")
        finally:
            Path.replace = real
        assert path.read_bytes() == before and len(rows(f)) == 1
        assert [x["state"] for x in release.releases(p)] == ["watching-ci"] and cli("status").returncode == 0
        assert release.advance(p, release.releases(p)[0], "watched")["state"] == "watched"


def test_a_change_that_cannot_be_logged_does_not_happen():
    release = load()
    with factory() as f:
        p = release.project()
        r = release.open_release(p, f.first)
        before = record(f, f.first).read_bytes()
        (f.home / "config.json").write_text("{")  # the row could not say which policy the change was made under
        assert "config.json" in refused(release.advance, p, r, "watched")
        assert record(f, f.first).read_bytes() == before and len(rows(f)) == 1
        (f.home / "config.json").unlink()
        log = f.folder / "releases.jsonl"
        kept = log.read_bytes()
        log.unlink()
        log.mkdir()  # nothing can be appended to it
        try:
            release.advance(p, r, "watched")
        except OSError:
            pass
        else:
            raise AssertionError("the change went through")
        assert record(f, f.first).read_bytes() == before
        second = f.commit("b.txt")
        f.git("push", "-q", "origin", "main")
        assert "releases.jsonl" in refused(release.open_release, p, second)
        assert len(release.releases(p)) == 1, "no release without the row that says it was opened"
        log.rmdir()
        log.write_bytes(kept)
        release.advance(p, r, "watched")
        release.open_release(p, second)
        assert [(x["merge_sha"], x["from"], x["to"]) for x in rows(f)] == [
            (f.first, None, "watching-ci"), (f.first, "watching-ci", "watched"), (second, None, "watching-ci")]


def test_an_open_that_died_before_its_record_is_opened_again():
    release = load()
    with factory() as f:
        p = release.project()
        (f.folder / f"20260101000000-{f.first[:12]}").mkdir(parents=True)
        assert release.releases(p) == []
        assert release.open_release(p, f.first)["state"] == "watching-ci" and len(release.releases(p)) == 1


def test_ids_sort_in_the_order_the_commits_were_opened():
    release = load()
    with factory() as f:
        p, shas = release.project(), [f.first] + [f.commit("b.txt", f"{n}\n") for n in range(4)]
        f.git("push", "-q", "origin", "main")
        for sha in shas:  # several within one second
            release.open_release(p, sha)
        assert [r["merge_sha"] for r in release.releases(p)] == shas


def test_a_folder_whose_name_is_not_an_id_is_named_or_left_out():
    release = load()
    with factory() as f:
        p = release.project()
        for stray in ("99991231235959-aaaaaaaaaaaa", "20261332000000-aaaaaaaaaaaa"):  # no second after it, no such month
            (f.folder / stray).mkdir(parents=True)
            assert stray in refused(release.open_release, p, f.first), stray
            assert not (f.folder / "hold.json").exists(), "removing the folder is all there is to do"
            (f.folder / stray).rmdir()
        (f.folder / ("\u0662" * 14 + "-aaaaaaaaaaaa")).mkdir()  # digits, but not the ones an id is made of
        assert release.open_release(p, f.first)["state"] == "watching-ci"


def test_status_shows_the_open_releases_and_an_unreadable_record_is_an_error():
    release = load()
    with factory() as f:
        res = cli("status")
        assert res.returncode == 0 and "no open release" in res.stdout, res.stdout + res.stderr
        p = release.project()
        r = release.open_release(p, f.first)
        assert r["id"] in cli("status").stdout and "watching-ci" in cli("status").stdout
        release.advance(p, r, "watched")
        assert r["id"] not in cli("status").stdout
        path, good = record(f, f.first), json.loads(record(f, f.first).read_text())
        for bad in ('{"id": "half', "[]", "{}", json.dumps({**good, "state": "deployed"}),
                    json.dumps({**good, "schema_version": 2}), json.dumps({**good, "id": "other"}),
                    json.dumps({**good, "merge_sha": "main"}), json.dumps({**good, "state": ["watched"]}),
                    json.dumps({**good, "schema_version": True}), json.dumps({**good, "schema_version": 1.0}),
                    json.dumps({**good, "job": 7}), json.dumps({**good, "pr": "7"}), json.dumps({**good, "pr": True}),
                    json.dumps({**good, "opened": "yesterday"}), json.dumps({**good, "opened": "2026-12-06T02:00:00"}),
                    json.dumps({**good, "opened": "2026-13-06T02:00:00Z"}),
                    json.dumps({**good, "opened": "\uff12\uff10\uff12\uff16-12-06T02:00:00Z"}),  # fullwidth digits
                    json.dumps({**good, "opened": "2026-12-6T02:00:00Z"}), json.dumps({**good, "pr": 0}),
                    json.dumps({**good, "pr": -3}), json.dumps({**good, "revert_pr": 0}),
                    *(json.dumps({k: v for k, v in good.items() if k != gone}) for gone in good), "[" * 200_000):
            path.write_text(bad)
            res = cli("status")
            assert res.returncode == 1 and path.parent.name in res.stderr, (bad[:500], res.stdout, res.stderr)


def test_files_that_cannot_be_used_are_named_not_a_crash():
    release = load()
    with factory() as f:
        config = f.home / "projects" / "demo" / "config.json"
        good = json.loads(config.read_text(encoding="utf-8"))
        for bad in ("", '{"base_branch": "ma', "[]", "{}", json.dumps({**good, "base_branch": 5}),
                    json.dumps({**good, "base_branch": ""}), "[" * 200_000):
            config.write_text(bad)
            for command in (["status"], ["open", f.first]):
                res = cli(*command)
                assert res.returncode == 1 and "config.json" in res.stderr, (bad[:100], res.stdout, res.stderr)
        config.write_text(json.dumps(good))
        assert cli("status").returncode == 0
        for name in ("hold.json", "cursor.json"):
            (f.folder / name).write_text("[" * 200_000)
            res = cli("status")
            assert res.returncode == 1 and name in res.stderr, (res.stdout, res.stderr)
            (f.folder / name).unlink()
        policies = f.home / "policy-revisions.jsonl"
        for bad in ("[]", '{"rev": 1}', '"text"', "7", '{"file": "config.json"}', "{", "[" * 200_000,
                    '{"file": "config.json", "hash": "x", "after": [1]}'):
            policies.write_text(bad + "\n")
            res = cli("open", f.first)
            assert res.returncode == 1 and policies.name in res.stderr, (bad[:100], res.stdout, res.stderr)
            assert not list(f.folder.glob("*/release.json")) and not (f.folder / "hold.json").exists(), bad[:100]
        policies.unlink()
        gh = os.environ["FACTORY_GH"]
        for bad in ('"unbalanced', "", "  "):  # an empty one would run gh's first argument as a program
            os.environ["FACTORY_GH"] = bad
            res = cli("status")
            assert res.returncode == 1 and "FACTORY_GH" in res.stderr, (bad, res.stdout, res.stderr)
        os.environ["FACTORY_GH"] = gh
        shutil.rmtree(f.folder)
        f.folder.write_text("a file where the folder belongs")
        for command in (["status"], ["open", f.first]):
            res = cli(*command)
            assert res.returncode == 1 and res.stderr.startswith("release: "), (res.stdout, res.stderr)


def test_a_row_cut_short_takes_no_other_row_with_it():
    release = load()
    with factory() as f:
        p = release.project()
        r = release.open_release(p, f.first)
        log, real = f.folder / "releases.jsonl", Path.open
        before = log.read_bytes()

        class Full(io.FileIO):
            """A file on a disk that fills up half way through a write, which ends as the system lets it end."""

            def write(self, data):
                super().write(bytes(data)[:len(data) // 2])
                if raises:
                    raise OSError("disk full")
                return len(data) // 2

        def opens(self, mode="r", *args, **kwargs):
            if self.name != log.name or "a" not in mode:
                return real(self, mode, *args, **kwargs)
            raw = Full(self, "a+")
            return raw if kwargs.get("buffering") == 0 else io.TextIOWrapper(io.BufferedRandom(raw), encoding="utf-8")

        for raises in (True, False):
            Path.open = opens
            try:
                release.advance(p, r, "watched")
            except OSError:
                pass
            else:
                raise AssertionError("the row did not fit and the change went through")
            finally:
                Path.open = real
            assert log.read_bytes() == before and release.releases(p) == [r], "both, or what was there"
        log.write_bytes(before + before[:40])  # a process killed half way through a row can't take it back
        release.advance(p, r, "watched")
        lines = log.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 3 and json.loads(lines[-1])["to"] == "watched", lines


def test_a_file_someone_is_reading_is_written_later_or_refused():
    release = load()
    with factory() as f:
        p = release.project()
        r = release.open_release(p, f.first)
        path = record(f, f.first)
        before = path.read_bytes()

        def command():
            with release.locked(p):
                release.advance(p, r, "watched")

        if release.proc.WINDOWS:  # a file that is open can't be replaced there; anywhere else it can
            with path.open("rb"):
                assert "release.json" in refused(command)
            assert path.read_bytes() == before and len(rows(f)) == 1
        reader = path.open("rb")
        threading.Timer(0.5, reader.close).start()
        command()
        assert [x["to"] for x in rows(f)] == ["watching-ci", "watched"]
        reader.close()


@contextmanager
def denied(owner, name, only=lambda *args: True, times=3):
    """Windows, where someone who reads a file can keep it from being written: the first calls of owner.name for
    which `only` holds are denied. Yields the list of those calls."""
    real, asked = getattr(owner, name), []

    def deny(*args, **kwargs):
        if only(*args) and len(asked) < times:
            asked.append(args)
            raise PermissionError(13, "Permission denied")
        return real(*args, **kwargs)

    setattr(owner, name, deny)
    try:
        yield asked
    finally:
        setattr(owner, name, real)


def test_a_log_or_policy_file_someone_is_reading_is_written_later():
    release = load()
    proc = release.proc
    with factory() as f:
        p = release.project()
        r = release.open_release(p, f.first)
        with swapped(proc, WINDOWS=True):  # nothing below starts a process or takes a lock
            with denied(Path, "open", lambda path, *mode: path.name == "releases.jsonl") as asked:
                release.log(p, {"release": r["id"], "to": "x"})
            assert len(asked) == 3 and [x["to"] for x in rows(f)] == ["watching-ci", "x"]
            with denied(proc, "record_policy") as asked, swapped(proc, lock=lambda held: True):
                assert release.policy_id(p) == r["policy_id"] and len(asked) == 3

            def no_room(p, row):
                raise OSError("disk full")

            path = record(f, f.first)
            path.unlink()
            with denied(Path, "unlink", lambda path, *rest: path.name == "release.json") as asked:
                with swapped(release, log=no_room):
                    try:
                        release.put(p, r, None, r["policy_id"])
                    except OSError as e:
                        assert "disk full" in str(e), repr(e)
            assert len(asked) == 3 and not path.exists(), "a release whose row does not fit is taken back"
            with denied(Path, "open", lambda path, *mode: path.name == "releases.jsonl", times=99) as asked:
                try:
                    release.log(p, {"release": r["id"], "to": "y"})
                except PermissionError:
                    pass
                else:
                    raise AssertionError("the row went through")
            assert 3 < len(asked) < 99, "it gives up in the end"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
