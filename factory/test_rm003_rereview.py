"""RM-003 (#364): a PR head that moved past the reviewed one goes back to review instead of merging, unless the move is
a base merge or changelog.d/ fragments.

Real git (a bare origin, a job worktree); GitHub, CI and the gate's checks are stand-ins.
Run from anywhere: python factory/test_rm003_rereview.py
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from testgit import run_git  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
REAL_RUN = subprocess.run


def sh(cwd, *args):
    res = REAL_RUN(["git", *args], cwd=cwd, capture_output=True, text=True)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


def commit(cwd, path, text, msg):
    f = Path(cwd) / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    sh(cwd, "add", "-A")
    sh(cwd, "commit", "-qm", msg)
    return sh(cwd, "rev-parse", "HEAD")


def load_job(tmp):
    home = tmp / "home"
    (home / "projects" / "test").mkdir(parents=True, exist_ok=True)
    (home / "projects" / "test" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
    os.environ.update(FACTORY_HOME=str(home), FACTORY_PROJECT="test")
    spec = importlib.util.spec_from_loader("job_rm003", importlib.machinery.SourceFileLoader("job_rm003", str(BIN / "job")))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.JOBS = tmp / "jobs"
    mod.JOBS.mkdir()
    mod.BASE = "main"
    mod.DOCKER = False
    mod.CONFIG["unattended_merge"] = mod.CONFIG["evidence_gate"] = True
    mod.CONFIG["repo"] = (tmp / "origin.git").as_posix()
    mod.CENTRAL = {**mod.CENTRAL, "runner": "docker"}  # unattended merge needs both
    mod.CONFIG.pop("merge", None)
    return mod


def setup(tmp, extra):
    """origin with main; the job's branch with one reviewed commit, then `extra` (None, or (path, text)) on top; main
    then moves on with an unrelated commit, so every merge below is a base merge."""
    origin, wt = tmp / "origin.git", tmp / "wt"
    run_git(["git", "init", "-q", "--bare", "-b", "main", str(origin)])
    run_git(["git", "clone", "-q", str(origin), str(wt)])
    for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
        sh(wt, "config", k, v)
    sh(wt, "checkout", "-qb", "main")
    commit(wt, "app.py", "x = 1\n", "base")
    sh(wt, "push", "-q", "origin", "main")
    sh(wt, "checkout", "-qb", "factory/364-test")
    reviewed = commit(wt, "app.py", "x = 2\n", "the change")
    if extra:
        commit(wt, extra[0], extra[1], "after the reviews")
    other = tmp / "other"
    run_git(["git", "clone", "-q", str(origin), str(other)])
    for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
        sh(other, "config", k, v)
    commit(other, "base.py", "y = 1\n", "main moves on")
    sh(other, "push", "-q", "origin", "main")
    return wt, reviewed


def make_job(mod, wt, reviewed):
    d = mod.JOBS / "364-test"
    (d / "round-1").mkdir(parents=True)
    (d / "spec.md").write_text("## Acceptance criteria\n1. AC-1: works\n", encoding="utf-8")
    (d / "round-1" / "checks.md").write_text(f"GATE: PASS\nCOMMIT: {reviewed}\n", encoding="utf-8")
    (d / "round-1" / "review-code.md").write_text(
        f"VERDICT: PASS\nCOMMIT: {reviewed}\n\n## Summary\n- ok\n\n## Evidence\n- factory/bin/job:1: ok\n\n"
        "## Acceptance\n- AC-1: PASS\n", encoding="utf-8")
    (d / "decision.md").write_text("APPROVE\n\n## Why\nok\n", encoding="utf-8")
    j = {"id": "364-test", "issue": 364, "title": "Test job", "stage": "approve", "round": 1, "round_limit": 3,
         "pr": 42, "branch": "factory/364-test", "worktree": str(wt), "intake": None, "gate": "PASS", "risk": "low",
         "agents": {"reviewers": {"code": "haiku"}}, "reviews": {"code": "PASS"}, "always_stop": [],
         "reviewed_head": reviewed}
    mod.save(j)
    return j


def merge(mod, j):
    """merge_alone with GitHub, CI and the gate's checks stood in. Returns the commits merge_when_allowed was given."""
    merged = []
    rd = lambda: mod.JOBS / j["id"] / f"round-{json.loads((mod.JOBS / j['id'] / 'job.json').read_text())['round']}"

    def fake_run(cmd, *a, **kw):
        if len(cmd) > 1 and str(cmd[1]).endswith("gate"):  # the merge gate passes the worktree's head
            (rd() / "merge-checks.md").write_text(f"GATE: PASS\nCOMMIT: {sh(j['worktree'], 'rev-parse', 'HEAD')}\n\n",
                                                  encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="gate: PASS", stderr="")
        if "--delete" in cmd:  # the engine's clone deletes the merged branch; there is none here
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return REAL_RUN(cmd, *a, **kw)

    mod.subprocess.run = fake_run
    mod.cost_usd = lambda job: 0.0
    mod.always_stop = lambda job: []
    mod.held_by_red_base = lambda job: False
    mod.file_flake_issue = lambda: None
    mod.wait_for_ci = lambda job: None
    mod.gh = lambda *a, **kw: ""
    mod.gh_json = lambda *a, **kw: {"isDraft": False, "baseRefName": "main", "mergeable": "MERGEABLE"}
    mod.pr_state = lambda job: "MERGED" if merged else "OPEN"
    mod.merge_when_allowed = lambda job, sha: merged.append(sha)
    mod.remove_worktree = lambda job, keep_copy=False: None
    mod.escalate = lambda job, why: (_ for _ in ()).throw(AssertionError(f"escalated: {why}"))
    try:
        mod.merge_alone(j)
    finally:
        mod.subprocess.run = REAL_RUN
    return merged


