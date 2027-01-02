"""The revert pull request a red release opens (RM-062, slice 6): merge, squash and rebase merges each undo exactly what
they brought, in a temporary worktree, and a revert the engine can't be sure of is left to a person. Real git
repositories and a stand-in for `gh`.

Run from anywhere: python factory/test_release_revert.py
"""

import json
import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from test_release import factory, load, no_answer, patient, pull, record, refused, swapped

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


def left(f):
    """The folders of reverts that are still there, and whatever is in the temporary folder."""
    return [x.name for x in (*f.folder.glob("factory-revert-*"), *(f.tmp / "t").iterdir())]


def checkout(f):
    """What a revert must not change: the branch, the commit, the uncommitted work, the worktrees, the folders."""
    return (f.git("symbolic-ref", "HEAD"), f.git("rev-parse", "HEAD"), f.git("status", "--porcelain"),
            f.git("worktree", "list", "--porcelain").count("worktree "), left(f))


def red(f, p, sha):
    return release.advance(p, release.open_release(p, sha), "ci-red", reason="ci: tests failure")


def revert(p, r):
    """open_revert, asked again when Windows kept a file from git: a call that failed goes on from there."""
    return patient(release.open_revert, p, r)


def noted(f, sha):
    """What the release on disk says about its revert, without what is empty."""
    r = json.loads(record(f, sha).read_text())
    return {k: r[k] for k in ("revert_pr", "revert_conflict", "revert_manual") if r.get(k) is not None}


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
        f.git("reset", "-q", "--hard", f.first)  # the clone's own main is not what a revert goes on top of
        f.git("tag", "origin/main", f.first)  # nor is a tag that `git fetch` brought
        dirty(f)
        before, everything = checkout(f), files(f, "main")
        for number, shas in landed.items():
            r = revert(p, red(f, p, shas[-1]))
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
        r = revert(p, red(f, p, f.git("rev-parse", "HEAD")))
        calls = len(f.calls())
        for same in (r, {**r, "revert_pr": None, "revert_manual": "x"}, {**r, "revert_pr": None, "revert_conflict": "x"}):
            assert release.open_revert(p, same) == same and len(f.calls()) == calls


def test_only_a_red_release_is_reverted():
    with project() as (f, p):
        r = release.open_release(p, f.first)
        for state in ("watching-ci", "watched", "healthy", "reverted", "abandoned"):
            assert state in refused(release.open_revert, p, {**r, "state": state})
        r = red(f, p, f.first)
        for labels in ({}, [], None, {"human_merge": ""}):  # the label that says a person merges it
            assert "human_merge" in refused(release.open_revert, p._replace(config={**p.config, "labels": labels}), r)
        assert not branches(f) and not created(f) and noted(f, f.first) == {}


def test_a_whole_rebase_of_up_to_50_commits_is_reverted():
    with project() as (f, p):
        commits = "".join(f"commit refs/heads/main\ncommitter t <t@example.test> {1_700_000_000 + n} +0000\ndata 1\nx\n"
                          + (f"from {f.first}\n" if n == 0 else "") + f"M 100644 inline r{n}.txt\ndata 1\n{n % 10}\n"
                          for n in range(50))
        f.git("checkout", "-q", "--detach")
        (f.tmp / "commits").write_bytes(commits.encode())  # a file: Windows line ends in what git is sent break it
        f.git("-c", f"alias.load=!git fast-import --quiet <'{(f.tmp / 'commits').as_posix()}'", "load")
        f.git("push", "-q", "origin", "main")
        sha = f.git("rev-parse", "main")
        answers = {"pulls/9": {"commits": 50}}
        with swapped(release, api=lambda p, path: answers.get(path, [pull(9, sha)])):
            r = revert(p, red(f, p, sha))
        assert r["revert_pr"] == 99 and files(f, branches(f)[0]) == {"a.txt"}, r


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
        known = {**release.open_release(p, top), "pr": 9, "revert_manual": None}
        assert "no longer lists #9" in release.open_revert(p, known)["revert_manual"]
        assert not branches(f) and not created(f)


def test_a_merge_among_the_commits_of_a_rebase_is_left_to_a_person():
    with project() as (f, p):
        first = f.commit("r1.txt")
        middle, = land(f, "merge", "m.txt")
        last = f.commit("r3.txt")
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(9, first, middle, last, commits=3)])  # a rebase leaves no merge commit
        assert "not a squash or a whole rebase" in revert(p, red(f, p, last))["revert_manual"]
        assert not branches(f) and not created(f)


