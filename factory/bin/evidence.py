"""Signed evidence bundles (RM-091).

A job's evidence-bundle.json is {"version", "entries", "digest", "signature"}. Each entry is a JSON object with a
"kind" and "prev": the sha256 of the entry before it (64 zeros for the first). An entry's hash is the sha256 of its
canonical JSON (sorted keys, no spaces, UTF-8), prev included. The digest is the hash of the last entry, so it
covers the whole chain. It needs one "criteria" entry (RM-011): a "map" from each AC-n id to its criterion and each
reviewer's verdict and cited proof. Version 1 bundles no longer verify.

Version 3 (slice 3) signs the digest with OpenSSH: `ssh-keygen -Y sign` with $FACTORY_HOME/evidence-signing-key
(ed25519, made on first write, owner-only), and verify checks it with `ssh-keygen -Y verify` against
$FACTORY_HOME/evidence.allowed_signers. Verify never reads the private key, so a home that holds only the allowed
signers file can verify but not sign. The key is outside $FACTORY_HOME/work, the only part of the home that job
containers mount, so with runner=docker no agent can sign a bundle. With the local runner, agent stages are host
processes and could read it. No Python dependency: ssh-keygen 8.1 or later must be on PATH, and there is no HMAC
fallback.

A "gate" entry with a "required" list (slice 5) names the proof kinds that were on for the project: each needs exactly
one entry of that kind bound to the "commit" entry's commit. Verify checks presence and binding, not pass or fail. A
bundle whose gate entry has no "required" key (written before slice 5) verifies as before; the version is unchanged.

With a folder, verify also re-hashes the files a proof entry's hash names (FILES) and fails when one changed or is
missing; an entry whose hash is null names no file. Without a folder nothing is re-hashed.

A "policy-hash" entry (RM-012) binds the bundle to the policy in force when it was written: "sha256" is policy_hash()
of the policy job reads (protected_paths, merge mode, unattended_merge, evidence_gate, runner, the human_merge label,
the base branch and the gate and review requirements; the list is job policy_snapshot()), and "policy" is that policy as hashed. Verify does not read it; job evidence_stop refuses a bundle with
none, or with a hash that is not the policy in force at merge time (policy_problem).

Version 2 bundles (HMAC-SHA256 of the digest with $FACTORY_HOME/evidence.key) still verify, read-only: nothing
writes version 2 or makes evidence.key any more.
"""

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import proc

KEY = "evidence.key"  # version 2 only: read, never made
SIGNING_KEY = "evidence-signing-key"
ALLOWED = "evidence.allowed_signers"
NAMESPACE = "hsf-evidence"  # the -n namespace, the -I principal and the key comment
BUNDLE = "evidence-bundle.json"
VERSION = 3
START = "0" * 64
POLICY = "policy-hash"  # the kind of the entry policy_problem reads
PROOFS = ("holdouts", "mutation")  # the kinds a gate entry's "required" may name
# The file each proof entry's hash names, relative to the job folder that holds the bundle. The writers: the gate
# writes holdouts/round-N-holdouts.log and round-N/checks-mutation-lines.json (factory/bin/gate, near lines 585 and
# 598), and job proof_entries() records their hashes from checks.md. The merge gate's merge-checks-* files are not
# checked on purpose: the entries come from checks.md, never merge-checks.md.
FILES = {"holdouts": ("log_sha256", "the holdouts log", "holdouts/round-{}-holdouts.log"),
         "mutation": ("lines_sha256", "the mutation lines", "round-{}/checks-mutation-lines.json")}
NEEDS = "evidence signing needs OpenSSH ssh-keygen 8.1 or later (-Y sign/verify) on PATH"


def entry_hash(entry):
    return hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def policy_hash(policy):
    """sha256 hex of the policy's canonical JSON (sorted keys, no whitespace, UTF-8), so key order does not matter."""
    return entry_hash(policy)


def policy_problem(entries, policy):
    """What is wrong with the bundle's binding to policy, the policy in force now, or None. Fails closed: no
    policy-hash entry (a bundle written before RM-012 bound it) or more than one is itself the problem."""
    found = [e for e in entries if e.get("kind") == POLICY]
    if len(found) != 1:
        return f"it needs one {POLICY} entry, and has {len(found)}"
    signed, want = found[0].get("sha256"), policy_hash(policy)
    if signed == want:
        return None
    old = found[0].get("policy") if isinstance(found[0].get("policy"), dict) else {}
    changed = sorted(k for k in {*old, *policy} if old.get(k) != policy.get(k))
    return (f"it was signed under policy {signed}, not the policy in force {want}"
            + (f" (changed: {', '.join(changed)})" if changed else ""))


