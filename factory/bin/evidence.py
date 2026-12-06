"""Signed evidence bundles (RM-091, first slice).

A job's evidence-bundle.json is {"version", "entries", "digest", "signature"}. Each entry is a JSON object with a
"kind" and "prev": the sha256 of the entry before it (64 zeros for the first). An entry's hash is the sha256 of its
canonical JSON (sorted keys, no spaces, UTF-8), prev included. The digest is the hash of the last entry, so it
covers the whole chain, and the signature is HMAC-SHA256 of the digest with the factory's evidence key.
Version 2 (RM-011) adds one "criteria" entry: a "map" from each AC-n id to its criterion and each reviewer's verdict
and cited proof, so the bundle shows every criterion with its proof. Version 1 bundles no longer verify.

The key is $FACTORY_HOME/evidence.key, made on first use, readable by its owner only. It is outside
$FACTORY_HOME/work, the only part of the home that job containers mount, so with runner=docker no agent can sign a
bundle. With the local runner, agent stages are host processes and could read it.
HMAC is a first step: whoever can verify can also sign. Asymmetric signing is the upgrade path.
"""

import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path

KEY = "evidence.key"
BUNDLE = "evidence-bundle.json"
VERSION = 2
START = "0" * 64


def entry_hash(entry):
    return hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def key(home, create=False):
    """The evidence key's bytes, or None when there is none and create is false."""
    path = Path(home) / KEY
    if not path.exists():
        if not create:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{KEY}.{os.getpid()}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_hex(32) + "\n")
            try:
                os.link(tmp, path)  # fails when another process made the key first: theirs is kept
            except FileExistsError:
                pass
        finally:
            tmp.unlink()
    return path.read_text(encoding="ascii").strip().encode()


def sign(k, digest):
    return hmac.new(k, digest.encode(), hashlib.sha256).hexdigest()


def write(home, folder, entries):
    """Chain and sign entries (dicts without prev) into folder/evidence-bundle.json. Returns the digest."""
    chained, prev = [], START
    for e in entries:
        chained.append({**e, "prev": prev})
        prev = entry_hash(chained[-1])
    bundle = {"version": VERSION, "entries": chained, "digest": prev, "signature": sign(key(home, create=True), prev)}
    path = Path(folder) / BUNDLE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    return prev


def verify(home, bundle):
    """What is wrong with the bundle, or None when its chain, digest and signature hold."""
    if not isinstance(bundle, dict) or bundle.get("version") != VERSION:
        return f"not a version {VERSION} evidence bundle"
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
    k = key(home)
    if k is None:
        return f"no evidence key at {Path(home) / KEY}"
    if not isinstance(bundle.get("signature"), str) or not hmac.compare_digest(bundle["signature"], sign(k, prev)):
        return "the signature does not match: the bundle was not signed with this factory's key"
    return None
