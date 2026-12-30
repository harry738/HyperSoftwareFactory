"""RM-012 slice 1: with config.json evidence_gate on, always_stop holds a merge unless the job's signed evidence bundle
verifies and is for this round's reviewed head with a passing gate. review -> approve writes the round's bundle before
always_stop reads it. The bundle's policy-hash entry must be the policy in force when the stop reads it.

Run from anywhere: python factory/test_evidence_merge_stop.py
Uses the real ssh-keygen in a temporary home; prints a skip line and exits 0 when it has no -Y sign.
No network or model.
"""

import hashlib
import contextlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import evidence  # noqa: E402
import proc  # noqa: E402

SHA, OTHER = "a" * 40, "b" * 40


def load_job(tmp):
    home = tmp / "home"
    (home / "projects" / "test").mkdir(parents=True, exist_ok=True)
    (home / "projects" / "test" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
    os.environ.update(FACTORY_HOME=str(home), FACTORY_PROJECT="test")
    spec = importlib.util.spec_from_loader("job_mod", importlib.machinery.SourceFileLoader("job_mod", str(BIN / "job")))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.JOBS = tmp / "jobs"
    mod.JOBS.mkdir(parents=True, exist_ok=True)
    mod.CONFIG = {"unattended_merge": True, "sensitive_paths": [], "risk_tiers": {}, "evidence_gate": True}
    mod.LABELS = {"human_merge": "human-merge", "needs_human": "needs-human"}
    mod.BASE, mod.DOCKER = "main", False
    mod.gh_json = lambda *a, **kw: {"labels": []}  # no labels: only the evidence stop can apply
    mod.gh = lambda *a, **kw: ""  # the human-merge PR label an always-stop adds (RM-082)
    mod.changed_files = lambda job: []
    mod.change = lambda job: contextlib.nullcontext(tmp)  # no repository: the bundle's base is None
    mod.current_policy = lambda: "c" * 12 + "." + "d" * 12
    return mod


def make_job(mod, tmp, round_=1):
    j = {"id": "012-test", "issue": 12, "title": "Test", "stage": "approve", "round": round_, "round_limit": 3,
         "pr": 42, "branch": "factory/012-test", "worktree": str(tmp), "intake": None, "gate": "PASS",
         "reviewed_head": SHA, "agents": {"reviewers": {"code": "haiku"}}, "reviews": {"code": "PASS"},
         "always_stop": []}
    d = mod.JOBS / j["id"]
    (d / f"round-{round_}").mkdir(parents=True, exist_ok=True)
    (d / "spec.md").write_text("## Acceptance criteria\n1. AC-1: works\n", encoding="utf-8")
    (d / "decision.md").write_text("APPROVE\n\n## Why\nok\n", encoding="utf-8")
    mod.save(j)
    return j


def bundle(mod, j, commit=SHA, round_=None, result="PASS", gate_commit=None):
    entries = [{"kind": "commit", "job": j["id"], "round": round_ or j["round"], "commit": commit},
               {"kind": "gate", "round": round_ or j["round"], "result": result, "commit": gate_commit or commit},
               {"kind": "criteria", "map": {"AC-1": {"criterion": "works", "reviews": {}}}}, *policy_entry(mod)]
    evidence.write(os.environ["FACTORY_HOME"], mod.JOBS / j["id"], entries)


def policy_entry(mod, policy=None):
    policy = mod.policy_snapshot() if policy is None else policy
    return [{"kind": evidence.POLICY, "sha256": evidence.policy_hash(policy), "policy": policy}]


LOG, LINES = b"AC-1 held\n", b'{"version": 1, "lines": {}}'


def proof_bundle(mod, j, rnd=None, log=LOG, lines=LINES):
    """A signed bundle with holdouts and mutation entries; the files they name are written when their hash is set."""
    rnd = j["round"] if rnd is None else rnd
    d = mod.JOBS / j["id"]
    sha = lambda b: None if b is None else hashlib.sha256(b).hexdigest()  # noqa: E731
    if log is not None:
        (d / "holdouts").mkdir(exist_ok=True)
        (d / "holdouts" / f"round-{rnd}-holdouts.log").write_bytes(log)
    if lines is not None:
        (d / f"round-{rnd}").mkdir(exist_ok=True)
        (d / f"round-{rnd}" / "checks-mutation-lines.json").write_bytes(lines)
    entries = [{"kind": "commit", "job": j["id"], "round": j["round"], "commit": SHA},
               {"kind": "gate", "round": j["round"], "result": "PASS", "commit": SHA,
                "required": ["holdouts", "mutation"]},
               {"kind": "criteria", "map": {"AC-1": {"criterion": "works", "reviews": {}}}},
               {"kind": "holdouts", "round": rnd, "commit": SHA, "result": "PASS", "log_sha256": sha(log)},
               {"kind": "mutation", "round": rnd, "commit": SHA, "result": "85.0 (minimum 80)", "score": 85.0,
                "min_score": 80, "lines_sha256": sha(lines)}, *policy_entry(mod)]
    evidence.write(os.environ["FACTORY_HOME"], d, entries)
    return d


def one_reason(stops):
    assert len(stops) == 1 and stops[0].startswith("evidence bundle:"), stops
    return stops[0]


def test_evidence_gate_on_tightens_on_any_set_value():
    assert [proc.evidence_gate_on(c) for c in ({}, {"evidence_gate": None}, {"evidence_gate": False})] == [False] * 3
    assert proc.evidence_gate_on({"evidence_gate": 0}) and proc.evidence_gate_on({"evidence_gate": "yes"})


def test_off_by_default_even_with_no_bundle():
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        for off in ({}, {"evidence_gate": False}):
            mod.CONFIG = {"unattended_merge": True, "sensitive_paths": [], "risk_tiers": {}, **off}
            assert mod.evidence_stop(j) == [] and mod.always_stop(j) == []


def test_valid_bundle_passes_and_each_fault_is_one_reason():
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td), round_=2)
        one_reason(mod.evidence_stop(j))  # no bundle file
        bundle(mod, j)
        assert mod.evidence_stop(j) == [] and mod.always_stop(j) == []
        path = mod.JOBS / j["id"] / evidence.BUNDLE
        b = json.loads(path.read_text(encoding="utf-8"))
        b["entries"][2]["map"]["AC-1"]["criterion"] = "workz"  # one entry edited after signing
        path.write_text(json.dumps(b), encoding="utf-8")
        one_reason(mod.evidence_stop(j))
        for kw in ({"commit": OTHER}, {"round_": 1}, {"result": "FAIL"}, {"result": None}, {"gate_commit": OTHER}):
            bundle(mod, j, **kw)  # result None: the stale build -> gate bundle
            one_reason(mod.evidence_stop(j))
        bundle(mod, j)  # a valid version 2 (HMAC) bundle: verify accepts it, the gate does not (no downgrade)
        home = Path(os.environ["FACTORY_HOME"])
        (home / evidence.KEY).write_text("k" * 64, encoding="ascii")
        b = json.loads(path.read_text(encoding="utf-8"))
        b.update(version=2, signature=evidence.hmac_sign(evidence.key(home), b["digest"]))
        assert evidence.verify(home, b) is None
        path.write_text(json.dumps(b), encoding="utf-8")
        assert "version 3" in one_reason(mod.evidence_stop(j))
        bundle(mod, j)
        j["reviewed_head"] = None
        assert "reviewed head" in one_reason(mod.evidence_stop(j))
        assert one_reason(mod.always_stop(j))


