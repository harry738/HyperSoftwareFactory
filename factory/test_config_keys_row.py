"""The `config-keys` readiness row (RM-013): top-level config.json keys the engine does not read from that file.

Run from anywhere: python factory/test_config_keys_row.py
"""

import json
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory" / "bin"))
import setup

TEMPLATE = json.loads((ROOT / "factory" / "config.json").read_text(encoding="utf-8"))


def row(config, central=None):
    """The one config-keys row of setup.rows() in a factory home whose central config.json is `central`: an object,
    raw text, or None for no file."""
    with tempfile.TemporaryDirectory(prefix="config-keys-") as d:
        home, repo = Path(d), Path(d) / "work" / "alpha" / "repo"
        conf = home / "projects" / "alpha"
        repo.mkdir(parents=True)
        conf.mkdir(parents=True)
        (conf / "checks.sh").write_text("#!/bin/sh\ntrue\n", encoding="utf-8")
        if central is not None:
            text = central if isinstance(central, str) else json.dumps(central)
            (home / "config.json").write_text(text, encoding="utf-8")
        with patch.object(setup, "gh", return_value=(False, "", "gh: Not Found (HTTP 404)")):  # as test_deps_row.py
            found = [r for r in setup.rows(repo, conf, config, []) if r["id"] == "config-keys"]
        assert len(found) == 1 and found[0]["change"] == "", found
        return found[0]


def test_misspelled_project_key_is_named_with_the_closest_key():
    bad = {("evidence_gates" if k == "evidence_gate" else k): v for k, v in {**TEMPLATE, "evidence_gate": True}.items()}
    r = row(bad)
    assert r["ok"] is False, r
    assert 'project config.json: "evidence_gates"' in r["fix"] and "did you mean evidence_gate?" in r["fix"], r


def test_key_in_the_wrong_file_is_named_with_the_right_one():
    r = row(TEMPLATE, {"holdouts": True})
    assert not r["ok"] and 'central config.json: "holdouts" is read from the project config.json only' in r["fix"], r
    r = row({**TEMPLATE, "runner": "docker"}, {"runner": "docker"})
    assert not r["ok"] and 'project config.json: "runner" is read from the central config.json only' in r["fix"], r
    assert "central config.json: " not in r["fix"], r


def test_a_key_like_no_other_gets_no_suggestion():
    r = row({**TEMPLATE, "zzz": 1})
    assert not r["ok"] and '"zzz"' in r["fix"] and "did you mean" not in r["fix"], r


def test_template_and_valid_keys_outside_it_are_ok():
    extra = dict.fromkeys(("repo", "gate_env", "ci_settle_seconds", "deploy", "grades", "separation", "schedule", "merge",
                           "tests", "labs", "council", "overflow", "bench", "holdouts", "quota_5h_pct", "quota_7d_pct"))
    central = dict.fromkeys(("schema_version", "runner", "containers", "labs", "grades", "separation", "council", "overflow",
                             "job_budget_usd", "stage_stall_minutes", "quota_5h_pct", "quota_7d_pct"))
    for config, top in ((TEMPLATE, None), (TEMPLATE, {}), ({**TEMPLATE, **extra}, central)):
        r = row(config, top)
        assert r["ok"] is True and r["fix"] == "", r


def test_unreadable_central_config_is_reported_not_raised():
    for text in ("{not json", "[]"):
        r = row({**TEMPLATE, "zzz": 1}, text)
        assert not r["ok"] and "central config.json" in r["fix"] and '"zzz"' in r["fix"], r


def test_every_documented_template_and_read_key_is_known():
    doc = (ROOT / "reference" / "config.md").read_text(encoding="utf-8")
    headings = set(re.findall(r"^### `(\w+)`$", doc, re.M))
    assert "evidence_gate" in headings, "the headings of reference/config.md changed form"
    assert not (missing := (headings | set(TEMPLATE)) - setup.PROJECT_KEYS), f"add to PROJECT_KEYS in setup.py: {missing}"
    code = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "factory" / "bin").iterdir() if p.is_file())
    for name, known in (("CONFIG", setup.PROJECT_KEYS), ("CENTRAL", setup.CENTRAL_KEYS)):
        read = set(re.findall(rf"\b{name}(?:\.get\(|\[)\"(\w+)\"", code))
        assert read and not read - known, f"add to {name}'s known keys in setup.py: {read - known}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