def test_a_merge_commit_needs_no_answer_from_github_to_be_reverted():
    with project() as (f, p):
        sha = land(f, "merge", "m1.txt", "m2.txt")[0]
        f.git("push", "-q", "origin", "main")
        f.github(down=["commits"])
        r = revert(p, red(f, p, sha))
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
        r = revert(p, red(f, p, conflicting))
        assert "b.txt" in r["revert_conflict"] and "revert_manual" not in r and r["revert_pr"] is None, r
        assert json.loads(record(f, conflicting).read_text()) == r and checkout(f) == before, checkout(f)
        r = revert(p, red(f, p, undone))
        assert "undone already" in r["revert_manual"] and "revert_conflict" not in r and checkout(f) == before, r
        assert not branches(f) and not created(f)


def test_a_rebase_that_is_partly_undone_already_says_which_commit_is():
    with project() as (f, p):
        three = land(f, "rebase", "r1.txt", "r2.txt", "r3.txt")
        f.git("revert", "--no-edit", three[1])
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(9, *three, commits=3)])
        before = checkout(f)
        why = revert(p, red(f, p, three[-1]))["revert_manual"]
        assert three[1][:12] in why and "one of 3 commits" in why, why
        assert {"r1.txt", "r3.txt"} <= files(f, "main") and not branches(f) and checkout(f) == before


def test_a_revert_that_was_stopped_from_outside_is_made_again():
    """Windows ends a git that someone stops with exit 1, which is also how `git revert` says there is nothing to do."""
    with project() as (f, p):
        three = land(f, "rebase", "r1.txt", "r2.txt", "r3.txt")
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(9, *three, commits=3)])
        r, before, real = red(f, p, three[-1]), checkout(f), release.call
        for reverted in range(4):  # how many of the three commits it came to
            stopped = []

            def call(cmd, cwd):
                if cmd[:2] != ["git", "revert"] or stopped:
                    return real(cmd, cwd)
                stopped.append(cmd)
                for sha in three[::-1][:reverted]:
                    assert real(["git", "revert", "--no-edit", sha], cwd).returncode == 0
                return subprocess.CompletedProcess(cmd, 1, "", "stopped")

            with swapped(release, call=call):
                assert "stopped" in refused(release.open_revert, p, r), reverted
            assert stopped and noted(f, three[-1]) == {} and not branches(f) and checkout(f) == before, reverted
        assert revert(p, r)["revert_pr"] == 99 and not {"r1.txt", "r2.txt", "r3.txt"} & files(f, branches(f)[0])


def test_a_git_that_gives_no_answer_is_asked_again_not_left_to_a_person():
    with project() as (f, p):
        sha = f.commit("b.txt")
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(7, sha)])
        r, before = red(f, p, sha), checkout(f)
        for words, code in ((("rev-list",), 124), (("ls-remote",), 128), (("worktree", "add"), 124), (("revert",), 124),
                            (("revert",), 128), (("push",), 124), (("rev-list",), 1), (("ls-remote",), 1),
                            (("worktree", "add"), 1), (("revert",), 1), (("push",), 1)):
            with no_answer(release, "git", *words, code=code) as asked:
                assert "no answer" in refused(revert, p, r), words
            assert asked and noted(f, sha) == {}, words
        assert not branches(f) and not created(f) and checkout(f) == before
        assert revert(p, r)["revert_pr"] == 99 and checkout(f) == before


def test_no_worktree_outlives_a_call_that_was_cut_short():
    with project() as (f, p):
        sha = f.commit("b.txt")
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(7, sha)])
        r, before, real = red(f, p, sha), checkout(f), release.call
        # an earlier call was killed in the middle: its worktree is whole, and so is its folder
        f.git("worktree", "add", "-q", "--detach", f.folder / "factory-revert-killed" / "repo", "main")
        (f.folder / "factory-revert-forgotten" / "repo").mkdir(parents=True)  # one the clone no longer lists
        theirs = f.tmp / "t" / "factory-revert-of-my-own" / "repo"  # a person's, whatever it is called
        f.git("worktree", "add", "-q", "--detach", theirs, "main")
        for unsaved in (theirs / "work.txt", theirs.parent / "notes.txt"):
            unsaved.write_text("not committed\n")

        def cut(cmd, cwd):
            if cmd[1:3] != ["worktree", "add"]:
                return real(cmd, cwd)
            assert real(cmd, cwd).returncode == 0
            f.git("worktree", "lock", "--reason", "initializing", cmd[4])  # as git keeps one until it is whole
            (Path(cmd[4]) / ".git").unlink()
            return subprocess.CompletedProcess(cmd, 124, "", "no answer within 60 seconds")

        with swapped(release, call=cut):
            for _ in range(2):
                assert "no answer" in refused(revert, p, r)
                trees = f.git("worktree", "list", "--porcelain")
                assert trees.count("worktree ") == 2 and "locked" not in trees, trees
                assert left(f) == ["factory-revert-of-my-own"]
        assert (theirs / "work.txt").exists() and (theirs.parent / "notes.txt").exists(), "not the engine's to remove"
        f.git("worktree", "remove", "--force", theirs)
        (theirs.parent / "notes.txt").unlink()
        theirs.parent.rmdir()
        assert revert(p, r)["revert_pr"] == 99 and checkout(f) == before


