"""Attack tests (assurance phase 4): an evidence bundle that is not this job's, this round's and this head's, or that
was changed or signed by anyone but this factory's key, stops the merge (job evidence_stop and evidence.verify).
Each test is named after the attack. Other head, other round, a failed gate, a v2 bundle and an edited entry are in
factory/test_evidence_merge_stop.py; an unlisted key is in factory/test_evidence_ssh.py.

Run from anywhere: python factory/test_attack_evidence.py
Uses the real ssh-keygen in a temporary home; prints a skip line and exits 0 when it has no -Y sign.
No network or model.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_evidence_merge_stop as m  # noqa: E402  (its helpers: a job module, a job and a signed bundle)
from test_evidence_merge_stop import SHA, evidence, one_reason  # noqa: E402


def setup(td):
    mod = m.load_job(Path(td))
    j = m.make_job(mod, Path(td))
    m.bundle(mod, j)
    assert mod.evidence_stop(j) == [], "the honest bundle passes"
    return mod, j, mod.JOBS / j["id"] / evidence.BUNDLE


def keygen(*args, stdin=None):
    return subprocess.run([shutil.which("ssh-keygen"), *args], input=stdin, capture_output=True, check=True).stdout


def test_a_bundle_copied_from_another_job_is_refused():
    with tempfile.TemporaryDirectory(prefix="factory-attack-ev-") as td:
        mod, j, path = setup(td)
        other = {**j, "id": "013-other", "issue": 13}
        (mod.JOBS / other["id"] / "round-1").mkdir(parents=True)
        m.bundle(mod, other)  # a valid, signed bundle for the same head and round, but job 013
        shutil.copy(mod.JOBS / other["id"] / evidence.BUNDLE, path)
        assert "for job 013-other" in one_reason(mod.evidence_stop(j))


def test_a_signature_lifted_from_another_bundle_is_refused():
    with tempfile.TemporaryDirectory(prefix="factory-attack-ev-") as td:
        mod, j, path = setup(td)
        mine = json.loads(path.read_text(encoding="utf-8"))
        m.bundle(mod, j, commit="c" * 40)  # another bundle this factory signed
        theirs = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**mine, "signature": theirs["signature"]}), encoding="utf-8")
        assert "signature" in one_reason(mod.evidence_stop(j))
        path.write_text(json.dumps({**theirs, "digest": mine["digest"]}), encoding="utf-8")  # digest swapped in
        assert "digest" in one_reason(mod.evidence_stop(j))


def test_a_gate_result_substituted_from_another_bundle_is_refused():
    with tempfile.TemporaryDirectory(prefix="factory-attack-ev-") as td:
        mod, j, path = setup(td)
        m.bundle(mod, j, result="FAIL")
        failed = json.loads(path.read_text(encoding="utf-8"))
        m.bundle(mod, j, commit="c" * 40)  # a passing gate, for another commit
        passed = json.loads(path.read_text(encoding="utf-8"))
        swapped = json.loads(json.dumps(failed))
        swapped["entries"][1] = {**passed["entries"][1], "commit": SHA}  # the PASS gate entry, rebound to this head
        path.write_text(json.dumps(swapped), encoding="utf-8")
        assert "entry 2" in one_reason(mod.evidence_stop(j))
        swapped["entries"][1] = passed["entries"][1]  # verbatim: its prev links to the other chain
        path.write_text(json.dumps(swapped), encoding="utf-8")
        one_reason(mod.evidence_stop(j))
        doubled = {**failed, "entries": [*failed["entries"], passed["entries"][1]]}  # a second gate entry appended
        path.write_text(json.dumps(doubled), encoding="utf-8")
        one_reason(mod.evidence_stop(j))


def test_reordered_or_dropped_entries_are_refused():
    with tempfile.TemporaryDirectory(prefix="factory-attack-ev-") as td:
        mod, j, path = setup(td)
        b = json.loads(path.read_text(encoding="utf-8"))
        for entries in ([b["entries"][1], b["entries"][0], b["entries"][2]], b["entries"][:2], b["entries"][1:]):
            path.write_text(json.dumps({**b, "entries": entries}), encoding="utf-8")
            one_reason(mod.evidence_stop(j))


def test_a_signature_made_for_another_namespace_is_refused():
    # the factory's own key, used to sign the same digest as something else (say a git commit signature)
    with tempfile.TemporaryDirectory(prefix="factory-attack-ev-") as td:
        mod, j, path = setup(td)
        b = json.loads(path.read_text(encoding="utf-8"))
        key = Path(os.environ["FACTORY_HOME"]) / evidence.SIGNING_KEY
        for ns in ("git", "file", "hsf-evidence-x"):
            sig = keygen("-Y", "sign", "-f", str(key), "-n", ns, stdin=b["digest"].encode()).decode().strip()
            path.write_text(json.dumps({**b, "signature": sig}), encoding="utf-8")
            assert "signature" in one_reason(mod.evidence_stop(j)), ns


def test_an_expired_or_unknown_signer_is_refused():
    with tempfile.TemporaryDirectory(prefix="factory-attack-ev-") as td:
        mod, j, path = setup(td)
        allowed = Path(os.environ["FACTORY_HOME"]) / evidence.ALLOWED
        line = allowed.read_text(encoding="ascii")
        principal, options, key = line.split(" ", 2)
        allowed.write_text(f'{principal} {options},valid-before="20200101" {key}', encoding="ascii")  # expired
        assert "signature" in one_reason(mod.evidence_stop(j))
        allowed.write_text(f'{principal} {options},valid-after="29990101" {key}', encoding="ascii")  # not yet valid
        assert "signature" in one_reason(mod.evidence_stop(j))
        allowed.write_text(line.replace("hsf-evidence ", "someone-else ", 1), encoding="ascii")  # unknown principal
        assert "signature" in one_reason(mod.evidence_stop(j))
        allowed.write_text(f'{principal} namespaces="git" {key}', encoding="ascii")  # key trusted for another use only
        assert "signature" in one_reason(mod.evidence_stop(j))
        allowed.unlink()  # no trust anchor at all
        assert "allowed signers" in one_reason(mod.evidence_stop(j))
        allowed.write_text(line, encoding="ascii")
        assert mod.evidence_stop(j) == [], "the real line still verifies"


def test_a_bundle_that_is_not_json_or_not_an_object_is_refused():
    with tempfile.TemporaryDirectory(prefix="factory-attack-ev-") as td:
        mod, j, path = setup(td)
        for text in ("", "null", "[]", '"x"', "{", json.dumps({"version": 3}), json.dumps({"version": "3"})):
            path.write_text(text, encoding="utf-8")
            one_reason(mod.evidence_stop(j))
        path.unlink()
        path.mkdir()  # a folder where the bundle should be
        one_reason(mod.evidence_stop(j))


if __name__ == "__main__":
    if not m.has_ssh_sign():
        print("skip: ssh-keygen -Y (OpenSSH 8.1 or later) is not installed")
        sys.exit(0)
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
