"""Claims with leases (RM-014, slice 1): two processes never both hold a job, an expired lease is reclaimed and
logged, and only the owner renews or releases. `factory run` claims each job before it moves it.

Run from anywhere: python factory/test_claims.py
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

RACER = ("import sys, time; sys.path.insert(0, sys.argv[1]); import claim; from pathlib import Path\n"
         "go = Path(sys.argv[2]) / 'go'\n"
         "while not go.exists(): time.sleep(0.001)\n"
         "print(claim.claim(Path(sys.argv[2]), 'job-1', sys.argv[3], 60)[0])")


def jobs():
    return Path(tempfile.mkdtemp(prefix="factory-claims-test-"))


def test_two_processes_never_both_take_a_job():
    for _ in range(5):
        d = jobs()
        racers = [subprocess.Popen([sys.executable, "-c", RACER, str(BIN), str(d), f"racer-{n}"],
                                   stdout=subprocess.PIPE, text=True) for n in range(2)]
        time.sleep(0.5)  # both are waiting on the start line
        (d / "go").touch()
        won = [p.communicate(timeout=60)[0].strip() for p in racers]
        assert sorted(won) == ["False", "True"], won
        assert json.loads((d / "claims" / "job-1.json").read_text())["owner"] in ("racer-0", "racer-1")


def test_a_live_claim_holds_and_only_its_owner_renews_or_releases():
    d = jobs()
    assert claim.claim(d, "job-1", "a", 60) == (True, None)
    took, holder = claim.claim(d, "job-1", "b", 60)
    assert not took and holder["owner"] == "a", holder
    assert claim.claim(d, "job-1", "a", 60) == (True, None), "the owner may claim again"
    assert not claim.renew(d, "job-1", "b", 60)
    claim.release(d, "job-1", "b")
    assert (d / "claims" / "job-1.json").exists(), "another owner released the claim"
    assert claim.renew(d, "job-1", "a", 60)
    claim.release(d, "job-1", "a")
    assert not (d / "claims" / "job-1.json").exists()
    assert not claim.renew(d, "job-1", "a", 60), "a released claim was renewed"
    assert claim.claim(d, "job-1", "b", 60) == (True, None)


def test_an_expired_lease_is_reclaimed_and_logged():
    d = jobs()
    assert claim.claim(d, "job-1", "dead-run", 0.01)[0]
    time.sleep(0.05)
    took, old = claim.claim(d, "job-1", "next-run", 60)
    assert took and old["owner"] == "dead-run", old
    row = json.loads((d / "events.jsonl").read_text().splitlines()[-1])
    assert (row["type"], row["job"], row["expired_owner"], row["owner"]) == \
        ("claim-reclaimed", "job-1", "dead-run", "next-run"), row
    assert not claim.renew(d, "job-1", "dead-run", 60), "the expired owner kept the job"


def test_an_unreadable_claim_is_never_reclaimed():
    d = jobs()
    (d / "claims").mkdir()
    for text in ("{not json", "[]", '{"owner": "a"}', "null", '{"owner": "a", "expires_at": true}',
                 '{"owner": "a", "expires_at": NaN}', '{"owner": "", "expires_at": 1}',
                 f'{{"owner": "a", "expires_at": {10**400}}}', f'{{"owner": "a", "expires_at": {-10**400}}}',
                 '{"owner": "a", "expires_at": 1e309}'):
        (d / "claims" / "job-1.json").write_text(text)
        took, holder = claim.claim(d, "job-1", "b", 60)
        assert not took and holder is claim.UNREADABLE, (text, holder)
        assert (d / "claims" / "job-1.json").read_text() == text


THIEF = r'''import json, re, subprocess, sys, time
from pathlib import Path
a = sys.argv[2:]  # another run takes the job while intake runs, then the stand-in Claude Code runs
if "-p" in a and "agent-intake" in a[a.index("--append-system-prompt-file") + 1]:
    folder = Path(re.search(r"Job folder: (.+?)/\. ", a[a.index("-p") + 1]).group(1))
    (folder.parent / "claims" / (folder.name + ".json")).write_text(
        json.dumps({"owner": "other-run", "expires_at": time.time() + 600}))
sys.exit(subprocess.call([sys.executable, sys.argv[1], *a]))
'''


def test_factory_run_leaves_a_held_job_stops_on_a_lost_claim_and_releases_its_own():
    import test_run as tr  # the stand-in project, gh and claude, in a home of this test's own
    tr.set_up()
    tr.test_onboard_registers_clones_and_reports()
    job_id = tr.job_cmd("create", "1").splitlines()[-1].strip()
    held = tr.JOBS / "claims" / f"{job_id}.json"
    held.parent.mkdir(exist_ok=True)
    held.write_text(json.dumps({"owner": "other-run", "expires_at": time.time() + 600}))
    before = (tr.job(1), tr.events(1))
    res = tr.factory("run", "demo")
    assert res.returncode == 0 and f"claim: {job_id} is held by other-run" in res.stdout, res.stdout + res.stderr
    assert (tr.job(1), tr.events(1)) == before and not tr.calls(), "a held job moved"
    assert json.loads(held.read_text())["owner"] == "other-run", "the run released a claim it did not hold"
    held.unlink()
    (tr.TMP / "thief.py").write_text(THIEF)
    res = tr.factory("run", "demo", FACTORY_CLAUDE=f"{tr.PY} {(tr.TMP / 'thief.py').as_posix()} "
                                                   f"{(tr.TMP / 'fake_claude.py').as_posix()}")
    assert res.returncode == 1 and "lost its claim on the job" in res.stdout, res.stdout + res.stderr
    assert tr.stages_run(1) == ["intake"], tr.stages_run(1)
    assert json.loads(held.read_text())["owner"] == "other-run", "the run released a claim it had lost"
    held.unlink()
    res = tr.factory("run", "demo")
    assert res.returncode == 0 and tr.job(1)["stage"] == "needs-human", res.stdout + res.stderr
    assert not held.exists(), "the run kept its claim after it left the job"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
