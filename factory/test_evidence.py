"""Signed evidence bundles (RM-091, first slice): a job's evidence-bundle.json is a hash chain of entries, each
carrying the sha256 of the one before, signed with an HMAC key the factory home keeps outside work/, and
`factory evidence verify <job>` finds an edit, a broken link, a wrong digest or signature, and a missing key.

Run from anywhere: python factory/test_evidence.py
Needs no git, Docker, network or model.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-evidence-test-"))
HOME = TMP / "factory-home"
sys.path.insert(0, str(BIN))
import acceptance  # noqa: E402
import evidence  # noqa: E402

ENTRIES = [{"kind": "commit", "job": "001-x", "commit": "a" * 40},
           {"kind": "spec", "acceptance_criteria": "1. feature.txt exists"},
           {"kind": "gate", "round": 1, "result": "PASS", "commit": "a" * 40},
           {"kind": "review", "reviewer": "code", "verdict": "PASS", "commit": "a" * 40},
           {"kind": "criteria", "map": {"AC-1": {"criterion": "feature.txt exists",
                                                 "reviews": {"code": {"verdict": "PASS", "proof": "feature.txt:1"}}}}},
           {"kind": "usage", "row": {"agent": "builder", "cost_usd": 0.01, "class": "ok", "policy_id": "b" * 12 + "." + "c" * 12}},
           {"kind": "policy", "policy_id": "b" * 12 + "." + "c" * 12, "revisions": [1, 2]}]


def factory(*args):
    res = subprocess.run([sys.executable, str(BIN / "factory"), *args], capture_output=True, text=True,
                         env={**os.environ, "FACTORY_HOME": str(HOME)})
    return res.returncode, res.stdout + res.stderr


def job_folder(project, job):
    d = HOME / "work" / project / "jobs" / job
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_the_key_is_made_once_owner_only_and_outside_what_job_containers_mount():
    assert evidence.key(HOME) is None, "reading must not make a key"
    k = evidence.key(HOME, create=True)
    path = HOME / evidence.KEY
    assert path.exists() and len(k) >= 32, path
    assert evidence.key(HOME, create=True) == k == evidence.key(HOME), "the key is made once and kept"
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0, oct(path.stat().st_mode)
    # Job containers mount only parts of <home>/work (factory/bin/launcher): the key is never among them.
    assert not path.resolve().is_relative_to((HOME / "work").resolve()), path


def test_a_sealed_bundle_chains_each_entry_to_the_one_before_and_verifies():
    d = job_folder("demo", "001-x")
    digest = evidence.write(HOME, d, ENTRIES)
    bundle = json.loads((d / evidence.BUNDLE).read_text(encoding="utf-8"))
    entries = bundle["entries"]
    assert bundle["version"] == 2 and bundle["digest"] == digest == evidence.entry_hash(entries[-1]), bundle
    assert entries[0]["prev"] == "0" * 64, entries[0]
    for before, entry in zip(entries, entries[1:]):
        assert entry["prev"] == evidence.entry_hash(before), entry
    assert [{k: v for k, v in e.items() if k != "prev"} for e in entries] == ENTRIES
    assert evidence.verify(HOME, bundle) is None
    code, out = factory("evidence", "verify", "001-x")
    assert code == 0 and digest in out and "a" * 40 in out and "7 entries" in out, out


def test_verify_finds_an_edit_a_broken_link_a_wrong_digest_or_signature_and_a_missing_key():
    d = job_folder("demo", "002-y")
    evidence.write(HOME, d, ENTRIES)
    good = json.loads((d / evidence.BUNDLE).read_text(encoding="utf-8"))

    def tampered(change):
        b = json.loads(json.dumps(good))
        change(b)
        return evidence.verify(HOME, b)

    assert "entry 3" in tampered(lambda b: b["entries"][2].update(result="FAIL")), "an edited entry breaks the next link"
    assert "entry 7" in tampered(lambda b: b["entries"][6].update(revisions=[9])), "an edited last entry breaks the digest"
    assert "entry 5" in tampered(lambda b: b["entries"][4]["map"]["AC-1"]["reviews"]["code"].update(verdict="FAIL"))
    assert "criteria" in tampered(lambda b: b["entries"].pop(4)), "a version 2 bundle must map criteria to proof"
    assert tampered(lambda b: b["entries"].pop(3)), "a removed entry breaks the chain"
    assert "digest" in tampered(lambda b: b.update(digest="f" * 64))
    assert "signature" in tampered(lambda b: b.update(signature="0" * 64))
    assert "version" in tampered(lambda b: b.update(version=1)), "a version 1 bundle has no criteria map"
    # Re-chained and re-hashed by someone without the key: only the signature gives it away.
    forged = json.loads(json.dumps(good))
    forged["entries"][2]["result"] = "FAIL"
    for before, entry in zip(forged["entries"], forged["entries"][1:]):
        entry["prev"] = evidence.entry_hash(before)
    forged["digest"] = evidence.entry_hash(forged["entries"][-1])
    assert "signature" in evidence.verify(HOME, forged)
    (d / evidence.BUNDLE).write_text(json.dumps(forged), encoding="utf-8")
    code, out = factory("evidence", "verify", "002-y")
    assert code == 1 and "signature" in out, out
    # The same job id in two projects: the operator names the project.
    evidence.write(HOME, job_folder("other", "002-y"), ENTRIES)
    code, out = factory("evidence", "verify", "002-y")
    assert code == 1 and "demo/002-y" in out and "other/002-y" in out, out
    code, out = factory("evidence", "verify", "other/002-y")
    assert code == 0, out
    code, out = factory("evidence", "verify", "003-none")
    assert code == 1 and "no evidence bundle" in out, out
    (HOME / evidence.KEY).unlink()
    code, out = factory("evidence", "verify", "other/002-y")
    assert code == 1 and "no evidence key" in out, out
    assert not (HOME / evidence.KEY).exists(), "verify must never make a key"


def test_the_criteria_map_gives_every_ac_id_each_reviewers_verdict_and_cited_proof():
    spec = "## Acceptance criteria\n1. AC-1: feature.txt exists. Check: cat it\n2. AC-2: it says hi\n"
    code = "VERDICT: CHANGES\n\n## Acceptance\n- AC-1: PASS feature.txt:1\n- AC-2: FAIL no test reads it\n"
    assert acceptance.trace(spec, {"code": code, "security": "VERDICT: PASS\n"}) == {
        "AC-1": {"criterion": "feature.txt exists. check: cat it",
                 "reviews": {"code": {"verdict": "PASS", "proof": "feature.txt:1"}}},
        "AC-2": {"criterion": "it says hi", "reviews": {"code": {"verdict": "FAIL", "proof": "no test reads it"}}}}
    assert acceptance.trace(spec, {})["AC-2"]["reviews"] == {}, "a criterion no review judged is still listed"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
