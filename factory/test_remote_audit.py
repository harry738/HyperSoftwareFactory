"""The audit log of remote commands (RM-096, slice 3b): the chain, its MACs, the anchor on its last row and the hourly
limit on refusals, in factory/bin/remote.py. Files in a temporary folder and made-up keys: no network.

Run from anywhere: python factory/test_remote_audit.py
"""

import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import evidence  # noqa: E402
import remote  # noqa: E402

KEY, OTHER = b"k" * 32, b"o" * 32
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
ROW = {"inbox_seq": 41, "from": 1001, "chat": 1001, "command": "stop", "project": "alpha", "job": "004-dark-mode",
       "text_sha256": "a" * 64, "class": "tighten", "step": "confirm", "approval": "3f9c0d1e2a4b5c6d",
       "decision": "ran", "reason": "004-dark-mode: needs-human", "exit": 0}


def log(rows=6):
    """(the log's path, the state that anchors it) of a genesis row and `rows` more."""
    path, state = Path(tempfile.mkdtemp(prefix="factory-remote-audit-")) / "audit.jsonl", {}
    remote.audit_append(path, KEY, state, {"command": "init", "step": "host", "decision": "host"}, NOW)
    for i in range(rows):
        state = json.loads(json.dumps(state))  # as state.json gives it back
        remote.audit_append(path, KEY, state, {**ROW, "inbox_seq": 41 + i}, NOW + timedelta(seconds=i))
    return path, state


def lines(path):
    return path.read_bytes().splitlines(keepends=True)


def refused(fn, *args):
    try:
        fn(*args)
    except remote.Refused as e:
        return e
    raise AssertionError(f"not refused: {args}")


def sign(row, key=KEY):
    """The row's line with a MAC that is right for what it says now, as somebody holding key would write it."""
    row = {k: v for k, v in row.items() if k != "mac"}
    return (json.dumps({**row, "mac": evidence.hmac_sign(key, evidence.entry_hash(row))}) + "\n").encode()


def test_a_clean_log_verifies():
    path, state = log()
    assert remote.audit_verify(path, KEY, state["audit_head"]) is None
    assert remote.audit_verify(path, KEY, state["audit_head"], dict(state["audit_head"])) is None
    rows = [json.loads(line) for line in lines(path)]
    assert [r["n"] for r in rows] == list(range(7)) and state["audit_head"]["count"] == 6
    assert set(rows[1]) == {"n", "at", "inbox_seq", "from", "chat", "command", "project", "job", "text_sha256", "class",
                            "step", "approval", "totp", "decision", "reason", "exit", "hsf", "prev", "mac"}
    assert rows[1]["at"] == "2026-12-06T12:00:00Z" and rows[1]["totp"] == "n/a" and rows[1]["hsf"]
    assert rows[0]["prev"] == "0" * 64 and rows[0]["project"] is None
    assert b"\r" not in path.read_bytes()


def test_an_altered_row_is_named():
    path, state = log()
    kept = lines(path)
    for n in (0, 3, 6):
        for change in ({"decision": "refused"}, {"at": "2026-12-06T11:00:00Z"}, {"exit": False}, {"mac": "0" * 64},
                       {"mac": None}, {"mac": "é"}, {"prev": "1" * 64}, {"extra": 1}, {"reason": "\ud800"}):
            rows = list(kept)
            rows[n] = (json.dumps({**json.loads(kept[n]), **change}) + "\n").encode()
            path.write_bytes(b"".join(rows))
            said = remote.audit_verify(path, KEY, state["audit_head"])
            assert said and said.startswith(f"row {n} "), (n, change, said)
        for raw in (b"not json\n", b"\n", b"[1]\n", b"[" * 30000 + b"\n", b"\xff\n", kept[n].replace(b'"n": ', b'"n":  '),
                    kept[n].replace(b'"decision": ', b'"decision": "ran", "decision": ')):  # shows one thing, parses as another
            path.write_bytes(b"".join([*kept[:n], raw, *kept[n + 1:]]))
            said = remote.audit_verify(path, KEY, state["audit_head"])
            assert said and said.startswith(f"row {n} "), (n, raw[:40], said)
    path.write_bytes(b"".join(kept))
    assert remote.audit_verify(path, KEY, state["audit_head"]) is None


