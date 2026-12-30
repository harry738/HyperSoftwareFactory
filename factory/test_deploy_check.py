"""RM-012, RM-091: `factory evidence deploy-check <project> <commit>` exits 0 only when a signed, passing evidence bundle
covers that merged commit: the commit adds exactly the bundle's reviewed head to its first parent.

Run from anywhere: python factory/test_deploy_check.py
Real git repos and the real ssh-keygen in a temporary home; prints a skip line and exits 0 when it has no -Y sign.
No network or model.
"""

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from testgit import run_git

FACTORY = Path(__file__).resolve().parent / "bin" / "factory"
sys.path.insert(0, str(FACTORY.parent))
import evidence  # noqa: E402

JOB = "012-demo"
LOG = b"AC-1 held\n"
TMP = Path(tempfile.mkdtemp(prefix="factory-deploy-check-"))
HOME = TMP / "home"
REPO, FOLDER = HOME / "work" / "demo" / "repo", HOME / "work" / "demo" / "jobs" / JOB
CALLED = TMP / "gh-called"


def git(*args):
    return run_git(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                    *args], cwd=REPO).stdout.strip()


def commit(files, msg="change"):
    for name, text in files.items():
        (REPO / name).parent.mkdir(parents=True, exist_ok=True)
        (REPO / name).write_text(text, encoding="utf-8", newline="\n")
        git("add", name)
    git("commit", "-q", "--allow-empty", "-m", msg)
    return git("rev-parse", "HEAD")


def at(rev):
    git("checkout", "-q", "-f", "--detach", rev)


def merge(rev, onto, files=None, index=(), squash=False):
    """The commit that merges rev into onto. files and index ("mode,sha,path") go into the same commit."""
    at(onto)
    git("merge", "-q", *(["--squash"] if squash else ["--no-ff", "--no-commit"]), rev)
    for entry in index:
        git("update-index", "--add", "--cacheinfo", entry)
    return commit(files or {}, "merge")


def entries(sha, base=None):
    policy = {"evidence_gate": True, "runner": "docker"}
    (FOLDER / "holdouts").mkdir(parents=True, exist_ok=True)
    (FOLDER / "holdouts" / "round-1-holdouts.log").write_bytes(LOG)
    return [{"kind": "commit", "job": JOB, "round": 1, "commit": sha, "base": base or BASE},
            {"kind": "gate", "round": 1, "result": "PASS", "commit": sha, "required": ["holdouts"]},
            {"kind": "review", "reviewer": "code", "verdict": "PASS", "commit": sha},
            {"kind": "review", "reviewer": "redteam", "verdict": "PASS", "commit": sha},
            {"kind": "criteria", "map": {"AC-1": {"criterion": "works", "reviews": {}}}},
            {"kind": "acceptance", "verdicts": {"AC-1": "PASS"}, "problems": ""},
            {"kind": "holdouts", "round": 1, "commit": sha, "result": "PASS",
             "log_sha256": hashlib.sha256(LOG).hexdigest()},
            {"kind": evidence.POLICY, "sha256": evidence.policy_hash(policy), "policy": policy}]


def sign(sha, change=lambda e: None, base=None):
    es = entries(sha, base)
    change(es)
    return evidence.write(HOME, FOLDER, es)


def check(sha, project="demo", env=None, tip=None):
    """deploy-check of sha with origin/main at tip, or at sha itself when it is a commit there is."""
    tip, ref = tip or sha, "refs/remotes/origin/main"
    if len(tip) == 40 and tip != git("for-each-ref", "--format=%(objectname)", ref) and subprocess.run(
            ["git", "cat-file", "-e", f"{tip}^{{commit}}"], cwd=REPO, capture_output=True).returncode == 0:
        git("update-ref", ref, tip)
    return subprocess.run([sys.executable, str(FACTORY), "evidence", "deploy-check", project, sha], capture_output=True,
                          text=True, env={**os.environ, "FACTORY_HOME": str(HOME),
                                          "FACTORY_GH": f'"{Path(sys.executable).as_posix()}" "{GH.as_posix()}"',
                                          **(env or {})})


def ok(sha, **kw):
    res = check(sha, **kw)
    assert res.returncode == 0, res.stderr
    return res.stdout


def refused(sha, why, **kw):
    res = check(sha, **kw)
    assert res.returncode == 1 and why in res.stderr and not res.stdout, (why, res.returncode, res.stdout, res.stderr)
    assert "Traceback" not in res.stderr, res.stderr


