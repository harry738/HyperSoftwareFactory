"""RM-060: a project's optional policy.md beside its config.json is copied once per review round for the reviewers
to read and cite, its sha256 goes on each reviewer's usage row, and `factory check` reports whether there is one.
A policy.md that is a link or a folder stops the review instead of being skipped.

Run from anywhere: python factory/test_project_policy.py
Uses stand-ins for gh and claude; needs no Docker, network or model.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-project-policy-test-"))
HOME = TMP / "factory-home"
FAIL = f"{Path(sys.executable).as_posix()} -c \"import sys; sys.exit(1)\""
os.environ["FACTORY_HOME"] = str(HOME)
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

CONF = HOME / "projects" / "alpha"
RULES = b"# Policy\n\n1. No new dependency without a reason in the PR.\n"


def setup():
    CONF.mkdir(parents=True, exist_ok=True)
    (CONF / "config.json").write_text((BIN.parent / "config.json").read_text(encoding="utf-8"), encoding="utf-8")
    (CONF / "checks.sh").write_text("exit 0\n", encoding="utf-8")
    (HOME / "work" / "alpha" / "repo").mkdir(parents=True, exist_ok=True)


def check_row():
    env = {**os.environ, "FACTORY_GH": FAIL, "FACTORY_CLAUDE": FAIL}
    res = subprocess.run([sys.executable, "-X", "utf8", str(BIN / "factory"), "check", "alpha", "--json"],
                         capture_output=True, text=True, env=env, check=True)
    return next(r for r in json.loads(res.stdout) if r["id"] == "policy-md")


def test_no_policy_is_fine_and_reported():
    setup()
    assert proc.project_policy(CONF) is None
    assert proc.round_policy(CONF, TMP / "r0") is None and not (TMP / "r0" / "policy.md").exists()
    assert check_row() == {"id": "policy-md", "ok": True, "what": "policy.md for reviewers: none", "fix": "", "change": ""}


def test_a_policy_is_copied_once_per_round_and_hashed():
    setup()
    (CONF / "policy.md").write_bytes(RULES)
    want = hashlib.sha256(RULES).hexdigest()
    assert proc.project_policy(CONF) == (RULES, want)
    rd = TMP / "job" / "round-1"
    assert proc.round_policy(CONF, rd) == want and (rd / "policy.md").read_bytes() == RULES
    (CONF / "policy.md").write_bytes(b"changed mid-round\n")  # every reviewer in the round reads the same bytes
    assert proc.round_policy(CONF, rd) == want
    (CONF / "policy.md").write_bytes(RULES)
    assert check_row()["what"] == f"policy.md for reviewers: sha256 {want[:12]}"


def test_a_policy_that_is_not_a_plain_file_fails_closed():
    setup()
    (CONF / "policy.md").unlink(missing_ok=True)
    (CONF / "policy.md").mkdir()
    for call in (lambda: proc.project_policy(CONF), lambda: proc.round_policy(CONF, TMP / "r2")):
        try:
            call()
            assert False, "a folder named policy.md was accepted"
        except ValueError as e:
            assert "not a regular file" in str(e)
    r = check_row()
    assert not r["ok"] and r["fix"].endswith("make it a plain file or remove it"), r
    (CONF / "policy.md").rmdir()


def test_run_hands_it_to_reviewers_and_records_it():
    source = (BIN / "run").read_text(encoding="utf-8")
    review = source[source.index("def review(j):"):source.index("def step(j):")]
    assert 'proc.round_policy(LAYOUT["config"].parent, rd)' in review and "{cite}{extra}" in review
    assert 'return stop(j, f"policy.md: {e}; the reviewers do not start")' in review
    assert 'row["policy_md_sha256"] = hashlib.sha256(pol.read_bytes()).hexdigest()' in source


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