def test_a_file_someone_has_open_does_not_keep_a_reverts_folder_for_good():
    with project() as (f, p):
        first, second = f.commit("b.txt"), f.commit("c.txt")
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(7, first), pull(8, second)])
        real, held = release.call, []

        def call(cmd, cwd):
            res = real(cmd, cwd)
            if cmd[1:3] == ["worktree", "add"]:
                held.append((Path(cmd[4]) / "a.txt").open())
            return res

        with swapped(release, call=call):
            assert revert(p, red(f, p, first))["revert_pr"] == 99 and held
        if release.proc.WINDOWS:  # nowhere else does a reader keep a file from being deleted
            assert len(left(f)) == 1
        for reader in held:
            reader.close()
        assert revert(p, red(f, p, second))["revert_pr"] == 99 and left(f) == []
        assert f.git("worktree", "list", "--porcelain").count("worktree ") == 1


def test_nothing_from_the_checked_out_tree_runs_while_a_revert_is_made():
    with project() as (f, p):
        (f.repo / ".githooks").mkdir()
        ran = f.tmp / "ran.txt"
        for hook in ("post-checkout", "pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "pre-push",
                     "reference-transaction", "fsmonitor"):
            (f.repo / ".githooks" / hook).write_text(f"#!/bin/sh\necho {hook} >> '{ran.as_posix()}'\n", newline="\n")
        f.git("add", ".githooks")
        f.git("update-index", "--chmod=+x", *[f".githooks/{x.name}" for x in (f.repo / ".githooks").iterdir()])
        f.git("commit", "-q", "-m", "hooks in the tree")
        sha = f.commit("b.txt")
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(7, sha)])
        r = red(f, p, sha)
        f.git("config", "core.hooksPath", ".githooks")  # as a project's own setup leaves it in the clone's config
        f.git("config", "core.fsmonitor", ".githooks/fsmonitor")
        assert revert(p, r)["revert_pr"] == 99
        assert not ran.exists(), ran.read_text().split()


def test_a_factory_home_given_from_the_current_folder_is_found_from_the_clone_too():
    with project() as (f, _):
        sha, here = f.commit("b.txt"), os.getcwd()
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(7, sha)])
        os.chdir(f.tmp)
        os.environ["FACTORY_HOME"] = "home"
        try:
            p = release.project()
            assert p.folder.is_absolute() and revert(p, red(f, p, sha))["revert_pr"] == 99
        finally:
            os.chdir(here)
        assert left(f) == [] and f.git("worktree", "list", "--porcelain").count("worktree ") == 1


def test_a_clone_in_a_folder_named_like_a_reverts_is_not_removed():
    with project() as (f, p):
        clone = f.tmp / "factory-revert-is-a-project" / "repo"
        f.git("clone", "-q", f.origin, clone)
        release.drop_reverts(p._replace(repo=clone))
        assert (clone / "a.txt").exists()


def test_a_revert_cut_short_after_its_push_is_finished_not_repeated():
    with project() as (f, p):
        sha = f.commit("b.txt")
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(7, sha)], down=["create"])
        r = red(f, p, sha)
        assert "502" in refused(revert, p, r)
        assert noted(f, sha) == {}, "GitHub was down: a later step tries again"
        branch, = branches(f)
        pushed = f.git("rev-parse", branch, cwd=f.origin)
        # a pull request from a fork can use the same branch name; it is not ours
        f.github(pulls=[pull(7, sha)], open=[{"number": 13, "isCrossRepository": True}])
        assert revert(p, r)["revert_pr"] == 99 and len(created(f)) == 2
        f.github(pulls=[pull(7, sha)], open=[{"number": 13, "isCrossRepository": True},
                                             {"number": 55, "isCrossRepository": False}])
        f.git("merge", "-q", "--no-ff", "-m", "Merge the revert", f"origin/{branch}")
        f.git("push", "-q", "origin", "main")  # a person merged it before the release could say it was there
        assert revert(p, r)["revert_pr"] == 55 and len(created(f)) == 2, "it was open: none is made"
        assert branches(f) == [branch] and f.git("rev-parse", branch, cwd=f.origin) == pushed


