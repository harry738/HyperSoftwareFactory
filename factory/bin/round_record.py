"""Round records: the round files that tie a result to one commit (GLOSSARY.md).

read_gate(path)    the header fields of a gate record (checks.md, merge-checks.md), keys in upper case: {} when
                   there is no file, and {"GATE": "UNREADABLE"} for a damaged one (a repeated key, or a file that
                   does not read as text), so a damaged record never passes and names no commit.
read_review(path)  a review record's Review(verdict, commit, session): what lines 1 to 3 claim, None for a claim
                   that is not there. Line 2 is the engine's COMMIT: stamp and line 3 its SESSION: stamp; nothing
                   further down counts.

This reports what a record claims; the caller judges it. No git and no Docker in here: the caller has the commit
to compare with.
"""
import re
from collections import namedtuple

Review = namedtuple("Review", "verdict commit session")


def _lines(path):
    """The file's lines, [] when there is no file. Only "\\n" ends a line: str.splitlines and text mode also end one
    at "\\r", "\\x0c", U+2028 and more, and a value holding one of those would read as a line of its own."""
    try:
        with open(path, newline="") as f:
            return [line.removesuffix("\r") for line in f.read().split("\n")]
    except FileNotFoundError:
        return []


def read_gate(path):
    fields = {}
    try:
        for line in _lines(path):
            if not line.strip():  # the header ends at the first blank line
                break
            key, _, value = line.partition(":")
            if key.strip().upper() in fields:
                raise ValueError(f"{key.strip()} is there twice")  # which one counts is not the reader's to pick
            fields[key.strip().upper()] = value.strip()
    except (OSError, ValueError):  # ValueError: also what bytes that are not text raise
        return {"GATE": "UNREADABLE"}
    return fields


def read_review(path):
    try:
        verdict, stamp, session = (_lines(path) + [""] * 3)[:3]
    except (OSError, ValueError):
        return Review(None, None, None)
    found = (re.fullmatch(r"VERDICT:\s*(PASS|CHANGES|BLOCKED)", verdict.strip()),
             re.fullmatch(r"COMMIT: ([0-9a-f]{40})", stamp),
             # as job read it before this module: the session counts under any COMMIT: line 2, a full hash or not
             re.fullmatch(r"SESSION: (\S+)", session) if re.fullmatch(r"COMMIT: \S+", stamp) else None)
    return Review(*(m and m.group(1) for m in found))
