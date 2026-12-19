"""Issue #323 (RM-013): merge_alone checks always_stop before approve -> merging and keeps the post-CI recheck.

Run from anywhere: python factory/test_i323_always_stop.py
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))


def load_job(tmp):
    home = tmp / "home"
    (home / "projects" / "test").mkdir(parents=True, exist_ok=True)
    (home / "projects" / "test" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
    os.environ.update(FACTORY_HOME=str(home), FACTORY_PROJECT="test")
    spec = importlib.util.spec_from_loader("job_mod", importlib.machinery.SourceFileLoader("job_mod", str(BIN / "job")))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    jobs_dir = tmp / "jobs"
    jobs_dir.mkdir(parents=True, exist_ok=True)
    mod.JOBS = jobs_dir
    mod.CONFIG = {"unattended_merge": True, "sensitive_paths": [], "risk_tiers": {}, "evidence_gate": True}
    mod.CENTRAL = {**mod.CENTRAL, "runner": "docker"}  # unattended merge needs both
    mod.LABELS = {"human_merge": "human-merge", "needs_human": "needs-human"}
    mod.BASE = "main"
    mod.DOCKER = False
    return mod


def make_approved_job(mod, tmp, job_id="323-test"):
    d = mod.JOBS / job_id
    (d / "round-1").mkdir(parents=True, exist_ok=True)
    (d / "spec.md").write_text("## Acceptance criteria\n1. AC-1: works\n", encoding="utf-8")
    (d / "round-1" / "checks.md").write_text("GATE: PASS\nCOMMIT: abc123\n", encoding="utf-8")
    (d / "round-1" / "review-code.md").write_text(
        "VERDICT: PASS\n\n## Summary\n- ok\n\n## Evidence\n- factory/bin/job:1: ok\n\n## Acceptance\n- AC-1: PASS\n",
        encoding="utf-8",
    )
    (d / "decision.md").write_text("APPROVE\n\n## Why\nok\n", encoding="utf-8")
    j = {
        "id": job_id,
        "issue": 323,
        "title": "Test job",
        "stage": "approve",
        "round": 1,
        "round_limit": 3,
        "pr": 42,
        "branch": "factory/323-test",
        "worktree": str(tmp),
        "intake": None,
        "gate": "PASS",
        "reviewed_head": "abc123",  # RM-003: approve records the reviewed head (#364)
        "agents": {"reviewers": {"code": "haiku"}},
        "reviews": {"code": "PASS"},
        "always_stop": [],
    }
    mod.save(j)
    return j


def test_merge_alone_checks_always_stop_before_merging_and_pushing():
    with tempfile.TemporaryDirectory(prefix="factory-i323-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        j = make_approved_job(mod, tmp)

        stages_saved = []
        orig_save = mod.save

        def spy_save(job):
            stages_saved.append(job["stage"])
            return orig_save(job)

        pushed = []
        pr_ready = []
        mod.save = spy_save
        mod.cost_usd = lambda job: 0.0
        mod.always_stop = lambda job: ["the issue is labelled `human-merge`"]
        mod.pr_state = lambda job: "OPEN"
        mod.held_by_red_base = lambda job: (_ for _ in ()).throw(AssertionError("reached held_by_red_base"))
        mod.hand_to_human = lambda job: None
        mod.git = lambda job, *args, **kwargs: (
            pushed.append(args) if args and args[0] == "push" else SimpleNamespace(returncode=0, stdout="", stderr="")
        )
        mod.gh = lambda *args, **kwargs: pr_ready.append(args) if args[:2] == ("pr", "ready") else ""
        mod.gh_json = lambda *args, **kwargs: {"isDraft": True}

        mod.merge_alone(j)

        assert "merging" not in stages_saved, f"job transitioned to merging: {stages_saved}"
        assert not pushed, f"git push was called: {pushed}"
        assert not pr_ready, f"gh pr ready was called: {pr_ready}"
        saved = json.loads((mod.JOBS / j["id"] / "job.json").read_text(encoding="utf-8"))
        assert saved["stage"] == "needs-human", saved
        assert saved["always_stop"] == ["the issue is labelled `human-merge`"], saved


def test_merge_alone_keeps_post_ci_always_stop_recheck():
    with tempfile.TemporaryDirectory(prefix="factory-i323-recheck-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        j = make_approved_job(mod, tmp, "323-recheck")

        stop_calls = []

        def dynamic_stops(job):
            stop_calls.append(job["stage"])
            return [] if len(stop_calls) == 1 else ["the issue is labelled `human-merge`"]

        merged_called = []
        pushed = []
        mod.cost_usd = lambda job: 0.0
        mod.always_stop = dynamic_stops
        mod.pr_state = lambda job: "OPEN"
        mod.held_by_red_base = lambda job: False
        mod.hand_to_human = lambda job: None
        mod.wait_for_ci = lambda job: None
        mod.file_flake_issue = lambda: None
        mod.merge_when_allowed = lambda job, sha: merged_called.append(sha)
        mod.subprocess.run = lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr="")
        mod.round_record = SimpleNamespace(read_review=mod.round_record.read_review,
                                           read_gate=lambda p: {"COMMIT": "abc123"})  # what merge-checks.md names

        def fake_git(job, *args, **kwargs):
            if args and args[0] == "push":
                pushed.append(args)
            if args and args[0] == "rev-parse":
                return SimpleNamespace(returncode=0, stdout="abc123\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        mod.git = fake_git
        mod.gh = lambda *args, **kwargs: ""
        mod.gh_json = lambda *args, **kwargs: {"isDraft": False, "baseRefName": "main", "mergeable": "MERGEABLE"}

        mod.merge_alone(j)

        assert len(stop_calls) == 2, f"expected 2 always_stop checks (pre-merging + post-CI), got {stop_calls}"
        assert pushed, "expected branch push before post-CI recheck"
        assert not merged_called, f"merge_when_allowed should not be called: {merged_called}"
        saved = json.loads((mod.JOBS / j["id"] / "job.json").read_text(encoding="utf-8"))
        assert saved["stage"] == "needs-human", saved
        assert saved["always_stop"] == ["the issue is labelled `human-merge`"], saved


def test_merge_alone_stops_when_config_changes_during_ci_wait():
    """#543 review: an edit to config.json during the CI wait stops the merge, since CONFIG is the old policy."""
    with tempfile.TemporaryDirectory(prefix="factory-i323-moved-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        j = make_approved_job(mod, tmp, "323-moved")
        merged_called = []
        mod.cost_usd = lambda job: 0.0
        mod.always_stop = lambda job: []
        mod.pr_state = lambda job: "OPEN"
        mod.held_by_red_base = lambda job: False
        mod.hand_to_human = lambda job: None
        mod.file_flake_issue = lambda: None
        mod.merge_when_allowed = lambda job, sha: merged_called.append(sha)
        mod.subprocess.run = lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr="")
        mod.round_record = SimpleNamespace(read_review=mod.round_record.read_review,
                                           read_gate=lambda p: {"COMMIT": "abc123"})
        conf = tmp / "home" / "projects" / "test" / "config.json"

        def ci_wait_with_edit(job):  # the operator switches to supervised while CI runs
            conf.write_text(conf.read_text().replace("{", '{"merge": {"mode": "supervised"},', 1))

        mod.wait_for_ci = ci_wait_with_edit
        mod.git = lambda job, *a, **kw: SimpleNamespace(returncode=0, stdout="abc123\n" if a[:1] == ("rev-parse",) else "", stderr="")
        mod.gh = lambda *args, **kwargs: ""
        mod.gh_json = lambda *args, **kwargs: {"isDraft": False, "baseRefName": "main", "mergeable": "MERGEABLE"}

        mod.merge_alone(j)

        assert not merged_called, f"merge_when_allowed should not be called: {merged_called}"
        saved = json.loads((mod.JOBS / j["id"] / "job.json").read_text(encoding="utf-8"))
        assert saved["stage"] == "needs-human", saved