def key(home):
    """The version 2 HMAC key's bytes, or None when there is none. Read-only: nothing makes it any more."""
    path = Path(home) / KEY
    return path.read_text(encoding="ascii").strip().encode() if path.exists() else None


def hmac_sign(k, digest):
    return hmac.new(k, digest.encode(), hashlib.sha256).hexdigest()


def ssh_keygen(*args, stdin=None):
    """Run ssh-keygen; raises ValueError naming the requirement when it is missing or has no -Y (before 8.1)."""
    exe = shutil.which("ssh-keygen")
    if not exe:
        raise ValueError(f"{NEEDS}: ssh-keygen was not found")
    res = subprocess.run([exe, *args], input=stdin, capture_output=True)
    err = res.stderr.decode("utf-8", "replace").strip()
    if res.returncode and re.search(r"(illegal|unknown|invalid) option", err):
        raise ValueError(f"{NEEDS}: {err.splitlines()[0]}")
    return res.returncode, res.stdout.decode("utf-8", "replace"), err


def signing_key(home):
    """Path of the signing key, made on first use with its .pub and allowed-signers line. When two processes make it
    at once, the first link wins and both write the .pub and allowed-signers line from the kept key."""
    home = Path(home)
    path, allowed = home / SIGNING_KEY, home / ALLOWED
    pub_path = path.with_name(SIGNING_KEY + ".pub")  # ssh-keygen 8.1 and 8.2 -Y sign load the public key from here
    if not path.exists():
        home.mkdir(parents=True, exist_ok=True)
        tmp = home / f".{SIGNING_KEY}.{os.getpid()}"
        try:
            code, _, err = ssh_keygen("-q", "-t", "ed25519", "-N", "", "-C", NAMESPACE, "-f", str(tmp))
            if code:
                raise ValueError(f"ssh-keygen could not make {path}: {err}")
            os.chmod(tmp, 0o600)  # ssh-keygen already does. Windows: chmod only clears read-only; ssh-keygen sets the ACL
            try:
                os.link(tmp, path)  # fails when another process made the key first: theirs is kept
            except FileExistsError:
                pass
        finally:
            for t in (tmp, tmp.with_name(tmp.name + ".pub")):
                t.unlink(missing_ok=True)
    if not allowed.exists() or not pub_path.exists():
        code, pub, err = ssh_keygen("-y", "-f", str(path))
        if code or len(pub.split()) < 2:
            raise ValueError(f"ssh-keygen could not read the public key of {path}: {err}")
        pub = " ".join(pub.split()[:2])
        lines = [(pub_path, f"{pub} {NAMESPACE}\n")]
        if not allowed.exists():  # ponytail: never rewritten, so a lost key cannot quietly replace the trusted one
            lines.append((allowed, f'{NAMESPACE} namespaces="{NAMESPACE}" {pub}\n'))
        for dest, text in lines:
            tmp = dest.with_name(f".{dest.name}.{os.getpid()}")
            tmp.write_text(text, encoding="ascii")
            try:
                proc.replace_when_free(tmp, dest)
            except PermissionError:  # Windows: another racer is replacing it with the same text from the kept key
                tmp.unlink(missing_ok=True)
                if not dest.exists():
                    raise
    return path


def write(home, folder, entries):
    """Chain and sign entries (dicts without prev) into folder/evidence-bundle.json. Returns the digest."""
    chained, prev = [], START
    for e in entries:
        chained.append({**e, "prev": prev})
        prev = entry_hash(chained[-1])
    code, sig, err = ssh_keygen("-Y", "sign", "-f", str(signing_key(home)), "-n", NAMESPACE, stdin=prev.encode())
    if code or "BEGIN SSH SIGNATURE" not in sig:
        raise ValueError(f"ssh-keygen could not sign the evidence bundle: {err} ({NEEDS})")
    problem = ssh_problem(home, prev, sig)  # e.g. the key was lost and remade: its line is not the allowed one
    if problem:
        raise ValueError(f"the new evidence bundle would not verify, so it was not written: {problem}")
    bundle = {"version": VERSION, "entries": chained, "digest": prev, "signature": sig.strip()}
    path = Path(folder) / BUNDLE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    proc.replace_when_free(tmp, path)
    return prev


