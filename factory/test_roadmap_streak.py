"""Checks `factory roadmap <project> streak` (RA-1): it counts the clean `run` syncs in a row at the end of
roadmap.runs.jsonl, skips `manual` lines, and stops at any other line, which it names.

Run from anywhere: python factory/test_roadmap_streak.py
Needs Python only. No process but the script, no GitHub access and no model calls.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

FACTORY = Path(__file__).resolve().parent / "bin" / "factory"
ZERO = {"4": 0, "5": 0, "6": 0, "7": 0, "8": 0, "total": 0}


def line(origin="run", outcome="ok", time="2026-01-01T00:00:00Z", **fields):
    ok = outcome == "ok"
    return json.dumps({"time": time, "origin": origin, "outcome": outcome, "unmapped": 0 if ok else None,
                       "mismatches": dict(ZERO) if ok else None, "reason": None if ok else "it broke", **fields})


def streak(*lines, write=True):
    with tempfile.TemporaryDirectory() as root:
        conf = Path(root) / "projects" / "project-alpha"
        conf.mkdir(parents=True)
        (conf / "config.json").write_text("{}")
        if write:
            (conf / "roadmap.runs.jsonl").write_text("".join(f"{t}\n" for t in lines), encoding="utf-8")
        env = {**os.environ, "FACTORY_HOME": root, "PYTHONDONTWRITEBYTECODE": "1"}
        env.pop("FACTORY_PROJECT", None)
        res = subprocess.run([sys.executable, str(FACTORY), "roadmap", "project-alpha", "streak"], env=env,
                             capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert sorted(p.name for p in conf.iterdir()) == ["config.json"] + ["roadmap.runs.jsonl"] * write
        return res.returncode, res.stdout.splitlines()


def test_all_clean():
    assert streak(*[line() for _ in range(3)]) == (0, ["streak: 3 of 20 clean run syncs"])


def test_manual_lines_are_skipped():
    bad = line(origin="manual", outcome="halted")
    assert streak(line(), bad, line(), line(origin="manual"), bad) == (0, ["streak: 2 of 20 clean run syncs"])


def test_a_halted_run_resets():
    code, out = streak(line(), line(), line(outcome="halted", time="2026-01-02T00:00:00Z"), line())
    assert code == 0 and out == ["streak: 1 of 20 clean run syncs",
                                 "broken at 2026-01-02T00:00:00Z: outcome halted: it broke"], out


def test_a_mismatch_resets():
    code, out = streak(line(), line(time="T9", mismatches=dict(ZERO, **{"7": 1, "total": 1})))
    assert code == 0 and out == ["streak: 0 of 20 clean run syncs", "broken at T9: 1 mismatches"], out


def test_a_garbage_line_resets():
    for garbage in ("not json", "[1, 2]", "", '{"origin": "run", "outcome": "ok", "mismatches": {"total": NaN}}'):
        code, out = streak(line(), garbage, line())
        assert code == 0 and out == ["streak: 1 of 20 clean run syncs", "broken at unknown: not a run line"], \
            (garbage, out)


def test_missing_file():
    code, out = streak(write=False)
    assert code == 1 and len(out) == 1 and out[0].startswith("missing: "), (code, out)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
