"""Each flat-rate lab's quota, stage counts and down marker in quota-status.json and on the dashboard, and
`factory lab-reset` (RM-074, multi-lab design slice 7b).

Run from anywhere: python factory/test_lab_status.py
Temporary FACTORY_HOME and quota folders only; no model, no network. The quotaRows check runs the page's own function
in node, and prints a skip line when node is not installed.
"""

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "bin"))
import labs  # noqa: E402

ROOT = Path(tempfile.mkdtemp(prefix="test-lab-status-"))
CODEX = {"family": "openai", "models": {"gpt-x": "openai"}, "roles": ["reviewer-code"], "projects": ["project-alpha"],
         "credential": "static", "max_stages_5h": 3, "max_stages_7d": 10, "max_stages_per_job": 5}
CLAUDE_LAB = {"family": "anthropic", "models": {"claude-x": "anthropic"}, "roles": "*"}
CENTRAL = {"runner": "docker", "labs": {"claude": CLAUDE_LAB, "codex": CODEX}}
READING = {"5h": {"utilization": 0.4, "reset_at": "2099-01-01T00:00:00Z"}, "observed_at": "2026-12-13T00:00:00Z"}


def folders(name):
    home, quota = ROOT / name / "home", ROOT / name / "quota"
    quota.mkdir(parents=True)
    return home, quota


def status(home, quota, central=CENTRAL, project=None, blind=False):
    return labs.quota_status(READING, blind, central, project or {}, "project-alpha", home, quota)


def test_each_serving_lab_gets_its_reading_counts_caps_and_marker():
    home, quota = folders("full")
    (quota / "codex.json").write_text(json.dumps({"7d": {"utilization": 0.5, "reset_at": "2099-01-02T00:00:00Z"}}))
    now = time.time()
    (home / "labs").mkdir(parents=True)
    (home / "labs" / "ledger.jsonl").write_text("".join(json.dumps(
        {"id": str(i), "lab": "codex", "project": "p", "job": "1", "agent": "x", "at": now - age, "state": "used"}) + "\n"
        for i, age in enumerate((60, 6 * 3600))))
    labs.mark_down("codex", "login expired", home)
    s = json.loads(status(home, quota))
    assert {k: s[k] for k in ("5h", "observed_at", "blind")} == {**READING, "blind": False}, s  # Claude's, as before
    codex = s["labs"]["codex"]
    assert set(s["labs"]) == {"codex"}, s  # claude is accounted in dollars: no lab row
    assert codex["reading"] == {"7d": {"utilization": 0.5, "reset_at": "2099-01-02T00:00:00Z"}}, codex
    assert codex["counts"] == {"5h": 1, "7d": 2} and (codex["max_stages_5h"], codex["max_stages_7d"]) == (3, 10), codex
    assert codex["down"]["reason"] == "login expired" and codex["down"]["at"], codex
    # the project's tighter cap is the one shown
    assert json.loads(status(home, quota, project={"labs": {"codex": {"max_stages_5h": 2}}}))["labs"]["codex"]["max_stages_5h"] == 2


def test_no_serving_lab_is_byte_identical_to_the_old_file():
    home, quota = folders("none")
    (quota / "codex.json").write_text(json.dumps({"5h": {"utilization": 0.1}}))
    old = json.dumps({**READING, "blind": True})
    no_codex = copy.deepcopy(CENTRAL)
    del no_codex["labs"]["codex"]
    other = copy.deepcopy(CENTRAL)
    other["labs"]["codex"]["projects"] = ["project-beta"]
    for central, project in (({"runner": "docker"}, {}), (no_codex, {}), (other, {}), (CENTRAL, {"labs": {"codex": False}})):
        assert status(home, quota, central, project, blind=True) == old, (central, project)
    assert labs.quota_status(None, False, {}, {}, "project-alpha", home, quota) == json.dumps({"blind": False})
    assert not (home / "labs").exists()  # reading the counts of no lab creates nothing


