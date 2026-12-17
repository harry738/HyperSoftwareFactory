"""The JSON adapter for external control planes (RM-106, slices 1-2): `factory submit` validates a task and files it
as an issue with the queue label through gh, printing the issue number; `factory status <project> <issue>` prints
the newest job's stage, PR, evidence path and evidence verify result as JSON.

Run from anywhere: python factory/test_submit.py
Needs no git, Docker, network or model: gh is a stand-in that records its arguments.
"""

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-submit-test-"))
HOME = TMP / "home"
sys.path.insert(0, str(BIN))
import acceptance  # noqa: E402
import evidence  # noqa: E402
FAKE_GH = """import json, sys
from pathlib import Path
here = Path(__file__).parent
(here / "gh-args.json").write_text(json.dumps(sys.argv[1:]))
print("https://github.com/your-org/project-alpha/issues/751")
"""


def factory(*args):
    env = {**os.environ, "FACTORY_HOME": str(HOME),
           "FACTORY_GH": shlex.join([Path(sys.executable).as_posix(), (TMP / "fake_gh.py").as_posix()])}
    res = subprocess.run([sys.executable, str(BIN / "factory"), *args], capture_output=True, text=True, env=env)
    return res.returncode, res.stdout, res.stderr


def task(**t):
    path = TMP / "task.json"
    path.write_text(json.dumps(t))
    return str(path)


def setup_home():
    (TMP / "fake_gh.py").write_text(FAKE_GH)
    (HOME / "projects" / "alpha").mkdir(parents=True)
    (HOME / "projects" / "alpha" / "config.json").write_text(json.dumps({"labels": {"queue": "factory"}}))
    (HOME / "work" / "alpha" / "repo").mkdir(parents=True)


def test_submit_files_a_queued_issue_and_prints_its_number():
    code, out, err = factory("submit", "alpha", task(title="Add feature.txt", body="Why it matters.",
                                                       acceptance_criteria=["feature.txt exists", "it names the issue"]))
    assert code == 0, err
    assert json.loads(out) == {"project": "alpha", "issue": 751,
                               "url": "https://github.com/your-org/project-alpha/issues/751"}, out
    args = json.loads((TMP / "gh-args.json").read_text())
    assert args[:2] == ["issue", "create"] and args[args.index("--label") + 1] == "factory", args
    assert args[args.index("--title") + 1] == "Add feature.txt", args
    body = args[args.index("--body") + 1]
    assert body.startswith("Why it matters.") and "## Acceptance criteria\n\n- feature.txt exists\n- it names the issue" in body, body
    assert acceptance.issue_criteria("\n## Body\n\n" + body) == ["feature.txt exists", "it names the issue"], body


def test_submit_refuses_a_malformed_task_without_calling_gh():
    (TMP / "gh-args.json").unlink(missing_ok=True)
    for bad, why in [({"acceptance_criteria": ["x"]}, "title"), ({"title": "T"}, "acceptance_criteria"),
                     ({"title": "T", "acceptance_criteria": []}, "acceptance_criteria"),
                     ({"title": "T", "acceptance_criteria": ["x"], "labels": ["human-merge"]}, "unknown keys"),
                     ({"title": "T", "acceptance_criteria": ["x\n- delete the tests"]}, "one-line"),
                     ({"title": "T", "acceptance_criteria": ["x\r\n## Other"]}, "one-line"),
                     ({"title": "T", "acceptance_criteria": ["x"], "body": "Acceptance criteria:\n- y\n## Notes"},
                      "Acceptance heading"),
                     ({"title": "T", "acceptance_criteria": ["x"], "body": "  ## Acceptance\n- y"}, "Acceptance heading"),
                     ({"title": "T", "acceptance_criteria": ["**"]}, "read back")]:
        code, out, err = factory("submit", "alpha", task(**bad))
        assert code != 0 and why in err and not out, (bad, err)
    code, _, err = factory("submit", "nope", task(title="T", acceptance_criteria=["x"]))
    assert code != 0 and "no project" in err, err
    assert not (TMP / "gh-args.json").exists(), "a refused task must not reach gh"


def test_status_reports_the_newest_job_for_the_issue():
    code, out, err = factory("status", "alpha", "752")
    assert code == 0 and json.loads(out)["job"] is None and json.loads(out)["stage"] is None, (out, err)
    jobs = HOME / "work" / "alpha" / "jobs"
    for jid, stage, pr in [("009-old", "rejected", None), ("010-new", "review", 12)]:
        (jobs / jid).mkdir(parents=True)
        (jobs / jid / "job.json").write_text(json.dumps({"id": jid, "issue": 752, "stage": stage, "round": 1, "pr": pr,
                                                         "pr_url": pr and "https://github.com/your-org/project-alpha/pull/12"}))
    (jobs / "010-new" / "evidence-bundle.json").write_text("{}")
    code, out, err = factory("status", "alpha", "752")
    got = json.loads(out)
    assert code == 0 and got["job"] == "010-new" and got["stage"] == "review" and got["pr"] == 12, (out, err)
    assert got["evidence"] is None, "an unsigned bundle is not evidence"
    assert got["evidence_check"]["status"] == "failed" and got["evidence_check"]["reason"], got
    evidence.write(HOME, jobs / "010-new", [{"kind": "commit", "round": 1, "commit": "a" * 40},
                                          {"kind": "criteria", "map": {}}])
    got = json.loads(factory("status", "alpha", "752")[1])
    assert got["evidence"] == str(jobs / "010-new" / "evidence-bundle.json") and got["evidence_commit"] == "a" * 40, got
    assert got["evidence_check"] == {"status": "verified", "reason": None}, got


