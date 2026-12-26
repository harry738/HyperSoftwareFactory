"""The revert pull request a red release opens (RM-062, slice 6): merge, squash and rebase merges each undo exactly what
they brought, in a temporary worktree, and a revert the engine can't be sure of is left to a person. Real git
repositories and a stand-in for `gh`.

Run from anywhere: python factory/test_release_revert.py
"""

import json
import tempfile
from contextlib import contextmanager

from test_release import factory, load, pull, record, refused

release = load()


@contextmanager
def project():
    """The fixture with its own temporary folder, a changed file and a new file in the main checkout, and a check that
    reverting left all of that alone."""
    with factory() as f:
        (f.tmp / "t").mkdir()
        before, tempfile.tempdir = tempfile.tempdir, str(f.tmp / "t")
        try:
            yield f, release.project()
        finally:
            tempfile.tempdir = before


def dirty(f):
    (f.repo / "a.txt").write_text("changed, not committed\n")
    (f.repo / "new.txt").write_text("not tracked\n")


def checkout(f):
    """What a revert must not change: the branch, the commit, the uncommitted work, the worktrees, the temp folder."""
    return (f.git("symbolic-ref", "HEAD"), f.git("rev-parse", "HEAD"), f.git("status", "--porcelain"),
            f.git("worktree", "list", "--porcelain").count("worktree "), [x.name for x in (f.tmp / "t").iterdir()])


def red(f, p, sha):
    return release.advance(p, release.open_release(p, sha), "ci-red", reason="ci: tests failure")


def branches(f):
    return f.git("for-each-ref", "--format=%(refname:short)", "refs/heads/factory", cwd=f.origin).split()


def files(f, ref):
    return set(f.git("ls-tree", "--name-only", ref, cwd=f.origin).split())


def created(f):
    """The `pr create` calls, each as {flag: value}."""
    return [dict(zip(c[2::2], c[3::2])) for c in f.calls() if c[:2] == ["pr", "create"]]


def land(f, how, *names):
    """Bring a branch that adds these files, one commit each, to main as GitHub's `how` merge does. The commits it
    left on main's first-parent line, oldest first."""
    f.git("checkout", "-q", "-b", "feature")
    made = [f.commit(n) for n in names]
    f.git("checkout", "-q", "main")
    if how == "merge":
        f.git("merge", "-q", "--no-ff", "-m", "Merge pull request", "feature")
    elif how == "squash":
        f.git("merge", "-q", "--squash", "feature")
        f.git("commit", "-q", "-m", "squashed")
    else:
        f.commit(f"before-{names[0]}")  # so the commits get new shas, as a rebase gives them
        f.git("cherry-pick", *made)
    f.git("branch", "-q", "-D", "feature")
    n = len(names) if how == "rebase" else 1
    return f.git("rev-list", "--reverse", "--first-parent", "-n", str(n), "HEAD").split()


def test_each_kind_of_merge_reverts_exactly_what_it_brought():
    with project() as (f, p):
        landed = {7: land(f, "merge", "m1.txt", "m2.txt"), 8: land(f, "squash", "s1.txt", "s2.txt"),
                  9: land(f, "rebase", "r1.txt", "r2.txt", "r3.txt"), 10: land(f, "squash", "one.txt"),
                  0: [f.commit("direct.txt")]}
        f.git("push", "-q", "origin", "main")
        brought = {7: {"m1.txt", "m2.txt"}, 8: {"s1.txt", "s2.txt"}, 9: {"r1.txt", "r2.txt", "r3.txt"},
                   10: {"one.txt"}, 0: {"direct.txt"}}
        f.github(pulls=[pull(n, *shas, commits=max(1, len(brought[n]))) for n, shas in landed.items() if n])
        dirty(f)
        before, everything = checkout(f), files(f, "main")
        for number, shas in landed.items():
            r = release.open_revert(p, red(f, p, shas[-1]))
            assert r["revert_pr"] == 99 and json.loads(record(f, shas[-1]).read_text()) == r, r
            branch = f"factory/revert-{r['id']}"
            assert everything - files(f, branch) == brought[number], (number, everything - files(f, branch))
            assert files(f, branch) <= everything and checkout(f) == before, (number, checkout(f), before)
            args = created(f)[-1]
            title = f'Revert "Add dark mode" (#{number})' if number else f"Revert {shas[-1][:12]}"
            assert (args["--title"], args["--base"], args["--head"], args["--label"]) == (
                title, "main", branch, "human-merge"), args
            for said in (r["id"], shas[-1], "ci: tests failure", f"#{number}" if number else "no pull request"):
                assert said in args["--body"], (said, args["--body"])
        assert len(created(f)) == 5 and not [c for c in f.calls() if "merge" in c[:2]], "nothing here merges"


def test_a_release_with_a_revert_is_not_reverted_again():
    with project() as (f, p):
        f.github(pulls=[pull(7, f.commit("b.txt"))])
        f.git("push", "-q", "origin", "main")
        r = release.open_revert(p, red(f, p, f.git("rev-parse", "HEAD")))
        calls = len(f.calls())
        for same in (r, {**r, "revert_pr": None, "revert_manual": "x"}, {**r, "revert_pr": None, "revert_conflict": "x"}):
            assert release.open_revert(p, same) == same and len(f.calls()) == calls


