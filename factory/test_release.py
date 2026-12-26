"""Release records (RM-062, slice 2): `release open` writes one record per commit on the base, however often it is asked,
only the moves in the design's table are allowed, and a write that dies half way leaves the last good record. A real git
origin and a stand-in for `gh`. test_release_revert.py and test_release_step.py use the fixture here.

Run from anywhere: python factory/test_release.py
"""

import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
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
if a[0] == "api":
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
    print("https://example.test/your-org/project-alpha/pull/99")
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


def fixture_git(*args, cwd=None):
    """A git call that sets up a test, never one the tests judge."""
    for tries_left in (3, 2, 1, 0):
        try:
            return run_git(["git", *args], cwd=cwd).stdout.strip()
        except AssertionError as e:  # Windows: something can hold a file git just made open for a moment (RM-006)
            if not (tries_left and "Permission denied" in str(e)):
                raise
            time.sleep(0.5)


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
        fixture_git("init", "-q", "--bare", "-b", "main", origin)
        fixture_git("clone", "-q", origin, repo)

        def git(*args, cwd=repo):
            return fixture_git(*args, cwd=cwd)

        def commit(name, text=None):
            """Commit a file on the current branch. Its sha."""
            (repo / name).write_text(text or name + "\n", encoding="utf-8")
            git("add", name)
            git("commit", "-q", "-m", f"change {name}")
            return git("rev-parse", "HEAD")

        def github(**state):
            """What the stand-in `gh` knows: pulls, open (what `pr list` prints), down (what fails) and hang."""
            (tmp / "gh.json").write_text(json.dumps({"pulls": [], "open": [], "down": [], "hang": False, **state}))

        def calls():
            log = tmp / "gh.log"
            return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

        github()
        git("checkout", "-q", "-B", "main")
        first = commit("a.txt")
        git("push", "-q", "-u", "origin", "main")
        yield SimpleNamespace(tmp=tmp, home=home, repo=repo, origin=origin, jobs=work / "jobs", first=first,
                              folder=work / "releases", git=git, commit=commit, github=github, calls=calls)


def pull(number, *shas, title="Add dark mode", commits=1, base="main", merged="2026-12-06T02:00:00Z"):
    """A merged pull request as GitHub's API lists it. Its last sha is the one its merge left on the base."""
    return {"number": number, "title": title, "commits": commits, "merged_at": merged, "base": {"ref": base},
            "merge_commit_sha": shas[-1], "shas": list(shas)}


def process(*args):
    return subprocess.run([sys.executable, str(BIN / "release"), *args], capture_output=True, text=True, timeout=120)


def cli(*args):
    """The same command in this process: starting one per call is slow on Windows."""
    out, err, code = io.StringIO(), io.StringIO(), 0
    with redirect_stdout(out), redirect_stderr(err):
        try:
            load().main(list(args))
        except SystemExit as e:
            code = e.code
    return SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())


def record(f, sha):
    return next(f.folder.glob(f"*-{sha[:12]}/release.json"))


def rows(f):
    path = f.folder / "releases.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def refused(fn, *args, **kwargs):
    """The message fn is refused with; fails when it goes through."""
    try:
        fn(*args, **kwargs)
    except Exception as e:
        assert type(e).__name__ == "Refused", repr(e)
        return str(e)
    raise AssertionError(f"{fn.__name__} was not refused")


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


def test_only_a_full_sha_on_the_base_opens():
    with factory() as f:
        f.git("checkout", "-q", "-b", "side")
        side = f.commit("side.txt")
        f.git("checkout", "-q", "main")
        for bad in (f.first[:12], f.first.upper(), "main", "HEAD", "0" * 40, side, f.first + "\n", "--help" + "0" * 34):
            res = cli("open", bad)
            assert res.returncode == 1 and res.stderr.startswith("release: "), (bad, res.stdout, res.stderr)
        assert not list(f.folder.glob("*/release.json")) and not rows(f)
        for bad in (["open"], ["open", f.first, "x"], ["advance", "x", "healthy"], ["start"], ["step"]):
            assert cli(*bad).returncode == 1, bad


ALLOWED = {
    "watching-ci": {"watched", "deploying-staging", "ci-red", "superseded"},
    "deploying-staging": {"verifying-staging", "rolling-back", "abandoned"},
    "deploying-canary": {"verifying-canary", "rolling-back", "abandoned"},
    "verifying-staging": {"deploying-canary", "healthy", "rolling-back"},
    "verifying-canary": {"healthy", "rolling-back"},
    "rolling-back": {"rolled-back", "rollback-failed"},
    "ci-red": {"reverted", "abandoned"},
}
TERMINAL = {"watched", "superseded", "healthy", "rolled-back", "rollback-failed", "reverted", "abandoned"}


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
                    json.dumps({**good, "merge_sha": "main"}), json.dumps({**good, "state": ["watched"]})):
            path.write_text(bad)
            res = cli("status")
            assert res.returncode == 1 and path.parent.name in res.stderr, (bad, res.stdout, res.stderr)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