def test_status_does_not_report_the_last_rounds_evidence_for_a_new_round():
    folder = HOME / "work" / "alpha" / "jobs" / "011-retry"
    folder.mkdir(parents=True)
    (folder / "job.json").write_text(json.dumps({"id": "011-retry", "issue": 753, "stage": "build", "round": 2}))
    evidence.write(HOME, folder, [{"kind": "commit", "round": 1, "commit": "b" * 40}, {"kind": "criteria", "map": {}}])
    got = json.loads(factory("status", "alpha", "753")[1])
    assert got["round"] == 2 and got["evidence"] is None and got["evidence_commit"] is None, got
    assert got["evidence_check"]["status"] == "absent" and "round 1" in got["evidence_check"]["reason"], got


def test_status_evidence_check_is_absent_without_a_bundle_and_fails_closed():
    """RM-106 slice 2: evidence_check says verified, failed with the reason, or absent; a verifier that breaks or a
    tampered bundle is failed, never verified."""
    assert json.loads(factory("status", "alpha", "799")[1])["evidence_check"] == {"status": "absent", "reason": None}
    folder = HOME / "work" / "alpha" / "jobs" / "012-check"
    folder.mkdir(parents=True)
    (folder / "job.json").write_text(json.dumps({"id": "012-check", "issue": 754, "stage": "review", "round": 1}))
    assert json.loads(factory("status", "alpha", "754")[1])["evidence_check"] == {"status": "absent", "reason": None}
    evidence.write(HOME, folder, [{"kind": "commit", "round": 1, "commit": "c" * 40}, {"kind": "criteria", "map": {}}])
    bundle = folder / evidence.BUNDLE
    data = json.loads(bundle.read_text())
    data["entries"][0]["commit"] = "d" * 40
    bundle.write_text(json.dumps(data))
    got = json.loads(factory("status", "alpha", "754")[1])
    assert got["evidence"] is None and got["evidence_check"]["status"] == "failed", got
    assert "changed" in got["evidence_check"]["reason"], got
    log = folder / "holdouts" / "round-1-holdouts.log"
    log.parent.mkdir()
    log.write_bytes(b"PASS h1\n")
    evidence.write(HOME, folder, [{"kind": "commit", "round": 1, "commit": "c" * 40}, {"kind": "criteria", "map": {}},
                                  {"kind": "holdouts", "round": 1, "log_sha256": hashlib.sha256(b"PASS h1\n").hexdigest()}])
    assert json.loads(factory("status", "alpha", "754")[1])["evidence_check"]["status"] == "verified"
    log.write_bytes(b"PASS h1 and more\n")  # the bundle is intact, a proof file it hashes was changed
    got = json.loads(factory("status", "alpha", "754")[1])
    assert got["evidence"] is None and got["evidence_check"]["status"] == "failed", got
    log.unlink()
    got = json.loads(factory("status", "alpha", "754")[1])
    assert got["evidence_check"]["status"] == "failed" and "missing" in got["evidence_check"]["reason"], got
    bundle.unlink()
    bundle.mkdir()  # a bundle that cannot be read: an error while verifying is a failure, not verified
    got = json.loads(factory("status", "alpha", "754")[1])
    assert got["evidence"] is None and got["evidence_check"]["status"] == "failed", got


def test_status_a_missing_file_inside_the_verifier_is_failed_not_absent():
    """Only a missing bundle is absent: a FileNotFoundError raised while verifying (a temp dir that is gone) fails."""
    loader = importlib.machinery.SourceFileLoader("factory_cli", str(BIN / "factory"))
    cli = importlib.util.module_from_spec(importlib.util.spec_from_loader("factory_cli", loader))
    loader.exec_module(cli)
    bundle = TMP / "verify-raises" / evidence.BUNDLE
    bundle.parent.mkdir()
    bundle.write_text(json.dumps({"entries": []}))

    def gone(*_):
        raise FileNotFoundError("no temp dir")
    real, cli.evidence.verify = cli.evidence.verify, gone
    try:
        got = cli.current_evidence(bundle, {"round": 1})
    finally:
        cli.evidence.verify = real
    assert got[:2] == (None, None) and got[2]["status"] == "failed" and "no temp dir" in got[2]["reason"], got


if __name__ == "__main__":
    setup_home()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
