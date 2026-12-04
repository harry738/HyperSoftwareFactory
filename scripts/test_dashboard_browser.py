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
            card.click()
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
            assert "quota: no reading yet" in page.inner_text("#s-body"), "a quota status with no windows says so"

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
    test_job_evidence_view()
    print("ok  browser: a job opens on its evidence trail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