def test_untouched_proof_files_pass():  # #521
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        proof_bundle(mod, j)
        assert mod.evidence_stop(j) == [] and mod.always_stop(j) == []


def test_an_edited_holdouts_log_stops_the_merge():  # #521
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        d = proof_bundle(mod, j)
        with open(d / "holdouts" / "round-1-holdouts.log", "ab") as f:
            f.write(b"x")
        reason = one_reason(mod.evidence_stop(j))
        assert "holdouts/round-1-holdouts.log" in reason and "changed" in reason, reason
        one_reason(mod.always_stop(j))


def test_a_deleted_mutation_lines_file_stops_the_merge():  # #521
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        d = proof_bundle(mod, j)
        (d / "round-1" / "checks-mutation-lines.json").unlink()
        reason = one_reason(mod.evidence_stop(j))
        assert "checks-mutation-lines.json" in reason and "missing" in reason, reason


def test_proof_round_nulls_and_gate_off():  # #521
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        proof_bundle(mod, j, rnd=0)  # a round that is not a positive int
        one_reason(mod.evidence_stop(j))
        d = mod.JOBS / j["id"]
        shutil.rmtree(d / "holdouts")
        shutil.rmtree(d / "round-0")
        proof_bundle(mod, j, log=None, lines=None)  # null hashes name no file
        assert not (d / "holdouts").exists() and mod.evidence_stop(j) == []
        proof_bundle(mod, j)
        with open(d / "holdouts" / "round-1-holdouts.log", "ab") as f:
            f.write(b"x")
        one_reason(mod.evidence_stop(j))
        mod.CONFIG = {**mod.CONFIG, "evidence_gate": False}
        assert mod.evidence_stop(j) == []