def ssh_problem(home, digest, signature):
    """What is wrong with a version 3 signature, or None when ssh-keygen -Y verify accepts it."""
    allowed = Path(home) / ALLOWED
    if not allowed.exists():
        return f"no allowed signers at {allowed}: the signature cannot be checked"
    if not isinstance(signature, str) or "BEGIN SSH SIGNATURE" not in signature:
        return "the signature is not an SSH signature: the bundle was not signed with this factory's key"
    fd, sig = tempfile.mkstemp(suffix=".sig")
    try:
        with os.fdopen(fd, "w", encoding="ascii", errors="replace") as f:
            f.write(signature.strip() + "\n")
        code, _, err = ssh_keygen("-Y", "verify", "-f", str(allowed), "-I", NAMESPACE, "-n", NAMESPACE, "-s", sig,
                                  stdin=digest.encode())
    except ValueError as e:
        return f"cannot check the signature: {e}"
    finally:
        os.unlink(sig)
    return None if code == 0 else f"the signature does not match: the bundle was not signed by a key in {allowed}"


def verify(home, bundle, folder=None):
    """What is wrong with the bundle, or None when its chain, digest and signature hold. With folder (the job folder
    that holds the bundle), the files its proof entries hash must be on disk with those hashes."""
    if not isinstance(bundle, dict) or bundle.get("version") not in (2, VERSION):
        return f"not a version {VERSION} evidence bundle (or a version 2 one, which still verifies)"
    entries = bundle.get("entries")
    if not isinstance(entries, list) or not entries or not all(isinstance(e, dict) for e in entries):
        return "the bundle has no entries"
    if [isinstance(e.get("map"), dict) for e in entries if e.get("kind") == "criteria"] != [True]:
        return "the bundle needs one criteria entry mapping each AC id to its proof"
    prev = START
    for i, e in enumerate(entries):
        if e.get("prev") != prev:
            return (f"entry {i + 1} does not start the chain" if i == 0
                    else f"entry {i} was changed or removed: entry {i + 1} does not link to it")
        prev = entry_hash(e)
    if bundle.get("digest") != prev:
        return f"entry {len(entries)} was changed, or the digest was: the digest does not match the chain"
    if bundle["version"] == VERSION:
        return ssh_problem(home, prev, bundle.get("signature")) or proofs_problem(entries) or files_problem(folder, entries)
    k = key(home)  # version 2: read-only HMAC compatibility
    if k is None:
        return f"no evidence key at {Path(home) / KEY}"
    if not isinstance(bundle.get("signature"), str) or not hmac.compare_digest(bundle["signature"], hmac_sign(k, prev)):
        return "the signature does not match: the bundle was not signed with this factory's key"
    return proofs_problem(entries) or files_problem(folder, entries)


def named_files(entries):
    """[(what, relative path, recorded sha256)] of the files the proof entries hash. Raises ValueError for an entry
    whose round is not a positive int: paths are built only from that int, so none can leave the folder."""
    out = []
    for e in entries:
        field, what, pattern = FILES.get(e.get("kind"), (None, None, None))
        if field is None or e.get(field) is None:
            continue
        r = e.get("round")
        if type(r) is not int or r <= 0:
            raise ValueError(f"the {e['kind']} entry's round {r!r} is not a positive whole number")
        out.append((what, pattern.format(r), e[field]))
    return out


def files_problem(folder, entries):
    """What is wrong with the files the proof entries hash, or None. No folder: nothing is checked."""
    if folder is None:
        return None
    try:
        files = named_files(entries)
    except ValueError as e:
        return str(e)
    for what, rel, sha in files:
        try:
            data = (Path(folder) / rel).read_bytes()
        except FileNotFoundError:
            return f"{what} {rel} is missing"
        except OSError as e:
            return f"{what} {rel} cannot be read: {e}"
        if hashlib.sha256(data).hexdigest() != sha:
            return f"{what} {rel} changed since the bundle was signed"
    return None


def proofs_problem(entries):
    """What is wrong with the proofs each gate entry's "required" list names, or None. No "required" key: nothing."""
    commit = next((e.get("commit") for e in entries if e.get("kind") == "commit"), None)
    for gate in (e for e in entries if e.get("kind") == "gate" and "required" in e):
        required = gate["required"]
        if not isinstance(required, list):
            return f"the gate entry's required is not a list of proof kinds ({', '.join(PROOFS)})"
        for kind in required:
            if kind not in PROOFS:
                return f"the gate entry requires an unknown proof kind: {kind!r}"
            found = [e for e in entries if e.get("kind") == kind]
            if len(found) != 1:
                return f"the gate entry requires one {kind} entry, and the bundle has {len(found)}"
            if found[0].get("commit") != commit:
                return f"the {kind} entry is for commit {found[0].get('commit')}, not the bundle's commit {commit}"
    return None
