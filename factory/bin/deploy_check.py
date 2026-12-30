"""Does a signed, passing evidence bundle cover a merged commit? (RM-012, RM-091)

`factory evidence deploy-check <project> <commit>` calls check(). It reads the project's clone and job folders only: no
network, no fetch and no writes under the factory home. A commit is covered when it is on the first-parent line of the
clone's origin/<base_branch>, adds exactly a bundle's reviewed head to its first parent, and that parent has the base the
review compared with. That says nothing about older commits: each needs its own check. The policy in force today is not
compared: job evidence_stop did that at merge, and a later, tighter policy must not block an older good commit.
"""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import evidence

SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
GIT = ["git", "-c", "core.useReplaceRefs=false"]  # older git lets the clone's config undo GIT_NO_REPLACE_OBJECTS


def git(repo, *args, **env):
    """git in repo, whatever git environment the caller has. Replace refs and grafts are off: a deploy that checks the
    commit out from the remote would not see them. The rest of the clone's .git is trusted: git does not check the hash
    of a loose object, and runs the merge drivers its config names. A missing object is never fetched."""
    drop = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_OBJECT_DIRECTORY",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES")
    return subprocess.run([*GIT, *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env={**{k: v for k, v in os.environ.items() if k not in drop}, "GIT_NO_REPLACE_OBJECTS": "1",
                               "GIT_GRAFT_FILE": os.devnull, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", **env})


def failed(res):
    """The error for a git call that failed, in git's own words."""
    return ValueError(f"git {res.args[len(GIT)]} failed ({res.returncode}): {res.stderr.strip()}")


def git_out(repo, *args, no=None, **env):
    """What git prints, or None when it exits with no: the code that means a plain no. Raises ValueError on any other."""
    res = git(repo, *args, **env)
    if res.returncode and res.returncode != no:
        raise failed(res)
    return None if res.returncode else res.stdout


def is_commit(repo, sha):
    """False when git has no such object or it is not a commit. Raises ValueError when git cannot tell."""
    if git_out(repo, "cat-file", "-e", sha, no=1) is None:
        return False
    return git_out(repo, "cat-file", "-t", sha).strip() == "commit"


def changes(repo, old, new, **env):
    """True when new differs from old by more than changelog.d/ fragments: the rule of job unreviewed_files(). Submodule
    changes always count, whatever .gitmodules or the clone's config says to ignore. Raises ValueError when git fails."""
    out = git_out(repo, "diff-tree", "-r", "-z", "--raw", "--no-renames", "--ignore-submodules=none", old, new,
                  **env).split("\0")
    return any(not re.fullmatch(r"changelog\.d/[^/]+\.md", path)
               or {"120000", "160000"} & set(meta.lstrip(":").split()[:2]) for meta, path in zip(out[0::2], out[1::2]))


def covers(repo, reviewed, commit):
    """True when commit adds exactly the reviewed head to its first parent, as a merge commit or a squash. False when it
    has no parent, the reviewed head is gone or conflicts, or its parent already has all of the reviewed change (a later
    commit on top of the merge); so a change of changelog.d/ fragments alone is never covered. Raises ValueError when git
    fails."""
    parent = (git_out(repo, "rev-parse", "--verify", "-q", f"{commit}^1", no=1) or "").strip()
    if not parent or not is_commit(repo, reviewed):
        return False
    git_dir, objects = git_out(repo, "rev-parse", "--absolute-git-dir", "--path-format=absolute", "--git-path",
                               "objects").splitlines()
    with tempfile.TemporaryDirectory(prefix="factory-deploy-check-") as tmp:  # merge-tree writes objects: not in the clone
        tree = Path(tmp, "work-tree")
        tree.mkdir()
        env = {"GIT_OBJECT_DIRECTORY": tmp, "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects, "GIT_DIR": git_dir,
               "GIT_WORK_TREE": str(tree), "GIT_INDEX_FILE": str(Path(tmp, "index"))}  # beside the tree, not in it
        # a merge takes its drivers from the .gitattributes in the work tree: the first parent's, not what the clone has
        # checked out. GIT_ATTR_SOURCE would do, but git 2.39, the image's, ignores it
        git_out(tree, "read-tree", parent, **env)
        names = git_out(tree, "ls-files", "-z", "--", ":(glob)**/.gitattributes", **env).split("\0")[:-1]
        git_out(tree, "checkout-index", "--", *names, **env)
        merged = git(tree, "merge-tree", "--write-tree", parent, reviewed, **env)
        if merged.returncode == 1 and merged.stdout:  # a conflict: what resolved it was not reviewed
            return False
        # 1 without a tree is no conflict: git could not read a commit. Git 2.43 exits 0 when it cannot read a tree
        if merged.returncode or "error:" in merged.stderr:
            if git_out(repo, "merge-base", reviewed, parent, no=1) is None:  # unrelated histories
                return False
            raise failed(merged)
        result = merged.stdout.split()[0]
        return changes(repo, parent, result, **env) and not changes(repo, result, commit, **env)


def bundle_problem(home, folder, bundle, repo, merged):
    """Why the bundle in the job folder is not proof that its commit passed, or that merged, which adds that commit to
    its first parent, adds no more than its review saw; or None."""
    if not isinstance(bundle, dict) or bundle.get("version") != evidence.VERSION:  # as job evidence_stop: no v2 HMAC
        return f"it is not a version {evidence.VERSION} (SSH-signed) bundle"
    if problem := evidence.verify(home, bundle, folder):
        return problem
    found = {}
    for e in bundle["entries"]:
        found.setdefault(e.get("kind"), []).append(e)
    for kind in ("commit", "gate", "acceptance", evidence.POLICY):
        if len(found.get(kind, [])) != 1:
            return f"it needs one {kind} entry, and has {len(found.get(kind, []))}"
    (commit,), (gate,), (acceptance,), (policy,) = (found[k] for k in ("commit", "gate", "acceptance", evidence.POLICY))
    sha = commit.get("commit")
    if commit.get("job") != folder.name:
        return f"it is for job {commit.get('job')}, not {folder.name}"
    if gate.get("result") != "PASS":
        return f"its gate result is {gate.get('result')}, not PASS"
    if gate.get("commit") != sha:
        return f"its gate passed commit {gate.get('commit')}, not the reviewed head {sha}"
    if not found.get("review"):
        return "it has no review entry"
    for r in found["review"]:
        if r.get("verdict") != "PASS":
            return f"its {r.get('reviewer')} review is {r.get('verdict')}, not PASS"
        if r.get("commit") != sha:
            return f"its {r.get('reviewer')} review is for commit {r.get('commit')}, not the reviewed head {sha}"
    if acceptance.get("problems") != "":
        return f"its acceptance entry has a problem: {acceptance.get('problems')}"
    for s in found.get("separation", []):  # as job evidence_stop (#514): the builder's lab is gone
        if not isinstance(s.get("builder"), dict) or s["builder"].get("family") is None:
            return "its separation builder has no family (its lab is gone)"
    if not isinstance(policy.get("policy"), dict) or policy.get("sha256") != evidence.policy_hash(policy["policy"]):
        return f"its {evidence.POLICY} entry is not the hash of its policy"
    base = commit.get("base")
    if not isinstance(base, str) or not SHA.fullmatch(base):
        return "its commit entry does not name the base its review compared with"
    if git_out(repo, "merge-base", "--is-ancestor", base, f"{merged}^1", no=1) is None:
        return f"its review compared with base {base}, which is not in the commit's first parent"
    return None


def check(home, project, commit):
    """(job, reviewed head, bundle digest) of the bundle that covers commit; raises ValueError with why there is none."""
    if not SHA.fullmatch(commit):
        raise ValueError(f"{commit!r} is not a full lowercase commit id")
    work = Path(home) / "work" / project
    config = json.loads((Path(home) / "projects" / project / "config.json").read_text(encoding="utf-8"))
    base = f"origin/{config.get('base_branch', 'main')}"
    # off that line a commit was never the branch's tip
    if commit not in git_out(work / "repo", "rev-list", "--first-parent", f"refs/remotes/{base}").split():
        raise ValueError(f"{commit} is not on the first-parent line of {base}; fetch first if it was just merged")
    problem, git_error, unreadable = None, None, 0
    # ponytail: tries every job's bundle, newest first, a few git calls each; index them by commit if that gets slow
    for path in sorted(work.glob(f"jobs/*/{evidence.BUNDLE}"), key=lambda p: p.lstat().st_mtime, reverse=True):
        try:
            bundle = json.loads(path.read_text(encoding="utf-8"))
            reviewed = next(e["commit"] for e in bundle["entries"] if e["kind"] == "commit")
            if not SHA.fullmatch(reviewed):  # not verified yet, so check it before git sees it
                raise ValueError(reviewed)
        except (OSError, ValueError, LookupError, TypeError, StopIteration, RecursionError):
            unreadable += 1
            continue
        try:
            covered = covers(work / "repo", reviewed, commit)
        except ValueError as e:  # one head git cannot read hides no good bundle, and is the reason when there is none
            git_error = git_error or str(e)
            continue
        if covered:
            try:
                found = bundle_problem(home, path.parent, bundle, work / "repo", commit)
            except Exception as e:  # noqa: BLE001 - as job evidence_stop: it proves nothing, and hides no good bundle
                found = f"it cannot be checked ({type(e).__name__}: {e})"
            if not found:
                return path.parent.name, reviewed, bundle["digest"]
            problem = problem or f"{path}: {found}"
    raise ValueError((problem or git_error or f"no signed bundle covers {commit}")
                     + (f" ({unreadable} unreadable bundles skipped)" if unreadable else ""))
