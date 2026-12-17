"""verify re-hashes the files a bundle's proof entries name (RM-091): with a folder, evidence.verify() re-hashes
holdouts/round-N-holdouts.log (log_sha256) and round-N/checks-mutation-lines.json (lines_sha256) and fails when one
changed or is missing. Without a folder it is unchanged. The dashboard badge passes the bundle's folder and turns red
after an earlier cached pass when a named file is edited.

Run from anywhere: python factory/test_evidence_files.py
Uses the real ssh-keygen in a temporary home; prints a skip line and exits 0 when it is not installed.
No git, Docker, network or model.
"""

import hashlib
import hmac
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="factory-evidence-files-test-"))
HOME = TMP / "home"
sys.path.insert(0, str(ROOT / "factory" / "bin"))
import evidence  # noqa: E402

A = "a" * 40
LOG, LINES = b"AC-1 held\n", b'{"version": 1, "lines": {}}'


def entries(rnd=1, log=LOG, lines=LINES):
    sha = lambda b: None if b is None else hashlib.sha256(b).hexdigest()  # noqa: E731
    return [{"kind": "commit", "round": 1, "commit": A},
            {"kind": "gate", "round": 1, "result": "PASS", "commit": A, "required": ["holdouts", "mutation"]},
            {"kind": "criteria", "map": {"AC-1": {"criterion": "it works", "reviews": {}}}},
            {"kind": "holdouts", "round": rnd, "commit": A, "result": "PASS", "log_sha256": sha(log)},
            {"kind": "mutation", "round": rnd, "commit": A, "result": "85.0 (minimum 80)", "score": 85.0,
             "min_score": 80, "lines_sha256": sha(lines)}]


def job(name, e=None, files=True, folder=None):
    """A job folder with the holdouts log and mutation lines on disk and a signed bundle; (folder, bundle)."""
    folder = folder or TMP / "jobs" / name
    (folder / "holdouts").mkdir(parents=True)
    (folder / "round-1").mkdir()
    if files:
        (folder / "holdouts" / "round-1-holdouts.log").write_bytes(LOG)
        (folder / "round-1" / "checks-mutation-lines.json").write_bytes(LINES)
    evidence.write(HOME, folder, entries() if e is None else e)
    return folder, json.loads((folder / evidence.BUNDLE).read_text(encoding="utf-8"))


def test_a_fresh_bundle_verifies_with_its_folder():
    folder, b = job("fresh")
    assert evidence.verify(HOME, b, folder) is None
    assert evidence.verify(HOME, b) is None


def test_an_edited_holdouts_log_fails_and_a_deleted_mutation_file_is_missing():
    folder, b = job("edited")
    with open(folder / "holdouts" / "round-1-holdouts.log", "ab") as f:
        f.write(b"x")
    problem = evidence.verify(HOME, b, folder)
    assert problem and "holdouts" in problem and "changed" in problem, problem
    assert evidence.verify(HOME, b) is None, "without a folder nothing is re-hashed"
    folder, b = job("deleted")
    (folder / "round-1" / "checks-mutation-lines.json").unlink()
    problem = evidence.verify(HOME, b, folder)
    assert problem and "mutation" in problem and "missing" in problem, problem


def test_null_hashes_are_not_rehashed():
    folder, b = job("nulls", entries(log=None, lines=None), files=False)
    assert evidence.verify(HOME, b, folder) is None


def test_a_round_that_is_not_a_positive_int_fails_and_reads_nothing():
    read, real = [], pathlib.Path.read_bytes
    pathlib.Path.read_bytes = lambda self: read.append(self) or real(self)
    try:
        for i, bad in enumerate(("../x", 0, "1", True)):
            folder, b = job(f"bad-round-{i}", entries(rnd=bad))
            read.clear()
            problem = evidence.verify(HOME, b, folder)
            assert problem and "round" in problem, (bad, problem)
            assert read == [], (bad, read)
    finally:
        pathlib.Path.read_bytes = real