def events(mod):
    return [json.loads(line) for line in (mod.JOBS / "events.jsonl").read_text().splitlines()]


def run_case(extra):
    td = tempfile.TemporaryDirectory(prefix="factory-rm003-")
    tmp = Path(td.name)
    mod = load_job(tmp)
    wt, reviewed = setup(tmp, extra)
    j = make_job(mod, wt, reviewed)
    merged = merge(mod, j)
    saved = json.loads((mod.JOBS / j["id"] / "job.json").read_text())
    return td, mod, wt, reviewed, merged, saved


def test_unchanged_head_merges_after_a_base_merge():
    td, mod, wt, reviewed, merged, saved = run_case(None)
    with td:
        head = sh(wt, "rev-parse", "HEAD")
        assert head != reviewed and merged == [head], (merged, head)  # AC-3: the base merge alone asks for no review
        assert saved["stage"] == "merged", saved["stage"]


def test_fragment_only_change_merges():
    td, mod, wt, reviewed, merged, saved = run_case(("changelog.d/rm003-note.md", "### Fixed\n\n- `RM-003`: x\n"))
    with td:
        assert merged == [sh(wt, "rev-parse", "HEAD")], merged
        assert saved["stage"] == "merged", saved["stage"]


def test_non_fragment_under_changelog_d_goes_back_to_review():
    td, mod, wt, reviewed, merged, saved = run_case(("changelog.d/template.jinja", "{{ x }}\n"))
    with td:
        assert not merged, merged  # only a top-level .md file in changelog.d/ is a fragment
        assert saved["stage"] == "review", saved["stage"]


