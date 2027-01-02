"""Checks the roadmap edit commands (`factory roadmap <project> add|set|pin|unpin|block|unblock|close|reopen|evidence`):
each success writes roadmap.json and one roadmap.edits.jsonl line, and each refusal exits 1 with nothing written.

Run from anywhere: python factory/test_roadmap_edit.py
Needs Python only. `gh` is a stand-in that is never called; no GitHub access and no model calls.
"""

import hashlib
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_roadmap_sync import Home, item, roadmap  # noqa: E402

KEYS = ["time", "origin", "command", "id", "before_sha256", "after_sha256"]


def two():
    return Home(roadmap(item("R1.1"), item("R1.2")))


def edits(h):
    log = h.conf / "roadmap.edits.jsonl"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def doc(h):
    return json.loads((h.conf / "roadmap.json").read_text(encoding="utf-8"))


def found(h, id):
    return next(i for i in doc(h)["items"] if i["id"] == id)


def edited(h, *args):
    """Run one edit that must succeed and log exactly one line, and return the edited item."""
    path = h.conf / "roadmap.json"
    before = path.read_bytes()
    res = h.run(*args)
    assert res.returncode == 0, (res.stdout, res.stderr)
    assert res.stdout == f"edited: {path}: {args[0]} {args[1]}\n", res.stdout
    after = path.read_bytes()
    assert after == (json.dumps(json.loads(after), indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    lines = edits(h)
    assert len(lines) == 1, lines
    assert list(lines[0]) == KEYS, lines[0]
    assert lines[0]["origin"] == "cli" and lines[0]["command"] == args[0] and lines[0]["id"] == args[1]
    assert lines[0]["before_sha256"] == hashlib.sha256(before).hexdigest()
    assert lines[0]["after_sha256"] == hashlib.sha256(after).hexdigest()
    assert time.strptime(lines[0]["time"], "%Y-%m-%dT%H:%M:%SZ")
    check = h.run("check")
    assert check.returncode == 0, check.stdout
    return found(h, args[1])


def refused(h, *args):
    """Run one edit that must be refused: exit 1, roadmap.json byte-identical, no log line, no temp file."""
    path = h.conf / "roadmap.json"
    before = path.read_bytes() if path.exists() else None
    res = h.run(*args)
    assert res.returncode == 1, (res.returncode, res.stdout, res.stderr)
    assert (path.read_bytes() if path.exists() else None) == before
    assert not edits(h)
    assert not [p for p in h.conf.iterdir() if p.name.endswith(".tmp")]
    return res.stdout


def test_add():
    h = two()
    new = edited(h, "add", "R9.1", "New thing")
    assert doc(h)["items"][-1] == new == {
        "id": "R9.1", "title": "New thing", "value": 3, "confidence": 0.5, "effort": 5, "depends_on": [],
        "blocker": False, "pinned": False, "never_queue": False, "source": "operator", "closed": None,
        "evidence": [], "notes": ""}
    h = two()
    new = edited(h, "add", "R9.2", "Another", "source=ci", "value=5")
    assert new["source"] == "ci" and new["value"] == 5 and "stage" not in new


def test_set():
    h = two()
    new = edited(h, "set", "R1.1", "effort=3", "notes=plain text", 'depends_on=["R1.2"]')
    assert new["effort"] == 3 and new["notes"] == "plain text" and new["depends_on"] == ["R1.2"]
    assert [i["id"] for i in doc(h)["items"]] == ["R1.1", "R1.2"]


def test_set_an_empty_string_and_the_last_pair_wins():
    h = two()
    new = edited(h, "set", "R1.1", "notes=", "value=4", "value=5")
    assert new["notes"] == "" and new["value"] == 5


def test_pin_and_unpin():
    h = two()
    assert edited(h, "pin", "R1.1")["pinned"] is True
    h = Home(roadmap({**item("R1.1"), "pinned": True}))
    assert edited(h, "unpin", "R1.1")["pinned"] is False


def test_block_and_unblock():
    h = two()
    assert edited(h, "block", "R1.1")["never_queue"] is True
    h = Home(roadmap({**item("R1.1"), "never_queue": True}))
    assert edited(h, "unblock", "R1.1")["never_queue"] is False


def test_close_done():
    assert edited(two(), "close", "R1.1", "done")["closed"] == {"as": "done"}


def test_close_superseded_with_a_reason():
    new = edited(two(), "close", "R1.1", "superseded", "--reason", "folded into R1.2")
    assert new["closed"] == {"as": "superseded", "reason": "folded into R1.2"}


def test_reopen():
    assert edited(Home(roadmap(item("R1.1", closed={"as": "done"}))), "reopen", "R1.1")["closed"] is None


def test_evidence():
    new = edited(two(), "evidence", "R1.1", "release gate met", "example.test/release")
    assert new["evidence"] == [{"level": "release gate met", "ref": "example.test/release"}]


def test_the_origin_is_dashboard_only_when_the_dashboard_says_so():
    os.environ.pop("FACTORY_ROADMAP_ORIGIN", None)
    for env, origin in (({"FACTORY_ROADMAP_ORIGIN": "dashboard"}, "dashboard"), ({}, "cli"),
                        ({"FACTORY_ROADMAP_ORIGIN": ""}, "cli"), ({"FACTORY_ROADMAP_ORIGIN": "approve"}, "cli"),
                        ({"FACTORY_ROADMAP_ORIGIN": "Dashboard"}, "cli"), ({"FACTORY_ROADMAP_ORIGIN": "run"}, "cli")):
        h = two()
        res = h.run("pin", "R1.1", **env)
        assert res.returncode == 0, (env, res.stdout, res.stderr)
        assert [line["origin"] for line in edits(h)] == [origin], (env, edits(h))


def test_a_no_op_edit_still_logs_a_line():
    assert edited(Home(roadmap({**item("R1.1"), "pinned": True})), "pin", "R1.1")["pinned"] is True


def test_an_edit_runs_no_gh_and_writes_no_other_file():
    h = two()
    edited(h, "pin", "R1.1")
    assert not (h.stand / "gh-calls.jsonl").exists()
    names = {p.name for p in h.conf.iterdir()}
    assert names == {"config.json", "roadmap.json", "roadmap.lock", "roadmap.edits.jsonl"}, names


# The edit log opens, takes part of a line and then fails, as a full disk does, and roadmap.json can be replaced only
# once: an edit that needs a second replace to undo itself stays in the file.
FULL_LOG = r"""
import builtins, os
swap, swaps = os.replace, []
def once(src, dst, *a, **kw):
    if str(dst).endswith("roadmap.json"):
        swaps.append(dst)
        if len(swaps) > 1:
            raise OSError(28, "No space left on device")
    return swap(src, dst, *a, **kw)
os.replace = once
real = builtins.open
class Full:
    def __init__(self, f): self.f = f
    def __enter__(self): return self
    def __exit__(self, *a): self.f.close()
    def __getattr__(self, name): return getattr(self.f, name)
    def write(self, data):
        self.f.write(data[:10])
        self.f.flush()
        raise OSError(28, "No space left on device")
def fake(path, *a, **kw):
    f = real(path, *a, **kw)
    return Full(f) if str(path).endswith("roadmap.edits.jsonl") else f
builtins.open = fake
"""


def test_an_edit_whose_log_line_fails_changes_nothing():
    h = two()
    edited(h, "pin", "R1.2")
    path, log = h.conf / "roadmap.json", h.conf / "roadmap.edits.jsonl"
    before, logged = path.read_bytes(), log.read_bytes()
    (h.stand / "sitecustomize.py").write_text(FULL_LOG, encoding="utf-8")
    res = h.run("pin", "R1.1", PYTHONPATH=str(h.stand))
    assert res.returncode == 3 and "No space left" in res.stderr, (res.returncode, res.stdout, res.stderr)
    assert path.read_bytes() == before, "the edit stayed in roadmap.json with no log line"
    assert log.read_bytes() == logged, log.read_bytes()
    assert "edited:" not in res.stdout, res.stdout


# roadmap.json cannot be replaced: what Windows says while another process has it open, or a full disk.
NO_REPLACE = """
import os
real = os.replace
def fake(src, dst, *a, **kw):
    if str(dst).endswith("roadmap.json"):
        raise PermissionError(13, "in use")
    return real(src, dst, *a, **kw)
os.replace = fake
"""


def test_an_edit_that_cannot_replace_the_roadmap_leaves_no_log_line():
    h = two()
    edited(h, "pin", "R1.2")
    path, log = h.conf / "roadmap.json", h.conf / "roadmap.edits.jsonl"
    before, logged = path.read_bytes(), log.read_bytes()
    (h.stand / "sitecustomize.py").write_text(NO_REPLACE, encoding="utf-8")
    res = h.run("pin", "R1.1", PYTHONPATH=str(h.stand))
    assert res.returncode == 3 and "in use" in res.stderr, (res.returncode, res.stdout, res.stderr)
    assert path.read_bytes() == before and log.read_bytes() == logged, log.read_bytes()


def test_a_log_line_after_a_torn_one_is_whole():
    h = two()
    log = h.conf / "roadmap.edits.jsonl"
    log.write_bytes(b'{"par')
    res = h.run("pin", "R1.1")
    assert res.returncode == 0, (res.stdout, res.stderr)
    torn, line = log.read_text(encoding="utf-8").splitlines()
    assert torn == '{"par' and json.loads(line)["id"] == "R1.1", (torn, line)


def test_an_unknown_field_is_refused():
    assert "R1.1: pined: not an item field" in refused(two(), "set", "R1.1", "pined=true")


def test_a_dependency_cycle_is_refused():
    h = Home(roadmap({**item("R1.1"), "depends_on": ["R1.2"]}, item("R1.2")))
    assert "dependency cycle" in refused(h, "set", "R1.2", 'depends_on=["R1.1"]')


def test_a_reused_id_is_refused():
    assert "R1.1: id: used by an earlier item" in refused(two(), "add", "R1.1", "Again")


def test_superseded_with_no_reason_is_refused():
    h = two()
    refused(h, "close", "R1.1", "superseded")
    refused(h, "close", "R1.1", "superseded", "--reason", "")
    refused(h, "close", "R1.1", "superseded", "--reason", "   ")
    refused(h, "set", "R1.1", 'closed={"as":"superseded"}')
    refused(h, "add", "R9.1", "New", 'closed={"as":"superseded"}')


def test_an_item_already_superseded_with_no_reason_can_still_be_edited():
    h = Home(roadmap(item("R1.1", closed={"as": "superseded"})))
    assert edited(h, "pin", "R1.1")["pinned"] is True


def test_set_refuses_status_score_and_id():
    h = two()
    assert "R1.1: status: not an item field" in refused(h, "set", "R1.1", "status=planned")
    assert "R1.1: score: not an item field" in refused(h, "set", "R1.1", "score=1")
    assert "R1.1: id:" in refused(h, "set", "R1.1", "id=R9.9")


def test_every_command_but_add_refuses_an_unknown_id():
    h = two()
    for args in (["set", "NOPE-1", "notes=x"], ["pin", "NOPE-1"], ["unpin", "NOPE-1"], ["block", "NOPE-1"],
                 ["unblock", "NOPE-1"], ["close", "NOPE-1", "done"], ["reopen", "NOPE-1"],
                 ["evidence", "NOPE-1", "release gate met", "x"]):
        assert refused(h, *args) == "NOPE-1: not an item in this file\n", args


def test_a_bad_evidence_level_is_refused():
    assert "R1.1: evidence:" in refused(two(), "evidence", "R1.1", "rumour", "x")


def test_a_missing_or_invalid_file_is_refused():
    h = Home()
    assert refused(h, "pin", "R1.1").startswith("missing: ")
    h = Home(roadmap({**item("R1.1"), "value": 9}))
    assert "R1.1: value: must be an integer from 1 to 5" in refused(h, "pin", "R1.1")
    h = Home(text="{not json")
    assert refused(h, "pin", "R1.1").startswith("unparsable: ")


def test_a_shape_no_command_has_prints_the_usage():
    h = two()
    for args in (["pin"], ["pin", "R1.1", "extra"], ["set", "R1.1"], ["set", "R1.1", "novalue"], ["set", "R1.1", "=x"],
                 ["close", "R1.1", "maybe"], ["close", "R1.1", "superseded", "--reason"], ["evidence", "R1.1", "x"]):
        refused(h, *args)
    assert not (h.conf / "roadmap.lock").exists()


def test_there_is_no_delete():
    h = two()
    before = (h.conf / "roadmap.json").read_bytes()
    res = h.run("delete", "R1.1")
    assert res.returncode != 0
    assert (h.conf / "roadmap.json").read_bytes() == before and not edits(h)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok {name} ({time.monotonic() - start:.1f}s)")
