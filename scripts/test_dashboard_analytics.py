"""Self-check for the Analytics view's two routes (RM-068). Run: python scripts/test_dashboard_analytics.py

FACTORY_BROWSER_TESTS=1 also opens every view in a real Chromium, as scripts/test_dashboard_browser.py does."""
import importlib.util, json, os, sys, tempfile, threading, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

spec = importlib.util.spec_from_file_location("dash", Path(__file__).with_name("factory-dashboard.py"))
fd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fd)

VIEWS = ("triage", "learnings", "jobs-summary", "jobs-quality", "jobs-time", "jobs-knowledge", "jobs-trends", "jobs-checks",
         "jobs-details", "prs-summary", "prs-quality", "prs-time", "prs-trends", "prs-checks", "prs-details", "usage-agents",
         "usage-models", "usage-labs", "secure-factory", "secure-prs", "errors-summary")
GH = """import json, sys
from pathlib import Path
here = Path(__file__)
with open(here.with_name("calls.txt"), "a") as f: f.write(sys.argv[2] + "\\n")
if here.with_name("down").exists(): sys.exit("gh: HTTP 502")
path = sys.argv[2]
rows = json.loads(here.with_name("comments.json" if "/comments?" in path else "prs.json").read_text())
print(json.dumps({"workflow_runs": []} if "/actions/" in path else rows))
"""


