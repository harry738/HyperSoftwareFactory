"""The dashboard's evidence badge (RM-091, slice 4): GET /<slug>/evidence.json maps each of a central project's jobs
to pass, fail (with the problem) or missing, from evidence.verify(), with the verify cached per unchanged bundle.

Run from anywhere: python factory/test_dashboard_evidence.py
Writes bundles with the real ssh-keygen in a temporary factory home; prints a skip line and exits 0 when it is not
installed. Serves the dashboard on a free localhost port. No git, Docker, model or network beyond localhost.
"""

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "factory" / "dashboard-pixel.html"


def load_chips():
    spec = importlib.util.spec_from_file_location("chips", ROOT / "scripts" / "test_dashboard_ac_chips.py")
    chips = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(chips)
    return chips


def load_dashboard():
    spec = importlib.util.spec_from_file_location("dash", ROOT / "scripts" / "factory-dashboard.py")
    fd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fd)
    return fd


def entries(job_id, rnd):
    return [{"kind": "commit", "job": job_id, "round": rnd, "commit": "a" * 40},
            {"kind": "criteria", "map": {"AC-1": {"criterion": "it works", "reviews": {}}}}]


def main():
    fd = load_dashboard()
    ev = fd.evidence
    tmp = Path(tempfile.mkdtemp(prefix="factory-dashboard-evidence-test-"))
    fd.CONFIG_PATH = tmp / "projects.yaml"  # none: central projects only
    fd.HOME = tmp / "home"  # never the real factory home
    (fd.HOME / "projects" / "gamma").mkdir(parents=True)
    (fd.HOME / "projects" / "gamma" / "config.json").write_text('{"repo": "your-org/project-alpha"}')
    jobs = fd.HOME / "work" / "gamma" / "jobs"

    def job(job_id, rnd):
        (jobs / job_id).mkdir(parents=True, exist_ok=True)
        (jobs / job_id / "job.json").write_text(json.dumps({"id": job_id, "stage": "needs-human", "round": rnd}))

    for job_id in ("001-good", "002-tampered", "003-none"):
        job(job_id, 1)
    ev.write(fd.HOME, jobs / "001-good", entries("001-good", 1))
    ev.write(fd.HOME, jobs / "002-tampered", entries("002-tampered", 1))
    bad = jobs / "002-tampered" / ev.BUNDLE
    bundle = json.loads(bad.read_text(encoding="utf-8"))
    bundle["entries"][0]["commit"] = "b" * 40  # the chain no longer holds
    bad.write_text(json.dumps(bundle), encoding="utf-8")
    (jobs / "claims").mkdir()  # not a job: no job.json

    fd.Handler.projects = fd.load_projects()
    server = ThreadingHTTPServer(("127.0.0.1", 0), fd.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def request(path, method="GET", host="localhost", **headers):
        req = urllib.request.Request(base + path, method=method, headers={"Host": host, **headers},
                                     data=b"{}" if method == "POST" else None)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, None

    # pass, fail with the problem, missing; a folder with no job.json is not a job.
    status, got = request("/gamma/evidence.json")
    assert status == 200, status
    assert set(got) == {"001-good", "002-tampered", "003-none"}, got
    assert got["001-good"] == {"status": "pass", "problem": None}, got
    assert got["002-tampered"]["status"] == "fail" and "changed" in got["002-tampered"]["problem"], got
    assert got["003-none"] == {"status": "missing", "problem": None}, got

    # The Host check at the top of do_GET applies; read-only mode still serves it.
    assert request("/gamma/evidence.json", host="evil.example")[0] == 403
    fd.READ_ONLY = True
    assert request("/gamma/evidence.json") == (200, got)
    fd.READ_ONLY = False

    # An unknown slug is 404; there is no POST route: the same 501 as any unknown POST path.
    assert request("/nobody/evidence.json")[0] == 404
    assert request("/gamma/evidence", method="POST", Origin="http://localhost",
                   **{"Content-Type": "application/json"})[0] == 501

    # The verify is cached per unchanged bundle; the round comparison is made fresh on every request.
    calls = []
    real = ev.verify
    ev.verify = lambda home, b, folder=None: calls.append(1) or real(home, b, folder)
    fd.verified.clear()
    assert request("/gamma/evidence.json") == (200, got)
    assert len(calls) == 2, calls  # two bundles
    assert request("/gamma/evidence.json") == (200, got)
    assert len(calls) == 2, "an unchanged bundle was verified again"
    job("001-good", 2)  # a new round, the bundle unchanged: pass turns into missing
    assert request("/gamma/evidence.json")[1]["001-good"] == {"status": "missing", "problem": None}
    assert len(calls) == 2, "the round change verified again"
    ev.write(fd.HOME, jobs / "001-good", entries("001-good", 2))  # the new round's bundle: verified again
    assert request("/gamma/evidence.json")[1]["001-good"] == {"status": "pass", "problem": None}
    assert len(calls) == 3, calls
    bad.write_text("{not json", encoding="utf-8")
    after = request("/gamma/evidence.json")[1]["002-tampered"]
    assert after["status"] == "fail" and "not valid JSON" in after["problem"], after
    # A verifier that cannot run is a failure with its error, not missing, and is not cached.
    fd.verified.clear()

    def broken(home, b):
        raise PermissionError("ssh-keygen cannot be started")
    ev.verify = broken
    after = request("/gamma/evidence.json")[1]["001-good"]
    assert after["status"] == "fail" and "cannot verify the bundle" in after["problem"], after
    ev.verify = real
    assert request("/gamma/evidence.json")[1]["001-good"] == {"status": "pass", "problem": None}
    server.shutdown()

    # The page script still parses (as scripts/test_dashboard_ac_chips.py checks it).
    if shutil.which("node"):
        for js in load_chips().inline_scripts(PAGE.read_text(encoding="utf-8")):
            f = tmp / "page.js"
            f.write_text(js, encoding="utf-8")
            res = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
            assert res.returncode == 0, res.stderr
    else:
        print("skip: node is not installed, the page script was not checked")
    shutil.rmtree(tmp, ignore_errors=True)
    print("ok: dashboard evidence badge")


if __name__ == "__main__":
    if not shutil.which("ssh-keygen"):
        print("skip: ssh-keygen is not installed")
        sys.exit(0)
    main()
