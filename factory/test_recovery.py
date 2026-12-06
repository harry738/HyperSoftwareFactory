"""Heartbeat and crash recovery (RM-014, slice 2): a heartbeat keeps a claim alive past its lease, a killed process's
claim expires, and `factory run` recovers a job whose run was killed mid-stage and resumes it in that stage.

Run from anywhere: python factory/test_recovery.py
"""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import claim  # noqa: E402

BEATER = ("import sys, time; sys.path.insert(0, sys.argv[1]); import claim; from pathlib import Path\n"
          "d = Path(sys.argv[2]); claim.claim(d, 'job-1', 'beater', 0.6)\n"
          "with claim.heartbeat(d, 'job-1', 'beater', 0.6):\n"
          "    print('beating', flush=True); time.sleep(600)")

# The stand-in Claude Code for intake kills the run that started it, mid-stage, as a crash or a power cut would.
KILLER = r'''import os, signal, subprocess, sys
a = sys.argv[2:]
if "-p" in a and "agent-intake" in a[a.index("--append-system-prompt-file") + 1]:
    os.kill(os.getppid(), getattr(signal, "SIGKILL", signal.SIGTERM))
    sys.exit(1)
sys.exit(subprocess.call([sys.executable, sys.argv[1], *a]))
'''


def test_a_heartbeat_outlives_its_lease_and_a_killed_process_lets_it_expire():
    d = Path(tempfile.mkdtemp(prefix="factory-recovery-test-"))
    beater = subprocess.Popen([sys.executable, "-c", BEATER, str(BIN), str(d)], stdout=subprocess.PIPE, text=True)
    assert beater.stdout.readline().strip() == "beating"
    time.sleep(1.5)  # over twice the lease
    took, holder = claim.claim(d, "job-1", "next-run", 60)
    assert not took and holder["owner"] == "beater", "the heartbeat did not keep the claim"
    beater.kill()
    beater.wait(timeout=60)
    time.sleep(1)
    rows = claim.recover(d, "next-run", lambda job: "building")
    assert [(r["type"], r["job"], r["stage"], r["expired_owner"]) for r in rows] == \
        [("claim-recovered", "job-1", "building", "beater")], rows
    assert not (d / "claims" / "job-1.json").exists()
    assert json.loads((d / "events.jsonl").read_text().splitlines()[-1])["type"] == "claim-recovered"
    assert claim.claim(d, "job-1", "next-run", 60) == (True, None)
    assert claim.recover(d, "other", lambda job: "x") == [], "a live claim was recovered"


def test_a_heartbeat_reports_a_lost_claim():
    d = Path(tempfile.mkdtemp(prefix="factory-recovery-test-"))
    claim.claim(d, "job-1", "a", 0.3)
    with claim.heartbeat(d, "job-1", "a", 0.3) as lost:
        (d / "claims" / "job-1.json").write_text(json.dumps({"owner": "b", "expires_at": time.time() + 60}))
        assert lost.wait(5), "the heartbeat did not notice the claim was taken"
    assert json.loads((d / "claims" / "job-1.json").read_text())["owner"] == "b"


def test_a_heartbeat_retries_a_passing_error_and_fails_closed_on_two_in_a_row():
    d, real, fails = Path(tempfile.mkdtemp(prefix="factory-recovery-test-")), claim.renew, []

    def flaky(*args):
        if fails and fails.pop(0):
            raise PermissionError("replace raced a reader")
        return real(*args)
    claim.renew = flaky
    try:
        claim.claim(d, "job-1", "a", 0.6)
        fails[:] = [True]
        with claim.heartbeat(d, "job-1", "a", 0.6) as lost:
            time.sleep(1.5)  # one failed beat, then renewals, past the lease of the claim's first write
            assert not lost.is_set(), "one passing error marked the claim lost"
            assert claim.claim(d, "job-1", "b", 60)[0] is False, "the claim was not renewed after the error"
            fails[:] = [True, True]
            assert lost.wait(5), "two failed renewals in a row did not mark the claim lost"
    finally:
        claim.renew = real


# The stand-in Claude Code for intake hands every claim to another owner, as a run that took the job would, and hangs.
THIEF = r'''import json, subprocess, sys, time
from pathlib import Path
a = sys.argv[3:]
if "-p" in a and "agent-intake" in a[a.index("--append-system-prompt-file") + 1]:
    for f in Path(sys.argv[2]).glob("*.json"):
        f.write_text(json.dumps({**json.loads(f.read_text()), "owner": "thief", "expires_at": time.time() + 600}))
    time.sleep(120)
    sys.exit(1)
sys.exit(subprocess.call([sys.executable, sys.argv[1], *a]))
'''


def test_factory_run_recovers_a_job_whose_run_was_killed_mid_stage():
    import test_run as tr  # the stand-in project, gh and claude, in a home of this test's own
    tr.set_up()
    tr.test_onboard_registers_clones_and_reports()
    (tr.TMP / "killer.py").write_text(KILLER)
    killer = f"{tr.PY} {(tr.TMP / 'killer.py').as_posix()} {(tr.TMP / 'fake_claude.py').as_posix()}"
    tr.factory("run", "demo", FACTORY_CLAUDE=killer)
    job_id, stage = tr.job(1)["id"], tr.job(1)["stage"]
    held = tr.JOBS / "claims" / f"{job_id}.json"
    dead = json.loads(held.read_text())
    assert stage == "intake" and dead["owner"].startswith("run-"), (stage, dead)
    res = tr.factory("run", "demo")
    assert f"claim: {job_id} is held by {dead['owner']}" in res.stdout, "a live lease was recovered"
    held.write_text(json.dumps({**dead, "expires_at": time.time() - 1}))  # its five minutes have passed
    res = tr.factory("run", "demo")
    out = res.stdout + res.stderr
    assert f"recovery: {job_id} was left in intake by {dead['owner']}" in out, out
    row = [e for e in map(json.loads, (tr.JOBS / "events.jsonl").read_text().splitlines())
           if e.get("type") == "claim-recovered"]
    assert [(r["job"], r["stage"], r["expired_owner"]) for r in row] == [(job_id, "intake", dead["owner"])], row
    assert res.returncode == 0 and tr.job(1)["stage"] == "needs-human", out
    assert tr.stages_run(1)[0] == "intake", tr.stages_run(1)
    assert not held.exists(), "the run kept its claim after it left the job"


def test_a_lost_claim_stops_the_running_stage_and_the_job():  # after the test above, in its home
    import test_run as tr
    tr.label(2)
    (tr.TMP / "thief.py").write_text(THIEF)
    thief = (f"{tr.PY} {(tr.TMP / 'thief.py').as_posix()} {(tr.TMP / 'fake_claude.py').as_posix()} "
             f"{(tr.JOBS / 'claims').as_posix()}")
    start = time.monotonic()
    res = tr.factory("run", "demo", FACTORY_CLAUDE=thief, FACTORY_LEASE_SECONDS="3")
    out = res.stdout + res.stderr
    assert time.monotonic() - start < 90, "the stage ran on after the claim was lost"
    assert "intake stopped: this run lost its claim on the job" in out, out
    assert res.returncode == 1 and tr.job(2)["stage"] == "intake", out
    assert json.loads((tr.JOBS / "claims" / f"{tr.job(2)['id']}.json").read_text())["owner"] == "thief", \
        "the run released a claim that was no longer its own"
    row = json.loads((tr.folder(2) / "usage.jsonl").read_text().splitlines()[-1])
    assert (row["how"], row["class"]) == ("lost", "lost"), row


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
