"""RM-011: nothing the factory publishes to GitHub carries a term from <factory home>/denylist.txt.

Run from anywhere: python factory/test_publish_guard.py
No network, token, gh or claude: a temp factory home and a gh stand-in that records its calls.
"""

import importlib.machinery
import importlib.util
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
import setup  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-publish-guard-"))
HOME = TMP / "home"  # override any real home: the tests must not read or write it
(HOME / "projects" / "p").mkdir(parents=True)
(HOME / "projects" / "p" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
(HOME / "work" / "p" / "repo").mkdir(parents=True)
GH_CALLS = TMP / "gh-calls.jsonl"
STUB = TMP / "gh_stub.py"
STUB.write_text(f"import json, sys\nopen({GH_CALLS.as_posix()!r}, 'a').write(json.dumps(sys.argv[1:]) + chr(10))\n")
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="p",
                  FACTORY_GH=f"{shlex.quote(Path(sys.executable).as_posix())} {shlex.quote(STUB.as_posix())}")
TERM = "Project-Zebra"  # a placeholder, not a real name


def home(name, denylist=None):
    h = TMP / name
    h.mkdir()
    if denylist is not None:
        (h / "denylist.txt").write_text(denylist, encoding="utf-8")
    return h


def rows(h):
    log = h / "publish-guard.jsonl"
    return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def refused(text, h):
    try:
        proc.publish_guard(text, h)
    except proc.PublishRefused as e:
        return str(e)
    return None


def test_a_match_is_refused_and_logged_without_the_term():
    h = home("match", f"# private names\n\n{TERM}\n")
    why = refused(f"Fixes the {TERM} login page", h)
    assert why and "line 3" in why and f"{len(TERM)} characters" in why, why
    assert TERM.casefold() not in why.casefold(), "the error must not echo the term"
    assert rows(h) == [{"at": rows(h)[0]["at"], "publish_guard": "refused", "line": 3, "length": len(TERM)}]
    assert TERM.casefold() not in (h / "publish-guard.jsonl").read_text(encoding="utf-8").casefold()


def test_no_match_publishes_and_logs_nothing():
    h = home("clean", f"{TERM}\n")
    assert refused("Fixes the login page", h) is None
    assert rows(h) == []


def test_the_match_ignores_case():
    h = home("case", "project-ZEBRA\n")
    assert refused(f"about {TERM.upper()}", h) and refused(f"about {TERM.lower()}", h)


def test_comment_and_blank_lines_are_not_terms():
    h = home("comments", "# login\n   \n  # page\n")
    assert refused("Fixes the login page # with a hash", h) is None


def test_a_missing_denylist_allows_and_warns_once():
    h = home("missing")
    for _ in range(3):
        assert refused(f"anything, {TERM} too", h) is None
    assert [r["publish_guard"] for r in rows(h)] == ["no-denylist"]


def test_an_unreadable_denylist_fails_closed():
    h = home("unreadable")
    (h / "denylist.txt").mkdir()  # a folder where the file should be
    try:
        proc.publish_guard("text", h)
    except proc.PublishRefused:
        raise AssertionError("a read error is not a refusal")
    except OSError:
        return
    raise AssertionError("an unreadable denylist must not let the text through")


def test_guard_gh_checks_what_gh_publishes():
    h = home("gh", f"{TERM}\n")
    for args in (["pr", "create", "--title", f"t {TERM}"], ["issue", "comment", "3", "--body", TERM],
                 ["pr", "edit", "4", "--body", TERM], ["issue", "create", "--title", "t", "--body-file", "-"],
                 ["api", "-X", "POST", "repos/{owner}/{repo}/issues/1/comments", "-f", f"body={TERM}"]):
        try:
            proc.guard_gh(args, TERM if "--body-file" in args else None, h)
        except proc.PublishRefused:
            continue
        raise AssertionError(f"not refused: {args}")
    proc.guard_gh(["pr", "view", "4", "--json", "body", "--jq", TERM], None, h)  # a read publishes nothing
    proc.guard_gh(["api", f"repos/{{owner}}/{{repo}}/issues?q={TERM}"], None, h)
    proc.guard_gh(["issue", "create", "--repo", f"org/{TERM}", "--title", "t", "--body", "b"], None, h)


def load_job():
    loader = importlib.machinery.SourceFileLoader("job", str(BIN / "job"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("job", loader))
    loader.exec_module(module)
    return module


def test_the_engine_and_setup_route_through_the_guard():
    (HOME / "denylist.txt").write_text(f"{TERM}\n", encoding="utf-8")
    GH_CALLS.write_text("")
    job = load_job()
    try:
        job.gh("issue", "comment", "7", "--body", f"from {TERM}")
        raise AssertionError("job posted a denylisted comment")
    except job.Refused as e:
        assert "denylist" in str(e) and TERM.casefold() not in str(e).casefold()
    job.gh("issue", "comment", "7", "--body", "clean")
    with patch.object(setup.subprocess, "run") as ran:
        ok, _, err = setup.gh(TMP, "pr", "create", "--title", f"Onboarding {TERM}", "--body", "b")
    assert not ok and "denylist" in err and not ran.called
    assert [c[:2] for c in map(json.loads, GH_CALLS.read_text().splitlines())] == [["issue", "comment"]]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