def test_an_unreadable_reading_or_ledger_is_null_and_never_raises():
    home, quota = folders("broken")
    (quota / "codex.json").write_text("{not json")
    (home / "labs" / "ledger.jsonl").mkdir(parents=True)  # a folder where the ledger should be: reading it fails
    codex = json.loads(status(home, quota))["labs"]["codex"]
    assert codex["reading"] is None and codex["counts"] is None and codex["down"] is None, codex
    home, quota = folders("torn")
    (home / "labs").mkdir(parents=True)
    (home / "labs" / "ledger.jsonl").write_bytes(b'{"lab":"codex"}\n\xff\xfe torn\n')  # not UTF-8
    assert json.loads(status(home, quota))["labs"]["codex"]["counts"] is None


def lab_reset(home, *args):
    env = {**os.environ, "FACTORY_HOME": str(home)}
    return subprocess.run([sys.executable, str(HERE / "bin" / "factory"), "lab-reset", *args], capture_output=True,
                          text=True, env=env)


def test_lab_reset_removes_the_marker_or_says_there_was_none():
    home, _ = folders("reset")
    labs.mark_down("codex", "too many 429s", home)
    at = labs.down("codex", home)["at"]
    res = lab_reset(home, "codex")
    assert res.returncode == 0 and at in res.stdout and "too many 429s" in res.stdout, res.stdout + res.stderr
    assert labs.down("codex", home) is None
    res = lab_reset(home, "codex")
    assert res.returncode == 0 and "no down marker" in res.stdout, res.stdout + res.stderr
    (home / "x.down").write_text("{}")  # what ../x would reach
    for bad in (["../x"], ["Codex"], [], ["codex", "extra"]):
        res = lab_reset(home, *bad)
        assert res.returncode == 2 and "usage: factory lab-reset <lab>" in res.stderr, (bad, res.stdout + res.stderr)
    assert (home / "x.down").read_text() == "{}"
    res = subprocess.run([sys.executable, str(HERE / "bin" / "factory")], capture_output=True, text=True)
    assert "factory lab-reset <lab>" in res.stderr, res.stderr  # listed in the usage text


def page_function(src, pattern):
    m = re.search(pattern, src, re.S | re.M)
    assert m, pattern
    return m.group(0)


def quota_rows(q):
    src = (HERE / "dashboard-pixel.html").read_text(encoding="utf-8")
    js = "\n".join([
        page_function(src, r"^const esc = .*?\[c\]\)$"),
        page_function(src, r"^const pairs = .*?$"),
        page_function(src, r"^function quotaRows\(q\) \{.*?^}$"),
        f"console.log(JSON.stringify(quotaRows({json.dumps(q)})))",
    ])
    res = subprocess.run(["node", "-e", js], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_quota_rows_show_one_line_per_lab():
    home, quota = folders("page")
    (quota / "codex.json").write_text(json.dumps({"5h": {"utilization": 0.25, "reset_at": "2099-01-01T00:00:00Z"}}))
    labs.mark_down("codex", "<b>login</b> expired", home)
    q = json.loads(status(home, quota))
    q["labs"]["gem<i>"] = {"reading": None, "counts": None, "max_stages_5h": 4, "max_stages_7d": 9, "down": None}
    rows = quota_rows(q)
    assert rows[0] == ["quota 5h", "40% used, resets 2099-01-01T00:00:00Z"], rows  # Claude's lines as today
    labs_rows = {k: v for k, v in rows if k.startswith("quota ") and k not in ("quota 5h", "quota 7d")}
    assert set(labs_rows) == {"quota codex", "quota gem<i>"}, rows  # kv() escapes the key
    codex = labs_rows["quota codex"]
    assert codex.startswith("0/3 stages 5h, 0/10 7d<br>5h 25% used, resets 2099-01-01T00:00:00Z<br>DOWN since "), codex
    assert codex.endswith(": &lt;b&gt;login&lt;/b&gt; expired") and "<b>" not in codex, codex
    assert labs_rows["quota gem<i>"] == "?/4 stages 5h, ?/9 7d", labs_rows
    del q["labs"]
    assert quota_rows(q) == [["quota 5h", "40% used, resets 2099-01-01T00:00:00Z"]]  # no labs key: as today
    assert len(quota_rows({**q, "blind": True, "labs": {"codex": {"down": None}}})) == 2  # blind keeps the lab line


if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_") and callable(test):
                if name == "test_quota_rows_show_one_line_per_lab" and not shutil.which("node"):
                    print(f"skip {name}: node is not installed")
                    continue
                test()
                print(f"ok {name}")
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
