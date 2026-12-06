"""RM-079 x dashboard: a code review whose file says VERDICT: PASS but that `job sync` turned into CHANGES
(an AC FAIL or a missing AC ID) shows CHANGES on the Kanban round chips, in both dashboards.

    python scripts/test_dashboard_ac_chips.py

Checks each page's whole inline script with node --check, then runs the pages' own verdictOf, acVerdict and
roundVerdicts in node with a stubbed fetchFirst; prints a skip line
and exits 0 when node is not installed.
"""

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = [ROOT / "factory" / "dashboard-pixel.html", ROOT / "factory" / "dashboard.html"]


def function(src, name):
    m = re.search(rf"^(?:async )?function {name}\(.*?^}}$", src, re.S | re.M)
    assert m, f"no function {name}"
    return m.group(0)


def chips(page, job, events):
    src = page.read_text(encoding="utf-8")
    pixel = "(job, n, base" in src
    call = "roundVerdicts(job, n, 'jobs/', events)" if pixel else "roundVerdicts(job, n, events)"
    js = "\n".join([
        "const roundCache = new Map(); const jobsDir = () => 'jobs/'",
        "async function fetchFirst(url) { return url.endsWith('checks.md') ? 'GATE: PASS' : 'VERDICT: PASS' }",
        *(function(src, f) for f in ("verdictOf", "roundVerdicts")),
        *(function(src, f) for f in ["acVerdict"] if "function acVerdict(" in src),
        f"const job = {json.dumps(job)}; const events = {json.dumps(events)};",
        f"(async () => {{ const out = []; for (let n = 1; n <= job.round; n++) out.push((await {call}).reviews)",
        "console.log(JSON.stringify(out)) })()",
    ])
    res = subprocess.run(["node", "-e", js], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_every_inline_script_parses():
    # the chip test runs only a few functions; a syntax error anywhere else would blank the page unseen
    for page in PAGES:
        scripts = re.findall(r"<script>(.*?)</script>", page.read_text(encoding="utf-8"), re.S)
        assert scripts, page.name
        for js in scripts:
            with tempfile.TemporaryDirectory() as tmp:
                f = Path(tmp) / "page.js"
                f.write_text(js, encoding="utf-8")
                res = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
            assert res.returncode == 0, (page.name, res.stderr)


def test_ac_changes_show_on_round_chips():
    job = {"id": "007-x", "stage": "needs-human", "round": 3, "agents": {"reviewers": {"code": "s", "security": "s"}},
           "reviews": {"code": "CHANGES", "security": "PASS"}}
    events = [  # round 1: AC-2 FAIL; round 2: every AC PASS; another job's row and a stage move are ignored
        {"type": "acceptance", "job": "007-x", "round": 1, "reviewer": "code", "verdicts": {"AC-1": "PASS", "AC-2": "FAIL"}, "missing": []},
        {"type": "acceptance", "job": "007-x", "round": 2, "reviewer": "code", "verdicts": {"AC-1": "PASS", "AC-2": "PASS"}, "missing": []},
        {"type": "acceptance", "job": "008-y", "round": 2, "reviewer": "code", "verdicts": {}, "missing": ["AC-1"]},
        {"job": "007-x", "to": "review"},
    ]
    for page in PAGES:
        got = chips(page, job, events)
        assert got == [{"code": "CHANGES", "security": "PASS"}, {"code": "PASS", "security": "PASS"},
                       {"code": "CHANGES", "security": "PASS"}], (page.name, got)
        # an AC ID left out counts as CHANGES too, from the event row alone
        miss = [{"type": "acceptance", "job": "007-x", "round": 1, "reviewer": "code", "verdicts": {"AC-1": "PASS"}, "missing": ["AC-2"]}]
        assert chips(page, {**job, "round": 1, "reviews": {}}, miss) == [{"code": "CHANGES", "security": "PASS"}], page.name


if __name__ == "__main__":
    if not shutil.which("node"):
        print("skip: node is not installed")
        sys.exit(0)
    test_every_inline_script_parses()
    test_ac_changes_show_on_round_chips()
    print("ok")