def test_policy_hash_is_stable_across_key_order():
    a = {"protected_paths": ["x/*"], "unattended_merge": False, "merge_mode": None}
    b = dict(reversed(list(a.items())))
    assert list(a) != list(b) and evidence.policy_hash(a) == evidence.policy_hash(b)
    assert len(evidence.policy_hash(a)) == 64 and evidence.policy_hash(a) != evidence.policy_hash({**a, "x": 1})


def test_a_policy_change_between_sign_and_merge_is_refused():
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        mod.CENTRAL = {**mod.CENTRAL, "runner": "docker"}  # RM-002: unattended_merge only takes effect on docker
        signed = dict(mod.CONFIG, protected_paths=["factory/bin/*"], unattended_merge=False)
        for change in ({"protected_paths": []}, {"unattended_merge": True}, {"holdouts": True},
                       {"mutation": {"command": ["x"], "min_score": 80}}, {"merge": {"mode": "supervised"}}):
            mod.CONFIG = signed
            bundle(mod, j)
            assert mod.evidence_stop(j) == [], change  # the policy it was signed under: passes
            mod.CONFIG = {**signed, **change}
            reason = one_reason(mod.evidence_stop(j))
            assert "not the policy in force" in reason and "changed:" in reason, (change, reason)
        mod.CONFIG = signed
        bundle(mod, j)
        mod.CONFIG = {**signed, "evidence_gate": "yes"}  # still on, but another value: the effective one binds
        assert mod.evidence_stop(j) == []
        mod.CENTRAL = {**mod.CENTRAL, "runner": "local"}
        assert "runner" in one_reason(mod.evidence_stop(j))


def test_every_merge_and_review_requirement_key_is_bound():
    """The keys always_stop, route_reviewers, route and the merge gate read: changing one after signing is refused."""
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        signed, labels, base = dict(mod.CONFIG), dict(mod.LABELS), mod.BASE
        for change, key in (({"risk_paths": {"low": ["*"], "high": []}}, "risk_paths"),
                            ({"routing": {"low": {}, "medium": {}, "high": {}}}, "routing"),
                            ({"sensitive_reviewers": {}}, "sensitive_reviewers"),
                            ({"surface_reviewers": {}}, "surface_reviewers"),
                            ({"flaky_policy": "pass"}, "flaky_policy"),
                            ({"ci_override_wait_minutes": 0}, "ci_override_wait_minutes"),
                            ("label", "human_merge"), ("base", "base_branch")):
            mod.CONFIG, mod.LABELS, mod.BASE = signed, labels, base
            bundle(mod, j)
            assert mod.evidence_stop(j) == [], key
            if change == "label":  # renamed between approve and merge: always_stop would look for another label
                mod.LABELS = {**labels, "human_merge": "renamed"}
            elif change == "base":
                mod.BASE = "release"
            else:
                mod.CONFIG = {**signed, **change}
            reason = one_reason(mod.evidence_stop(j))
            assert "not the policy in force" in reason and key in reason, (key, reason)
        mod.CONFIG, mod.LABELS, mod.BASE = signed, labels, base


def test_a_bundle_without_a_policy_hash_is_refused():
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        entries = [{"kind": "commit", "job": j["id"], "round": 1, "commit": SHA},
                   {"kind": "gate", "round": 1, "result": "PASS", "commit": SHA},
                   {"kind": "criteria", "map": {"AC-1": {"criterion": "works", "reviews": {}}}}]
        for extra in ([], policy_entry(mod) * 2):
            evidence.write(os.environ["FACTORY_HOME"], mod.JOBS / j["id"], entries + extra)
            assert evidence.POLICY in one_reason(mod.evidence_stop(j)), extra