def serve(tmp):
    """The dashboard on a made-up home with one project and one merged job, and a gh that records its calls."""
    fd.CONFIG_PATH, fd.HOME = tmp / "projects.yaml", tmp / "home"
    fd.analytics_cache.clear()
    (fd.HOME / "projects" / "gamma").mkdir(parents=True)
    (fd.HOME / "projects" / "gamma" / "config.json").write_text('{"repo": "your-org/project-alpha"}')
    at = lambda h: (datetime.now(timezone.utc) - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
    jobs = fd.HOME / "work" / "gamma" / "jobs"
    (jobs / "1-a").mkdir(parents=True)
    (jobs / "events.jsonl").write_text("".join(json.dumps({"at": at(h), "job": "1-a", "from": a, "to": b, "round": 1}) + "\n"
                                               for h, a, b in ((9, None, "intake"), (3, "merging", "merged"))))
    (tmp / "gh.py").write_text(GH)
    (tmp / "prs.json").write_text(json.dumps([{
        "number": 7, "title": "=1+1 <img src=x onerror=document.title='owned'>", "html_url": "javascript:alert(1)", "state": "open",
        "draft": False, "user": {"login": "op", "type": "User"}, "created_at": at(5), "updated_at": at(2), "merged_at": None}]))
    bot = lambda i, login, body: {"id": i, "user": {"login": login, "type": "Bot"}, "body": body, "path": "a.py",
                                  "pull_request_url": "x/pulls/7", "created_at": at(4), "updated_at": at(4)}
    (tmp / "comments.json").write_text(json.dumps([
        bot(1, "coderabbitai[bot]", "**Major** · **Security & Privacy**\n\nAddressed in commit abc1234"),
        bot(2, "codex[bot]", "![P1 Badge](https://example.test/p1)")]))
    fd.GH = [sys.executable, str(tmp / "gh.py")]
    fd.Handler.projects = fd.load_projects()
    server = ThreadingHTTPServer(("127.0.0.1", 0), fd.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def test_routes():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        server, base = serve(tmp)

        def get(path, **headers):
            try:
                with urllib.request.urlopen(urllib.request.Request(base + path, headers=headers)) as r:
                    return r.status, r.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, ""

        try:
            status, body = get("/gamma/analytics.json?days=7")
            assert status == 200 and json.loads(body)["summary"]["lead"]["median"] == 6, body
            assert json.loads(get("/gamma/analytics.json")[1])["days"] == 30
            for bad in ("0", "31", "9999999", "x", "-7"):
                assert get(f"/gamma/analytics.json?days={bad}")[0] == 400, bad
            assert get("/nope/analytics.json")[0] == 404
            assert get("/gamma/analytics.json", Host="evil.example")[0] == 403, "private titles went to a rebound host"

            (tmp / "down").write_text("")
            assert "HTTP 502" in json.loads(get("/gamma/analytics-github.json")[1])["error"]
            (tmp / "down").unlink()
            assert json.loads(get("/gamma/analytics-github.json")[1])["summary"]["created"] == 1, "the error was kept"
            calls = len((tmp / "calls.txt").read_text().splitlines())
            get("/gamma/analytics-github.json")
            assert len((tmp / "calls.txt").read_text().splitlines()) == calls, "a second read within the TTL asked GitHub again"
            ask = lambda who: get(f"/gamma/analytics-github.json?author={who}")
            assert json.loads(ask("op")[1])["summary"]["created"] == 1 and json.loads(ask("peer")[1])["summary"]["created"] == 0
            assert json.loads(ask("peer")[1])["everyone"] == ["op"], "a filter hid the other authors from the list"
            assert ask("dependabot%5Bbot%5D")[0] == 200 and ask("a%20b")[0] == 400 and ask("%3Cimg%3E")[0] == 400
            assert len((tmp / "calls.txt").read_text().splitlines()) == calls, "a filter asked GitHub again"
            assert get("/analytics.html")[0] == 200
        finally:
            server.shutdown()


def test_page():
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        server, base = serve(Path(tmp))
        browser = p.chromium.launch(channel=os.environ.get("FACTORY_BROWSER_CHANNEL"))
        try:
            for width in (1280, 360):
                page = browser.new_page(viewport={"width": width, "height": 800})
                problems = []
                page.on("pageerror", lambda e: problems.append(str(e)))
                page.goto(f"{base}/")
                page.click("#analytics")
                page.wait_for_selector("text=Merged jobs")
                for view in VIEWS:
                    page.goto(f"{base}/analytics.html#gamma--{view}")
                    page.wait_for_selector("main .card h3, main .lane")
                    page.wait_for_function("!document.querySelector('.skel')")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{view} is wider than {width}px"
                    assert not page.query_selector("main .note"), f"{view}: {page.inner_text('main')}"
                page.goto(f"{base}/analytics.html#gamma--prs-quality")
                page.wait_for_selector("text=Fixed rate by severity")
                rate = page.inner_text(".card:has-text('Fixed rate by severity')")
                assert "100.0%" in rate, f"a bot that never reports fixes was counted as not fixed: {rate}"
                page.goto(f"{base}/analytics.html#gamma--prs-details")
                page.wait_for_selector("text=#7")
                assert not page.query_selector("main img, main a[href^=javascript]"), "a PR title or link became markup"
                page.click('[data-sort=prs][data-key=title]')
                assert page.evaluate("document.activeElement.dataset.key") == "title", "sorting dropped the keyboard focus"
                page.click("main .def summary")
                assert page.is_visible("main .def p")
                page.keyboard.press("Escape")
                assert not page.is_visible("main .def p"), "Escape left the definition open"
                page.select_option("#author", "op")
                page.wait_for_function("document.querySelector('#author').value === 'op'")
                with page.expect_download() as got:
                    page.click("#export")
                assert "\"'=1+1" in Path(got.value.path()).read_text(encoding="utf-8"), "a title would run as a formula"
                held = []  # the job files answer late: after GitHub, and after the author filter asked GitHub again
                page.route("**/analytics.json*", lambda route: held.append(route))
                page.click("#refresh")
                page.wait_for_function("document.querySelectorAll('#author option').length > 1")
                page.select_option("#author", "")
                held.pop().continue_()
                page.unroute("**/analytics.json*")
                page.goto(f"{base}/analytics.html#gamma--jobs-summary")
                page.wait_for_selector("text=Merged jobs", timeout=5000)  # times out when the late answer was dropped
                assert not problems, problems
                page.close()
        finally:
            browser.close()
            server.shutdown()


if __name__ == "__main__":
    test_routes()
    print("ok  routes: the window, refusals, GitHub errors and the cache")
    if os.environ.get("FACTORY_BROWSER_TESTS") == "1":
        test_page()
        print("ok  browser: every view at 1280 and 360 px, titles stay text, CSV cells are not formulas")
    else:
        print("skip  browser: set FACTORY_BROWSER_TESTS=1")
