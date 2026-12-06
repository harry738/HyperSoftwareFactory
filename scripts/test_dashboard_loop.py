"""Self-check for the dashboard's PAUSE, RESUME and roadmap SYNC actions (RM-094). Run: python scripts/test_dashboard_loop.py"""
import importlib.util, json, sys, tempfile, threading, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

spec = importlib.util.spec_from_file_location("dash", Path(__file__).with_name("factory-dashboard.py"))
fd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fd)


def test_pause_resume_sync():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        fd.CONFIG_PATH = tmp / "projects.yaml"  # none: central projects only
        fd.HOME = tmp / "home"  # never the real factory home
        folder = fd.HOME / "projects" / "gamma"
        folder.mkdir(parents=True)
        (folder / "config.json").write_text('{"repo": "your-org/project-alpha"}')
        stop, events = fd.HOME / "work" / "gamma" / "stop", fd.HOME / "work" / "gamma" / "jobs" / "events.jsonl"
        stub = tmp / "factory_stub.py"  # stands in for factory/bin/factory: records its arguments
        stub.write_text("import sys\nfrom pathlib import Path\n"
                        "with open(Path(__file__).with_name('calls.txt'), 'a') as f: f.write(' '.join(sys.argv[1:]) + '\\n')\n"
                        "print('synced')\n")
        fd.FACTORY = [sys.executable, str(stub)]
        calls = tmp / "calls.txt"
        ran = lambda: calls.read_text().splitlines() if calls.exists() else []

        fd.Handler.projects = fd.load_projects()
        server = ThreadingHTTPServer(("127.0.0.1", 0), fd.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def post(leaf, body, **headers):
            req = urllib.request.Request(f"{base}/gamma/{leaf}", data=json.dumps(body).encode(), method="POST",
                                         headers={"Origin": base, "Content-Type": "application/json", **headers})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, None

        try:
            # Refused before anything happens: another client, another site, a malformed approval.
            real, fd.loopback = fd.loopback, lambda address: False
            assert post("pause", {})[0] == 403, "a non-loopback client paused the loop"
            fd.loopback = real
            assert post("pause", {}, Origin="https://evil.example")[0] == 403, "another site paused the loop"
            assert post("pause", {"approval": "--all"})[0] == 400
            assert not stop.exists() and not events.exists()

            # PAUSE: a preview, a stale approval refused, then the stop file.
            status, preview = post("pause", {})
            assert status == 200 and preview["ok"] and "stop file" in preview["output"], preview
            assert preview["approval"] == fd.proc.approval("pause", "gamma", {"paused": False}) and not stop.exists()
            assert post("resume", {})[1]["ok"] is False, "resumed a loop that was not paused"
            assert post("pause", {"approval": "0" * 16})[1]["ok"] is False and not stop.exists(), "a wrong approval"
            assert post("pause", {"approval": preview["approval"]})[1]["ok"] and stop.is_file(), "not paused"
            assert post("pause", {"approval": preview["approval"]})[1]["ok"] is False, "paused twice"

            # RESUME: bound to the paused state; the PAUSE approval does not resume.
            assert post("resume", {"approval": preview["approval"]})[1]["ok"] is False and stop.exists()
            status, again = post("resume", {})
            assert again["approval"] == fd.proc.approval("resume", "gamma", {"paused": True}), again
            assert post("resume", {"approval": again["approval"]})[1]["ok"] and not stop.exists(), "not resumed"

            # SYNC: needs a roadmap; the approval binds its bytes; only then `factory roadmap gamma sync` runs.
            assert post("sync", {})[1]["ok"] is False, "a sync previewed with no roadmap.json"
            (folder / "roadmap.json").write_text('{"items": []}')
            status, sync = post("sync", {})
            assert status == 200 and sync["ok"] and sync["approval"] and ran() == [], sync
            (folder / "roadmap.json").write_text('{"items": [{"id": "RM-001"}]}')
            assert post("sync", {"approval": sync["approval"]})[1]["ok"] is False and ran() == [], "a stale sync ran"
            status, sync = post("sync", {})
            assert post("sync", {"approval": sync["approval"]}) == (200, {"ok": True, "output": "synced"})
            assert ran() == ["roadmap gamma sync"], ran()

            rows = [json.loads(line) for line in events.read_text().splitlines()]
            assert [(r["approval"], r["ok"]) for r in rows] == [
                ("pause", False), ("pause", True), ("resume", False), ("resume", True), ("sync", False), ("sync", True)
            ], rows
        finally:
            server.shutdown()


if __name__ == "__main__":
    test_pause_resume_sync()
    print("ok")
