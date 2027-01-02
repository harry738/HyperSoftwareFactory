"""Browser check of the pixel dashboard's keyboard behaviour, in a real Chromium.

Runs only when FACTORY_BROWSER_TESTS=1, because it needs Playwright and a browser:

    pip install playwright && python -m playwright install chromium
    FACTORY_BROWSER_TESTS=1 python scripts/test_dashboard_browser.py

Without the variable it prints a skip line and exits 0, so CI is unaffected.
It serves factory/dashboard-pixel.html from a temporary folder with three made-up
jobs, then checks focus on open, the Tab trap, and focus on close, for the job drawer and
the Settings drawer, and what a job opens on: its evidence view.
"""

import json
import os
import shutil
import sys
import tempfile
import threading
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "factory" / "dashboard-pixel.html"


def make_site(site: Path) -> None:
    shutil.copy(PAGE, site / "dashboard.html")
    (site / "VERSION").write_text("0.0.0-test\n", encoding="utf-8")
    jobs = {
        "001-add-export": {"title": "Add CSV export to the orders page", "stage": "needs-human", "round": 1,
                           "cost_usd": 1.42, "started": "2026-11-27T09:00:00Z", "issue": 14,
                           "issue_url": "https://example.invalid/issues/14", "pr": 21,
                           "pr_url": "https://example.invalid/pull/21", "agents": {"reviewers": {"code": "sonnet"}}},
        "002-fix-login": {"title": "Fix login redirect loop", "stage": "build", "round": 1,
                          "cost_usd": 0.37, "started": "2026-11-27T10:00:00Z", "issue": 15,
                          "issue_url": "https://example.invalid/issues/15"},
        "003-dark-mode": {"title": "Add dark mode toggle", "stage": "merged", "round": 1,
                          "cost_usd": 2.10, "started": "2026-11-26T08:00:00Z", "ended": "2026-11-26T11:00:00Z",
                          "issue": 9, "issue_url": "https://example.invalid/issues/9", "pr": 18,
                          "pr_url": "https://example.invalid/pull/18", "agents": {"reviewers": {"code": "sonnet"}}},
    }
    for job_id, job in jobs.items():
        folder = site / "jobs" / job_id
        folder.mkdir(parents=True)
        (folder / "job.json").write_text(json.dumps({"id": job_id, **job}), encoding="utf-8")
    (site / "jobs" / "001-add-export" / "spec.md").write_text("## Summary\n- Adds CSV export\n", encoding="utf-8")
    (site / "jobs" / "001-add-export" / "round-1").mkdir()
    (site / "jobs" / "001-add-export" / "round-1" / "checks.md").write_text("PASS\n", encoding="utf-8")


def make_hub_site(site: Path) -> None:
    """One project under a slug, as scripts/factory-dashboard.py serves it, so the SETTINGS button shows."""
    shutil.copy(PAGE, site / "dashboard.html")
    (site / "VERSION").write_text("0.0.0-test\n", encoding="utf-8")
    (site / "projects.json").write_text(json.dumps([{"slug": "alpha", "name": "Alpha", "installed": True}]), encoding="utf-8")
    (site / "alpha" / "jobs").mkdir(parents=True)
    (site / "alpha" / "settings.json").write_text(json.dumps({
        "config": {"repo": "o/alpha", "github_token": "[hidden]"},
        "readiness": [{"ok": True, "what": "GitHub CLI signed in", "fix": ""}],
        "spend": {"day": "2026-11-27", "today_usd": 1.0, "daily_budget_usd": 10},
        "quota": {"blind": False}}), encoding="utf-8")