def test_a_removed_moved_or_added_row_is_named():
    path, state = log()
    kept = lines(path)
    for what, rows, n in (("removed", kept[:3] + kept[4:], 3), ("the first removed", kept[1:], 0),
                          ("two removed", kept[:2] + kept[4:], 2), ("swapped", [*kept[:3], kept[4], kept[3], *kept[5:]], 3),
                          ("repeated", kept[:4] + kept[3:], 4)):
        path.write_bytes(b"".join(rows))
        said = remote.audit_verify(path, KEY, state["audit_head"])
        assert said and said.startswith(f"row {n} "), (what, said)
    # Renumbered and signed again by somebody who holds the key, but not linked again: the chain still shows it.
    row = {**json.loads(kept[4]), "n": 3}
    path.write_bytes(b"".join([*kept[:3], sign(row), *kept[5:]]))
    said = remote.audit_verify(path, KEY, state["audit_head"])
    assert said and said.startswith("row 3 "), said
    path.write_bytes(b"".join([*kept[:6], sign({**json.loads(kept[6]), "n": 9})]))  # linked and signed, misnumbered
    said = remote.audit_verify(path, KEY, state["audit_head"])
    assert said and said.startswith("row 6 "), said


def test_a_cut_off_tail_is_truncation_against_either_anchor():
    for cut in (1, 3):
        path, state = log()
        path.write_bytes(b"".join(lines(path)[:-cut]))
        want = f"log truncated after row {6 - cut}, the anchor records 6"
        said = remote.audit_verify(path, KEY, state["audit_head"])
        assert said.startswith(want) and "state.json" in said, said
        # state.json rolled back to match the shorter log: heartbeat.json, in another volume, still says 6
        rolled = {"count": 6 - cut, "hash": evidence.entry_hash(json.loads(lines(path)[-1]))}
        assert remote.audit_verify(path, KEY, rolled) is None
        said = remote.audit_verify(path, KEY, rolled, state["audit_head"])
        assert said.startswith(want) and "heartbeat.json" in said, said
    path.write_bytes(b"")
    assert "truncated" in remote.audit_verify(path, KEY, state["audit_head"])
    path.unlink()
    assert "missing" in remote.audit_verify(path, KEY, state["audit_head"])


def test_a_half_written_last_row_is_named():
    path, state = log()
    path.write_bytes(path.read_bytes()[:-1])
    assert remote.audit_verify(path, KEY, state["audit_head"]).startswith("row 6 ")
    refused(remote.audit_append, path, KEY, state, ROW, NOW)  # and nothing is written after it


def test_another_key():
    path, state = log()
    kept = lines(path)
    assert remote.audit_verify(path, OTHER, state["audit_head"]).startswith("row 0 ")
    path.write_bytes(b"".join([*kept[:5], sign(json.loads(kept[5]), OTHER), kept[6]]))
    assert remote.audit_verify(path, KEY, state["audit_head"]).startswith("row 5 ")
    for key in (None, b"", b"k" * 31, "k" * 32):
        assert "audit.key" in remote.audit_verify(path, key, state["audit_head"]), key
        before = path.read_bytes()
        assert refused(remote.audit_append, path, key, state, ROW, NOW).reason == "no key"
        assert path.read_bytes() == before


def test_a_whole_new_chain_does_not_match_the_anchor():
    path, state = log()
    other, _ = log()  # as long, and signed with the same key
    other.write_bytes(b"")
    forged = {}
    other.unlink()
    for i in range(7):
        remote.audit_append(other, KEY, forged, {**ROW, "command": "resume"}, NOW)
    said = remote.audit_verify(other, KEY, state["audit_head"])
    assert said and "row 6" in said and "state.json" in said, said
    said = remote.audit_verify(other, KEY, forged["audit_head"], state["audit_head"])
    assert said and "row 6" in said and "heartbeat.json" in said, said