def snapshot():
    """Every path under the home with its content, and its mtime but for git objects: git refreshes the time of an object
    it would otherwise write again."""
    return {str(p): (None if "objects" in p.parts else p.stat().st_mtime_ns, p.is_file() and p.read_bytes())
            for p in HOME.rglob("*")}


NONE = "no signed bundle covers"


def test_a_merge_commit_a_squash_and_a_moved_base_pass():
    digest = sign(HEAD)
    merged = merge(HEAD, BASE)
    out = ok(merged)
    assert out.count("\n") == 1 and all(s in out for s in (f"demo/{JOB}", merged, HEAD, digest, "not older commits")), out
    ok(merge(HEAD, BASE, squash=True))
    at(BASE)
    moved = commit({"other.txt": "moved\n"})
    ok(merge(HEAD, moved))
    ok(merge(HEAD, moved, squash=True))


def test_only_a_changelog_fragment_may_be_added_at_the_merge():
    sign(HEAD)
    ok(merge(HEAD, BASE, {"changelog.d/x.md": "### Added\n"}))
    ok(merge(HEAD, BASE, {"changelog.d/x.md": "### Added\n", "changelog.d/y.md": "### Fixed\n"}))
    refused(merge(HEAD, BASE, {"extra.txt": "unreviewed\n"}), NONE)
    refused(merge(HEAD, BASE, {"feature.txt": "not what was reviewed\n"}), NONE)
    refused(merge(HEAD, BASE, {"changelog.d/sub/x.md": "x\n"}), NONE)
    blob = git("rev-parse", f"{BASE}:a.txt")
    refused(merge(HEAD, BASE, index=[f"120000,{blob},changelog.d/x.md"]), NONE)
    refused(merge(HEAD, BASE, {"changelog.d/a.md": "x\n"}, index=[f"120000,{blob},changelog.d/x.md"]), NONE)
    refused(merge(HEAD, BASE, index=[f"160000,{BASE},changelog.d/x.md"]), NONE)


def test_a_submodule_bump_is_seen_even_when_gitmodules_says_ignore():
    sign(HEAD)
    refused(merge(HEAD, BASE, index=[f"160000,{HEAD},dep"]), NONE)


def test_a_conflicting_merge_is_refused():
    sign(HEAD)
    at(BASE)
    other = commit({"feature.txt": "theirs\n"})
    tree = git("rev-parse", f"{HEAD}^{{tree}}")
    refused(git("commit-tree", tree, "-p", other, "-p", HEAD, "-m", "resolved by hand"), NONE)


def test_a_file_both_sides_changed_is_merged_in_the_order_a_real_merge_takes():
    at(BASE)
    base = commit({"log.txt": "", ".gitattributes": "log.txt merge=union\n",
                   "index/.gitattributes": "log.txt merge=union\n"})  # a folder with the name of git's own file
    head = commit({"log.txt": "reviewed\n"})
    sign(head)
    at(base)
    moved = commit({"log.txt": "moved\n"})
    merged = merge(head, moved)
    ok(merged)  # union keeps both lines, the first parent's first
    at(BASE)  # no .gitattributes here: what the clone has checked out decides nothing
    ok(merged)
    refused(merge(head, moved, {"index/extra.txt": "unreviewed\n"}), NONE)


def test_a_later_commit_is_not_covered_by_the_merge_below_it():
    sign(HEAD)
    for squash in (False, True):  # after a squash the reviewed head is not an ancestor, so ancestry alone cannot tell
        at(merge(HEAD, BASE, squash=squash))
        refused(commit({}, "empty"), NONE)
        refused(commit({"changelog.d/y.md": "### Added\n"}), NONE)
        refused(commit({"later.txt": "unreviewed\n"}), NONE)


def test_a_commit_off_the_base_branchs_own_line_is_refused():
    at(BASE)
    newer = commit({"newer.txt": "on main, and in no bundle\n"})
    head = commit({"feature2.txt": "reviewed\n"})
    sign(head, base=newer)
    merged = merge(head, newer)
    at(merged)
    later = commit({"later.txt": "later\n"})
    release = merge(head, BASE)  # an older base: the reviewed head brings newer.txt along, which no review saw
    refused(release, "not on the first-parent line of origin/main", tip=later)
    refused(head, "not on the first-parent line", tip=later)  # reachable, but only through the merge
    # pushed to main it is a fast-forward, and newer.txt is off the first-parent line where no check would report it
    refused(release, f"its review compared with base {newer}, which is not in the commit's first parent")
    refused(merge(head, BASE, squash=True), f"compared with base {newer}")
    ok(merged, tip=later)
    config = HOME / "projects" / "demo" / "config.json"
    config.write_text('{"base_branch": "trunk"}\n', encoding="utf-8")
    try:
        refused(merged, "origin/trunk")
    finally:
        config.write_text("{}\n", encoding="utf-8")


