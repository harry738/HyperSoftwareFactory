"""Self-check for the Roadmap view's PIN, BLOCK and CLOSE buttons: POST /<slug>/roadmap/edit (RM-084, slice 2).
Run: python scripts/test_factory_dashboard_roadmap_edit.py"""
import hashlib, importlib.util, json, os, sys, tempfile, threading, urllib.error, urllib.request
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

spec = importlib.util.spec_from_file_location("dash", Path(__file__).with_name("factory-dashboard.py"))
fd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fd)
REAL = list(fd.FACTORY)  # factory/bin/factory itself
RECORD = "import json, sys\nfrom pathlib import Path\n" \
         "with open(Path(__file__).with_name('calls.txt'), 'a') as f: f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
ROADMAP = {"version": 1, "scoring": {"value": 1, "confidence": 1, "effort": 1}, "items": [
    {"id": i, "title": f"Item {i}", "value": 3, "confidence": 1, "effort": 2, "depends_on": [], "blocker": False,
     "pinned": False, "never_queue": False, "source": "operator", "closed": None, "evidence": [], "notes": ""}
    for i in ("RM-001", "RM-002")]}
COMMANDS = {"pin": ["pin", "RM-001"], "unpin": ["unpin", "RM-001"], "block": ["block", "RM-001"],
            "unblock": ["unblock", "RM-001"], "close-done": ["close", "RM-001", "done"],
            "close-superseded": ["close", "RM-001", "superseded", "--reason", "replaced by RM-200"]}
writes = None  # while a list: every write, rename, replace, truncate or remove this process makes


def audit(event, args):
    if writes is None:
        return
    if event == "open":
        path, mode, flags = args
        flags = flags or 0
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                mode is None and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)):
            writes.append((event, str(path)))
    elif event in ("os.rename", "os.remove", "os.truncate", "os.rmdir"):
        writes.append((event, " ".join(str(a) for a in args[:2])))


sys.addaudithook(audit)


