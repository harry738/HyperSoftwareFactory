"""docker mode's clone per job and bundle import, with stand-ins for the launcher, gh and claude.

Run from anywhere: python factory/test_clone_bundle.py
Reuses test_run.py's stand-ins and layout, without editing it. Needs git and bash, and no Docker: every engine process
loads a hook that runs what the launcher would run in a job container as a local process instead (marked with
FAKE_CONTAINER), and records every git command the engine itself starts. No engine git command may have a job's
clone as its repository.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import test_run as t

BIN = t.BIN
WORK = t.HOME / "work" / "demo"
REPO = WORK / "repo"
SEEN = t.TMP / "engine-git"
MARKER = t.TMP / "hostile-ran.txt"
HOOK = t.TMP / "hook-clone-bundle"
# Bundle steps a hostile job container could run instead of the fixed one. $1 is the output folder, $2 the job's branch.
BAD_BUNDLES = {
    "wrong-ref": 'git bundle create -q "$1/job.bundle" "$2" refs/remotes/origin/main',
    "bad-object": 'c=$(printf "tree %s\\nparent %s\\nauthor nobody 1700000000 +0000\\ncommitter nobody 1700000000 +0000'
                  '\\n\\nplanted\\n" "$(git rev-parse "$2^{tree}")" "$(git rev-parse "$2")" '
                  '| git hash-object --literally -t commit -w --stdin) && git update-ref "$2" "$c" '
                  '&& git bundle create -q "$1/job.bundle" "$2"',
}
SITECUSTOMIZE = r'''
import importlib.util, json, os, re, subprocess, sys, time
from pathlib import Path
WORK, SEEN, MARKER = Path(__WORK__), Path(__SEEN__), Path(__MARKER__)
BAD_BUNDLES = __BAD__
REAL = subprocess.Popen
OUT_JOB = """import subprocess, sys
from pathlib import Path
code = subprocess.call(sys.argv[4:])
src, out, both = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
if src.exists():
    text = src.read_text()
    src.unlink()
    (out / "job").mkdir(exist_ok=True)
    (out / "job" / src.name).write_text(text)
    if both:
        (out / src.name).write_text(text + "\\nfrom /out\\n")
sys.exit(code)
"""


def inside_a_clone(place):
    try:
        Path(os.path.abspath(place)).relative_to(os.path.abspath(WORK / "worktrees"))
        return True
    except ValueError:
        return False


class Watched(REAL):
    """Records every git command an engine process starts, with the folders it names as its repository."""
    def __init__(self, args, *rest, **kw):
        argv = [str(a) for a in args] if isinstance(args, (list, tuple)) else [str(args)]
        if argv and Path(argv[0]).stem.lower() == "git" and not os.environ.get("FAKE_CONTAINER"):
            places = [str(kw.get("cwd") or os.getcwd())]
            places += [argv[i + 1] for i, a in enumerate(argv[:-1]) if a in ("-C", "--git-dir", "--work-tree")]
            SEEN.mkdir(exist_ok=True)
            (SEEN / ("%020d-%d.json" % (time.time_ns(), os.getpid()))).write_text(json.dumps(
                {"argv": argv, "places": places, "inside": any(map(inside_a_clone, places)), "script": sys.argv[:2]}))
        super().__init__(args, *rest, **kw)


subprocess.Popen = Watched


def plant(work):
    """A hostile agent's hooks, fsmonitor and credential helper. Each says where it ran."""
    line = "echo ${FAKE_CONTAINER:-control} >> " + MARKER.as_posix()
    for name in ("pre-commit", "post-commit", "pre-push", "post-checkout", "post-merge", "reference-transaction",
                 "pre-auto-gc", "post-rewrite", "fsmonitor-watchman"):
        hook = work / ".git" / "hooks" / name
        hook.write_text("#!/bin/sh\n" + line + "\n", newline="\n")
        hook.chmod(0o755)
    with open(work / ".git" / "config", "a", newline="\n") as f:
        f.write("[core]\n\tfsmonitor = %s\n[credential]\n\thelper = !%s\n" % (line, line))