def test_a_branch_someone_else_made_under_the_reverts_name_is_left_to_a_person():
    with project() as (f, p):
        sha = f.commit("b.txt")
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(7, sha)], open=[{"number": 13, "isCrossRepository": False}])
        r = red(f, p, sha)
        branch = f"refs/heads/factory/revert-{r['id']}"
        f.git("checkout", "-q", "--detach")
        planted = [sha, f.commit("payload.txt")]  # the base as it is, and something that reverts nothing
        f.git("revert", "--no-edit", sha)
        planted.append(f.git("rev-parse", "HEAD"))  # the revert, on top of more than the base
        for tip in planted:
            f.git("push", "-q", "-f", "origin", f"{tip}:{branch}")
            r = revert(p, {**r, "revert_manual": None})
            assert r["revert_pr"] is None and "not this revert" in r["revert_manual"], (planted.index(tip), r)
        assert not created(f)
        f.git("push", "-q", "origin", f"HEAD:refs/notes/x/{branch}", f":{branch}")  # `ls-remote` lists this one for ours
        assert revert(p, {**r, "revert_manual": None})["revert_pr"] == 99 and len(created(f)) == 1


def test_an_answer_that_is_no_list_of_pull_requests_is_no_answer():
    with project() as (f, p):
        for answer in ({"number": 5}, None, ["x"], [{"number": 5}], [{"number": True, "isCrossRepository": False}],
                       [{"number": "13 oops", "isCrossRepository": False}], [{"number": 5, "isCrossRepository": "no"}]):
            with swapped(release, gh=lambda p, *args: json.dumps(answer)):
                assert "not a list" in refused(release.pull_from, p, "factory/revert-x"), answer
        for answer, number in (([], None), ([{"number": 5, "isCrossRepository": True}], None),
                               ([{"number": 5, "isCrossRepository": True}, {"number": 6, "isCrossRepository": False}], 6)):
            with swapped(release, gh=lambda p, *args: json.dumps(answer)):
                assert release.pull_from(p, "factory/revert-x") == number, answer


def test_what_git_and_gh_print_is_read_strictly():
    with project() as (f, p):
        sha = f.commit("b.txt")
        f.git("push", "-q", "origin", "main")
        f.github(pulls=[pull(7, sha)])
        r, real_call, real_gh = red(f, p, sha), release.call, release.gh
        for printed in ("no tab\n", "a\tb\tc\n", "x" * 100, f"{sha[:12]}\trefs/heads/x\n"):
            def call(cmd, cwd):
                listing = cmd[1:2] == ["ls-remote"]
                return subprocess.CompletedProcess(cmd, 0, printed, "") if listing else real_call(cmd, cwd)

            with swapped(release, call=call):
                assert "ls-remote" in refused(release.open_revert, p, r), printed
        assert not branches(f) and noted(f, sha) == {}
        url = "https://example.test/your-org/project-alpha/pull/"
        for printed in ("", "junk /pull/12\n", url + "0\n", url + "\u0663\u0664\n",
                        url + "9" * 5000 + "\n", url + "12x\n"):
            with swapped(release, gh=lambda p, *a: printed if a[:2] == ("pr", "create") else real_gh(p, *a)):
                assert "address" in refused(revert, p, r), printed[:100]
            assert noted(f, sha) == {}, printed[:100]
        (f.home / "publish-guard.jsonl").write_bytes(b"\xff\n")
        assert "publish" in refused(revert, p, r) and noted(f, sha) == {} and not created(f)
        (f.home / "publish-guard.jsonl").unlink()
        assert revert(p, r)["revert_pr"] == 99


def test_a_title_with_a_denied_term_is_not_published_and_a_long_one_is_cut():
    with project() as (f, p):
        sha = f.commit("b.txt")
        f.git("push", "-q", "origin", "main")
        (f.home / "denylist.txt").write_text("secret-name\n")
        f.github(pulls=[pull(7, sha, title="Add Secret-Name")])
        r = red(f, p, sha)
        assert "publish refused" in refused(release.open_revert, p, r) and not created(f)
        f.github(pulls=[pull(7, sha, title="x" * 256)])  # GitHub refuses a title over 256 characters
        revert(p, r)
        assert created(f)[0]["--title"] == f'Revert "{"x" * 200}" (#7)'


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