@contextmanager
def dashboard(stub=RECORD, roadmap=True, factory=None):
    """A temp home with project gamma, a factory stand-in running `stub` (or `factory`), and a server for it."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        fd.CONFIG_PATH = tmp / "projects.yaml"  # none: central projects only
        fd.HOME = tmp / "home"  # never the real factory home
        folder = fd.HOME / "projects" / "gamma"
        folder.mkdir(parents=True)
        (folder / "config.json").write_text('{"repo": "your-org/project-alpha"}')
        (fd.HOME / "work" / "gamma" / "repo").mkdir(parents=True)
        if roadmap:
            (folder / "roadmap.json").write_text(json.dumps(ROADMAP, indent=2) + "\n")
        (tmp / "factory_stub.py").write_text(stub)
        fd.FACTORY = factory or [sys.executable, str(tmp / "factory_stub.py")]
        calls = tmp / "calls.txt"
        fd.Handler.projects = fd.load_projects()
        server = ThreadingHTTPServer(("127.0.0.1", 0), fd.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def post(body, slug="gamma", raw=None, **headers):
            req = urllib.request.Request(f"{base}/{slug}/roadmap/edit", data=raw or json.dumps(body).encode(),
                                         method="POST", headers={"Origin": base, "Content-Type": "application/json",
                                                                 **headers})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, None

        class Board:
            pass
        b = Board()
        b.post, b.folder, b.path = post, folder, folder / "roadmap.json"
        b.ran = lambda: [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
        b.events = fd.HOME / "work" / "gamma" / "jobs" / "events.jsonl"
        b.log = folder / "roadmap.edits.jsonl"
        try:
            yield b
        finally:
            server.shutdown()
            fd.FACTORY = REAL


def body(command, id="RM-001", **extra):
    return {"command": command, "id": id, **({"reason": "replaced by RM-200"} if command == "close-superseded" else {}),
            **extra}


def test_a_stale_approval_is_refused_and_nothing_changes():  # AC-1
    with dashboard() as b:
        status, preview = b.post(body("pin"))
        assert status == 200 and preview["ok"] and preview["approval"], preview
        b.path.write_text(b.path.read_text().replace('"notes": ""', '"notes": "edited by hand"', 1))
        before = b.path.read_bytes()
        status, reply = b.post(body("pin", approval=preview["approval"]))
        assert status == 200 and reply["ok"] is False and "press the button again" in reply["output"], reply
        assert "approval" not in reply and b.ran() == [] and b.path.read_bytes() == before and not b.log.exists()

        assert b.post(body("pin", approval="0" * 16))[1]["ok"] is False
        _, pin = b.post(body("pin"))
        _, close = b.post(body("close-superseded"))
        for replay in (body("block", approval=pin["approval"]), body("pin", id="RM-002", approval=pin["approval"]),
                       {**body("close-superseded"), "reason": "something else", "approval": close["approval"]},
                       body("close-done", approval=close["approval"])):
            status, reply = b.post(replay)
            assert status == 200 and reply["ok"] is False and "press the button again" in reply["output"], (replay, reply)
        assert b.ran() == [] and b.path.read_bytes() == before and not b.log.exists()


def test_a_read_only_dashboard_refuses_edits():  # AC-2
    with dashboard() as b:
        _, preview = b.post(body("pin"))
        before = b.path.read_bytes()
        fd.READ_ONLY = True
        try:
            assert b.post(body("pin"))[0] == 403
            assert b.post(body("pin", approval=preview["approval"]))[0] == 403
        finally:
            fd.READ_ONLY = False
        assert b.ran() == [] and b.path.read_bytes() == before and not b.log.exists()


def test_the_dashboard_never_writes_the_roadmap():  # AC-3
    global writes
    with dashboard(stub="print('edited')\n") as b:
        before, files = b.path.read_bytes(), sorted(p.name for p in b.folder.iterdir())
        writes = []
        try:
            for command in COMMANDS:
                _, preview = b.post(body(command))
                status, reply = b.post(body(command, approval=preview["approval"]))
                assert status == 200 and reply == {"ok": True, "output": "edited"}, (command, reply)
        finally:
            seen, writes = writes, None
        names = ("roadmap.json", "roadmap.edits.jsonl", "roadmap.lock")
        assert not [w for w in seen if any(n in w[1] for n in names)], seen
        assert b.path.read_bytes() == before and sorted(p.name for p in b.folder.iterdir()) == files


def test_an_accepted_edit_runs_exactly_the_documented_command():  # AC-4
    with dashboard() as b:
        sha = hashlib.sha256(b.path.read_bytes()).hexdigest()
        for command, argv in COMMANDS.items():
            status, preview = b.post(body(command))
            assert status == 200 and preview["ok"] and b.ran() == [], (command, preview)
            reason = "replaced by RM-200" if command == "close-superseded" else None
            assert preview["approval"] == fd.proc.approval(
                "roadmap-edit", "gamma", {"roadmap": sha, "command": command, "id": "RM-001", "reason": reason})
            assert f"factory roadmap gamma {argv[0]} RM-001" in preview["output"] and "RM-001" in preview["output"]
            assert b.post(body(command, approval=preview["approval"]))[1]["ok"], command
            assert b.ran() == [["roadmap", "gamma", *argv]], (command, b.ran())
            (fd.HOME.parent / "calls.txt").unlink()  # one call per command
        assert "replaced by RM-200" in b.post(body("close-superseded"))[1]["output"]


def test_a_dashboard_edit_logs_origin_dashboard():  # AC-5 (a)
    with dashboard(factory=REAL) as b:
        _, preview = b.post(body("pin"))
        status, reply = b.post(body("pin", approval=preview["approval"]))
        assert status == 200 and reply["ok"] and reply["output"].startswith("edited:"), reply
        doc = json.loads(b.path.read_text(encoding="utf-8"))
        assert next(i for i in doc["items"] if i["id"] == "RM-001")["pinned"] is True
        last = json.loads(b.log.read_text(encoding="utf-8").splitlines()[-1])
        assert last["origin"] == "dashboard" and last["command"] == "pin" and last["id"] == "RM-001", last


def test_a_malformed_request_is_refused():  # AC-6
    bad = [body("reopen"), body("set"), body("close"), body("sync"), {"id": "RM-001"}, {"id": "RM-001", "command": 1},
           {"command": "pin"}, body("pin", id=5), body("pin", id="--reason"), body("pin", id="-x"),
           body("pin", id="rm-1"), body("pin", id="RM-A"), body("pin", id="R" + "1" * 80),
           {"command": "close-superseded", "id": "RM-001"}, {**body("close-superseded"), "reason": ""},
           {**body("close-superseded"), "reason": "   "}, {**body("close-superseded"), "reason": 7},
           {**body("close-superseded"), "reason": "two\nlines"}, {**body("close-superseded"), "reason": "x" * 501},
           body("pin", reason="why"), body("pin", approval="abc"), body("pin", approval="0" * 15 + "G"),
           body("pin", approval=12)]
    with dashboard() as b:
        for request in bad:
            assert b.post(request)[0] == 400, request
        assert b.ran() == [] and not b.events.exists()
        assert b.post(body("pin", id="R" + "1" * 79))[0] == 200  # 80 characters is the limit, not past it
        assert b.post({**body("close-superseded"), "reason": "x" * 500})[1]["ok"]


def test_an_absent_item_or_roadmap_gets_no_approval():  # AC-7
    with dashboard() as b:
        status, reply = b.post(body("pin", id="RM-999"))
        assert status == 200 and reply["ok"] is False and "approval" not in reply, reply
        assert b.ran() == []
    with dashboard(roadmap=False) as b:
        status, reply = b.post(body("pin"))
        assert status == 200 and reply["ok"] is False and "approval" not in reply, reply
        assert b.ran() == []


def test_every_post_guard_holds():  # AC-8
    with dashboard() as b:
        real, fd.loopback = fd.loopback, lambda address: False
        try:
            assert b.post(body("pin"))[0] == 403, "a non-loopback client"
        finally:
            fd.loopback = real
        assert b.post(body("pin"), Origin="https://evil.example")[0] == 403, "another site"
        assert b.post(body("pin"), slug="nosuch")[0] == 404
        assert b.post(body("pin"), **{"Content-Type": "text/plain"})[0] == 415
        assert b.post(None, raw=json.dumps({**body("pin"), "pad": "x" * 4096}).encode())[0] == 413
        assert b.ran() == []


def test_a_refusal_reaches_the_page_and_two_approvals_cannot_both_run():  # AC-9
    with dashboard(stub="import sys\nprint('RM-001: refused by check')\nsys.exit(1)\n") as b:
        _, preview = b.post(body("pin"))
        assert b.post(body("pin", approval=preview["approval"])) == (
            200, {"ok": False, "output": "RM-001: refused by check"})
    with dashboard(factory=REAL) as b:
        _, pin = b.post(body("pin"))
        _, block = b.post(body("block", id="RM-002"))
        answers = []
        both = [threading.Thread(target=lambda r=r: answers.append(b.post(r)[1]))
                for r in (body("pin", approval=pin["approval"]), body("block", id="RM-002", approval=block["approval"]))]
        [t.start() for t in both]
        [t.join() for t in both]
        assert sorted(a["ok"] for a in answers) == [False, True], answers
        assert "press the button again" in next(a for a in answers if not a["ok"])["output"]
        assert len(b.log.read_text(encoding="utf-8").splitlines()) == 1


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok {name}")