def drive_review_to_approve(mod, j, sha, post=None):
    """advance(review -> approve) with git, the reviews check and GitHub stood in for; write_evidence is the real one."""
    rd = mod.round_dir(j)
    (rd / "checks.md").write_text(f"GATE: PASS\nCOMMIT: {sha}\n", encoding="utf-8")
    (rd / "review-code.md").write_text("VERDICT: PASS\n\n## Acceptance\n- AC-1: PASS\n", encoding="utf-8")
    j.update(stage="review", reviews={"code": "PASS"})
    mod.check_reviews_done = lambda job: None
    mod.git = lambda job, *a, **kw: SimpleNamespace(returncode=0, stdout=sha + "\n", stderr="")
    mod.file_follow_ups = mod.stop_dev_server = lambda *a, **kw: None
    mod.comment = lambda *a, **kw: post and post(a)
    return mod.advance(j, "approve")


def test_review_to_approve_writes_the_bundle_before_always_stop():
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        bundle(mod, j, result=None)  # the build -> gate bundle: the gate had not run
        j = drive_review_to_approve(mod, j, SHA)
        assert j["stage"] == "approve" and j["reviewed_head"] == SHA, j
        assert j["always_stop"] == [], j["always_stop"]
        # merging -> review: next_round leaves the old bundle stale until the new round's approve writes it
        mod.next_round(j)
        j["reviewed_head"] = OTHER
        one_reason(mod.evidence_stop(j))
        j = drive_review_to_approve(mod, j, OTHER)
        assert j["round"] == 2 and j["always_stop"] == [] and mod.evidence_stop(j) == [], j


def test_a_builder_lab_removed_during_review_still_stops_the_merge():  # #514: a null builder family fails closed
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        j["agents"]["builder"] = "gonelab:x"  # its lab left the labs block during review
        claude = {"family": "anthropic", "models": {"opus": "anthropic"}, "roles": "*"}
        mod.CENTRAL = {**mod.CENTRAL, "separation": "shadow", "labs": {"claude": claude}}
        bundle(mod, j, result=None)
        j = drive_review_to_approve(mod, j, SHA)
        assert "builder" in one_reason(mod.evidence_stop(j)), j
        assert j["always_stop"], j


def test_a_raise_in_always_stop_posts_no_comment_and_approve_writes_once():
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        posted, writes, real_write, real_always = [], [], mod.write_evidence, mod.always_stop
        mod.write_evidence = lambda job: writes.append(job["round"]) or real_write(job)
        mod.always_stop = lambda job: (_ for _ in ()).throw(OSError("gh is down"))
        try:
            drive_review_to_approve(mod, j, SHA, posted.append)
            raise AssertionError("always_stop's raise was swallowed")
        except OSError:
            pass
        assert not posted, posted  # the retry will not post a second evidence comment
        mod.always_stop, writes[:] = real_always, []
        j = drive_review_to_approve(mod, j, SHA, posted.append)  # the retry
        assert writes == [1] and j["always_stop"] == [] and len(posted) == 1, (writes, j["always_stop"], posted)


def test_merge_alone_goes_to_needs_human_without_merging():
    with tempfile.TemporaryDirectory(prefix="factory-rm012-") as td:
        mod = load_job(Path(td))
        j = make_job(mod, Path(td))
        merged = []
        mod.cost_usd = lambda job: 0.0
        mod.pr_state = lambda job: "OPEN"
        mod.hand_to_human = mod.escalate = lambda *a, **kw: None
        mod.merge_when_allowed = lambda job, sha: merged.append(sha)
        mod.held_by_red_base = lambda job: (_ for _ in ()).throw(AssertionError("reached held_by_red_base"))
        assert one_reason(mod.always_stop(j))
        mod.merge_alone(j)
        saved = json.loads((mod.JOBS / j["id"] / "job.json").read_text(encoding="utf-8"))
        assert saved["stage"] == "needs-human" and not merged, saved
        one_reason(saved["always_stop"])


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
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