def test_bundles_without_proof_entries_and_version_2_bundles_verify_as_before():
    plain = [e for e in entries() if e["kind"] in ("commit", "criteria")]
    folder, b = job("plain", plain, files=False)
    assert evidence.verify(HOME, b, folder) is None
    k = b"k" * 32
    (HOME / evidence.KEY).write_text(k.decode(), encoding="ascii")
    chained, prev = [], evidence.START
    for e in plain:
        chained.append({**e, "prev": prev})
        prev = evidence.entry_hash(chained[-1])
    v2 = {"version": 2, "entries": chained, "digest": prev, "signature": hmac.new(k, prev.encode(), "sha256").hexdigest()}
    assert evidence.verify(HOME, v2, folder) is None
    assert evidence.verify(HOME, v2) is None


def factory(*args):
    res = subprocess.run([sys.executable, str(ROOT / "factory" / "bin" / "factory"), *args], capture_output=True,
                         text=True, env={**os.environ, "FACTORY_HOME": str(HOME)})
    return res.returncode, res.stdout + res.stderr


def test_factory_evidence_verify_rehashes_the_named_files():  # #521
    folder, _ = job("cli-ok", folder=HOME / "work" / "proj" / "jobs" / "cli-ok")
    code, out = factory("evidence", "verify", "cli-ok")
    assert code == 0 and "OK" in out, out
    folder, _ = job("cli-edited", folder=HOME / "work" / "proj" / "jobs" / "cli-edited")
    with open(folder / "holdouts" / "round-1-holdouts.log", "ab") as f:
        f.write(b"x")
    code, out = factory("evidence", "verify", "cli-edited")
    assert code != 0 and "round-1-holdouts.log" in out and "changed" in out, out
    folder, _ = job("cli-deleted", folder=HOME / "work" / "proj" / "jobs" / "cli-deleted")
    (folder / "round-1" / "checks-mutation-lines.json").unlink()
    code, out = factory("evidence", "verify", "proj/cli-deleted")
    assert code != 0 and "checks-mutation-lines.json" in out and "missing" in out, out


def test_the_dashboard_badge_turns_red_after_a_cached_pass():
    spec = importlib.util.spec_from_file_location("dash", ROOT / "scripts" / "factory-dashboard.py")
    fd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fd)
    fd.HOME = HOME  # never the real factory home
    folder, _ = job("dash")
    bundle = folder / evidence.BUNDLE
    problem, commit = fd.bundle_check(bundle)
    assert problem is None and commit["commit"] == A, problem
    assert fd.bundle_check(bundle)[0] is None, "cached pass"
    with open(folder / "holdouts" / "round-1-holdouts.log", "ab") as f:
        f.write(b"x")
    problem, _ = fd.bundle_check(bundle)
    assert problem and "holdouts" in problem and "changed" in problem, problem
    # Same length, mtime put back: the stat does not change, the re-hash still catches it.
    folder2, _ = job("dash2")
    assert fd.bundle_check(folder2 / evidence.BUNDLE)[0] is None
    log2 = folder2 / "holdouts" / "round-1-holdouts.log"
    st, data = log2.stat(), log2.read_bytes()
    log2.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    os.utime(log2, ns=(st.st_atime_ns, st.st_mtime_ns))
    problem, _ = fd.bundle_check(folder2 / evidence.BUNDLE)
    assert problem and "changed" in problem, problem
    (folder / "holdouts" / "round-1-holdouts.log").unlink()
    problem, _ = fd.bundle_check(bundle)
    assert problem and "missing" in problem, problem


if __name__ == "__main__":
    if not shutil.which("ssh-keygen"):
        print("skip: ssh-keygen is not installed; test_evidence_files needs it")
        sys.exit(0)
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print("ok", name, flush=True)
        print("all passed")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
