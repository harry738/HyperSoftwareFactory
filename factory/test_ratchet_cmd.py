"""`factory ratchet <project> incident|link` (RM-111, #422): operator incidents as journal rows and their guard and
test links in jobs/ratchet.jsonl. Runs factory/bin/factory in a temporary FACTORY_HOME; no model, gh or network.

Run from anywhere: python factory/test_ratchet_cmd.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import kaizen  # noqa: E402

HOME = Path(tempfile.mkdtemp(prefix="factory-ratchet-cmd-test-")) / "home"
WORK = HOME / "work" / "demo"
JOBS = WORK / "jobs"
ROWS = WORK / "journal" / "rows.jsonl"
LINKS = JOBS / "ratchet.jsonl"
AT = "2026-03-01T09:00:00Z"
SHA = "abc1234"


def factory(*args):
    env = {**os.environ, "FACTORY_HOME": str(HOME), "PYTHONUTF8": "1"}
    return subprocess.run([sys.executable, str(BIN / "factory"), *args], env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=60, stdin=subprocess.DEVNULL)


def incident(ref, kind="work-loss", at=AT, text="lost a worktree"):
    return factory("ratchet", "demo", "incident", "--kind", kind, "--ref", ref, "--at", at, "--text", text)


def link(ref, guard="hooks/guard-work.py", test="test_guard.py", commit=SHA):
    return factory("ratchet", "demo", "link", "--ref", ref, "--guard", guard, "--test", test, "--commit", commit)


def snapshot():
    return tuple(p.read_bytes() if p.exists() else None for p in (ROWS, LINKS))


def refused(res, before, why=""):
    assert res.returncode != 0 and res.stderr.startswith("factory: "), (why, res.returncode, res.stdout, res.stderr)
    assert why in res.stderr, (why, res.stderr)
    assert snapshot() == before, f"refusal wrote a file: {why}"


def gaps():
    res = factory("kaizen", "demo", "--json")
    assert res.returncode == 0, res.stderr
    return {g["ref"]: g for g in json.loads(res.stdout)["ratchet_gaps"]}


def setup():
    (HOME / "projects" / "demo").mkdir(parents=True)
    (HOME / "projects" / "demo" / "config.json").write_text(json.dumps({"repo": "your-org/project-alpha"}))


def test_incident_without_jobs_folder_writes_the_5_1_row():
    res = incident("WL-1")
    assert res.returncode == 0 and res.stdout.strip() == "recorded work-loss WL-1", res.stdout + res.stderr
    raw = ROWS.read_bytes()
    assert raw.endswith(b"\n") and b"\r" not in raw and raw.count(b"\n") == 1
    row = json.loads(raw)
    assert row == {"v": 1, "at": AT, "day": "2026-03-01", "job": None, "issue": None, "closed_to": None,
                   "heading": "didnt_work", "kind": "work-loss", "text": "lost a worktree", "detail": {},
                   "source": "operator", "source_key": {"ref": "WL-1"}, "ref": "WL-1"}, row
    assert raw == (json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    assert gaps()["WL-1"]["missing"] == ["guard", "test"]


def test_second_incident_with_same_ref_is_refused_byte_identical():
    before = snapshot()
    refused(incident("WL-1", kind="escape", text="other text"), before, "ref WL-1 already recorded")


def test_operator_key_only_changes_operator_rows():
    assert kaizen._journal_key({"source": "operator", "ref": "X", "text": "a"}) == ("operator", "X")
    r = {"job": "j", "heading": "didnt_work", "text": "t", "source": "events"}
    assert kaizen._journal_key(r) == ("j", "didnt_work", "t")
    d = {"job": "j", "heading": "do_better", "kind": "repeat-class", "detail": {"class": "c"}, "source": "usage"}
    assert kaizen._journal_key(d) == ("j", "do_better", "repeat-class", "c")


def test_incident_refusals_write_nothing():
    JOBS.mkdir(parents=True, exist_ok=True)
    (JOBS / "042-some-job").mkdir()
    (JOBS / "free-ref").mkdir()
    (JOBS / "grading.jsonl").write_text(
        json.dumps({"at": AT, "job": "j-rev", "pr": 1, "grade": "reverted", "by": [2]}) + "\n"
        + json.dumps({"at": AT, "job": "j-hot", "pr": 2, "grade": "hot-fixed", "by": [3]}) + "\n", encoding="utf-8")
    before = snapshot()
    for res, why in (
        (incident("E-1", kind="bug"), "kind must be"),
        (incident("-bad"), "ref must match"),
        (incident("a" * 65), "ref must match"),
        (incident("has space"), "ref must match"),
        (incident("042-some-job"), "is a job id"),
        (incident("123-not-there"), "is a job id"),
        (incident("free-ref"), "is a job id"),
        (incident("j-rev"), "already a graded incident"),
        (incident("j-hot"), "already a graded incident"),
        (incident("E-1", at="2026-03-01 09:00:00Z"), "YYYY-MM-DDTHH:MM:SSZ"),
        (incident("E-1", at="2026-03-01T09:00:00+00:00"), "YYYY-MM-DDTHH:MM:SSZ"),
        (incident("E-1", at="2026-02-30T09:00:00Z"), "not a real date"),
        (incident("E-1", at="2026-03-01T25:00:00Z"), "not a real date"),
        (incident("E-1", at="2999-01-01T00:00:00Z"), "in the future"),
        (incident("E-1", text=""), "text is empty"),
        (incident("E-1", text="   "), "text is empty"),
        (incident("E-1", text="x" * 201), "longer than 200"),
        (incident("E-1", text="two\nlines"), "line-separator"),
        (incident("E-1", text="evil \u202e txt"), "line-separator"),
        (incident("E-1", text="para\u2028graph"), "line-separator"),
        (incident("E-1", text="tab\there"), "line-separator"),
        (factory("ratchet", "demo", "incident", "--kind", "escape", "--ref", "E-1", "--at", AT), "usage"),
        (factory("ratchet", "demo", "incident", "--kind", "escape", "--ref", "E-1", "--ref", "E-2", "--at", AT,
                 "--text", "t"), "usage"),
        (factory("ratchet", "demo", "incident", "--kind", "escape", "--ref", "E-1", "--at", AT, "--text", "t",
                 "extra"), "usage"),
        (factory("ratchet", "nope", "incident", "--kind", "escape", "--ref", "E-1", "--at", AT, "--text", "t"),
         "no project 'nope'"),
    ):
        refused(res, before, why)
    assert "E-1" not in gaps()


def test_link_refusals_write_nothing():
    assert incident("E-1", kind="escape", text="bug shipped").returncode == 0
    before = snapshot()
    for res, why in (
        (link("UNKNOWN"), "not an incident"),
        (link("j-clean"), "not an incident"),
        (link("E-1", guard=""), "guard is empty"),
        (link("E-1", guard="  "), "guard is empty"),
        (link("E-1", test=" "), "test is empty"),
        (link("E-1", guard="g" * 201), "longer than 200"),
        (link("E-1", test="t" * 201), "longer than 200"),
        (link("E-1", guard="a\nb"), "line-separator"),
        (link("E-1", guard="a\u202eb"), "line-separator"),
        (link("E-1", guard="a\u2028b"), "line-separator"),
        (link("E-1", test="a\nb"), "line-separator"),
        (link("E-1", test="a\u202eb"), "line-separator"),
        (link("E-1", test="a\u2028b"), "line-separator"),
        (link("E-1", commit="abc"), "commit must match"),
        (link("E-1", commit="ABC1234"), "commit must match"),
        (link("E-1", commit="g" * 8), "commit must match"),
        (factory("ratchet", "demo", "link", "--ref", "E-1", "--guard", "g", "--test", "t"), "usage"),
        (factory("ratchet", "demo", "link", "--ref", "E-1", "--guard", "g", "--guard", "h", "--test", "t",
                 "--commit", SHA), "usage"),
        (factory("ratchet", "nope", "link", "--ref", "E-1", "--guard", "g", "--test", "t", "--commit", SHA),
         "no project 'nope'"),
    ):
        refused(res, before, why)
    assert gaps()["E-1"]["missing"] == ["guard", "test"]


def test_ambiguous_ref_is_refused():
    assert incident("dup-1", kind="escape", text="shipped twice").returncode == 0
    with open(JOBS / "grading.jsonl", "a", encoding="utf-8") as f:  # graded after the incident was recorded
        f.write(json.dumps({"at": AT, "job": "dup-1", "pr": 9, "grade": "reverted", "by": [10]}) + "\n")
    before = snapshot()
    refused(link("dup-1"), before, "ref dup-1 is ambiguous")


def test_links_clear_grading_and_operator_gaps():
    assert {"j-rev", "E-1", "WL-1"} <= set(gaps())
    for ref in ("j-rev", "E-1"):
        res = link(ref)
        assert res.returncode == 0 and res.stdout.strip() == f"linked {ref}", res.stdout + res.stderr
    rows_ = [json.loads(line) for line in LINKS.read_bytes().split(b"\n") if line]
    assert [(r["ref"], r["kind"]) for r in rows_] == [("j-rev", "reverted"), ("E-1", "escape")], rows_
    for r in rows_:
        assert set(r) == {"ref", "kind", "guard", "test", "commit", "at"} and r["commit"] == SHA
        assert kaizen.AT_RE.fullmatch(r["at"]), r
    assert LINKS.read_bytes() == b"".join(
        (json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode() for r in rows_)
    left = gaps()
    assert "j-rev" not in left and "E-1" not in left and "WL-1" in left and "j-hot" in left, left


def test_second_complete_link_is_refused():
    before = snapshot()
    refused(link("E-1", guard="another guard"), before, "ref E-1 is already linked")


def test_record_link_creates_jobs_folder_and_uses_now():
    from datetime import datetime, timezone
    home = Path(tempfile.mkdtemp(prefix="factory-ratchet-lib-")) / "work" / "p"
    jobs = home / "jobs"
    kaizen.record_incident(jobs, "escape", "E-9", AT, "t")
    assert not jobs.exists()
    row = kaizen.record_link(jobs, "E-9", "g", "t", SHA, now=datetime(2026, 5, 1, 1, 2, 3, tzinfo=timezone.utc))
    assert row == {"ref": "E-9", "kind": "escape", "guard": "g", "test": "t", "commit": SHA,
                   "at": "2026-05-01T01:02:03Z"}
    assert kaizen.ratchet_gaps(jobs) == []
    empty = Path(tempfile.mkdtemp(prefix="factory-ratchet-lib-")) / "jobs"
    try:
        kaizen.record_link(empty, "E-9", "g", "t", SHA)
    except ValueError as e:
        assert "not an incident" in str(e)
    else:
        raise AssertionError("link with no incident must refuse")
    assert empty.is_dir() and not (empty / "ratchet.jsonl").exists()


def test_no_process_calls():
    src = (BIN / "kaizen.py").read_text(encoding="utf-8")
    body = src[src.index("# ---- Ratchet commands"):]
    for word in ("subprocess", "urllib", "socket", "GH", "CLAUDE"):
        assert word not in body, word


if __name__ == "__main__":
    setup()
    for name, fn in list(globals().items()):  # in file order: later tests build on earlier rows
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