def test_a_revert_that_is_not_certain_is_left_to_a_person():
    with project() as (f, p):
        three = land(f, "rebase", "r1.txt", "r2.txt", "r3.txt")
        f.git("push", "-q", "origin", "main")
        dirty(f)
        before, top = checkout(f), three[-1]
        whole = pull(9, *three, commits=3)
        for why, sha, state in (
                ("the pull request can't be read", top, {"pulls": [whole], "down": ["commits"]}),
                ("its commits can't be counted", top, {"pulls": [whole], "down": ["pulls"]}),
                ("over 50 commits", top, {"pulls": [{**whole, "commits": 51}]}),
                ("a count that is not a number", top, {"pulls": [{**whole, "commits": "3"}]}),
                ("GitHub dropped one of 4 commits, so 3 landed", top, {"pulls": [{**whole, "commits": 4}]}),
                ("the pull request went on after this commit", three[1], {"pulls": [whole]}),
                ("the first of three commits is not a squash", three[0], {"pulls": [whole]}),
                ("two pull requests claim it", top, {"pulls": [whole, {**whole, "number": 10}]})):
            f.github(**state)
            r = release.open_revert(p, {**release.open_release(p, sha), "state": "ci-red"})
            assert r["revert_manual"] and r["revert_pr"] is None and "revert_conflict" not in r, (why, r)
            assert json.loads(record(f, sha).read_text()) == r and checkout(f) == before, why
        f.github()  # the release knows its pull request, and GitHub now lists none
        assert release.open_revert(p, {**release.open_release(p, top), "pr": 9})["revert_manual"]
        assert not branches(f) and not created(f)


def test_a_merge_commit_needs_no_answer_from_github_to_be_reverted():
    with project() as (f, p):
        sha = land(f, "merge", "m1.txt", "m2.txt")[0]
        f.git("push", "-q", "origin", "main")
        f.github(down=["commits"])
        r = release.open_revert(p, red(f, p, sha))
        assert r["revert_pr"] == 99 and files(f, branches(f)[0]) == {"a.txt"}, r
        assert created(f)[0]["--title"] == f"Revert {sha[:12]}"


def test_a_conflict_and_a_change_already_undone_are_left_to_a_person():
    with project() as (f, p):
        conflicting, undone = f.commit("b.txt", "one\n"), f.commit("c.txt")
        f.commit("b.txt", "two\n")
        f.git("revert", "--no-edit", undone)
        f.git("push", "-q", "origin", "main")
        dirty(f)
        before = checkout(f)
        r = release.open_revert(p, red(f, p, conflicting))
        assert "b.txt" in r["revert_conflict"] and "revert_manual" not in r and r["revert_pr"] is None, r
        assert json.loads(record(f, conflicting).read_text()) == r and checkout(f) == before, checkout(f)
        r = release.open_revert(p, red(f, p, undone))
        assert r["revert_manual"] and "revert_conflict" not in r and checkout(f) == before, r
        assert not branches(f) and not created(f)


def test_a_revert_cut_short_after_its_push_is_finished_not_repeated():
    with project() as (f, p):
        sha = f.commit("b.txt")
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(7, sha)], down=["create"])
        r = red(f, p, sha)
        assert "502" in refused(release.open_revert, p, r)
        assert "revert_manual" not in json.loads(record(f, sha).read_text()), "GitHub was down: a later step tries again"
        branch, = branches(f)
        pushed = f.git("rev-parse", branch, cwd=f.origin)
        # a pull request from a fork can use the same branch name; it is not ours
        f.github(pulls=[pull(7, sha)], open=[{"number": 13, "isCrossRepository": True}])
        assert release.open_revert(p, r)["revert_pr"] == 99 and len(created(f)) == 2
        f.github(pulls=[pull(7, sha)], open=[{"number": 13, "isCrossRepository": True},
                                             {"number": 55, "isCrossRepository": False}])
        assert release.open_revert(p, r)["revert_pr"] == 55 and len(created(f)) == 2, "it was open: none is made"
        assert branches(f) == [branch] and f.git("rev-parse", branch, cwd=f.origin) == pushed


def test_a_title_with_a_denied_term_is_not_published_and_a_long_one_is_cut():
    with project() as (f, p):
        sha = f.commit("b.txt")
        f.git("push", "-q", "origin", "main")
        (f.home / "denylist.txt").write_text("secret-name\n")
        f.github(pulls=[pull(7, sha, title="Add Secret-Name")])
        r = red(f, p, sha)
        assert "publish refused" in refused(release.open_revert, p, r) and not created(f)
        f.github(pulls=[pull(7, sha, title="x" * 256)])  # GitHub refuses a title over 256 characters
        release.open_revert(p, r)
        assert created(f)[0]["--title"] == f'Revert "{"x" * 200}" (#7)'


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