def test_the_anchor_must_be_there_and_be_the_last_row():
    path, state = log()
    for head in (None, {}, {"count": 6}, {"count": "6", "hash": state["audit_head"]["hash"]}, [6], {"count": 6, "hash": None}):
        assert "state.json" in remote.audit_verify(path, KEY, head), head
    before = dict(state["audit_head"])
    remote.audit_append(path, KEY, state, ROW, NOW)
    assert "after row 6" in remote.audit_verify(path, KEY, before)  # state.json was not saved with the row
    assert remote.audit_verify(path, KEY, state["audit_head"], before) is None  # a heartbeat is a tick behind


def test_append_only_goes_on_from_the_anchored_row():
    path, state = log()
    kept, head = path.read_bytes(), dict(state["audit_head"])
    for what, content in (("cut", b"".join(lines(path)[:-1])), ("empty", b""), ("another row", kept + sign({"n": 7}))):
        path.write_bytes(content)
        assert refused(remote.audit_append, path, KEY, state, ROW, NOW).reason == "audit", what
        assert path.read_bytes() == content and state["audit_head"] == head, what
    path.unlink()
    assert refused(remote.audit_append, path, KEY, state, ROW, NOW).reason == "audit" and not path.exists()
    path.write_bytes(kept)
    assert refused(remote.audit_append, path, KEY, {}, ROW, NOW).reason == "audit"  # a lost anchor starts no second chain
    assert path.read_bytes() == kept
    remote.audit_append(path, KEY, state, ROW, NOW)
    assert remote.audit_verify(path, KEY, state["audit_head"]) is None


def test_append_and_verify_take_the_same_anchors():
    """An anchor verify would not take is not one to go on from: the row after it would break the chain."""
    path, state = log(1)
    before, good = path.read_bytes(), state["audit_head"]
    for bad in ({}, [1], "x", 5, {"count": 1}, {"hash": good["hash"]}, {**good, "count": "1"}, {**good, "count": True},
                {**good, "count": 5}, {**good, "count": 0}, {**good, "hash": None}):
        state = {"audit_head": bad}
        assert remote.audit_verify(path, KEY, bad), bad
        assert refused(remote.audit_append, path, KEY, state, ROW, NOW).reason == "audit", bad
        assert path.read_bytes() == before and state == {"audit_head": bad}, bad


def test_only_known_fields_and_never_a_code():
    path, state = log(0)
    before = path.read_bytes()
    for bad in ({"code": "492039"}, {"totp": "492039"}, {"text": "/ok 3f9c0d1e2a4b5c6d 492039"}, {"n": 5},
                {"decision": "merged"}, {"decision": None}):
        try:
            remote.audit_append(path, KEY, state, {**ROW, **bad}, NOW)
        except ValueError as e:
            assert "492039" not in str(e), e
        else:
            raise AssertionError(f"written: {bad}")
    assert path.read_bytes() == before
    remote.audit_append(path, KEY, state, {**ROW, "totp": "replay"}, NOW)


def test_text_from_outside_is_one_clean_line():
    path, state = log(0)
    row = remote.audit_append(path, KEY, state, {**ROW, "reason": "a\u202eb\ud800\x1b[31m " + "🙂" * 2100 + "\nnext"}, NOW)
    assert row["reason"].startswith("ab[31m") and len(row["reason"]) == 2000, row["reason"]
    remote.audit_append(path, KEY, state, ROW, NOW)
    assert len(lines(path)) == 3 and remote.audit_verify(path, KEY, state["audit_head"]) is None


def test_every_row_that_is_written_can_be_followed():
    """An append reads only the log's end to find the anchored row, so no row may be longer than what it reads."""
    path, state = log(1)
    before, head = path.read_bytes(), dict(state["audit_head"])
    for value in ({"a": "x" * 100000}, ["x" * 70000], ["alpha"], ("alpha",), 1.5, 10 ** 5000):  # a list goes in as text
        try:
            remote.audit_append(path, KEY, state, {**ROW, "reason": value}, NOW)
        except ValueError:
            pass
        else:
            raise AssertionError(f"written: {str(type(value))}")
        assert path.read_bytes() == before and state["audit_head"] == head
    free = [field for field in remote.ROW if field not in ("totp", "decision")]
    for longest in (10 ** 4299, "🙂" * 5000):  # 4300 digits: the most Python reads or writes
        remote.audit_append(path, KEY, state, {**dict.fromkeys(free, longest), "decision": "ran"}, NOW)
        remote.audit_append(path, KEY, state, ROW, NOW)
    assert remote.audit_verify(path, KEY, state["audit_head"]) is None