def test_a_rebase_merge_covers_no_commit_but_the_one_that_completes_the_reviewed_change():
    at(HEAD)
    second = commit({"second.txt": "2\n"})
    sign(second)
    at(BASE)
    commit({"other.txt": "moved\n"})
    git("cherry-pick", HEAD)
    first = git("rev-parse", "HEAD")
    git("cherry-pick", second)
    refused(first, NONE)
    ok(git("rev-parse", "HEAD"))  # its tree is exactly its parent plus the reviewed head


def test_a_bad_bundle_is_refused_with_its_problem():
    merged = merge(HEAD, BASE)
    path = FOLDER / evidence.BUNDLE

    def edited(change):
        sign(HEAD)
        b = json.loads(path.read_text(encoding="utf-8"))
        change(b)
        path.write_text(json.dumps(b), encoding="utf-8")

    edited(lambda b: b["entries"][4]["map"]["AC-1"].update(criterion="other"))
    refused(merged, "entry 5 was changed")
    good = evidence.write(HOME, FOLDER, entries(HEAD)) and json.loads(path.read_text(encoding="utf-8"))["signature"]
    sign(HEAD, lambda e: e[5].update(verdicts={}))
    b = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**b, "signature": good}), encoding="utf-8")
    refused(merged, "signature does not match")
    key = HOME / evidence.KEY
    key.write_text("k" * 64, encoding="ascii")
    try:
        edited(lambda b: b.update(version=2, signature=evidence.hmac_sign(evidence.key(HOME), b["digest"])))
        assert evidence.verify(HOME, json.loads(path.read_text(encoding="utf-8")), FOLDER) is None, "a valid v2 bundle"
        refused(merged, "not a version 3")
    finally:
        key.unlink()

    def drop(kind):
        return lambda es: es.__setitem__(slice(None), [e for e in es if e["kind"] != kind])

    for change, why in (
            (lambda e: e[1].update(result="FAIL"), "gate result is FAIL"),
            (lambda e: e[1].update(result=None, commit=None), "gate result is None"),
            (lambda e: e[1].update(commit=BASE), f"gate passed commit {BASE}"),
            (drop("gate"), "one gate entry"),
            (lambda e: e.insert(1, copy.deepcopy(e[0])), "one commit entry"),
            (lambda e: e[0].update(job="013-other"), "it is for job 013-other"),
            (lambda e: e[0].pop("base"), "does not name the base"),  # a bundle from before the field
            (lambda e: e[0].update(base=None), "does not name the base"),
            (lambda e: e[0].update(base="--help"), "does not name the base"),
            (lambda e: e[0].update(base="1" * 40), "it cannot be checked"),
            (lambda e: e[3].update(verdict="CHANGES"), "redteam review is CHANGES"),
            (lambda e: e[3].update(verdict="pending"), "redteam review is pending"),
            (drop("review"), "no review"),
            (lambda e: e[2].update(commit=BASE), f"code review is for commit {BASE}"),
            (lambda e: e[2].update(commit=None), "code review is for commit None"),
            (lambda e: e[5].update(problems="review-code.md gives FAIL for AC-1."), "gives FAIL for AC-1"),
            (lambda e: e[5].pop("problems"), "acceptance"),
            (drop("acceptance"), "one acceptance entry"),
            (drop(evidence.POLICY), "one policy-hash entry"),
            (lambda e: e[-1].update(sha256="0" * 64), "policy-hash"),
            (lambda e: e[-1].pop("policy"), "policy-hash"),
            (lambda e: e.insert(4, {"kind": "separation", "builder": None}), "no family"),
            (lambda e: e.insert(4, {"kind": "separation", "builder": {"ref": "x/y", "family": None}}), "no family")):
        sign(HEAD, change)
        refused(merged, why)
    sign(HEAD, lambda e: e.insert(4, {"kind": "separation", "builder": {"ref": "x/y", "family": "x"}}))
    ok(merged)
    sign(HEAD)
    (FOLDER / "holdouts" / "round-1-holdouts.log").write_bytes(b"edited\n")
    refused(merged, "changed since the bundle was signed")