def test_forged_review_stamp_is_not_recorded():
    with tempfile.TemporaryDirectory(prefix="factory-rm003-forge-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        wt, reviewed = setup(tmp, None)
        j = make_job(mod, wt, reviewed)
        rv = mod.JOBS / j["id"] / "round-1" / "review-code.md"
        rv.write_text(rv.read_text().replace(f"COMMIT: {reviewed}\n", f"COMMIT: a\ncommit: {'d' * 40}\n"))
        mod.cost_usd = lambda job: 0.0
        assert mod.sync(j)["review_commits"] == {"code": None}  # only the line run writes counts


def test_stale_review_is_refused_whatever_the_reviewer_wrote_under_the_stamp():
    with tempfile.TemporaryDirectory(prefix="factory-rm091-stale-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        wt, reviewed = setup(tmp, ("app.py", "x = 3\n"))
        j = make_job(mod, wt, reviewed)
        head = sh(wt, "rev-parse", "HEAD")
        rv = mod.JOBS / j["id"] / "round-1" / "review-code.md"
        body = rv.read_text().split("\n", 2)[2]

        def refused(stamp):
            rv.write_text(f"VERDICT: PASS\n{stamp}\n{body}")
            try:
                mod.check_reviews_done(j)
            except mod.Refused as e:
                assert "written for another commit" in str(e), e
                return True
            return False

        assert refused(f"COMMIT: {reviewed}")
        assert refused(f"COMMIT: {reviewed}\ncommit: {head}")  # the engine's line wins over a later key
        assert refused("COMMIT: a")  # a malformed stamp is not an unstamped review
        assert not refused(f"COMMIT: {head}")


def test_code_change_goes_back_to_review():
    td, mod, wt, reviewed, merged, saved = run_case(("app.py", "x = 3\n"))
    with td:
        assert not merged, merged
        head = sh(wt, "rev-parse", "HEAD")
        assert saved["stage"] == "review" and saved["round"] == 2, (saved["stage"], saved["round"])
        assert saved["reviews"] == {"code": "pending"} and saved["reviewed_head"] is None, saved
        checks = (mod.JOBS / j_id(saved) / "round-2" / "checks.md").read_text()
        assert f"COMMIT: {head}" in checks and "GATE: PASS" in checks, checks  # the new round's reviewers read `head`
        row = events(mod)[-1]
        assert (row["from"], row["to"]) == ("merging", "review"), row
        assert "app.py" in row["why"] and reviewed in row["why"] and head in row["why"], row["why"]


def test_reviewed_head_is_recorded_with_the_verdicts():
    with tempfile.TemporaryDirectory(prefix="factory-rm003-rec-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        wt, reviewed = setup(tmp, None)
        j = make_job(mod, wt, reviewed)
        j.update(stage="review", reviewed_head=None)
        mod.save(j)
        mod.cost_usd = lambda job: 0.0
        mod.post_evidence = lambda job, written=None: None
        mod.file_follow_ups = lambda job: None
        mod.always_stop = lambda job: []
        j = mod.advance(mod.sync(j), "approve")
        assert j["review_commits"] == {"code": reviewed}, j["review_commits"]  # AC-1: with each verdict
        assert j["reviewed_head"] == reviewed, j["reviewed_head"]
        mod.save(j)
        row = events(mod)[-1]
        assert row["reviewed_head"] == reviewed and row["review_commits"] == {"code": reviewed}, row


def test_commit_after_the_reviewed_round_is_not_recorded_as_reviewed():
    with tempfile.TemporaryDirectory(prefix="factory-rm003-late-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        wt, reviewed = setup(tmp, ("app.py", "x = 3\n"))  # lands after checks.md was written for `reviewed`
        j = make_job(mod, wt, reviewed)
        rv = mod.JOBS / j["id"] / "round-1" / "review-code.md"  # an in-session review: no engine stamp
        rv.write_text(rv.read_text().replace(f"COMMIT: {reviewed}\n", ""))
        j.update(stage="review", reviewed_head=None)
        mod.save(j)
        mod.cost_usd = lambda job: 0.0
        mod.always_stop = lambda job: []
        j = mod.advance(mod.sync(j), "approve")
        assert j["reviewed_head"] is None, j["reviewed_head"]  # job merge then sends it back to review


def test_no_reviewed_head_counts_as_a_change():
    with tempfile.TemporaryDirectory(prefix="factory-rm003-none-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        wt, reviewed = setup(tmp, None)
        j = make_job(mod, wt, reviewed)
        j["reviewed_head"], j["review_commits"] = None, {"code": None}
        assert mod.unreviewed_files(j, reviewed) == ["(no reviewed head recorded)"]


def j_id(saved):
    return saved["id"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
