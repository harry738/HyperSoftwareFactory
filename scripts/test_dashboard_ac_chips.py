"""RM-079 x dashboard: a code review whose file says VERDICT: PASS but that `job sync` turned into CHANGES
(an AC FAIL or a missing AC ID) shows CHANGES on the Kanban round chips, in both dashboards.

    python scripts/test_dashboard_ac_chips.py

Checks each page's whole inline script with node --check, then runs the pages' own verdictOf, acVerdict and
roundVerdicts in node with a stubbed fetchFirst; prints a skip line
and exits 0 when node is not installed.
"""

import json
from html.parser import HTMLParser
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = [ROOT / "factory" / "dashboard-pixel.html", ROOT / "factory" / "dashboard.html"]


def inline_scripts(html):
    """The bodies of a page's inline <script> elements (no src), read by html.parser, not a regex."""
    found = []

    class Scripts(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag == "script" and "src" not in dict(attrs):
                found.append("")
                self.inside = True

        def handle_endtag(self, tag):
            if tag == "script":
                self.inside = False

        def handle_data(self, data):
            if getattr(self, "inside", False):
                found[-1] += data

    parser = Scripts()
    parser.feed(html)
    parser.close()
    return found


def test_inline_scripts():
    page = '<p>x</p><SCRIPT>let a = "</p>"</SCRIPT><script src="x.js"></script><script type="module">b()</script >'
    assert inline_scripts(page) == ['let a = "</p>"', "b()"], inline_scripts(page)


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
        scripts = inline_scripts(page.read_text(encoding="utf-8"))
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
    test_inline_scripts()
    if not shutil.which("node"):
        print("skip: node is not installed")
        sys.exit(0)
    test_every_inline_script_parses()
    test_ac_changes_show_on_round_chips()
    print("ok")