def test_a_long_job_id_is_kept_whole():
    path, state = log(0)
    job = "004-" + "a" * 251
    assert remote.audit_append(path, KEY, state, {**ROW, "job": job}, NOW)["job"] == job


def test_a_log_that_cannot_be_opened_is_named():
    path, state = log()
    folder = path.with_name("folder")
    folder.mkdir()  # opening it fails, as a file with the wrong owner would
    said = remote.audit_verify(folder, KEY, state["audit_head"])
    assert said and said.startswith("audit.jsonl cannot be read") and "folder" not in said, said
    assert refused(remote.audit_append, folder, KEY, state, ROW, NOW).reason == "audit"


def test_thirty_refusals_in_an_hour_need_no_summary():
    path, state = log(0)
    for _ in range(30):
        remote.audit_refused(path, KEY, state, remote.Refused("malformed", "what was wrong"), {}, NOW)
    remote.audit_hour(path, KEY, state, NOW + timedelta(hours=1))
    assert len(lines(path)) == 31 and state["refusals"] is None


def test_refusals_past_thirty_in_an_hour_are_one_summary_row():
    path, state = log(0)
    who = {"inbox_seq": 7, "from": 5, "chat": 5}

    def refuse(reason, times, now):
        nonlocal state
        for _ in range(times):
            remote.audit_refused(path, KEY, state, remote.Refused(reason, "what was wrong"), who, now)
            state = json.loads(json.dumps(state))  # the count survives a restart

    def since(n):
        return [json.loads(line) for line in lines(path)[n:]]
    refuse("malformed", 45, NOW)
    rows = since(1)
    assert len(rows) == 30 and {r["decision"] for r in rows} == {"malformed"}, len(rows)
    assert rows[0]["reason"] == "malformed: what was wrong" and rows[0]["from"] == 5
    refuse("identity", 2, NOW + timedelta(minutes=59))  # each reason has its own count
    assert [r["decision"] for r in since(31)] == ["refused", "refused"]
    remote.audit_hour(path, KEY, state, NOW + timedelta(minutes=59))
    assert len(lines(path)) == 33, "the hour is not over"
    remote.audit_hour(path, KEY, state, NOW + timedelta(minutes=60))  # each tick calls it, so the row comes with no refusal
    rows = since(33)
    assert len(rows) == 1 and rows[0]["decision"] == "malformed" and "15 more" in rows[0]["reason"], rows
    assert "2026-12-06T12" in rows[0]["reason"]
    remote.audit_hour(path, KEY, state, NOW + timedelta(minutes=61))
    assert len(lines(path)) == 34
    refuse("malformed", 31, NOW + timedelta(minutes=62))  # a new hour, a new count
    assert len(lines(path)) == 64
    refuse("malformed", 1, NOW + timedelta(minutes=125))  # the summary of the last hour comes before the new row
    assert ["1 more" in r["reason"] for r in since(64)] == [True, False]
    assert remote.audit_verify(path, KEY, state["audit_head"]) is None


def test_only_what_is_not_the_operators_is_counted_and_not_written():
    path, state = log(0)
    for _ in range(35):
        remote.audit_refused(path, KEY, state, remote.Refused("wrong code", "it is not the code of this moment"), {}, NOW)
    assert len(lines(path)) == 36 and state.get("refusals") is None
    for reason in ("malformed", "identity"):
        for _ in range(35):
            remote.audit_refused(path, KEY, state, remote.Refused(reason, "what was wrong"), {}, NOW)
    assert len(lines(path)) == 96 and state["refusals"]["counts"] == {"malformed": 35, "identity": 35}


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