def serve(site: Path) -> ThreadingHTTPServer:
    handler = partial(SimpleHTTPRequestHandler, directory=str(site))
    handler.log_message = lambda *args, **kwargs: None  # keep the test output readable
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_dashboard_keyboard_focus():
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_site(site)
    server = serve(site)
    url = f"http://127.0.0.1:{server.server_address[1]}/dashboard.html"

    def state(page):
        return page.evaluate("""() => {
            const a = document.activeElement;
            return {
                inDrawer: !!a.closest('.drawer'),
                card: a.closest('[data-job]') && !a.closest('.drawer') ? a.closest('[data-job]').dataset.job : null,
                bodyOpen: document.body.classList.contains('open'),
                inert: [...document.body.children].filter(e => e.inert).map(e => e.id || e.tagName),
            };
        }""")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(url)
            page.wait_for_selector("[data-job]")
            page.wait_for_timeout(1200)  # let the first poll finish

            card = page.locator("[data-job='002-fix-login']")
            card.locator(".feature").click()  # a card is narrow: its centre can be the issue link
            page.wait_for_timeout(600)  # the drawer slides in over .25s, then takes focus

            opened = state(page)
            assert opened["bodyOpen"], opened
            assert opened["inDrawer"], f"focus did not move into the drawer on open: {opened}"
            assert sorted(opened["inert"]) == ["FOOTER", "HEADER", "MAIN", "SCRIPT", "s-overlay"], opened

            for i in range(15):
                page.keyboard.press("Tab")
                s = state(page)
                assert s["inDrawer"], f"Tab left the drawer on press {i + 1}: {s}"
            for i in range(4):
                page.keyboard.press("Shift+Tab")
                s = state(page)
                assert s["inDrawer"], f"Shift+Tab left the drawer on press {i + 1}: {s}"

            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            closed = state(page)
            assert not closed["bodyOpen"] and closed["inert"] == [], closed
            assert closed["card"] == "002-fix-login", f"focus did not return to the card that opened the drawer: {closed}"

            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def test_settings_keyboard_focus():
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_hub_site(site)
    server = serve(site)
    url = f"http://127.0.0.1:{server.server_address[1]}/dashboard.html"

    def state(page):
        return page.evaluate("""() => ({
            inDrawer: !!document.activeElement.closest('#s-drawer'),
            id: document.activeElement.id,
            open: document.body.classList.contains('settings-open'),
            inert: [...document.body.children].filter(e => e.inert).map(e => e.id || e.tagName),
        })""")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(url)
            page.wait_for_selector("#settings:not([hidden])")
            page.focus("#settings")
            page.keyboard.press("Enter")
            page.wait_for_selector("#s-body .ready")  # settings.json loaded
            page.wait_for_timeout(400)  # the drawer slides in over .25s, then takes focus
            assert "no reading yet: only the model proxy (docker runner) measures it" in page.inner_text("#s-body"), \
                "a quota status with no windows says so, and why"
            assert "quota: no reading" not in page.inner_text("#s-body"), "the label is not repeated in the value"

            opened = state(page)
            assert opened["open"], opened
            assert opened["inDrawer"], f"focus did not move into the Settings drawer on open: {opened}"
            assert sorted(opened["inert"]) == ["FOOTER", "HEADER", "MAIN", "SCRIPT", "overlay"], opened

            for i in range(10):
                page.keyboard.press("Tab")
                s = state(page)
                assert s["inDrawer"], f"Tab left the Settings drawer on press {i + 1}: {s}"
            for i in range(4):
                page.keyboard.press("Shift+Tab")
                s = state(page)
                assert s["inDrawer"], f"Shift+Tab left the Settings drawer on press {i + 1}: {s}"

            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            closed = state(page)
            assert not closed["open"] and closed["inert"] == [], closed
            assert closed["id"] == "settings", f"focus did not return to SETTINGS: {closed}"

            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def test_settings_fix_button():
    """FIX shows the exact change, sends nothing when dismissed, and on OK POSTs JSON, then shows the result."""
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_hub_site(site)
    row = {"id": "auto-delete", "ok": False, "what": "head branches deleted on merge", "fix": "turn it on",
           "change": "PATCH repos/{owner}/{repo} delete_branch_on_merge=true", "approval": "0123456789abcdef"}
    settings = site / "alpha" / "settings.json"
    settings.write_text(json.dumps({**json.loads(settings.read_text()), "readiness": [row]}), encoding="utf-8")
    posts = []

    class Fixer(SimpleHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            posts.append((self.path, self.headers["Content-Type"], json.loads(body)))
            data = json.loads(settings.read_text())
            data["readiness"] = [{**row, "ok": True, "change": ""}]
            settings.write_text(json.dumps(data), encoding="utf-8")
            out = json.dumps({"ok": True, "output": "head branches deleted on merge: done"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Fixer, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/dashboard.html")
            page.wait_for_selector("#settings:not([hidden])")
            page.click("#settings")
            page.wait_for_selector("#s-body .s-fix")
            asked = []
            page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
            page.click("#s-body .s-fix")
            page.wait_for_timeout(300)
            assert asked and row["change"] in asked[0], asked
            assert posts == [], "a dismissed FIX sent the change"
            page.once("dialog", lambda d: d.accept())
            page.click("#s-body .s-fix")
            page.wait_for_selector("#s-body .s-fixed")
            assert posts == [("/alpha/fix", "application/json", {"id": "auto-delete", "approval": "0123456789abcdef"})], posts
            assert "Done: head branches deleted on merge: done" in page.inner_text("#s-body .s-fixed")
            assert page.locator("#s-body .s-fix").count() == 0, "the row is fixed: no FIX button"
            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def test_settings_fix_does_not_reopen_or_leak_after_close():
    """Closing Settings or switching projects while POST /<slug>/fix is in flight never reopens Settings or leaks output."""
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_hub_site(site)
    projects = json.loads((site / "projects.json").read_text(encoding="utf-8"))
    beta = {**projects[0], "slug": "beta", "name": "Beta"}
    (site / "projects.json").write_text(json.dumps([projects[0], beta]), encoding="utf-8")
    (site / "beta" / "jobs").mkdir(parents=True)
    row = {"id": "auto-delete", "ok": False, "what": "head branches deleted on merge", "fix": "turn it on",
           "change": "PATCH repos/{owner}/{repo} delete_branch_on_merge=true", "approval": "0123456789abcdef"}
    alpha_settings = json.loads((site / "alpha" / "settings.json").read_text(encoding="utf-8"))
    (site / "alpha" / "settings.json").write_text(json.dumps({**alpha_settings, "readiness": [row]}), encoding="utf-8")
    (site / "beta" / "settings.json").write_text(json.dumps({**alpha_settings, "readiness": []}), encoding="utf-8")

    release = threading.Event()
    posted = threading.Event()

    class SlowFixer(SimpleHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            posted.set()
            release.wait(timeout=5)
            out = json.dumps({"ok": True, "output": "alpha fix output"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SlowFixer, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/dashboard.html")
            page.wait_for_selector("#settings:not([hidden])")

            page.click("#settings")
            page.wait_for_selector("#s-body .s-fix")
            page.once("dialog", lambda d: d.accept())
            page.click("#s-body .s-fix")
            assert posted.wait(timeout=5), "POST /alpha/fix was not sent"
            page.click("#s-drawer .close")
            release.set()
            page.wait_for_timeout(300)
            assert "settings-open" not in (page.get_attribute("body", "class") or ""), "Settings reopened after close"

            posted.clear()
            release.clear()
            page.click("#settings")
            page.wait_for_selector("#s-body .s-fix")
            page.once("dialog", lambda d: d.accept())
            page.click("#s-body .s-fix")
            assert posted.wait(timeout=5)
            page.click("#s-drawer .close")
            page.select_option("#project", "beta")
            page.click("#settings")
            page.wait_for_selector("#s-body .s-note")
            release.set()
            page.wait_for_timeout(300)
            assert page.inner_text("#s-num") == "Beta"
            assert page.locator("#s-body .s-fixed").count() == 0, "alpha fix result leaked into beta Settings"
            browser.close()
    finally:
        release.set()
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def test_demo_on_a_projector():
    """A test-drive board at 1280x720: all nine columns fit, the stand-in banner shows, a failed gate reads as one,
    the labels are readable, and a job still in build asks for no checks.md it cannot have yet."""
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_hub_site(site)
    projects = json.loads((site / "projects.json").read_text(encoding="utf-8"))
    (site / "projects.json").write_text(json.dumps([{**projects[0], "project": "demo", "test_drive": True}]), encoding="utf-8")
    jobs = site / "alpha" / "jobs"
    common = {"cost_usd": 0.19, "started": "2026-11-27T09:00:00Z", "agents": {"reviewers": {"code": "sonnet"}}}
    for job_id, job in {
        "001-add-a-greeting-page": {"title": "Add a greeting page", "stage": "needs-human", "round": 2, "issue": 1,
                                    "issue_url": "https://example.test/issues/1", "pr": 10, "pr_url": "https://example.test/pull/10"},
        "002-add-a-footer": {"title": "Add a footer", "stage": "build", "round": 1, "issue": 2},
    }.items():
        (jobs / job_id).mkdir(parents=True)
        (jobs / job_id / "job.json").write_text(json.dumps({"id": job_id, **common, **job}), encoding="utf-8")
    for n, gate in ((1, "GATE: FAIL"), (2, "GATE: PASS")):
        (jobs / "001-add-a-greeting-page" / f"round-{n}").mkdir()
        (jobs / "001-add-a-greeting-page" / f"round-{n}" / "checks.md").write_text(gate + "\n", encoding="utf-8")
    (jobs / "001-add-a-greeting-page" / "round-2" / "review-code.md").write_text("VERDICT: PASS\n", encoding="utf-8")
    server = serve(site)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            asked = []
            page.on("request", lambda r: asked.append(r.url))
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/dashboard.html")
            page.wait_for_selector("[data-job='001-add-a-greeting-page'] .chip.FAIL")
            page.wait_for_timeout(2500)  # a second poll
            wrap = page.evaluate("(() => { const w = document.querySelector('.board-wrap'); return [w.scrollWidth, w.clientWidth] })()")
            assert wrap[0] <= wrap[1], f"the board does not fit at 1280x720: {wrap}"
            assert "Stand-ins for GitHub and Claude" in page.inner_text("#banner"), page.inner_text("#banner")
            assert "PROBLEM" not in page.evaluate("getComputedStyle(document.querySelector('#banner .banner'), '::before').content")
            fail = page.evaluate("getComputedStyle(document.querySelector('.chip.FAIL')).color")
            assert fail == "rgb(245, 177, 76)", f"a failed gate is not amber: {fail}"
            for sel in (".kpi .l", ".col-head h2", ".flag", ".tag"):
                size = float(page.evaluate(f"getComputedStyle(document.querySelector('{sel}')).fontSize").removesuffix("px"))
                assert size >= 10, f"{sel} is {size}px: too small for a projector"
            assert "comment /factory <feedback> on the PR" in page.inner_text("[data-job='001-add-a-greeting-page'] .hint")
            assert "subscription" in (page.get_attribute(".kpi[data-filter='all']", "title") or "")
            assert not [u for u in asked if "002-add-a-footer/round-1/" in u], "asked for a round a job in build has not written"
            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def test_job_retry_and_stop_buttons():
    """RETRY on a stopped job and STOP on a running one: each previews, sends nothing when dismissed, and on OK
    sends back exactly the approval the preview gave (RM-094)."""
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_hub_site(site)
    (site / "projects.json").write_text(json.dumps([{"slug": "alpha", "name": "Alpha", "installed": True,
                                                     "project": "alpha"}]), encoding="utf-8")
    for job_id, job in {"001-stopped": {"stage": "needs-human", "stopped_in": "intake"},  # no FEEDBACK before a build
                        "002-running": {"stage": "build"}, "003-merged": {"stage": "merged"},
                        "004-waiting": {"stage": "needs-human"}}.items():
        (site / "alpha" / "jobs" / job_id).mkdir()
        (site / "alpha" / "jobs" / job_id / "job.json").write_text(json.dumps(
            {"id": job_id, "title": job_id, "round": 1, "cost_usd": 0, "issue": 1, **job}), encoding="utf-8")
    posts = []

    class Actor(SimpleHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            posts.append((self.path, self.headers["Content-Type"], body))
            out = json.dumps({"ok": True, "output": f"done {body['approval']}"} if "approval" in body
                             else {"ok": True, "output": f"preview of {body['job']}", "approval": "00112233445566ff"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Actor, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/dashboard.html")
            for job_id, act in (("001-stopped", "retry"), ("002-running", "stop")):
                posts.clear()
                page.click(f"[data-job='{job_id}']")
                page.wait_for_selector(f"#d-actions [data-act='{act}']")
                assert page.locator("#d-actions .d-act").count() == 1, f"{job_id}: one action"
                asked = []
                page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
                page.click(f"#d-actions [data-act='{act}']")
                page.wait_for_function("!document.querySelector('#d-actions .d-act').disabled")
                assert asked and f"preview of {job_id}" in asked[0], asked
                assert posts == [(f"/alpha/{act}", "application/json", {"job": job_id})], "a dismissed action sent more"
                page.once("dialog", lambda d: d.accept())
                page.click(f"#d-actions [data-act='{act}']")
                page.wait_for_function("document.querySelector('#d-said').textContent.startsWith('Done')")
                assert posts[-1] == (f"/alpha/{act}", "application/json", {"job": job_id, "approval": "00112233445566ff"}), posts
                assert page.inner_text("#d-said") == "Done: done 00112233445566ff"
                page.keyboard.press("Escape")
                page.wait_for_timeout(200)
            page.click("[data-job='004-waiting']")  # FEEDBACK sends the typed text with the preview and the approval
            page.wait_for_selector("#d-actions [data-act='feedback']")
            page.fill("#d-feedback", "<b>rename</b> it")
            page.once("dialog", lambda d: d.accept())
            page.click("#d-actions [data-act='feedback']")
            page.wait_for_function("document.querySelector('#d-said').textContent.startsWith('Done')")
            body = {"job": "004-waiting", "text": "<b>rename</b> it"}
            assert [x[2] for x in posts[-2:]] == [body, {**body, "approval": "00112233445566ff"}], posts
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            page.click("[data-job='003-merged']")
            page.wait_for_timeout(600)
            assert page.locator("#d-actions .d-act").count() == 0, "a merged job has no action"
            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def test_loop_pause_resume_sync_buttons():
    """PAUSE, RESUME and SYNC in Settings, shown where RETRY and STOP are: each previews, sends nothing when
    dismissed, and on OK sends back exactly the approval the preview gave (RM-094)."""
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_hub_site(site)
    posts = []

    class Actor(SimpleHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            posts.append((self.path, body))
            out = json.dumps({"ok": True, "output": f"done {body['approval']}"} if "approval" in body
                             else {"ok": True, "output": f"preview of {self.path}", "approval": "00112233445566ff"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Actor, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            url = f"http://127.0.0.1:{server.server_address[1]}/dashboard.html"
            page.goto(url)  # no factory-home project (no "project"): no buttons, as for RETRY and STOP
            page.click("#settings")
            page.wait_for_selector("#s-body .ready")
            assert page.locator("#s-actions .s-act").count() == 0, "a project with no factory home has no loop action"
            page.close()
            (site / "projects.json").write_text(json.dumps([{"slug": "alpha", "name": "Alpha", "installed": True,
                                                             "project": "alpha"}]), encoding="utf-8")
            page = browser.new_page()
            page.goto(url)
            page.click("#settings")
            page.wait_for_selector("#s-actions [data-act='sync']")
            assert page.locator("#s-actions .s-act").count() == 3
            for act in ("pause", "resume", "sync"):
                posts.clear()
                asked = []
                page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
                page.click(f"#s-actions [data-act='{act}']")
                page.wait_for_function(f"!document.querySelector(\"#s-actions [data-act='{act}']\").disabled")
                assert asked and f"preview of /alpha/{act}" in asked[0], asked
                assert posts == [(f"/alpha/{act}", {})], "a dismissed action sent more"
                page.once("dialog", lambda d: d.accept())
                page.click(f"#s-actions [data-act='{act}']")
                page.wait_for_function("document.querySelector('#s-said').textContent.startsWith('Done')")
                assert posts[-1] == (f"/alpha/{act}", {"approval": "00112233445566ff"}), posts
                assert page.inner_text("#s-said") == "Done: done 00112233445566ff"
            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def test_job_evidence_view():
    """A job opens on its evidence: stages, rounds, each stage run with its policy, estimated costs, quota holds,
    MCP quarantine and hash-bound approvals, read from job.json, usage.jsonl and events.jsonl. Nothing of another job."""
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_site(site)
    job = site / "jobs" / "001-add-export"
    data = json.loads((job / "job.json").read_text(encoding="utf-8"))
    (job / "job.json").write_text(json.dumps({**data, "worktree": "/private/worktree/path"}), encoding="utf-8")
    (job / "round-1" / "checks.md").write_text("GATE: PASS\n", encoding="utf-8")
    (job / "round-1" / "review-code.md").write_text("VERDICT: PASS\n", encoding="utf-8")
    run = {"mcp": [], "ok": True, "how": "ok", "class": "ok", "day": "2026-11-27", "policy_id": "pol-aaa.111"}
    (job / "usage.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {**run, "agent": "intake", "model": "haiku", "round": 0, "cost_usd": 0.12},
        {**run, "agent": "builder", "model": "opus", "round": 1, "cost_usd": 3, "ok": False, "how": "stall",
         "class": "stall", "estimated": True},
        {**run, "agent": "builder", "model": "opus", "round": 1, "cost_usd": 0, "ok": False, "how": "failed",
         "class": "quota", "policy_id": "pol-bbb.222"},
    ]) + '\n{"agent": "half-writ', encoding="utf-8")  # a row half-written by a running stage
    (site / "jobs" / "events.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"at": "2026-11-27T09:00:00Z", "job": "001-add-export", "from": None, "to": "intake", "round": 0,
         "cost_usd": 0, "policy_id": "pol-aaa.111"},
        {"at": "2026-11-27T09:05:00Z", "job": "001-add-export", "from": "approve", "to": "needs-human", "round": 1,
         "cost_usd": 1.42, "gate": "PASS", "decision": "APPROVE", "policy_id": "pol-aaa.111"},
        {"at": "2026-11-27T09:02:00Z", "job": "001-add-export", "type": "mcp", "stage": "builder", "mcp": "docs",
         "new": ["wipe_all"], "quarantined": ["wipe_all"], "policy_id": "pol-aaa.111"},
        {"at": "2026-11-27T09:06:00Z", "approval": "retry", "target": "001-add-export", "hash": "0123456789abcdef", "ok": True},
        {"at": "2026-11-27T09:07:00Z", "approval": "retry", "target": "001-add-export", "hash": "fedcba9876543210", "ok": False},
        {"at": "2026-11-27T10:00:00Z", "job": "002-fix-login", "from": None, "to": "intake", "round": 0,
         "policy_id": "pol-other-job"},
    ]) + "\n", encoding="utf-8")
    server = serve(site)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/dashboard.html")
            page.wait_for_selector("[data-job='001-add-export']")
            page.click("[data-job='001-add-export']")
            page.wait_for_selector("#d-doc .ev")  # the evidence is what a job opens on
            text = page.inner_text("#d-doc")
            for want in ("pol-aaa.111", "pol-bbb.222", "QUOTA HOLD", "ESTIMATED", "QUARANTINED", "wipe_all",
                         "0123456789abcdef", "REFUSED", "needs-human", "APPROVE", "opus", "stall"):
                assert want in text, f"{want!r} missing from the evidence view:\n{text}"
            assert "pol-other-job" not in text, "another job's events were shown"
            assert "/private/worktree/path" not in text, "a local path from job.json was shown"
            assert "half-writ" not in text
            assert page.locator("#d-doc a[href='https://example.invalid/pull/21']").count() == 1, "no PR link"
            assert page.locator("#d-doc .rounds .chip.PASS").count() == 2, "the round's gate and review verdicts"
            assert page.locator("#d-files .file.on").inner_text().strip() == "evidence"
            page.click("[data-file='spec.md']")
            page.wait_for_selector("#d-doc .summary")
            assert page.locator("#d-doc .ev").count() == 0, "a file replaces the evidence"
            page.click("[data-file='EVIDENCE']")
            page.wait_for_selector("#d-doc .ev")
            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def test_kanban_view():
    """The board is a Kanban (RM-075): a column per stage in pipeline order, the council and gate stages in their own
    columns, each card with a cost badge and a time-in-stage badge from events.jsonl, and a card opens its drawer."""
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_site(site)
    common = {"cost_usd": 0.5, "started": "2026-11-27T08:00:00Z", "round": 1, "agents": {"reviewers": {"code": "sonnet"}}}
    for job_id, stage in (("004-in-gate", "gate"), ("005-in-council", "council")):
        (site / "jobs" / job_id).mkdir()
        (site / "jobs" / job_id / "job.json").write_text(json.dumps(
            {"id": job_id, "title": f"Job in {stage}", "stage": stage, "issue": 30, **common}), encoding="utf-8")
    (site / "jobs" / "events.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"at": "2026-11-27T08:00:00Z", "job": "005-in-council", "from": None, "to": "intake", "round": 0},
        {"at": "2026-11-27T09:00:00Z", "job": "005-in-council", "from": "approve", "to": "council", "round": 1},
        {"at": "2026-11-27T09:30:00Z", "job": "005-in-council", "type": "mcp", "to": "council"},  # not a stage move
    ]) + "\n", encoding="utf-8")
    server = serve(site)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.clock.install(time="2026-11-27T10:15:00Z")
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/dashboard.html")
            page.wait_for_selector("[data-job='005-in-council']")
            heads = page.eval_on_selector_all("#board .col", "cs => cs.map((c) => c.getAttribute('aria-label'))")
            assert heads == ["INTAKE", "SPEC", "BUILD", "GATE", "REVIEW", "COUNCIL", "MERGING", "NEEDS HUMAN", "MERGED"], heads
            for col, job_id in (("GATE", "004-in-gate"), ("COUNCIL", "005-in-council"), ("BUILD", "002-fix-login"),
                                ("NEEDS HUMAN", "001-add-export"), ("MERGED", "003-dark-mode")):
                assert page.locator(f"#board .col[aria-label='{col}'] [data-job='{job_id}']").count() == 1, (col, job_id)
            assert "unknown stage" not in page.inner_text("#banner"), page.inner_text("#banner")
            council = page.locator("[data-job='005-in-council']")
            assert council.locator("[data-badge='cost']").inner_text() == "$0.50"
            assert council.locator("[data-badge='stage']").inner_text() == "council 1h15m", "time since the move into council"
            assert page.locator("[data-job='004-in-gate'] [data-badge='stage']").count() == 0, "no event: no guessed badge"
            assert page.locator("[data-job='003-dark-mode'] [data-badge='stage']").count() == 0, "a merged job has no stage time"
            wrap = page.evaluate("(() => { const w = document.querySelector('.board-wrap'); return [w.scrollWidth, w.clientWidth] })()")
            assert wrap[0] <= wrap[1], f"the nine columns do not fit at 1280x720: {wrap}"
            council.click()
            page.wait_for_selector("#d-doc .ev")
            assert "approve → council" in page.inner_text("#d-doc"), "the card opens the job's event trail"
            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def test_folders_without_job_json_are_not_jobs():
    """A jobs/ folder with no job.json (claims/, from factory/bin/claim.py, RM-014) is not a job: the board still
    shows every real job and no error chip, instead of an empty board and an HTTP 404."""
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_site(site)
    (site / "jobs" / "claims").mkdir()
    (site / "jobs" / "claims" / "001-add-export.json").write_text("{}", encoding="utf-8")
    server = serve(site)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/dashboard.html")
            page.wait_for_selector("[data-job='003-dark-mode']", timeout=5000)
            for job_id in ("001-add-export", "002-fix-login", "003-dark-mode"):
                assert page.locator(f"#board [data-job='{job_id}']").count() == 1, job_id
            assert page.locator("[data-job='claims']").count() == 0
            assert "404" not in page.inner_text("body"), "no error for a folder that is not a job"
            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def test_roadmap_view():
    """The Roadmap view shows totals, stages with the current one marked, ready next and the filtered items, and each
    row's PIN / UNPIN, BLOCK / UNBLOCK and CLOSE, which preview first and then send the approval (RM-084)."""
    from playwright.sync_api import sync_playwright

    site = Path(tempfile.mkdtemp(prefix="dash-browser-"))
    make_hub_site(site)
    projects = json.loads((site / "projects.json").read_text(encoding="utf-8"))
    (site / "projects.json").write_text(json.dumps([projects[0], {**projects[0], "slug": "beta", "name": "Beta"}]),
                                        encoding="utf-8")
    (site / "beta" / "jobs").mkdir(parents=True)
    (site / "beta" / "roadmap.json").write_text(json.dumps({"empty": "No status yet. Run factory roadmap beta sync."}),
                                                encoding="utf-8")
    item = lambda id, stage, status, rank, ready=False: {"id": id, "title": f"Item {id}", "stage": stage,
                                                          "status": status, "rank": rank, "ready": ready}
    (site / "alpha" / "roadmap.json").write_text(json.dumps({"stages": ["S1", "S2", "S3"], "current_stage": "S2", "items": [
        {**item("A1", "S1", "released", 5), "closed": {"as": "done"}}, item("A2", "S1", "implemented", 4),
        {**item("A3", "S2", "in progress", 3), "pinned": True}, item("A4", "S2", "planned", 2, True),
        item("A5", "S3", "planned", 1, True), {"id": "A6", "title": "Item A6", "status": "superseded", "rank": 6, "ready": False},
        {**item("A7", "S2", "blocked", 7), "never_queue": True}]}), encoding="utf-8")
    posts = []

    class Editor(SimpleHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            posts.append((self.path, body))
            out = json.dumps({"ok": True, "output": f"edited {body['id']}"} if "approval" in body
                             else {"ok": True, "output": f"preview of {body['command']} {body['id']}",
                                   "approval": "00112233445566ff"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Editor, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    acts = lambda page, id: page.eval_on_selector_all(f"#r-items [data-item='{id}'] .r-edit",
                                                      "els => els.map(e => e.textContent)")
    url = f"http://127.0.0.1:{server.server_address[1]}/dashboard.html"
    ids = lambda page, sel: page.eval_on_selector_all(sel, "els => els.map(e => e.dataset.item)")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for scheme in ("dark", "light"):  # the page has one theme; it must read the same either way
                page = browser.new_page(color_scheme=scheme, viewport={"width": 1280, "height": 900})
                page.goto(url)
                page.wait_for_selector("#roadmap #r-items")
                counts = page.eval_on_selector_all("#roadmap [data-road]", "els => Object.fromEntries(els.map(e => "
                                                   "[e.dataset.road, Number(e.querySelector('.n').textContent)]))")
                assert counts == {"all": 7, "done": 1, "built": 1, "progress": 1, "blocked": 1, "planned": 2,
                                  "superseded": 1}, counts
                assert page.locator("#roadmap > .rbar span").count() == 6, "one bar segment per status present"
                stages = page.eval_on_selector_all("#r-stages [data-stage]", "els => els.map(e => "
                                                   "[e.dataset.stage, !!e.querySelector('.flag'), e.querySelector('.count').textContent])")
                assert stages == [["S1", False, "2"], ["S2", True, "3"], ["S3", False, "1"]], stages
                assert ids(page, "#r-next [data-item]") == ["A5", "A4"], "ready next, by rank"
                assert page.eval_on_selector_all("#r-items .r-group > h3", "els => els.map(e => e.textContent)") == \
                    ["S1", "S2", "S3", "No stage"], "items by stage, no stage last"
                assert ids(page, "#r-items [data-item]") == ["A2", "A1", "A4", "A3", "A7", "A5", "A6"]
                page.click("#roadmap [data-road='planned']")
                assert ids(page, "#r-items [data-item]") == ["A4", "A5"], "filtered by status"
                assert page.get_attribute("#roadmap [data-road='planned']", "aria-pressed") == "true"
                page.click("#roadmap [data-road='planned']")
                assert len(ids(page, "#r-items [data-item]")) == 7, "clicking the filter that is on clears it"
                page.set_viewport_size({"width": 375, "height": 812})
                page.wait_for_timeout(100)
                wide = page.evaluate("() => [...document.querySelectorAll('#roadmap *')].filter(e => "
                                     "e.getBoundingClientRect().right > document.documentElement.clientWidth).length")
                assert wide == 0, f"{wide} roadmap elements overflow a phone-width screen"
                page.click("#r-items [data-item='A4'] [data-edit='close']")
                wide = page.evaluate("() => [...document.querySelectorAll('#roadmap *')].filter(e => "
                                     "e.getBoundingClientRect().right > document.documentElement.clientWidth).length")
                assert wide == 0, f"{wide} roadmap elements overflow a phone-width screen with CLOSE open"
                page.close()
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(url)
            page.wait_for_selector("#roadmap #r-items")
            assert acts(page, "A4") == ["PIN", "BLOCK", "CLOSE"], acts(page, "A4")
            assert acts(page, "A3") == ["UNPIN", "BLOCK", "CLOSE"], "a pinned item offers UNPIN"
            assert acts(page, "A7") == ["PIN", "UNBLOCK", "CLOSE"], "a blocked item offers UNBLOCK"
            assert acts(page, "A1") == ["PIN", "BLOCK"], "a closed item has no CLOSE"
            names = page.eval_on_selector_all("#roadmap [data-item]", "els => els.flatMap(li => [...li.querySelectorAll("
                                              "'button')].map(b => [li.dataset.item, b.type, b.getAttribute('aria-label')]))")
            assert names and all(t == "button" and n and id in n for id, t, n in names), names
            page.click("#r-items [data-item='A4'] [data-edit='close']")
            row = "#r-items [data-item='A4']"
            assert acts(page, "A4") == ["PIN", "BLOCK", "DONE", "SUPERSEDED", "CANCEL"], acts(page, "A4")
            assert page.locator(f"{row} input.r-reason[maxlength='500']").count() == 1, "a reason input"
            assert "A4" in page.get_attribute(f"{row} input.r-reason", "aria-label")
            page.fill(f"{row} input.r-reason", "typed for A4")
            page.evaluate("() => { lastRoad = ''; renderRoadmap() }")
            assert page.input_value(f"{row} input.r-reason") == "typed for A4", "a re-render lost what was typed"
            page.click("#r-items [data-item='A5'] [data-edit='close']")
            assert page.locator("#roadmap input.r-reason").count() == 1, "one row's choice open at a time"
            assert page.input_value("#roadmap input.r-reason") == "", "A4's reason was copied to A5"
            page.click("#r-items [data-item='A5'] [data-edit='cancel']")
            assert page.locator("#roadmap input.r-reason").count() == 0 and not posts, "CANCEL sends nothing"
            page.click(f"{row} [data-edit='close']")
            page.fill(f"{row} input.r-reason", "   ")
            page.click(f"{row} [data-edit='close-superseded']")
            assert not posts, "SUPERSEDED with no reason sent a POST"
            assert "reason" in page.inner_text("#roadmap [role='status']"), page.inner_text("#roadmap [role='status']")
            asked = []
            page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
            page.click(f"{row} [data-edit='pin']")
            page.wait_for_function("!document.querySelector(\"#r-items [data-item='A4'] [data-edit='pin']\").disabled")
            assert asked and "preview of pin A4" in asked[0], asked
            assert posts == [("/alpha/roadmap/edit", {"id": "A4", "command": "pin"})], "a dismissed edit sent more"
            posts.clear()
            page.once("dialog", lambda d: d.accept())
            page.click(f"{row} [data-edit='pin']")
            page.wait_for_function("document.querySelector('#r-said').textContent.startsWith('Done')")
            assert posts == [("/alpha/roadmap/edit", {"id": "A4", "command": "pin"}),
                             ("/alpha/roadmap/edit", {"id": "A4", "command": "pin", "approval": "00112233445566ff"})], posts
            assert page.inner_text("#roadmap [role='status']") == "Done: edited A4"
            page.wait_for_timeout(2500)  # the next poll re-renders the view: the line stays
            assert page.inner_text("#roadmap [role='status']") == "Done: edited A4"
            assert page.locator("#roadmap [role='status']").count() == 1
            page.close()
            page = browser.new_page()
            page.goto(url + "#beta")
            page.wait_for_selector("#roadmap .s-note")
            assert "factory roadmap beta sync" in page.inner_text("#roadmap .s-note")
            assert page.locator("#r-items").count() == 0, "alpha's roadmap stayed on beta's page"
            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(site, ignore_errors=True)


def main() -> int:
    if os.environ.get("FACTORY_BROWSER_TESTS") != "1":
        print("skipped: set FACTORY_BROWSER_TESTS=1 to run the browser check")
        return 0
    test_dashboard_keyboard_focus()
    print("ok  browser: focus on open, Tab trap, focus back on close")
    test_settings_keyboard_focus()
    print("ok  browser: the same for the Settings drawer")
    test_settings_fix_button()
    print("ok  browser: FIX asks first, then posts the change")
    test_settings_fix_does_not_reopen_or_leak_after_close()
    print("ok  browser: FIX never reopens closed Settings or leaks across projects")
    test_demo_on_a_projector()
    print("ok  browser: a test-drive board fits a 1280x720 projector and says it runs on stand-ins")
    test_job_retry_and_stop_buttons()
    print("ok  browser: RETRY and STOP preview first, then send the approval they showed")
    test_loop_pause_resume_sync_buttons()
    print("ok  browser: PAUSE, RESUME and SYNC preview first, then send the approval they showed")
    test_job_evidence_view()
    print("ok  browser: a job opens on its evidence trail")
    test_kanban_view()
    print("ok  browser: the Kanban board, a column per stage, cost and time-in-stage badges")
    test_folders_without_job_json_are_not_jobs()
    print("ok  browser: a jobs/ folder with no job.json (claims/) is skipped, not a 404 for the board")
    test_roadmap_view()
    print("ok  browser: the Roadmap view, in both colour schemes and at phone width, and its edit buttons")
    return 0


if __name__ == "__main__":
    sys.exit(main())
