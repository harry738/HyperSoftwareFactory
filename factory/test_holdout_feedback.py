"""RM-070: `job feedback` refuses a job that holdouts are on for and that has no holdouts.sh, pointing to `job retry`.
Feedback would start round 2, where run refuses to write holdouts.sh, so the job could only stop again.

Run from anywhere: python factory/test_holdout_feedback.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"


def feedback(tmp, holdouts_sh):
    home = tmp / "home"
    conf, job = home / "projects" / "demo", home / "work" / "demo" / "jobs" / "j1"
    conf.mkdir(parents=True)
    job.mkdir(parents=True)
    (conf / "config.json").write_text(json.dumps({"base_branch": "main", "labels": {}, "concurrency": 1,
                                                  "holdouts": True}))
    state = {"id": "j1", "issue": 1, "stage": "needs-human", "stopped_in": "build", "round": 1, "round_limit": 3}
    (job / "job.json").write_text(json.dumps(state))
    if holdouts_sh:
        (job / "holdouts.sh").write_text("exit 0\n", newline="\n")
    env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8",
           "FACTORY_GH": f'"{sys.executable}" -c "import sys; sys.exit(1)"'}
    res = subprocess.run([sys.executable, str(BIN / "job"), "feedback", "j1"], input="do it again", env=env,
                         capture_output=True, text=True, timeout=120)
    return res, json.loads((job / "job.json").read_text()), state


def test_feedback_without_holdouts_sh_is_refused_and_points_to_retry():
    with tempfile.TemporaryDirectory(prefix="holdout-feedback-") as d:
        res, after, before = feedback(Path(d), False)
        assert res.returncode == 1 and "holdouts.sh" in res.stderr and "job retry" in res.stderr, res.stderr
        assert after == before, "the refused feedback changed the job"
        assert not list((Path(d) / "home" / "work" / "demo" / "jobs" / "j1").glob("feedback-*.md"))


def test_feedback_with_holdouts_sh_is_not_refused_for_it():
    with tempfile.TemporaryDirectory(prefix="holdout-feedback-") as d:
        res, _, _ = feedback(Path(d), True)
        assert "holdouts.sh" not in res.stderr, res.stderr


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
