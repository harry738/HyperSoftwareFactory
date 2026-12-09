"""Evidence bundles signed with an SSH key (RM-091, slice 3): write signs version 3 bundles with
`ssh-keygen -Y sign`, verify checks them against evidence.allowed_signers and never reads the private key,
version 2 (HMAC) bundles still verify read-only, and a missing ssh-keygen fails closed with no HMAC fallback.

Run from anywhere: python factory/test_evidence_ssh.py
Uses the real ssh-keygen in a temporary home; prints a skip line and exits 0 when it is not installed.
No git, Docker, network or model.
"""

import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-evidence-ssh-test-"))
sys.path.insert(0, str(BIN))
import evidence  # noqa: E402

ENTRIES = [{"kind": "commit", "job": "001-x", "commit": "a" * 40},
           {"kind": "criteria", "map": {"AC-1": {"criterion": "it works", "reviews": {}}}},
           {"kind": "policy", "policy_id": "b" * 12 + "." + "c" * 12, "revisions": [1]}]


def home(name):
    h = TMP / name
    (h / "work" / "demo" / "jobs" / "001-x").mkdir(parents=True)
    return h


def write(h):
    d = h / "work" / "demo" / "jobs" / "001-x"
    digest = evidence.write(h, d, ENTRIES)
    return digest, json.loads((d / evidence.BUNDLE).read_text(encoding="utf-8"))


def keygen(*args, stdin=None):
    return subprocess.run([shutil.which("ssh-keygen"), *args], input=stdin, capture_output=True, check=True).stdout


def test_write_makes_one_owner_only_key_and_its_allowed_signers_line_and_signs_version_3():
    h = home("a")
    digest, bundle = write(h)
    key, allowed = h / evidence.SIGNING_KEY, h / evidence.ALLOWED
    assert bundle["version"] == 3 and bundle["digest"] == digest, bundle
    assert not (h / evidence.KEY).exists(), "write never makes the version 2 HMAC key"
    assert not key.resolve().is_relative_to((h / "work").resolve()), key
    if os.name == "posix":
        assert key.stat().st_mode & 0o777 == 0o600, oct(key.stat().st_mode)
    # Windows: st_mode says nothing about the ACL; ssh-keygen refuses to sign with a key others can read, so the
    # signature above already shows the key is owner-only.
    pub = keygen("-y", "-f", str(key)).decode().split()
    assert allowed.read_text(encoding="ascii") == f'hsf-evidence namespaces="hsf-evidence" {pub[0]} {pub[1]}\n'
    assert [p.name for p in h.iterdir() if p.name.startswith(".")] == [], "no temp key left behind"
    # The signature is what ssh-keygen -Y sign prints for the digest with no trailing newline (ed25519 is
    # deterministic, so signing again gives the same bytes).
    again = keygen("-Y", "sign", "-f", str(key), "-n", "hsf-evidence", stdin=digest.encode()).decode()
    assert bundle["signature"] == again.strip() and bundle["signature"].startswith("-----BEGIN SSH SIGNATURE-----")
    k = key.read_bytes()
    write(h)
    assert key.read_bytes() == k, "the key is made once and kept"
    assert evidence.verify(h, bundle) is None


def test_two_writers_racing_end_with_one_key_and_a_matching_allowed_signers_line():
    h = home("race")
    code = (f"import sys; sys.path.insert(0, {str(BIN)!r}); import evidence; "
            f"evidence.signing_key({str(h)!r})")
    procs = [subprocess.Popen([sys.executable, "-c", code]) for _ in range(4)]
    assert all(p.wait() == 0 for p in procs)
    pub = keygen("-y", "-f", str(h / evidence.SIGNING_KEY)).decode().split()
    assert (h / evidence.ALLOWED).read_text(encoding="ascii").split()[2:4] == pub[:2]
    assert sorted(p.name for p in h.iterdir()) == sorted(["work", evidence.SIGNING_KEY, evidence.SIGNING_KEY + ".pub", evidence.ALLOWED])
    _, bundle = write(h)
    assert evidence.verify(h, bundle) is None


def test_verify_needs_only_the_allowed_signers_file():
    h = home("b")
    _, bundle = write(h)
    (h / evidence.SIGNING_KEY).unlink()
    assert evidence.verify(h, bundle) is None, "verify never reads the private key"
    assert not (h / evidence.SIGNING_KEY).exists(), "verify never makes a key"


