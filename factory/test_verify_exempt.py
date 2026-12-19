"""deploy/verify.py's token scans exempt a file of the job's checkout only when its bytes are its blob at the job's
base commit, as listed by proc.exempt_manifest from the engine's own clone (RM-087). No Docker, no network.

Run from anywhere: python factory/test_verify_exempt.py
Needs git. Fake keys are built at run time, so no file in this repo matches a token pattern.
"""

import hashlib
import importlib.util
import io
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import tracemalloc
from contextlib import redirect_stdout
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-verify-exempt-test-"))
GITHUB_KEY = "ghp_" + "a" * 36
ANTHROPIC_KEY = "sk-ant-" + "x" * 30
FIXTURE = "keys/a fake key.txt"  # a space in the name: the manifest reads git's output with -z


def load_verify():
    spec = importlib.util.spec_from_file_location("verify", BIN.parents[1] / "deploy" / "verify.py")
    verify = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verify)
    return verify


def git(repo, *args, data=None):
    res = subprocess.run(["git", "-c", "user.email=t@example.test", "-c", "user.name=t", "-c", "core.autocrlf=false",
                          *args], cwd=repo, capture_output=True, input=data)
    assert res.returncode == 0, (args, res.stderr)
    return res.stdout.decode().strip()


def commit_fixture(name, key):
    """A temp git repo whose one commit holds FIXTURE with `key` in it, a clean file, a symlink to FIXTURE, a
    submodule entry, and a file with `key` that is over 1,000,000 bytes. Returns (repo, commit, the fixture's bytes)."""
    repo = TMP / name
    repo.mkdir()
    git(repo, "init", "-q")
    content = f"token = {key}\n".encode()
    (repo / "keys").mkdir()
    (repo / FIXTURE).write_bytes(content)
    (repo / "clean.txt").write_bytes(b"nothing here\n")
    (repo / "big.txt").write_bytes(content + b"x" * 1_000_001)
    git(repo, "add", "--", FIXTURE, "clean.txt", "big.txt")
    # The link and the submodule go into the index directly, so the test needs no symlink rights on Windows.
    link = git(repo, "hash-object", "-w", "--stdin", data=FIXTURE.encode())
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{link},link.txt")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},sub")
    git(repo, "commit", "-q", "-m", "fixtures")
    return repo, git(repo, "rev-parse", "HEAD"), content


def tree(verify):
    """A checkout and a folder outside it, the two places the scan reads, both fresh."""
    top = Path(tempfile.mkdtemp(dir=TMP))
    checkout, outside = top / "work", top / "other"
    checkout.mkdir()
    outside.mkdir()
    verify.READABLE = (str(checkout), str(outside))
    verify.CHECKOUT = str(checkout)
    return checkout, outside


def scan(verify, pattern, exempt):
    out = io.StringIO()
    with redirect_stdout(out):
        found, _ = verify.token_files(pattern=pattern, environments=False, exempt=exempt)
    return found, out.getvalue()


def test_the_manifest_lists_only_matching_regular_files_up_to_the_size_limit():
    verify = load_verify()
    repo, commit, _ = commit_fixture("manifest", GITHUB_KEY)
    manifest = proc.exempt_manifest(repo, commit, [verify.TOKEN, verify.ANTHROPIC_TOKEN])
    assert manifest == {FIXTURE: git(repo, "rev-parse", f"{commit}:{FIXTURE}")}, manifest
    assert GITHUB_KEY not in json.dumps(manifest)
    assert proc.exempt_manifest(repo, commit, [verify.ANTHROPIC_TOKEN]) == {}, "no Anthropic key in it"
    try:
        proc.exempt_manifest(repo, "0" * 40, [verify.TOKEN])
        assert False, "an unknown commit is an error, for run to report"
    except subprocess.CalledProcessError:
        pass


def test_the_manifest_holds_one_blob_at_a_time():
    verify = load_verify()
    repo = TMP / "many"
    repo.mkdir()
    git(repo, "init", "-q")
    for i in range(8):  # eight 900 KB files under the size limit; only the last holds a key
        (repo / f"f{i}.txt").write_bytes(b"y" * 900_000 + (GITHUB_KEY.encode() if i == 7 else b""))
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "many")
    tracemalloc.start()
    try:
        manifest = proc.exempt_manifest(repo, "HEAD", [verify.TOKEN])
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert list(manifest) == ["f7.txt"], manifest
    assert peak < 3_000_000, f"held {peak} bytes; the batch is read whole, not one blob at a time"


def cases(name, key, pattern_of, label):
    """Cases (a) to (d) for one pattern."""
    verify = load_verify()
    pattern = pattern_of(verify)
    repo, commit, content = commit_fixture(name, key)
    manifest = proc.exempt_manifest(repo, commit, [pattern])
    checkout, outside = tree(verify)
    (checkout / "keys").mkdir()
    fixture = checkout / FIXTURE
    fixture.write_bytes(content)

    # (a) the committed fixture, byte for byte: exempt, and noted with its path and the pattern
    found, out = scan(verify, pattern, manifest)
    assert found == [], found
    assert verify.notes == [f"exempt: {FIXTURE} matches the {label}, identical to its blob at the base commit"], verify.notes
    assert key not in out and not any(key in n for n in verify.notes)

    # (b) the same path with one byte changed: found
    fixture.write_bytes(content.replace(b"=", b":"))
    found, _ = scan(verify, pattern, manifest)
    assert found == [str(fixture)], found
    fixture.write_bytes(content)

    # (c) the same bytes in a file outside the checkout: found, even under the listed path
    (outside / "keys").mkdir()
    (outside / FIXTURE).write_bytes(content)
    found, _ = scan(verify, pattern, manifest)
    assert found == [str(outside / FIXTURE)], found
    (outside / FIXTURE).unlink()

    # (d) a checkout file with the key that is not in the manifest: found
    (checkout / "new.txt").write_bytes(content)
    found, _ = scan(verify, pattern, manifest)
    assert found == [str(checkout / "new.txt")], found

    # with no manifest at all, every match is found, as before
    found, _ = scan(verify, pattern, None)
    assert sorted(found) == sorted([str(fixture), str(checkout / "new.txt")]), found


