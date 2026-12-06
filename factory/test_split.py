"""RM-092 slice 1 wiring: `job split` files a NEEDS-SPLIT child list through gh, made fit to post, and keeps what
it filed when gh fails; `run`'s spec step puts the split's result or refusal in the stop reason.

Run from anywhere: python factory/test_split.py. Needs no network: gh is a stand-in that logs its calls.
"""

import importlib.machinery
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if not sys.flags.utf8_mode:  # as proc.setup() does when run loads: re-exec once, before any files are made
    sys.exit(subprocess.call([sys.executable, "-X", "utf8", *sys.argv]))
ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-split-test-"))
HOME, JOBS = TMP / "home", TMP / "home" / "work" / "demo" / "jobs"
(HOME / "projects" / "demo").mkdir(parents=True)
(HOME / "work" / "demo" / "repo").mkdir(parents=True)  # gh runs from the clone
shutil.copy(ROOT / "factory" / "config.json", HOME / "projects" / "demo" / "config.json")
GH = TMP / "gh.py"  # issue create -> a new number; --jq -> an id; fails on the call numbered in fail_at
GH.write_text("""import json, sys
from pathlib import Path
d = Path(sys.argv[0]).parent
calls = json.loads((d / "calls.json").read_text()) if (d / "calls.json").exists() else []
fail = (d / "fail_at").read_text() if (d / "fail_at").exists() else ""
if fail == str(len(calls)):
    sys.exit("gh: failed")
calls.append(sys.argv[1:])
(d / "calls.json").write_text(json.dumps(calls))
if sys.argv[1:3] == ["issue", "create"]:
    print(f"https://github.com/your-org/project-alpha/issues/{800 + sum(c[:2] == ['issue', 'create'] for c in calls)}")
elif "--jq" in sys.argv:
    print("9" + sys.argv[2].rsplit("/", 1)[-1])
""")
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="demo", PYTHONUTF8="1",
                  FACTORY_GH=shlex.join([Path(sys.executable).as_posix(), GH.as_posix()]))
for name in ("GH_TOKEN", "GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
    os.environ.pop(name, None)
TOKEN = "ghp_" + "a1b2c3d4e5f6g7h8"


def kids(body="Build it."):
    return [{"key": "a", "title": "First @someone", "body": body, "owns": ["src/a"]},
            {"key": "b", "title": "Second", "body": "Then this.", "owns": ["src/b"], "after": ["a"]}]


def setup(children, stage="spec", first="STATUS: NEEDS-SPLIT", fail_at=None):
    for f in ("calls.json", "fail_at"):
        (TMP / f).unlink(missing_ok=True)
    if fail_at is not None:
        (TMP / "fail_at").write_text(str(fail_at))
    shutil.rmtree(JOBS, ignore_errors=True)
    (JOBS / "job-5").mkdir(parents=True)
    (JOBS / "job-5" / "job.json").write_text(json.dumps({"id": "job-5", "issue": 5, "stage": stage, "round": 0}))
    (JOBS / "job-5" / "spec.md").write_text(f"{first}\n\n## Why\n\nToo big.\n\n## Children\n\n```json\n"
                                            + json.dumps(children) + "\n```\n")


def split():
    res = subprocess.run([sys.executable, str(BIN / "job"), "split", "job-5"], capture_output=True, text=True)
    calls = json.loads((TMP / "calls.json").read_text()) if (TMP / "calls.json").exists() else []
    return res, calls, json.loads((JOBS / "job-5" / "job.json").read_text())


def test_only_a_needs_split_spec_is_filed():
    for args in ({"stage": "build"}, {"first": "STATUS: BLOCKED"}):
        setup(kids(), **args)
        res, calls, _ = split()
        assert res.returncode == 1 and "has no NEEDS-SPLIT spec" in res.stderr and not calls, (args, res.stderr)


def test_titles_and_bodies_are_made_fit_to_post():
    setup(kids(f"Use {TOKEN} and ask @maintainer."))
    res, calls, saved = split()
    assert res.returncode == 0, res.stderr
    posted = json.dumps([c for c in calls if c[:2] == ["issue", "create"]], ensure_ascii=False)
    assert TOKEN not in posted and "[secret]" in posted, posted
    assert "@\u200bmaintainer" in posted and "@\u200bsomeone" in posted and "@maintainer" not in posted, posted
    assert {k: v["issue"] for k, v in saved["children"].items()} == {"a": 801, "b": 802}


def test_a_gh_failure_mid_way_keeps_what_was_filed_and_a_changed_list_is_refused():
    setup(kids(), fail_at=2)  # a and b are created; b's link fails
    res, _, saved = split()
    assert res.returncode == 1 and "gh: failed" in res.stderr, res.stderr
    assert {k: (v["issue"], v["linked"]) for k, v in saved["children"].items()} == {"a": (801, []), "b": (802, [])}
    spec = JOBS / "job-5" / "spec.md"
    spec.write_text(spec.read_text().replace("Then this.", "Something else."))
    res, calls, _ = split()
    assert res.returncode == 1 and "b was filed as #802 and is now changed" in res.stderr, res.stderr
    assert len(calls) == 2, calls  # refused before any gh call


def load_run():
    spec = importlib.util.spec_from_loader("run", importlib.machinery.SourceFileLoader("run", str(BIN / "run")))
    sys.path.insert(0, str(BIN))
    run = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run)
    return run


def test_run_puts_the_split_in_the_stop_reason_and_still_stops():
    run, stopped = load_run(), []
    run.run_agent = lambda *a, **k: True  # the spec writer already wrote spec.md
    run.stop = lambda j, why: stopped.append(why) or False
    for children, want in ((kids(), "job-5: filed #801 (a) #802 (b)"),
                           ([kids()[0]], "the child list was refused: give a list of 2 to")):
        setup(children)
        assert run.step({"id": "job-5", "issue": 5, "stage": "spec"}) is False
        assert want in stopped[-1] and "STATUS: NEEDS-SPLIT" in stopped[-1], stopped[-1]


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn()
                print("ok", name)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
