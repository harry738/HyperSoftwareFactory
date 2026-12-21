"""What factory/bin/round_record.py reads from, and writes to, a gate record and a review record (GLOSSARY.md).

Usage: python factory/test_round_record.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import round_record  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-round-record-test-"))
SHA, OTHER = "c" * 40, "d" * 40
UNREADABLE = {"GATE": "UNREADABLE"}


def write(text, name="checks.md"):
    (TMP / name).write_bytes(text if isinstance(text, bytes) else text.encode())
    return TMP / name


# ---- Gate records ----------------------------------------------------------------------------------------------


def test_a_gate_record_gives_its_header_fields_up_to_the_first_blank_line():
    for end in ("\n", "\r\n"):  # a record written on Windows reads the same
        text = f"GATE: PASS\nCOMMIT: {SHA}\nholdouts: not run\n\n## Summary\nCOMMIT: {OTHER}\n".replace("\n", end)
        assert round_record.read_gate(write(text)) == {"GATE": "PASS", "COMMIT": SHA, "HOLDOUTS": "not run"}, text


def test_no_gate_record_gives_no_fields():
    assert round_record.read_gate(TMP / "absent.md") == {}


def test_a_repeated_key_makes_the_gate_record_unreadable():
    for text in (f"GATE: FAIL\nGATE: PASS\nCOMMIT: {SHA}\n", f"GATE: PASS\nCOMMIT: {SHA}\ncommit: {OTHER}\n"):
        assert round_record.read_gate(write(text)) == UNREADABLE, text


def test_a_gate_record_that_cannot_be_read_as_text_is_unreadable():
    assert round_record.read_gate(write(b"GATE: PASS\nCOMMIT: \x81\n")) == UNREADABLE
    assert round_record.read_gate(TMP) == UNREADABLE  # a folder where the record should be


def test_only_a_line_feed_ends_a_line_of_a_gate_record():
    for sep in ("\r", "\x0c", "\x1c"):  # str.splitlines and text mode end a line at these too
        fields = round_record.read_gate(write(f"GATE: FAIL\nCOMMIT: {SHA}{sep}HOLDOUTS: PASS\n"))
        assert fields == {"GATE": "FAIL", "COMMIT": f"{SHA}{sep}HOLDOUTS: PASS"}, fields


# ---- Review records --------------------------------------------------------------------------------------------


def review(text):
    return round_record.read_review(write(text, "review-code.md"))


def test_a_review_record_gives_the_verdict_and_the_stamp():
    assert review(f"VERDICT: PASS\nCOMMIT: {SHA}\nSESSION: c1\nbody\n") == ("PASS", SHA, "c1")
    assert review(f" VERDICT:CHANGES \r\nCOMMIT: {SHA}\r\nSESSION: c1\r\n") == ("CHANGES", SHA, "c1")
    assert review("VERDICT: BLOCKED\n") == ("BLOCKED", None, None)
    assert round_record.read_review(TMP / "absent.md") == (None, None, None)


def test_a_first_line_that_is_not_one_verdict_is_no_verdict():
    for line in ("VERDICT: MAYBE", "VERDICT: PASS, mostly", "verdict: PASS", "", "\x81"):
        assert review(line.encode("latin-1") + b"\n").verdict is None, line


def test_the_commit_is_the_full_hash_on_line_2_and_nothing_further_down():
    for text in (f"VERDICT: PASS\n\nCOMMIT: {SHA}\n", f"VERDICT: PASS\ncommit: {SHA}\n", "VERDICT: PASS\nCOMMIT: c0ffee\n",
                 f"VERDICT: PASS\nCOMMIT: {SHA} \n", f"VERDICT: PASS\nSESSION: c1\nCOMMIT: {SHA}\n"):
        assert review(text).commit is None, text
    assert review(f"VERDICT: PASS\nCOMMIT: {SHA}\nCOMMIT: {OTHER}\n\nCOMMIT: {OTHER}\n").commit == SHA


def test_the_session_is_line_3_under_a_commit_stamp_and_nothing_else():
    for text in ("VERDICT: PASS\nSESSION: c1\n", f"VERDICT: PASS\nCOMMIT: {SHA}\n\nSESSION: c1\n",
                 "VERDICT: PASS\nCOMMIT: by me\nSESSION: c1\n", f"VERDICT: PASS\nCOMMIT: {SHA}\nSESSION: c1 extra\n"):
        assert review(text).session is None, text


def test_only_a_line_feed_ends_a_line_of_a_review_record():
    for sep in ("\r", "\x0c", "\x1c"):  # line 2 is the engine's stamp, wherever a reviewer put one of these
        assert review(f"VERDICT: PASS{sep}COMMIT: {OTHER}\nCOMMIT: {SHA}\n") == (None, SHA, None), repr(sep)


# ---- Writing them ----------------------------------------------------------------------------------------------


def test_a_gate_header_reads_back_as_the_fields_it_was_given():
    fields = {"GATE": "PASS", "COMMIT": SHA, "HOLDOUTS": "FAIL (exit 3)", "LOCAL_FAIL_OVERRIDDEN_BY_CI": '{"runs": ["1"]}'}
    text = round_record.gate_header(fields)
    assert text == f"GATE: PASS\nCOMMIT: {SHA}\nHOLDOUTS: FAIL (exit 3)\n" + 'LOCAL_FAIL_OVERRIDDEN_BY_CI: {"runs": ["1"]}\n\n', text
    assert round_record.read_gate(write(text + "## Summary\nGATE: FAIL\n")) == fields


def test_a_gate_header_refuses_fields_that_would_not_read_back():
    for fields in ({"GATE": "FAIL", "NOTE": f"x\nGATE: PASS\nCOMMIT: {OTHER}"}, {"GATE": "PASS\r"}, {"NOTE": "a\x0cb"},
                   {"NOTE": "a\u2028COMMIT: c"}, {"GATE": "PASS", "NOTE": "\n## Summary"}, {"gate": "PASS"},
                   {"GATE": "PASS", "Gate": "FAIL"}, {"A:B": "c"}, {"GATE": " PASS"}, {"ROUND": 1}):
        try:
            round_record.gate_header(fields)
        except ValueError:
            continue
        raise AssertionError(f"wrote {fields}")


def test_a_stamp_is_lines_2_and_3_reads_back_and_a_rerun_replaces_it():
    path = write(f"VERDICT: PASS\nSESSION: mine\nCOMMIT: {OTHER}\nfinding\nCOMMIT: {OTHER}\n", "review-code.md")
    assert round_record.stamp(path, SHA, "s1") == f"finding\nCOMMIT: {OTHER}\n"  # the rest, unstamped
    assert round_record.read_review(path) == ("PASS", SHA, "s1")
    assert path.read_text() == f"VERDICT: PASS\nCOMMIT: {SHA}\nSESSION: s1\nfinding\nCOMMIT: {OTHER}\n", path.read_text()
    round_record.stamp(path, OTHER, None)  # no session this time: the old SESSION: line goes too
    assert path.read_text() == f"VERDICT: PASS\nCOMMIT: {OTHER}\nfinding\nCOMMIT: {OTHER}\n", path.read_text()
    assert round_record.read_review(path) == ("PASS", OTHER, None)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
