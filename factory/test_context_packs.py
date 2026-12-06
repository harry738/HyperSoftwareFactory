"""RM-018, first slice: a project keeps one context pack per stage in its factory home config folder, at
context/<agent>.md; the engine appends it to that stage's instructions and records its sha256 on the stage's
usage row as context_sha256. No pack: the instructions are the neutral agent's alone and context_sha256 is null.

Run from anywhere: python factory/test_context_packs.py
Needs no git, Docker, network or model.
"""

import ast
import hashlib
import os
import tempfile
from pathlib import Path

RUN = Path(__file__).resolve().parent / "bin" / "run"
SOURCE = RUN.read_text(encoding="utf-8")
TMP = Path(tempfile.mkdtemp(prefix="factory-packs-test-"))
CONF = TMP / "projects" / "project-alpha"


def context_pack():
    fns = [n for n in ast.parse(SOURCE).body if isinstance(n, ast.FunctionDef) and n.name == "context_pack"]
    assert fns, "run has no context_pack"
    scope = {"LAYOUT": {"config": CONF / "config.json"}, "os": os, "hashlib": hashlib}
    exec(compile(ast.Module(fns, []), "run", "exec"), scope)
    return scope["context_pack"]


def test_no_pack_is_none():
    CONF.mkdir(parents=True, exist_ok=True)
    assert context_pack()("builder") == (None, None)


def test_a_pack_gives_its_text_and_the_sha256_of_its_bytes():
    raw = "Use the money helpers.\r\nNever touch ledgers/.\n".encode("utf-8")
    (CONF / "context").mkdir(parents=True, exist_ok=True)
    (CONF / "context" / "builder.md").write_bytes(raw)
    assert context_pack()("builder") == ("Use the money helpers.\nNever touch ledgers/.", hashlib.sha256(raw).hexdigest())
    assert context_pack()("reviewer-security") == (None, None)  # one pack per stage: the builder's is not the reviewer's


def test_a_pack_that_is_not_utf8_fails_closed():
    (CONF / "context").mkdir(parents=True, exist_ok=True)
    (CONF / "context" / "approver.md").write_bytes(b"\xff\xfe bad")
    try:
        context_pack()("approver")
    except UnicodeDecodeError:
        return
    assert False, "a pack that is not UTF-8 was read"


def test_the_stage_gets_the_pack_and_its_usage_row_records_the_sha256():
    attempts = next(n for n in ast.parse(SOURCE).body if isinstance(n, ast.FunctionDef) and n.name == "attempts")
    body = ast.get_source_segment(SOURCE, attempts)
    assert "pack, pack_sha = context_pack(agent)" in body
    assert 'definition["prompt"] + (f"\\n\\n## Project context pack\\n\\n{pack}" if pack else "")' in body
    assert '"context_sha256": pack_sha, "agent_sha256": definition["sha256"]}' in body


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
