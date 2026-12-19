"""Self-check for factory-dashboard.py. Run: python scripts/test_factory_dashboard.py"""
import importlib.util, json, sys, tempfile, threading, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

spec = importlib.util.spec_from_file_location("dash", Path(__file__).with_name("factory-dashboard.py"))
fd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fd)

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    job = tmp / "alpha" / "factory" / "jobs" / "001-x"
    job.mkdir(parents=True)
    (job / "job.json").write_text('{"id": "001-x"}')
    (tmp / "alpha" / "factory" / "config.json").write_text("private")
    (tmp / "alpha" / "secret.txt").write_text("private")
    fd.CONFIG_PATH = tmp / "projects.yaml"
    fd.HOME = tmp / "home"  # never the real factory home
    assert fd.load_projects() == {}, "no registry yet is not an error"
    fd.CONFIG_PATH.write_text(
        f"projects:\n  alpha:\n    name: Alpha\n    path: '{tmp / 'alpha'}'\n  beta:\n    repo: o/beta\n")

    # Central layout: gamma has a job, delta none yet, "half" was never given a config.
    # alpha is installed both ways; beta is in the registry without a checkout.
    for name in ("alpha", "beta", "gamma", "delta"):
        (fd.HOME / "projects" / name).mkdir(parents=True)
        (fd.HOME / "projects" / name / "config.json").write_text("private")
    (fd.HOME / "projects" / "gamma" / "config.json").write_text('{"repo": "o/gamma", "note": "private"}')
    (fd.HOME / "projects" / "half").mkdir()
    central = fd.HOME / "work" / "gamma" / "jobs" / "002-y"
    central.mkdir(parents=True)
    (central / "job.json").write_text('{"id": "002-y"}')
    gh = tmp / "gh.py"
    gh.write_text("""print('[{"number": 7, "statusCheckRollup": [{"conclusion": "SUCCESS"}, {"state": "FAILURE"}]}]')""")
    fd.GH = [sys.executable, str(gh)]
    assert fd.check_state([]) == "none" and fd.check_state([{"status": "IN_PROGRESS", "conclusion": ""}]) == "pending"
    assert fd.check_state([{"conclusion": "SUCCESS"}, {"conclusion": "SKIPPED"}]) == "pass"

    fd.Handler.projects = fd.load_projects()
    server = ThreadingHTTPServer(("127.0.0.1", 0), fd.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    def get(path):
        try:
            with urllib.request.urlopen(base + path) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, ""

    assert json.loads(get("/projects.json")[1]) == [
        {"slug": "alpha", "name": "Alpha", "installed": True, "project": None, "repo": None},
        {"slug": "beta", "name": "beta", "installed": True, "project": "beta", "repo": "o/beta"},
        {"slug": "alpha-central", "name": "Alpha (central)", "installed": True, "project": "alpha", "repo": None},
        {"slug": "delta", "name": "delta", "installed": True, "project": "delta", "repo": None},
        {"slug": "gamma", "name": "gamma", "installed": True, "project": "gamma", "repo": "o/gamma"},
    ]
    # /projects.json reads the list again, so a project onboarded after start (a test-drive's) shows on reload,
    # and a test-drive home (its marker file) is flagged so the page can say it runs on stand-ins.
    (fd.HOME / "projects" / "epsilon").mkdir()
    (fd.HOME / "projects" / "epsilon" / "config.json").write_text('{"repo": "o/epsilon"}')
    (fd.HOME / "test-drive").write_text("")
    listed = {p["slug"]: p for p in json.loads(get("/projects.json")[1])}
    # On a test-drive home the registry is left out: its real projects would come first, names and all.
    assert sorted(listed) == ["alpha", "beta", "delta", "epsilon", "gamma"], listed
    assert all(p["test_drive"] is True and p["project"] == s for s, p in listed.items()), listed
    (fd.HOME / "projects" / "epsilon" / "config.json").write_text('{"repo": "C:/Users/someone/Temp/x/origin.git"}')
    assert json.loads(get("/projects.json")[1])[-2]["repo"] == "…/origin.git", "no machine paths in projects.json"
    (fd.HOME / "test-drive").unlink()
    assert "test_drive" not in get("/projects.json")[1]
    good = fd.CONFIG_PATH.read_text()
    fd.CONFIG_PATH.write_text("projects:\n  alpha: [unclosed\n")  # half-edited: the list read last time stays
    assert "alpha-central" in get("/projects.json")[1]
    fd.CONFIG_PATH.write_text(good)
    (fd.HOME / "projects" / "epsilon" / "config.json").unlink()
    (fd.HOME / "projects" / "epsilon").rmdir()
    assert "epsilon" not in get("/projects.json")[1]
    # A local-path repo (a test-drive's origin) shows by its folder name only: no machine paths on screen.
    for local in ("C:/Users/someone/AppData/Local/Temp/x/origin.git", "/tmp/x/origin.git", r"C:\Temp\origin.git"):
        assert fd.redact_config({"repo": local})["repo"] == "…/origin.git", local
    assert fd.redact_config({"repo": "o/gamma"})["repo"] == "o/gamma"
    assert json.loads(get("/gamma/prs.json")[1]) == {"prs": [{"number": 7, "checks": "fail"}]}
    assert get("/alpha/prs.json")[0] == 404, "no repo, no PRs"
    try:
        urllib.request.urlopen(urllib.request.Request(base + "/gamma/prs.json", headers={"Host": "evil.example"}))
        raise AssertionError("a foreign Host header was served")
    except urllib.error.HTTPError as e:
        assert e.code == 403
    assert get("/gamma/jobs/002-y/job.json") == (200, '{"id": "002-y"}')
    assert "002-y/" in get("/gamma/jobs/")[1]
    (central / "mcp-builder.json").write_text('{"mcpServers": {"docs": {"headers": {"Authorization": "private"}}}}')
    for spelling in ("mcp-builder.json", "MCP-Builder.json", "%6dcp-builder.json", "mcp-builder.json/"):
        assert get(f"/gamma/jobs/002-y/{spelling}")[0] == 404, f"{spelling}: a stage's MCP headers and env were served"
    assert "mcp-builder.json" in get("/gamma/jobs/002-y/")[1], "the listing still shows the file is there"
    assert get("/delta/jobs/")[0] == 404, "no job yet: the page shows an empty board"
    for escape in ("/gamma/jobs/../../../projects/gamma/config.json",
                   "/gamma/jobs/%2e%2e/%2e%2e/%2e%2e/projects/gamma/config.json"):
        assert "private" not in get(escape)[1], f"{escape} left the jobs directory"
    assert get("/alpha/jobs/001-x/job.json") == (200, '{"id": "001-x"}')
    assert "001-x/" in get("/alpha/jobs/")[1], "the board reads the directory listing"
    assert get("/") == (200, (fd.FACTORY_ROOT / "factory" / "dashboard-pixel.html").read_bytes().decode()), "/ serves the current layout"
    assert get("/dashboard.html")[0] == 200, "the previous layout stays reachable"

    # /<slug>/settings.json: the config with its secrets hidden, the readiness rows, today's spend.
    secrets = ["s-top", "s-nested", "s-list", "s-dash", "s-auth", "s-cred", "s-header", "s-env", "s-flat-env", "s-pkey", "s-docker"]
    (fd.HOME / "projects" / "gamma" / "config.json").write_text(json.dumps({
        "repo": "o/gamma", "note": "private", "github_token": "s-top", "daily_budget_usd": 50, "job_budget_usd": 15,
        "deploy": {"Password": "s-nested", "hosts": [{"apiKey": "s-list"}, {"api-key": "s-dash"}], "private_key": "s-pkey"},
        "gate_env": {"DOCKER_AUTH_CONFIG": "s-docker", "CI": "1"},
        "AUTHORIZATION": "s-auth", "store": {"credentials": {"user": "s-cred"}},
        "mcp": {"docs": {"why": "library docs", "stages": ["builder"],
                         "server": {"type": "http", "url": "https://docs.example", "headers": {"X-Custom": "s-header"},
                                    "env": {"PLAIN": "s-env"}}},
                "flat": {"why": "w", "stages": ["intake"], "server": {"command": "x"}, "env": {"OTHER": "s-flat-env"}}},
    }))
    today = fd.datetime.now(fd.timezone.utc).strftime("%Y-%m-%d")
    (central / "usage.jsonl").write_text("\n".join([
        json.dumps({"cost_usd": 1.25, "day": today}), json.dumps({"cost_usd": 100, "day": "2001-01-01"}),
        json.dumps({"cost_usd": 100}), '{"cost_usd": 3, "day": "' + today + '"', ""]))  # the last row is half-written
    (central.parent / "003-z").mkdir()
    (central.parent / "003-z" / "usage.jsonl").write_text(json.dumps({"cost_usd": 0.5, "day": today}) + "\n")
    stub = tmp / "factory_stub.py"  # stands in for factory/bin/factory: no gh, no claude
    stub.write_text(
        "import json, os, sys, time\n"
        "from pathlib import Path\n"
        "with open(Path(__file__).with_name('check-calls.txt'), 'a') as f: f.write(' '.join(sys.argv[1:]) + ' ' + os.environ['FACTORY_HOME'] + '\\n')\n"
        "if sys.argv[1] == 'setup': print('fixed ' + sys.argv[4]); sys.exit(0 if sys.argv[4] != 'labels' else 1)\n"
        "if sys.argv[1] == 'job' and sys.argv[3] == 'stop': print('stopped: ' + sys.stdin.read()); sys.exit(0)\n"
        "if sys.argv[1] == 'job' and len(sys.argv) == 5: print('002-y: stopped_in build, round 1.\\n  job retry 002-y abcdef0123456789'); sys.exit(0)\n"
        "if sys.argv[1] == 'job': print('002-y: back in build'); sys.exit(0 if sys.argv[5] == 'abcdef0123456789' else 1)\n"
        "if sys.argv[2] == 'delta': sys.exit('factory: delta has no clone; onboard it again')\n"
        "if sys.argv[2] == 'beta': import subprocess; subprocess.run([sys.executable, '-c',"
        " 'import sys, time; open(sys.argv[2], \"w\").close(); time.sleep(3); open(sys.argv[1], \"w\")',"
        " str(Path(__file__).with_name('orphan.txt')), str(Path(__file__).with_name('started.txt'))])\n"
        "print(json.dumps([{'ok': True, 'what': 'GitHub CLI signed in', 'fix': 'set GH_TOKEN'},"
        " {'ok': False, 'what': 'CONTEXT.md', 'fix': 'add <b>one</b>'},"
        " {'id': 'labels', 'ok': False, 'what': 'labels', 'fix': 'create them', 'change': 'gh label create'}]))\n")
    fd.FACTORY, fd.CHECK_TIMEOUT = [sys.executable, str(stub)], 2
    for name in ("beta", "delta"):
        (fd.HOME / "projects" / name / "config.json").write_text('{"note": "private"}')
    (central.parent.parent / "quota-status.json").write_text(json.dumps({"7d": {"utilization": 0.5}, "blind": False}))
    status, body = get("/gamma/settings.json")
    assert status == 200, status
    for secret in secrets:
        assert secret not in body, f"{secret} was served"
    s = json.loads(body)
    c = s["config"]
    assert c["github_token"] == c["AUTHORIZATION"] == c["deploy"]["Password"] == c["store"]["credentials"] == "[hidden]", c
    assert c["deploy"]["hosts"] == [{"apiKey": "[hidden]"}, {"api-key": "[hidden]"}], c
    assert c["mcp"]["docs"]["server"]["headers"] == {"X-Custom": "[hidden]"} and c["mcp"]["docs"]["server"]["env"] == {"PLAIN": "[hidden]"}
    assert c["mcp"]["flat"]["env"] == {"OTHER": "[hidden]"}, c["mcp"]["flat"]
    assert c["mcp"]["docs"]["why"] == "library docs" and c["mcp"]["docs"]["stages"] == ["builder"], "a grant's why and stages stay"
    assert c["mcp"]["docs"]["server"]["url"] == "https://docs.example" and c["job_budget_usd"] == 15 and c["repo"] == "o/gamma"
    assert c["gate_env"] == {"DOCKER_AUTH_CONFIG": "[hidden]", "CI": "1"} and c["deploy"]["private_key"] == "[hidden]", c
    assert s["spend"] == {"day": today, "today_usd": 1.75, "daily_budget_usd": 50}, s["spend"]
    assert s["quota"] == {"7d": {"utilization": 0.5}, "blind": False}, s["quota"]  # the quota gate's last reading
    fixable = {"id": "labels", "ok": False, "what": "labels", "fix": "create them", "change": "gh label create"}
    assert s["readiness"] == [{"ok": True, "what": "GitHub CLI signed in", "fix": "set GH_TOKEN"},
                              {"ok": False, "what": "CONTEXT.md", "fix": "add <b>one</b>"},
                              {**fixable, "approval": fd.proc.approval("fix", "gamma/labels", fixable)}], s["readiness"]
    assert get("/gamma/settings.json")[1] == body, "the cached answer"
    calls = (tmp / "check-calls.txt").read_text().splitlines()
    assert calls == [f"check gamma --json {fd.HOME}"], "the checklist runs once a minute per project, with FACTORY_HOME set"
    delta = json.loads(get("/delta/settings.json")[1])
    assert delta["readiness"] == {"error": "factory: delta has no clone; onboard it again"}, delta
    real_kill, started = fd.proc.kill_tree, []
    def kill_once_started(pid):  # stop a check that is waiting on its gh, not one a slow runner has yet to start it from
        deadline = fd.time.time() + 30
        while not (tmp / "started.txt").exists():
            assert fd.time.time() < deadline, "the slow check never started its gh"
            fd.time.sleep(0.05)
        started.append(fd.time.time())
        real_kill(pid)
    fd.proc.kill_tree = kill_once_started
    slow = []  # two requests during one slow check: the second waits for the first instead of starting another
    pair = [threading.Thread(target=lambda: slow.append(json.loads(get("/beta/settings.json")[1]))) for _ in range(2)]
    for t in pair:
        t.start()
    for t in pair:
        t.join()
    fd.proc.kill_tree = real_kill
    assert len(slow) == 2 and all("took longer than 2s" in r["readiness"]["error"] for r in slow), "a slow check does not hang the page"
    assert sum(" beta " in c for c in (tmp / "check-calls.txt").read_text().splitlines()) == 1, "one check at a time per project"
    # A fresh answer does not wait for a running check (keep_ready's, on a test drive); max_age sets fresh.
    fd.check_cache["warm"] = (fd.time.time() - 40, ["rows"])
    with fd.check_locks.setdefault("warm", threading.Lock()):
        assert fd.readiness("warm") == ["rows"]
    real_check, fd.run_check = fd.run_check, lambda project: ["new rows"]
    assert fd.readiness("warm", max_age=30) == ["new rows"] and fd.readiness("warm") == ["new rows"]
    fd.run_check = real_check
    assert len(started) == 1, started
    while fd.time.time() < started[0] + 4:  # a gh that kept running writes orphan.txt 3s after it starts
        assert not (tmp / "orphan.txt").exists(), "the gh a timed-out check was waiting on kept running"
        fd.time.sleep(0.1)
    assert not (tmp / "orphan.txt").exists(), "the gh a timed-out check was waiting on kept running"
    assert "error" in json.loads(get("/alpha/settings.json")[1]), "a registry-only project has no central config"
    assert get("/nope/settings.json")[0] == 404
    try:
        urllib.request.urlopen(urllib.request.Request(base + "/gamma/settings.json", headers={"Host": "evil.example"}))
        raise AssertionError("a foreign Host header was served settings")
    except urllib.error.HTTPError as e:
        assert e.code == 403
    def post(path, body=b'{"id": "auto-delete", "approval": "0123456789abcdef"}', **headers):
        headers = {"Origin": base, "Content-Type": "application/json", **headers}
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, data=body, method="POST", headers=headers)) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, None

    assert post("/gamma/settings.json")[0] == 501, "settings accepted a POST"
    # POST /<slug>/fix runs one fix, and only for the page itself.
    assert post("/gamma/fix", Origin="https://evil.example")[0] == 403, "another site's page sent a fix"
    assert post("/gamma/fix", Origin="null")[0] == 403
    assert post("/gamma/fix", Host="evil.example", Origin="http://evil.example")[0] == 403, "a rebound name sent a fix"
    assert post("/gamma/fix", **{"Content-Type": "text/plain"})[0] == 415, "a form or no-cors fetch sent a fix"
    assert post("/gamma/fix", **{"Content-Type": "application/x-www-form-urlencoded"})[0] == 415
    for bad in (b'{"id": "--all"}', b'{"id": ["x"]}', b"not json", b"[]", b'{"id": "a b"}', b"",
                b'{"id": "auto-delete"}', b'{"id": "auto-delete", "approval": "--all"}',  # nothing approved
                b'{"id": "auto-delete", "approval": "0123456789ABCDEF"}', b'{"id": "auto-delete", "approval": 1}'):
        assert post("/gamma/fix", bad)[0] == 400, bad
    assert post("/gamma/fix", b'{"id": "' + b"a" * 5000 + b'"}')[0] == 413, "oversized POST body accepted"
    assert post("/gamma/fix", b'{"id": "auto-delete"}', **{"Content-Length": "-1"})[0] == 400, "negative Content-Length accepted"
    assert post("/nope/fix")[0] == 404 and post("/alpha/fix")[0] == 404, "a registry-only project has no setup"
    assert len((tmp / "check-calls.txt").read_text().splitlines()) == 3, "the refused requests ran nothing"
    try:
        urllib.request.urlopen(urllib.request.Request(base + "/gamma/fix", data=b"{}", method="POST"))
        raise AssertionError("a POST with no Origin was served")
    except urllib.error.HTTPError as e:
        assert e.code == 403
    assert post("/gamma/fix") == (200, {"ok": True, "output": "fixed auto-delete"})
    labels = b'{"id": "labels", "approval": "fedcba9876543210"}'
    assert post("/gamma/fix", labels) == (200, {"ok": False, "output": "fixed labels"}), "a failed fix says so"
    calls = (tmp / "check-calls.txt").read_text().splitlines()
    assert calls[3:] == [f"setup gamma --fix auto-delete --approve 0123456789abcdef {fd.HOME}",
                         f"setup gamma --fix labels --approve fedcba9876543210 {fd.HOME}"], calls
    get("/gamma/settings.json")
    assert (tmp / "check-calls.txt").read_text().splitlines()[-1] == f"check gamma --json {fd.HOME}", "a fix drops the cached checklist"

    # RM-094: RETRY and STOP a job, each previewed with a hash approval and acted on only while it still matches.
    assert fd.loopback("127.0.0.1") and fd.loopback("::1") and not fd.loopback("192.168.1.5") and not fd.loopback("x")
    (central / "job.json").write_text(json.dumps({"id": "002-y", "stage": "build", "round": 1, "pr": None}))
    events = central.parent / "events.jsonl"
    calls_before = len((tmp / "check-calls.txt").read_text().splitlines())
    for leaf in ("retry", "stop"):
        assert post(f"/gamma/{leaf}", b'{"job": "002-y"}', Origin="https://evil.example")[0] == 403, leaf
        assert post(f"/gamma/{leaf}", b'{"job": "002-y"}', **{"Content-Type": "text/plain"})[0] == 415, leaf
        for bad in (b'{"job": "--all"}', b'{"job": "../x"}', b'{"job": "12"}', b'{"job": 1}', b"[]",
                    b'{"job": "002-y", "approval": "--all"}', b'{"job": "002-y", "approval": "0123456789ABCDEF"}'):
            assert post(f"/gamma/{leaf}", bad)[0] == 400, (leaf, bad)
        assert post(f"/gamma/{leaf}", b'{"job": "009-gone"}')[0] == 404, "no such job"
        assert post(f"/alpha/{leaf}", b'{"job": "001-x"}')[0] == 404, "a registry-only project has no job command"
    assert len((tmp / "check-calls.txt").read_text().splitlines()) == calls_before, "the refused requests ran nothing"
    assert post("/gamma/retry", b'{"job": "002-y"}') == (200, {
        "ok": True, "output": "002-y: stopped_in build, round 1.\n  job retry 002-y abcdef0123456789",
        "approval": "abcdef0123456789"}), "RETRY previews with the approval `job retry` prints"
    assert post("/gamma/retry", b'{"job": "002-y", "approval": "abcdef0123456789"}') == (200, {"ok": True, "output": "002-y: back in build"})
    assert post("/gamma/retry", b'{"job": "002-y", "approval": "0000000000000000"}')[1]["ok"] is False, "job retry refused it"
    shown = {"stage": "build", "round": 1, "pr": None}
    preview = post("/gamma/stop", b'{"job": "002-y"}')
    assert preview[0] == 200 and preview[1]["ok"] and preview[1]["approval"] == fd.proc.approval("stop", "002-y", shown), preview
    assert "build" in preview[1]["output"], preview
    assert post("/gamma/stop", b'{"job": "002-y", "approval": "0000000000000000"}')[1]["ok"] is False, "approved something else"
    assert json.loads(events.read_text().splitlines()[-1]) | {"at": None} == {
        "at": None, "approval": "stop", "target": "002-y", "hash": "0000000000000000", "ok": False,
        "hsf": fd.proc.hsf()}, "the refusal is logged, with the build identity (RM-108)"
    ok = json.dumps({"job": "002-y", "approval": preview[1]["approval"]}).encode()
    assert post("/gamma/stop", ok) == (200, {"ok": True, "output": "stopped: Stopped by the operator from the dashboard."})
    assert json.loads(events.read_text().splitlines()[-1])["ok"] is True, "the STOP is logged"
    (central / "job.json").write_text(json.dumps({"id": "002-y", "stage": "review", "round": 1, "pr": None}))
    assert post("/gamma/stop", ok)[1]["ok"] is False, "the job moved on since the operator was shown it"
    (central / "job.json").write_text(json.dumps({"id": "002-y", "stage": "needs-human", "round": 1, "pr": None}))
    assert post("/gamma/stop", b'{"job": "002-y"}')[1] == {"ok": False, "output": "002-y is already needs-human"}
    calls = (tmp / "check-calls.txt").read_text().splitlines()[calls_before:]
    assert calls == [f"job gamma retry 002-y {fd.HOME}", f"job gamma retry 002-y abcdef0123456789 {fd.HOME}",
                     f"job gamma retry 002-y 0000000000000000 {fd.HOME}", f"job gamma stop 002-y {fd.HOME}"], calls

    # /<slug>/roadmap.json: roadmap.json's items with what the last sync wrote; reads only.
    roadmap = {"version": 1, "stages": ["S1", "S2"], "current_stage": "S1",
               "scoring": {"value": 1, "confidence": 1, "effort": 1},
               "items": [{"id": "A1", "title": "First", "stage": "S1", "value": 3},
                         {"id": "A2", "title": "Second", "stage": "S2", "value": 2},
                         {"id": "A3", "title": "Loose", "value": 1}]}
    (fd.HOME / "projects" / "gamma" / "roadmap.json").write_text(json.dumps(roadmap))
    (fd.HOME / "projects" / "gamma" / "roadmap.status.json").write_text(json.dumps({"version": 1, "items": [
        {"id": "A1", "status": "verified", "evidence": "none", "rank": 2, "ready": False},
        {"id": "A2", "status": "planned", "evidence": "none", "rank": 1, "ready": True}]}))
    (fd.HOME / "projects" / "delta" / "roadmap.json").write_text(json.dumps(roadmap))

    def tree(root):
        return {str(f): (f.read_bytes(), f.stat().st_mtime_ns) for f in sorted(root.rglob("*")) if f.is_file()}

    before = tree(fd.HOME)
    status, body = get("/gamma/roadmap.json")
    assert status == 200, status
    assert json.loads(body) == {"stages": ["S1", "S2"], "current_stage": "S1", "items": [
        {"id": "A1", "title": "First", "stage": "S1", "value": 3, "status": "verified", "rank": 2, "ready": False},
        {"id": "A2", "title": "Second", "stage": "S2", "value": 2, "status": "planned", "rank": 1, "ready": True},
        {"id": "A3", "title": "Loose", "value": 1, "status": None, "rank": None, "ready": None}]}, body
    assert "sync" in json.loads(get("/delta/roadmap.json")[1])["empty"], "no status file: says to run the sync"
    assert "reference/roadmap.md" in json.loads(get("/beta/roadmap.json")[1])["empty"], "no roadmap: says how to start one"
    assert "empty" in json.loads(get("/alpha/roadmap.json")[1]), "a registry-only project has no roadmap"
    assert get("/nope/roadmap.json")[0] == 404
    (fd.HOME / "projects" / "beta" / "roadmap.json").write_text("{not json")
    assert "error" in json.loads(get("/beta/roadmap.json")[1]), "an unreadable roadmap says so"
    (fd.HOME / "projects" / "beta" / "roadmap.json").unlink()
    try:
        urllib.request.urlopen(urllib.request.Request(base + "/gamma/roadmap.json", headers={"Host": "evil.example"}))
        raise AssertionError("a foreign Host header was served the roadmap")
    except urllib.error.HTTPError as e:
        assert e.code == 403
    assert tree(fd.HOME) == before, "serving the roadmap wrote under the factory home"

    fd.HOME = tmp / "none"
    assert fd.load_projects()["beta"]["jobs"] is None, "no checkout, no board"
    for escape in ("/alpha/jobs/../config.json", "/alpha/jobs/%2e%2e/config.json",
                   "/alpha/jobs/../../secret.txt", "/alpha/jobs/..%5c..%5csecret.txt"):
        assert "private" not in get(escape)[1], f"{escape} left the jobs directory"
    server.shutdown()

# A job id is checked without a backtracking regex; the accepted set is the old [0-9]+-[a-z0-9-]{1,80}.
for good in ("001-good", "7-x", "12-a-b-", "3--", "0-" + "a" * 80):
    assert fd.job_id_ok(good), good
for bad in ("--all", "001", "-x", "a1-x", "1-X", "1-" + "a" * 81, "1-x\n", "\u00b2-x", "\u0661-x", 7, None, "0" * 50000):
    assert not fd.job_id_ok(bad), bad

print("ok")