def test_a_lost_key_is_remade_but_write_refuses_a_bundle_the_allowed_signers_reject():
    h = home("lost")
    _, bundle = write(h)
    pub = (h / (evidence.SIGNING_KEY + ".pub")).read_text(encoding="ascii").split()
    assert pub[2:] == ["hsf-evidence"] and pub[:2] == keygen("-y", "-f", str(h / evidence.SIGNING_KEY)).decode().split()[:2]
    allowed = (h / evidence.ALLOWED).read_text(encoding="ascii")
    (h / evidence.SIGNING_KEY).unlink()
    (h / (evidence.SIGNING_KEY + ".pub")).unlink()
    d = h / "work" / "demo" / "jobs" / "001-x"
    old = (d / evidence.BUNDLE).read_bytes()
    try:
        write(h)
        raise AssertionError("write must not succeed with a key the allowed signers file does not list")
    except ValueError as e:
        assert "would not verify" in str(e), e
    assert (d / evidence.BUNDLE).read_bytes() == old, "no unverifiable bundle written"
    assert (h / evidence.ALLOWED).read_text(encoding="ascii") == allowed, "the trusted line is never replaced"
    assert evidence.verify(h, bundle) is None


def test_an_unlisted_signer_a_changed_digest_and_an_hmac_signature_fail():
    h = home("c")
    digest, bundle = write(h)
    other = TMP / "other-key"
    keygen("-q", "-t", "ed25519", "-N", "", "-C", "hsf-evidence", "-f", str(other))
    forged = {**bundle, "signature": keygen("-Y", "sign", "-f", str(other), "-n", "hsf-evidence",
                                            stdin=digest.encode()).decode().strip()}
    assert "signature" in evidence.verify(h, forged), "a key not in evidence.allowed_signers"
    assert "digest" in evidence.verify(h, {**bundle, "digest": "f" * 64})
    k = b"k" * 32
    assert "signature" in evidence.verify(h, {**bundle, "signature": hmac.new(k, digest.encode(),
                                                                              hashlib.sha256).hexdigest()})


def test_a_version_2_hmac_bundle_still_verifies_read_only():
    h = home("d")
    k = b"e" * 64
    chained, prev = [], "0" * 64
    for e in ENTRIES:
        chained.append({**e, "prev": prev})
        prev = evidence.entry_hash(chained[-1])
    v2 = {"version": 2, "entries": chained, "digest": prev,
          "signature": hmac.new(k, prev.encode(), hashlib.sha256).hexdigest()}
    assert "no evidence key" in evidence.verify(h, v2)
    (h / evidence.KEY).write_bytes(k + b"\n")
    assert evidence.verify(h, v2) is None
    assert "signature" in evidence.verify(h, {**v2, "signature": "0" * 64})
    assert not (h / evidence.SIGNING_KEY).exists() and not (h / evidence.ALLOWED).exists(), "verify makes nothing"


def test_without_ssh_keygen_write_and_verify_fail_closed():
    signed = home("e")
    _, bundle = write(signed)
    fresh = home("f")
    path = os.environ.get("PATH", "")
    os.environ["PATH"] = ""
    try:
        try:
            write(fresh)
            raise AssertionError("write must not sign without ssh-keygen")
        except ValueError as e:
            assert "ssh-keygen" in str(e) and "8.1" in str(e), e
        assert "ssh-keygen" in evidence.verify(signed, bundle)
        assert evidence.verify(fresh, bundle), "no allowed signers: never passes"
    finally:
        os.environ["PATH"] = path
    assert sorted(p.name for p in fresh.iterdir()) == ["work"], "no key, allowed signers or HMAC key made"
    assert not (fresh / "work" / "demo" / "jobs" / "001-x" / evidence.BUNDLE).exists()
    if os.name == "posix":  # an ssh-keygen before OpenSSH 8.1, which has no -Y
        old = TMP / "old-openssh"
        old.mkdir()
        (old / "ssh-keygen").write_text("#!/bin/sh\necho 'ssh-keygen: illegal option -- Y' >&2\nexit 1\n")
        (old / "ssh-keygen").chmod(0o755)
        os.environ["PATH"] = str(old)
        try:
            try:
                write(signed)
                raise AssertionError("write must not sign with an ssh-keygen that has no -Y")
            except ValueError as e:
                assert "8.1" in str(e), e
            assert "ssh-keygen" in evidence.verify(signed, bundle)
        finally:
            os.environ["PATH"] = path


if __name__ == "__main__":
    if not shutil.which("ssh-keygen"):
        print("skip: ssh-keygen is not installed")
        sys.exit(0)
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