def test_approve_to_merging_is_refused_naming_why_without_the_docker_runner_or_the_evidence_gate():
    """RM-002: job refuses approve -> merging, naming merge_problem's reason, on the local runner or with the gate off."""
    with tempfile.TemporaryDirectory(prefix="factory-i323-refuse-") as td:
        tmp = Path(td)
        mod = load_job(tmp)
        docker = mod.CENTRAL
        for central, config, why in [({**docker, "runner": "local"}, mod.CONFIG, 'needs runner "docker"'),
                                     ({k: v for k, v in docker.items() if k != "runner"}, mod.CONFIG, 'needs runner "docker"'),
                                     (docker, {**mod.CONFIG, "evidence_gate": False}, "needs the evidence gate on")]:
            mod.CENTRAL, mod.CONFIG = central, config
            j = make_approved_job(mod, tmp)
            try:
                mod.advance(dict(j), "merging")
                raise AssertionError(f"approve -> merging was allowed: {central}, {config}")
            except mod.Refused as e:
                assert why in str(e) and str(e).endswith(": go to needs-human"), e
        mod.CENTRAL, mod.CONFIG = docker, {**mod.CONFIG, "evidence_gate": True}
        assert mod.advance(dict(make_approved_job(mod, tmp)), "merging")["stage"] == "merging"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