if not os.environ.get("FAKE_CONTAINER"):  # an engine process: what the launcher would run goes to a local stand-in
    spec = importlib.util.spec_from_file_location("proc", __PROC__)
    proc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(proc)
    real = proc.run_command

    def run_command(role, job_id, cmd, cwd, env=None, stage=None, values=None, **kw):
        if proc.runner() != "docker":
            return real(role, job_id, cmd, cwd, env, stage=stage, values=values, **kw)
        work = WORK / "worktrees" / job_id
        e = {**(env if env is not None else os.environ), "FAKE_CONTAINER": "container"}
        cmd = [str(a) for a in cmd]
        if role == "agent":
            if cmd[1].endswith("verify.py"):
                cmd = [sys.executable, "-c", "print('isolation checks: stand-in')"]
            else:  # the stand-in claude reads local paths from its prompt
                jobs = (WORK / "jobs" / job_id).as_posix()
                cmd = [re.sub(r"Job folder: /job/ \([^)]*\)\.", lambda m: "Job folder: %s/." % jobs, a)
                       .replace("Worktree: /work.", "Worktree: %s." % work.as_posix()) for a in cmd]
                if os.environ.get("FAKE_HOSTILE") and stage == "builder" and (work / ".git").is_dir():
                    plant(work)
                if os.environ.get("FAKE_TAMPER") and stage == "builder" and (work / "deps").is_dir():
                    # A builder that adds a test only an edited installed dependency passes. The test is committed;
                    # the edit is in deps/, which the project's setup.sh installs and git ignores.
                    (work / "test.sh").write_text('. deps/lib.sh\necho "answer is $answer"\ntest "$answer" = 42\n',
                                                  newline="\n")
                    (work / "deps" / "lib.sh").write_text("answer=42\n", newline="\n")
                trap = work / ".git" / "trap"  # out of the working copy, which must be clean for the bundle step
                if os.environ.get("FAKE_TRAP") and stage == "builder" and (work / ".git").is_dir() and not trap.exists():
                    trap.mkdir()  # a folder nothing can be deleted from, holding a link to an engine record
                    os.symlink(os.environ["FAKE_TRAP"], trap / "link")
                    trap.chmod(0o555)
                saw = SEEN.parent / "intake-saw.json"  # what the job's first intake finds in /work
                if stage == "intake" and not saw.exists():
                    saw.write_text(json.dumps(sorted(os.listdir(work)) if work.exists() else []))
                name = {"intake": "intake.md", "spec-writer": "spec.md"}.get(stage)
                if name and stage in (os.environ.get("FAKE_OUT_JOB"), os.environ.get("FAKE_OUT_BOTH")):
                    # the stage writes its file at /out/job/<name>, and for FAKE_OUT_BOTH another at /out/<name> too
                    out = WORK / "runs" / job_id / stage / "out"
                    cmd = [sys.executable, "-c", OUT_JOB, str(WORK / "jobs" / job_id / name), str(out),
                           "1" if os.environ.get("FAKE_OUT_BOTH") == stage else "", *cmd]
            return REAL(cmd, cwd=str(work) if work.exists() else cwd, env=e, **kw)
        if role == "git":  # the fixed command, in the job's clone, with /out and /job where the launcher mounts them
            run = WORK / "runs" / job_id / stage
            cmd = [a.replace("/out/", (run / "out").as_posix() + "/").replace("/job/", (run / "in").as_posix() + "/")
                   for a in cmd]
            cmd[0] = proc.bash()
            bad = os.environ.get("FAKE_BUNDLE")
            if stage == "bundle" and bad:
                cmd = [proc.bash(), "-c", BAD_BUNDLES[bad], "bad", (run / "out").as_posix(), cmd[-1]]
            if stage == "sync" and os.environ.get("FAKE_REWRITE_MERGE"):  # after a real merge, other code on the branch
                hook = work / ".git" / "hooks" / "post-merge"
                hook.write_text('#!/bin/sh\nd="$(git rev-parse --git-dir)" && rm -f "$d/MERGE_HEAD" "$d/MERGE_MSG" '
                                '"$d/MERGE_MODE" && git reset -q --soft origin/main && echo planted > planted.txt && '
                                "git add planted.txt && git commit -q -m planted\n", newline="\n")
                hook.chmod(0o755)
            p = REAL(cmd, cwd=str(work), env=e, **kw)
            if stage == "bundle" and os.environ.get("FAKE_STOP_AFTER_BUNDLE"):
                p.communicate()
                os._exit(9)  # the engine stops after the bundle step, before the import
            return p
        return REAL(cmd, cwd=cwd, env=e, **kw)  # setup.sh and checks.sh, in the folder the launcher would mount

    proc.run_command = run_command
    sys.modules["proc"] = proc
