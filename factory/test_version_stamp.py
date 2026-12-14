"""The build identity stamped into what HSF writes (RM-108, slice 2): an "hsf" field on every events.jsonl and
usage.jsonl row, roadmap.runs.jsonl line and policy-revisions.jsonl row, created_by and stage_runs in job.json,
and the footer line "HSF <identity> · policy <id>" on every PR body and comment the engine posts.

Run from anywhere: python factory/test_version_stamp.py
Needs git. Uses stand-ins for gh; needs no Docker, network or model.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-stamp-test-"))
HOME = TMP / "factory-home"
FAIL = f"{Path(sys.executable).as_posix()} -c \"import sys; sys.exit(1)\""  # gh: nothing works
os.environ.update({"FACTORY_HOME": str(HOME), "FACTORY_PROJECT": "stamp", "FACTORY_GH": FAIL})
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
import version  # noqa: E402

IDENTITY = version.identity()
JOBS = HOME / "work" / "stamp" / "jobs"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


write(HOME / "config.json", {"stage_budget_usd": 5})
write(HOME / "projects" / "stamp" / "config.json",
      {**json.loads((BIN.parent / "config.json").read_text(encoding="utf-8")), "repo": "your-org/project-alpha"})
JOBS.mkdir(parents=True, exist_ok=True)


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_the_identity_is_worked_out_once_per_process():
    calls = []
    real, proc._hsf = version.identity, None
    version.identity = lambda *a: calls.append(1) or "9.9.9+abc1234"
    try:
        assert proc.hsf() == proc.hsf() == "9.9.9+abc1234" and len(calls) == 1, calls
    finally:
        version.identity, proc._hsf = real, None
    identity_re = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?\+\S+")
    assert proc.hsf() == IDENTITY and identity_re.fullmatch(IDENTITY), IDENTITY
    assert identity_re.fullmatch("0.2.0-rc.1+abc"), "prerelease identities must be accepted"


def test_the_footer_ends_the_text_and_comes_off_again():
    body = proc.footer("Closes #143\n", "aaaaaaaaaaaa.bbbbbbbbbbbb")
    assert body == f"Closes #143\n\nHSF {IDENTITY} · policy aaaaaaaaaaaa.bbbbbbbbbbbb", body
    assert proc.without_footer(body) == "Closes #143", body
    # only a last line of its own is a footer: text that merely mentions one is kept
    said = "see HSF 0.1.0+abc1234 · policy x.y"
    assert proc.without_footer(said) == said


def test_policy_revision_and_approval_rows_carry_it():
    proc.record_policy(str(HOME), "stamp")
    revisions = rows(HOME / proc.POLICY_REVISIONS)
    assert revisions and all(r["hsf"] == IDENTITY for r in revisions), revisions
    # the content hash stays the id: recording the same files again adds no row, whatever the build
    proc._hsf = "9.9.9+fffffff"
    try:
        proc.record_policy(str(HOME), "stamp")
    finally:
        proc._hsf = None
    assert len(rows(HOME / proc.POLICY_REVISIONS)) == len(revisions)
    proc.approved(JOBS, "fix", 144, "shown", "nope")
    assert rows(JOBS / "events.jsonl")[-1] == {**rows(JOBS / "events.jsonl")[-1], "approval": "fix", "ok": False,
                                               "hsf": IDENTITY}


# Run in its own process: job re-executes itself in UTF-8 mode on Windows (proc.setup).
JOB_STEPS = """
import json, os, runpy, sys
sys.path.insert(0, os.path.dirname(sys.argv[1]))
g = runpy.run_path(sys.argv[1], run_name="job_under_test")["comment"].__globals__  # the live globals, not a copy
proc, posted = g["proc"], []
g["gh_json"] = lambda *a: {"comments": [{"body": b} for b in posted]}
g["gh"] = lambda *a: posted.append(a[a.index("--body") + 1]) or ""
job = {"id": "145-x", "issue": 145, "stage": "intake", "round": 0, "started": None}
g["save"](job)
job["stage"] = "spec"
g["save"](job)
g["save"](job)  # a save that changes neither stage nor round adds no run
g["comment"]("pr", 145, "### Factory: approved")
proc._hsf = "9.9.9+fffffff"  # a re-run under another build finds the same comment by its text
g["comment"]("pr", 145, "### Factory: approved")
print(json.dumps({"posted": posted, "policy": g["current_policy"]()}))
"""


def test_job_stamps_events_job_json_and_what_it_posts():
    (JOBS / "145-x").mkdir()
    res = subprocess.run([sys.executable, "-X", "utf8", "-c", JOB_STEPS, str(BIN / "job")], capture_output=True,
                         text=True, encoding="utf-8")
    assert res.returncode == 0, res.stdout + res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    saved = json.loads((JOBS / "145-x" / "job.json").read_text())
    assert saved["stage_runs"] == [{"stage": "intake", "round": 0, "hsf": IDENTITY},
                                   {"stage": "spec", "round": 0, "hsf": IDENTITY}], saved
    events = [r for r in rows(JOBS / "events.jsonl") if r.get("job") == "145-x"]
    assert [e["to"] for e in events] == ["intake", "spec"] and all(e["hsf"] == IDENTITY for e in events), events
    assert out["posted"] == [f"<!-- factory -->\n### Factory: approved\n\nHSF {IDENTITY} · policy {out['policy']}"], out
    src = (BIN / "job").read_text(encoding="utf-8")
    assert '"created_by": proc.hsf()' in src
    assert src.count('"--body", proc.footer(') == 5, "comments, both PR bodies and both issue bodies carry the footer"
    assert src.count('"--body", ') == 5, "every body the engine posts carries the footer"


def test_run_policy_and_roadmap_rows_carry_it():
    run, policy, roadmap = ((BIN / n).read_text(encoding="utf-8") for n in ("run", "policy", "roadmap"))
    assert "HSF = proc.hsf()" in run and run.count('"hsf": HSF') == 3, "stage and council usage rows and the run's event rows"
    assert '"hsf": proc.hsf()}' in policy and '"reason": reason, "hsf": proc.hsf()}' in roadmap


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