def test_what_no_bundle_covers_and_what_is_not_a_full_commit_id():
    sign(HEAD)
    merged = merge(HEAD, BASE)
    ok(merged)
    refused(BASE, NONE)  # has no parent
    for bad in ("main", "HEAD", "--help", "", merged[:12], merged.upper(), merged + "\n", merged + "^1"):
        refused(bad, "full lowercase commit id")
    refused("1" * 40, "fetch")
    refused(git("rev-parse", f"{merged}^{{tree}}"), "fetch")  # an object, but not a commit
    refused(merged, "no project", project="nope")
    refused(merged, "no project", project="../demo")
    for args in ((), (merged, "x")):  # no commit, and one word too many: the usage, not a pass or a crash
        res = subprocess.run([sys.executable, str(FACTORY), "evidence", "deploy-check", "demo", *args],
                             capture_output=True, text=True, env={**os.environ, "FACTORY_HOME": str(HOME)})
        assert res.returncode and "Traceback" not in res.stderr, res


def test_unreadable_bundles_are_counted_and_do_not_hide_a_good_one():
    sign(HEAD)
    merged = merge(HEAD, BASE)
    texts = {"1-bad": "not json", "2-list": "[]", "3-ref": '{"entries": [{"kind": "commit", "commit": "--help"}]}',
             "4-num": '{"entries": [{"kind": "commit", "commit": 7}, 3]}', "5-none": '{"entries": null}',
             "6-deep": "[" * 200000}
    try:
        for name, text in texts.items():
            (FOLDER.parent / name).mkdir()
            (FOLDER.parent / name / evidence.BUNDLE).write_text(text, encoding="utf-8")
        ok(merged)
        refused(BASE, "6 unreadable")
    finally:
        for name in texts:
            shutil.rmtree(FOLDER.parent / name)


def test_a_bundle_that_breaks_the_check_does_not_hide_a_good_one():
    sign(HEAD)
    merged = merge(HEAD, BASE)
    b = json.loads((FOLDER / evidence.BUNDLE).read_text(encoding="utf-8"))
    b["entries"][0]["job"] = "\ud800"  # it has no UTF-8, so its hash raises
    other = FOLDER.parent / "013-other"
    other.mkdir()
    bad = other / evidence.BUNDLE
    try:
        bad.write_text(json.dumps(b), encoding="utf-8")
        os.utime(bad, (2 ** 31, 2 ** 31))  # the newest, so it is tried first
        ok(merged)
        bad.unlink()
        if os.name != "nt":  # Windows: a link needs a privilege
            bad.symlink_to(other / "gone")
            ok(merged)
    finally:
        shutil.rmtree(other)


def test_replace_refs_and_the_callers_git_environment_change_nothing():
    sign(HEAD)
    merged, bad = merge(HEAD, BASE), merge(HEAD, BASE, {"extra.txt": "unreviewed\n"})
    git("replace", bad, merged)  # git would now show the unreviewed commit as the reviewed one
    git("config", "core.useReplaceRefs", "true")  # older git: this undid GIT_NO_REPLACE_OBJECTS
    try:
        refused(bad, NONE)
    finally:
        git("config", "--unset", "core.useReplaceRefs")
        git("replace", "-d", bad)
    ok(merged, env=dict(GIT_DIR=str(TMP / "nowhere"), GIT_INDEX_FILE=str(TMP / "nowhere")))


def test_a_git_failure_is_reported_as_git_says_it():
    sign(HEAD)
    at(BASE)
    moved = commit({"other.txt": "moved\n"})
    merged = merge(HEAD, moved)
    ok(merged)

    def fails(why, **kw):
        refused(merged, why, **kw)
        err = check(merged, **kw).stderr
        assert "fetch first" not in err and NONE not in err, err

    fails("dubious ownership", env={"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1", "GIT_CONFIG_NOSYSTEM": "1",
                                    "GIT_CONFIG_GLOBAL": str(TMP / "no-config")})  # no safe.directory of the caller's
    # merge-tree also exits 1, as for a conflict, when a commit is missing: here the parent
    for rev in (f"{HEAD}^{{tree}}", moved):
        sha = git("rev-parse", rev)
        obj = REPO / ".git" / "objects" / sha[:2] / sha[2:]
        obj.rename(TMP / "lost")
        try:
            fails(sha)
        finally:
            (TMP / "lost").rename(obj)
    ok(merged)