def test_the_github_scan_exempts_only_an_unchanged_checkout_file():
    cases("github", GITHUB_KEY, lambda v: v.TOKEN, "GitHub token pattern")


def test_the_anthropic_scan_exempts_only_an_unchanged_checkout_file():
    cases("anthropic", ANTHROPIC_KEY, lambda v: v.ANTHROPIC_TOKEN, "Anthropic token pattern")


def test_a_sha256_blob_hash_is_checked_too():
    verify = load_verify()
    checkout, _ = tree(verify)
    data = f"{GITHUB_KEY}\n".encode()
    (checkout / "k.txt").write_bytes(data)
    good = hashlib.sha256(b"blob %d\0" % len(data) + data).hexdigest()
    assert scan(verify, verify.TOKEN, {"k.txt": good})[0] == []
    assert scan(verify, verify.TOKEN, {"k.txt": "0" * 64})[0] == [str(checkout / "k.txt")]


def test_a_bad_manifest_exempts_nothing_and_the_scan_still_runs():
    verify = load_verify()
    checkout, _ = tree(verify)
    data = f"{ANTHROPIC_KEY}\n".encode()
    (checkout / "k.txt").write_bytes(data)
    good = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    manifest = TMP / "manifest.json"
    manifest.write_text(json.dumps({"k.txt": good}))
    assert verify.exemptions(manifest) == {"k.txt": good}, "the good one, for contrast"
    assert scan(verify, verify.ANTHROPIC_TOKEN, verify.exemptions(manifest))[0] == []
    bad = {
        "missing": None,
        "not JSON": "{k.txt",
        "a JSON list": json.dumps([["k.txt", good]]),
        "a ../ key": json.dumps({"../work/k.txt": good}),
        "an absolute key": json.dumps({(checkout / "k.txt").as_posix(): good, "/k.txt": good}),
        "a value that is not hex": json.dumps({"k.txt": "z" * 40}),
        "an upper-case hash": json.dumps({"k.txt": good.upper()}),
        "a short hash": json.dumps({"k.txt": good[:39]}),
        "a value that is not a string": json.dumps({"k.txt": 1}),
    }
    for name, text in bad.items():
        manifest.unlink(missing_ok=True)
        if text is not None:
            manifest.write_text(text)
        found, _ = scan(verify, verify.ANTHROPIC_TOKEN, verify.exemptions(manifest))
        assert found == [str(checkout / "k.txt")], (name, found)


def test_a_symlink_is_never_exempt():
    verify = load_verify()
    checkout, outside = tree(verify)
    data = f"{GITHUB_KEY}\n".encode()
    good = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    (outside / "real").mkdir()
    (outside / "real" / "k.txt").write_bytes(data)
    try:
        os.symlink(outside / "real" / "k.txt", checkout / "link.txt")
        os.symlink(outside / "real", checkout / "folder", target_is_directory=True)
    except (OSError, NotImplementedError):
        print("skipped: this system cannot make symlinks")
        return
    manifest = {"link.txt": good, "folder/k.txt": good}
    found, _ = scan(verify, verify.TOKEN, manifest)
    assert str(checkout / "link.txt") in found, found
    # The walk does not enter a linked folder, so its file is found at its real path, outside the checkout; read
    # through the link it is not exempt either.
    assert str(outside / "real" / "k.txt") in found, found
    assert not verify.identical(checkout / "folder" / "k.txt", data, manifest)
    assert verify.notes == [], verify.notes


def test_the_model_login_scan_takes_the_same_manifest():
    verify = load_verify()
    checkout, _ = tree(verify)
    data = f"{ANTHROPIC_KEY}\n".encode()
    (checkout / "k.txt").write_bytes(data)
    good = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    saved = os.environ.copy()
    os.environ.clear()
    os.environ.update({"PATH": saved.get("PATH", ""), "CLAUDE_CONFIG_DIR": str(TMP / "session")})
    probe = {"env": {}, "proxy_token": "t", "upstream_auth": "Bearer t", "in_proc": False, "hook": False, "said": ""}
    out = io.StringIO()
    try:
        with redirect_stdout(out):
            verify.model_login(probe=lambda: probe, proxy_probe=lambda: (True, {}), exempt={"k.txt": good})
            verify.model_login(probe=lambda: probe, proxy_probe=lambda: (True, {}))
    finally:
        os.environ.clear()
        os.environ.update(saved)
    lines = [line for line in out.getvalue().splitlines() if "Anthropic token in a readable file" in line]
    assert len(lines) == 2 and lines[0].startswith("ok    "), lines
    assert lines[1].startswith("FAIL  ") and str(checkout / "k.txt") in lines[1], "with no manifest it fails as before"
    assert verify.notes == ["exempt: k.txt matches the Anthropic token pattern, identical to its blob at the base commit"]
    assert ANTHROPIC_KEY not in out.getvalue()



def test_the_tls_check_never_allows_below_tls_1_2():
    ctx = load_verify().tls_context()
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_2, ctx.minimum_version
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname, "still a verifying context"

if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_"):
                test()
                print(f"ok  {name}", flush=True)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("all passed")