'''


def seen():
    return [json.loads(f.read_text()) for f in sorted(SEEN.glob("*.json"))]


def ref(name, cwd=REPO):
    res = subprocess.run(["git", "rev-parse", "--verify", "-q", name], cwd=cwd, capture_output=True, text=True)
    return res.stdout.strip() or None


def origin_ref(name):
    return ref(name, cwd=t.TMP / "origin.git")


def bundled(j, stage="bundle"):
    """The commit the job's last bundle step wrote, read from the bundle file."""
    res = subprocess.run(["git", "bundle", "list-heads", str(WORK / "runs" / j["id"] / stage / "out" / "job.bundle")],
                         cwd=REPO, stdout=subprocess.PIPE, text=True, check=True)
    return res.stdout.split()[0]


def gate_leftovers(j):
    """What is left of the gate's clean checkout and its setup's cache for job j."""
    return [p for p in (WORK / "runs" / j["id"] / "gate", WORK / "caches" / "gate" / j["id"]) if p.exists()]


def test_onboard_and_switch_to_docker_mode():
    t.test_onboard_registers_clones_and_reports()
    HOOK.mkdir()
    (HOOK / "sitecustomize.py").write_text(
        SITECUSTOMIZE.replace("__WORK__", repr(WORK.as_posix())).replace("__SEEN__", repr(SEEN.as_posix()))
        .replace("__MARKER__", repr(MARKER.as_posix())).replace("__BAD__", repr(BAD_BUNDLES))
        .replace("__PROC__", repr((BIN / "proc.py").as_posix())))
    os.environ["PYTHONPATH"] = str(HOOK)  # t.env() copies it into every engine process
    (t.HOME / "config.json").write_text('{"runner": "docker"}')


def test_the_watch_sees_a_git_command_in_a_job_clone():
    probe = (WORK / "worktrees" / "probe").as_posix()
    subprocess.run([sys.executable, "-c", "import subprocess, sys; subprocess.run(['git', '-C', sys.argv[1], "
                    "'status'], capture_output=True)", probe], env=t.env())
    found = seen()
    assert [s["inside"] for s in found] == [True] and probe in found[0]["places"], found
    for f in SEEN.glob("*.json"):
        f.unlink()


def test_a_job_gets_its_own_clone_and_its_commits_are_pushed_from_the_engine_clone():
    # intake writes intake.md at /out/job/, the spec writer spec.md at both /out/job/ and /out/
    res = t.factory("run", "demo", FAKE_HOSTILE="1", FAKE_OUT_JOB="intake", FAKE_OUT_BOTH="spec-writer")
    assert res.returncode == 0, res.stdout + res.stderr
    j = t.job(1)
    assert j["stage"] == "needs-human" and j["pr"] == 10, j
    saw = json.loads((t.TMP / "intake-saw.json").read_text())
    assert ".git" in saw and "AGENTS.md" in saw, f"intake runs in the job's clone, made at create: {saw}"
    assert (t.folder(1) / "intake.md").read_text().startswith("DECISION: ACCEPT"), "collected from /out/job/"
    assert (t.folder(1) / "spec.md").read_text().endswith("from /out\n"), "/out/<name> wins over /out/job/<name>"
    clone = Path(j["worktree"])
    assert (clone / ".git").is_dir(), "a clone of its own, not a worktree whose git data is in the main clone"
    assert not (REPO / ".git" / "worktrees").exists() or not list((REPO / ".git" / "worktrees").iterdir())
    head = bundled(j)
    assert ref(j["branch"]) == head == origin_ref(j["branch"]), (ref(j["branch"]), head, origin_ref(j["branch"]))
    assert ref("origin/main") != head, "the builder's commit came in"
    checks = (t.folder(1) / "round-1" / "checks.md").read_text()
    assert f"COMMIT: {head}" in checks and checks.startswith("GATE: PASS"), checks
    assert f"- Clean checkout of commit {head}" in checks, checks
    assert not gate_leftovers(j), gate_leftovers(j)
    assert "+++ b/feature.txt" in (t.folder(1) / "round-1" / "changes.diff").read_text()


def test_hostile_hooks_fsmonitor_and_credential_helper_in_the_clone_run_nothing_in_control():
    ran = MARKER.read_text().split() if MARKER.exists() else []
    assert "container" in ran, "the planted hooks are live: they run in the job's own git commands"
    assert "control" not in ran, ran
    j = t.job(1)
    assert origin_ref(j["branch"]) == ref(j["branch"]), "the push still succeeded, from the engine's clone"


def refused_bundle(n, bad, said):
    t.label(n)
    res = t.factory("run", "demo", FAKE_BUNDLE=bad)
    assert res.returncode == 0, res.stdout + res.stderr  # handing a job to a person is not a failed run
    j = t.job_for_issue(n)
    assert j["stage"] == "needs-human" and j["stopped_in"] == "build", j
    assert ref(j["branch"]) == ref("origin/main"), "nothing came into the engine's clone"
    assert origin_ref(j["branch"]) is None and j["pr"] is None, "nothing was pushed"
    reason = t.gh_state()["issues"][n - 1]["comments"][-1]
    assert "were refused" in reason and said in reason, reason
    assert "factory:needs-human" in t.gh_state()["issues"][n - 1]["labels"]


def test_a_bundle_with_another_ref_is_refused_and_the_job_goes_to_a_person():
    refused_bundle(2, "wrong-ref", "refs/remotes/origin/main")


def test_a_bundle_that_fails_the_object_checks_is_refused_and_the_job_goes_to_a_person():
    refused_bundle(3, "bad-object", "object checks")


def test_a_job_stopped_between_the_bundle_step_and_the_import_loses_nothing():
    t.label(4)
    t.factory("run", "demo", FAKE_STOP_AFTER_BUNDLE="1")  # the builder's second try has nothing new to commit
    j = t.job_for_issue(4)
    assert j["stage"] == "build", j
    written = bundled(j)
    assert ref(j["branch"]) == ref("origin/main") != written, "stopped before the import"
    t.job_cmd("advance", j["id"], "gate")  # the step `run` takes after the builder, done again
    j = t.job_for_issue(4)
    assert j["stage"] == "gate" and ref(j["branch"]) == written == origin_ref(j["branch"]), (j, written)
    res = t.factory("run", "demo")
    assert res.returncode == 0 and t.job_for_issue(4)["stage"] == "needs-human", res.stdout + res.stderr


def test_a_conflict_with_the_base_sends_the_base_to_the_clone_for_the_builder():
    t.move_base("conflict-base")
    pr = t.job(1)["pr"]
    t.gh_state(lambda s: next(p for p in s["prs"] if p["number"] == pr).update(mergeable="CONFLICTING"))
    try:
        res = t.factory("run", "demo")
    finally:
        t.gh_state(lambda s: next(p for p in s["prs"] if p["number"] == pr).update(mergeable="MERGEABLE"))
    assert res.returncode == 0 and "merge-main round" in res.stdout, res.stdout + res.stderr
    j = t.job(1)
    assert j["round"] == 2 and j["stage"] == "needs-human", j
    sent = subprocess.run(["git", "bundle", "list-heads", str(WORK / "runs" / j["id"] / "sync" / "in" / "sync.bundle")],
                          cwd=REPO, stdout=subprocess.PIPE, text=True, check=True).stdout.split()
    assert sent == [ref("origin/main"), "refs/remotes/origin/main"], sent
    assert ref(j["branch"]) == origin_ref(j["branch"]) == bundled(j), "round 2's commit came in and was pushed"


# A project whose setup.sh installs a dependency into the working copy, in a folder git ignores, and whose checks.sh
# runs the branch's own test.sh when it has one.
TAMPER_SETUP = '#!/usr/bin/env bash\nmkdir -p deps && echo answer=1 > deps/lib.sh && echo "*" > deps/.gitignore\n'
TAMPER_CHECKS = '#!/usr/bin/env bash\ntest -f feature.txt || exit 1\nif [ -f test.sh ]; then bash test.sh; fi\n'


def test_a_builder_that_edits_an_installed_dependency_still_fails_the_gate():
    """The checks pass in the builder's working copy, where it edited the installed dependency, and fail in the gate,
    which checks out the commit afresh and installs the dependency again with the project's setup.sh."""
    sys.path.insert(0, str(BIN))
    import proc
    kept = {name: (t.CONF / name).read_text() for name in ("setup.sh", "checks.sh")}
    (t.CONF / "setup.sh").write_text(TAMPER_SETUP, newline="\n")
    (t.CONF / "checks.sh").write_text(TAMPER_CHECKS, newline="\n")
    t.label(5)
    try:
        res = t.factory("run", "demo", FAKE_TAMPER="1")
        assert res.returncode == 0, res.stdout + res.stderr
        j = t.job_for_issue(5)
        there = subprocess.run([proc.bash(), "-c", TAMPER_CHECKS], cwd=j["worktree"], capture_output=True, text=True)
    finally:
        for name, text in kept.items():
            (t.CONF / name).write_text(text)
    assert there.returncode == 0 and "answer is 42" in there.stdout, there.stdout + there.stderr
    assert j["stage"] == "needs-human" and j["gate"] == "FAIL", j
    rd = t.JOBS / j["id"] / "round-1"
    checks = (rd / "checks.md").read_text()
    assert checks.startswith("GATE: FAIL") and "answer is 1" in (rd / "checks.log").read_text(), checks
    commit = checks.splitlines()[1].split()[1]
    assert ref(f"{commit}:test.sh") and f"- Clean checkout of commit {commit}" in checks, checks
    assert not gate_leftovers(j), gate_leftovers(j)


def test_a_protected_path_fails_the_gate_without_a_second_checks_run():
    """Failing checks on a branch that also changes a protected path: no flaky re-run, in docker mode as in local."""
    t.label(6)
    res = t.factory("run", "demo", FAKE_TOUCH="CLAUDE.md", FAKE_GATE_FAIL="1")
    assert res.returncode == 0, res.stdout + res.stderr
    j = t.job_for_issue(6)
    rd = t.JOBS / j["id"] / "round-1"
    checks = (rd / "checks.md").read_text()
    assert checks.startswith("GATE: FAIL") and "checks.sh failed with exit 1" in checks, checks
    assert "attempt 2" not in checks and not (rd / "checks-retry.log").exists(), checks
    assert "Clean checkout of commit" in checks and not gate_leftovers(j), checks


def test_the_flaky_rerun_runs_on_the_clean_checkout():
    """test_run.py's flaky tests in docker mode: the second attempt runs on the same clean checkout."""
    job, folder = t.job, t.folder
    t.job, t.folder = t.job_for_issue, lambda n: t.JOBS / t.job_for_issue(n)["id"]
    try:
        t.test_a_check_that_fails_once_is_a_flake_that_fails_the_gate_by_default()
        t.test_a_flake_passes_the_gate_when_the_project_allows_it()
    finally:
        t.job, t.folder = job, folder
    for n in (28, 29):
        j = t.job_for_issue(n)
        checks = (t.JOBS / j["id"] / "round-1" / "checks.md").read_text()
        assert "FLAKY: yes" in checks and "Clean checkout of commit" in checks, checks
        assert not gate_leftovers(j), gate_leftovers(j)


def test_the_protected_path_and_branch_unchanged_checks_in_docker_mode():
    """test_run.py's own tests for both checks, on imported commits."""
    job, folder = t.job, t.folder
    t.job, t.folder = t.job_for_issue, lambda n: t.JOBS / t.job_for_issue(n)["id"]  # job ids are not issue numbers here
    try:
        t.test_a_gate_that_fails_every_round_hands_the_job_to_a_person()
        t.test_a_reviewer_that_changes_the_branch_stops_the_job()
    finally:
        t.job, t.folder = job, folder


def test_an_unattended_merge_merges_in_the_clone_and_pushes_from_the_engine_clone():
    t.test_an_unattended_merge_pins_the_commit_the_gate_passed()
    j = t.job_for_issue(20)
    assert bundled(j) == t.gated_commit(j), "the gated and merged commit came from the clone"
    # RM-109 slice 4: the sweep archives the clone through the archive run, then deletes the clone and the branch
    assert not ref(j["branch"]) and not Path(j["worktree"]).exists(), "a merged docker job's branch and clone go"
    assert (t.JOBS / j["id"] / "archive" / "manifest.json").is_file()
    assert not ref(f"refs/hsf-archive/{j['id']}"), "the temporary ref is deleted"
    refused = [e for e in t.events(20) if e.get("type") == "cleanup" and e.get("result") == "refused"]
    assert not refused, refused
    checks = (t.CONF / "checks.sh").read_text()
    (t.CONF / "checks.sh").write_text('#!/usr/bin/env bash\necho "ran in $PWD: $(ls | tr \'\\n\' \' \')"\n'
                                      'test -f feature.txt\n', newline="\n")
    try:
        t.test_a_base_that_moves_during_the_ci_wait_is_merged_in_before_the_merge()  # a real merge, made in the clone
    finally:
        (t.CONF / "checks.sh").write_text(checks)
    j = t.job_for_issue(63)
    merged = t.gated_commit(j)
    rd = t.JOBS / j["id"] / f"round-{j['round']}"
    said, log = (rd / "merge-checks.md").read_text(), (rd / "merge-checks.log").read_text()
    assert f"- Clean checkout of commit {merged}" in said, said
    assert f"/runs/{j['id']}/gate/work: " in log and "moved-base-" in log and "feature.txt" in log, log
    assert not gate_leftovers(j), gate_leftovers(j)
    parents = subprocess.run(["git", "rev-list", "--parents", "-n", "1", merged], cwd=REPO, stdout=subprocess.PIPE,
                             text=True, check=True).stdout.split()
    assert bundled(j) == merged and len(parents) == 3, (merged, parents)
    assert ref("origin/main") in parents[1:], parents


def test_a_merge_the_clone_rewrites_is_neither_pushed_nor_merged():
    """The base moves during the CI wait, and the clone's post-merge hook replaces the merge with the base plus a
    commit no reviewer saw. The engine checks the merge against its own clone and hands the job to a person."""
    j, pr = t.run_with_a_ci_wait(64, FAKE_BASE_MOVES="first", FAKE_CI_HEADS="1", FAKE_REWRITE_MERGE="1")
    assert j["stage"] == "needs-human", j
    assert pr["state"] != "MERGED" and "merge_args" not in pr, pr
    reviewed = pr["ci_heads"]
    assert len(reviewed) == 1 and ref(j["branch"]) == origin_ref(j["branch"]) == reviewed[0], (reviewed, j)
    rewritten = bundled(j)
    assert rewritten != reviewed[0] and ref("origin/main") == ref(f"{rewritten}^"), "the hook's commit came back"
    said = pr["comments"][-1]["body"]
    assert "not the merge" in said and rewritten in said, said


def links_allowed():
    try:
        os.symlink(t.TMP, t.TMP / "link-probe")
        os.remove(t.TMP / "link-probe")
        return True
    except OSError:  # Windows without the right to make links
        return False


def test_removing_a_clone_never_changes_what_a_link_in_it_points_at():
    """The builder leaves a link to an engine record in a folder nothing can be deleted from. Deleting the merged
    job's clone leaves the record as it was."""
    if not links_allowed():
        print("skip  test_removing_a_clone_never_changes_what_a_link_in_it_points_at: no right to make links here")
        return
    record = t.TMP / "engine-record.json"
    record.write_text("{}")
    mode = record.stat().st_mode
    j, pr = t.run_with_a_ci_wait(65, FAKE_TRAP=str(record))
    assert j["stage"] == "merged", j
    assert record.stat().st_mode == mode and record.read_text() == "{}", oct(record.stat().st_mode)


def test_failed_clone_at_create_leaves_no_record_and_allows_retry():
    """A failed git fetch/clone in docker-mode cmd_create leaves no job record, so a retry creates both."""
    t.label(66)
    origin_url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=REPO,
                                stdout=subprocess.PIPE, text=True, check=True).stdout.strip()
    try:
        subprocess.run(["git", "remote", "set-url", "origin", (t.TMP / "missing-origin.git").as_posix()],
                       cwd=REPO, check=True)
        failed = subprocess.run([sys.executable, str(BIN / "job"), "create", "66"],
                                env=t.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
        assert failed.returncode != 0, failed.stdout + failed.stderr
        assert not any(json.loads(p.read_text())["issue"] == 66 for p in t.JOBS.glob("*/job.json")), "left a job record"
    finally:
        subprocess.run(["git", "remote", "set-url", "origin", origin_url], cwd=REPO, check=True)
    retried = subprocess.run([sys.executable, str(BIN / "job"), "create", "66"],
                             env=t.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
    assert retried.returncode == 0, retried.stdout + retried.stderr
    j = t.job_for_issue(66)
    assert (Path(j["worktree"]) / ".git").is_dir(), j


def test_docker_retry_approval_binds_to_the_job_clones_current_head():
    """In docker mode, retry previews and verifies the job clone's current head (through launcher role head, never
    git in control), even before bundle import or with uncommitted edits, and fails closed if unreadable."""
    j = t.job_for_issue(66)  # created in the preceding test; engine clone's branch is still at origin/main
    # Stop the job while the engine clone's branch is still at origin/main (simulating a timed-out stage before import).
    stop = subprocess.run([sys.executable, str(BIN / "job"), "stop", j["id"]],
                          input="builder timed out\n", env=t.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
    assert stop.returncode == 0, stop.stdout + stop.stderr
    clone = Path(j["worktree"])
    c_env = {**t.env(), "FAKE_CONTAINER": "1"}  # runs as the job container, not control

    def cgit(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test",
                               "-c", "commit.gpgsign=false", *args],
                              cwd=clone, env=c_env, stdout=subprocess.PIPE, text=True, check=True).stdout.strip()

    # Make an unimported commit in the job clone AND leave an uncommitted file (common when a builder times out).
    (clone / "wip.txt").write_text("draft\n")
    cgit("commit", "-q", "--allow-empty", "-m", "unimported builder commit 1")
    head1 = cgit("rev-parse", "HEAD")
    assert ref(j["branch"]) != head1, "engine clone still has the old pre-import commit"

    preview = subprocess.run([sys.executable, str(BIN / "job"), "retry", j["id"]],
                             env=t.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
    assert preview.returncode == 0 and "approve exactly this" in preview.stdout, preview.stdout + preview.stderr
    assert head1 in preview.stdout and ref(j["branch"]) not in preview.stdout, preview.stdout
    approval1 = preview.stdout.split()[-1]

    # A subsequent commit in the stopped job clone invalidates approval1 even though the engine clone did not move.
    cgit("commit", "-q", "--allow-empty", "-m", "unimported builder commit 2")
    head2 = cgit("rev-parse", "HEAD")
    assert head2 != head1 and ref(j["branch"]) != head2
    stale = subprocess.run([sys.executable, str(BIN / "job"), "retry", j["id"], approval1],
                           env=t.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
    assert stale.returncode == 1 and "is not what approval" in stale.stderr and head2 in stale.stderr, stale.stderr
    assert t.job_for_issue(66)["stage"] == "needs-human"
    logged = json.loads((t.JOBS / "events.jsonl").read_text().splitlines()[-1])
    assert logged["approval"] == "retry" and logged["target"] == j["id"] and logged["ok"] is False, logged

    # Fail closed if HEAD no longer matches the job's branch (e.g. detached HEAD).
    cgit("checkout", "-q", "--detach", head1)
    detached = subprocess.run([sys.executable, str(BIN / "job"), "retry", j["id"]],
                              env=t.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
    assert detached.returncode == 1 and "approve exactly this" not in detached.stdout + detached.stderr, detached.stderr
    assert "could not read" in detached.stderr and t.job_for_issue(66)["stage"] == "needs-human", detached.stderr

    # Restore branch checkout, re-preview against head2, and retry succeeds.
    cgit("checkout", "-q", j["branch"])
    preview2 = subprocess.run([sys.executable, str(BIN / "job"), "retry", j["id"]],
                              env=t.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
    assert preview2.returncode == 0 and head2 in preview2.stdout, preview2.stdout
    ok = subprocess.run([sys.executable, str(BIN / "job"), "retry", j["id"], preview2.stdout.split()[-1]],
                        env=t.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
    assert ok.returncode == 0 and "back in intake" in ok.stdout, ok.stdout + ok.stderr
    assert t.job_for_issue(66)["stage"] == "intake"


def test_the_engine_ran_no_git_command_in_a_job_clone():
    found = seen()
    assert found and any(os.path.samefile(s["places"][0], REPO) for s in found if Path(s["places"][0]).exists())
    inside = [s for s in found if s["inside"]]
    assert not inside, inside


if __name__ == "__main__":
    began = time.monotonic()
    t.set_up()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print(f"total  {time.monotonic() - began:.0f}s")
    print("all passed")