def test_a_bundle_for_an_unrelated_or_missing_head_does_not_hide_a_good_one():
    sign(HEAD)
    merged = merge(HEAD, BASE)
    unrelated = git("commit-tree", f"{BASE}^{{tree}}", "-m", "no shared history")
    other = FOLDER.parent / "013-other"
    other.mkdir()
    try:
        for sha in (unrelated, "1" * 40):
            (other / evidence.BUNDLE).write_text(json.dumps({"entries": [{"kind": "commit", "commit": sha}]}),
                                                 encoding="utf-8")
            os.utime(other / evidence.BUNDLE, (2 ** 31, 2 ** 31))  # the newest, so it is tried first
            ok(merged)
            refused(merge(HEAD, BASE, {"extra.txt": "unreviewed\n"}), NONE)
        at(BASE)
        broken = commit({"broken.txt": "its tree is lost\n"})
        (other / evidence.BUNDLE).write_text(json.dumps({"entries": [{"kind": "commit", "commit": broken}]}),
                                             encoding="utf-8")
        os.utime(other / evidence.BUNDLE, (2 ** 31, 2 ** 31))
        lost = git("rev-parse", f"{broken}^{{tree}}")
        obj = REPO / ".git" / "objects" / lost[:2] / lost[2:]
        obj.rename(TMP / "lost")
        try:
            at(BASE)
            ok(merged)
            refused(BASE, NONE)  # has no parent, so git never reads that tree
            refused(merge(HEAD, BASE, {"extra.txt": "unreviewed\n"}), lost)  # no good bundle: git's error is the reason
            sign(HEAD, lambda e: e[1].update(result="FAIL"))
            refused(merged, "gate result is FAIL")  # the covering bundle's own problem comes first
        finally:
            (TMP / "lost").rename(obj)
    finally:
        shutil.rmtree(other)


def test_it_writes_nothing_and_never_starts_gh():
    sign(HEAD)
    at(BASE)
    moved = commit({"a.txt": "0\n" + A})  # a.txt changed on both sides: the merge makes a new blob and a new tree
    at(HEAD)
    both = commit({"a.txt": A + "z\n"})
    sign(both)
    merged = merge(both, moved, {"changelog.d/x.md": "### Added\n"})
    git("prune", "--expire=now")  # the merge without its changelog fragment is in no commit: the check has to make it
    git("update-ref", "refs/remotes/origin/main", merged)
    before = snapshot()
    ok(merged)
    refused(BASE, NONE, tip=merged)
    after = snapshot()
    assert after == before, sorted(k for k in {*before, *after} if before.get(k) != after.get(k))
    assert not CALLED.exists(), "gh was started"


def test_evidence_verify_is_unchanged():
    sign(HEAD, lambda e: e[1].update(result="FAIL"))  # verify checks integrity only, so a failed gate still verifies
    res = subprocess.run([sys.executable, str(FACTORY), "evidence", "verify", f"demo/{JOB}"], capture_output=True,
                         text=True, env={**os.environ, "FACTORY_HOME": str(HOME)})
    assert res.returncode == 0 and f"OK, 8 entries for commit {HEAD}" in res.stdout, res


def has_ssh_sign():
    exe = shutil.which("ssh-keygen")
    if not exe:
        return False
    out = subprocess.run([exe, "-Y", "sign"], capture_output=True, text=True)
    return not any(w in out.stderr for w in ("illegal option", "unknown option", "invalid option"))


if __name__ == "__main__":
    if not has_ssh_sign():
        print("skip: ssh-keygen -Y (OpenSSH 8.1 or later) is not installed")
        sys.exit(0)
    try:
        GH = TMP / "gh.py"
        GH.write_text(f"open({str(CALLED)!r}, 'w').close()\nraise SystemExit(1)\n", encoding="utf-8")
        (HOME / "projects" / "demo").mkdir(parents=True)
        (HOME / "projects" / "demo" / "config.json").write_text("{}\n", encoding="utf-8")
        REPO.mkdir(parents=True)
        git("init", "-q", "-b", "main")
        git("config", "core.autocrlf", "false")
        A = "".join(f"line {i}\n" for i in range(12))
        first = commit({"a.txt": A, ".gitmodules": '[submodule "dep"]\n\tpath = dep\n\turl = ./dep\n\tignore = all\n'})
        git("update-index", "--add", "--cacheinfo", f"160000,{first},dep")
        git("commit", "-q", "--amend", "-m", "base")
        BASE = git("rev-parse", "HEAD")
        at(BASE)
        HEAD = commit({"feature.txt": "reviewed\n"})
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn()
                print("ok", name)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("all passed")
