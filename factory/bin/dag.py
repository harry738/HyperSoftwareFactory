"""RM-092 slice 1: a NEEDS-SPLIT spec's child list, checked and filed as issues with blocked_by links.

A `STATUS: NEEDS-SPLIT` spec.md may carry, under `## Children`, one fenced json block: a list of
{"key", "title", "body", "owns": [paths], "after": [keys]}. `problems` refuses a list whose edges
name an unknown key or form a cycle, or whose children own the same path or one inside another.
`file` creates the issues blockers first and links each to its blockers; a script decides, not a model.
It refuses a list that no longer matches what an earlier call filed: a person decides about those issues.
"""

import hashlib
import json
import re

MAX_CHILDREN = 8  # ponytail: a fixed cap; more than this is a roadmap, not one split


def parse(spec):
    """The child list from spec.md's `## Children` json block, or None when there is none."""
    m = re.search(r"^## Children\s*\n+```json\s*\n(.*?)\n```", spec, re.M | re.S)
    return json.loads(m.group(1)) if m else None


def order(children):
    """Keys blockers first, or None when the `after` edges form a cycle."""
    after = {c["key"]: set(c.get("after", [])) for c in children}
    done = []
    while after:
        ready = sorted(k for k, deps in after.items() if deps <= set(done))
        if not ready:
            return None
        done += ready
        for k in ready:
            del after[k]
    return done


def problems(children):
    """Why the child list can't be filed, or "" when it can."""
    if not isinstance(children, list) or not 2 <= len(children) <= MAX_CHILDREN:
        return f"give a list of 2 to {MAX_CHILDREN} children"
    keys, owned = set(), {}
    for c in children:
        if not isinstance(c, dict) or not all(isinstance(c.get(f), str) and c[f].strip() for f in ("key", "title", "body")):
            return "each child needs a key, a title and a body"
        if c["key"] in keys:
            return f"key {c['key']} is used twice"
        keys.add(c["key"])
        owns, after = c.get("owns"), c.get("after", [])
        if not isinstance(after, list) or not all(isinstance(a, str) for a in after):
            return f"{c['key']}: after must be a list of keys"
        if not isinstance(owns, list) or not owns or not all(isinstance(p, str) and p.strip() for p in owns):
            return f"{c['key']}: owns must list the paths it alone changes"
        for p in owns:
            parts = p.strip().strip("/").split("/")
            if p.startswith("/") or ":" in p or "\\" in p or {"", ".", ".."} & set(parts):
                return f"{c['key']}: {p} is not a path inside the repo"
            owned.setdefault(tuple(parts), c["key"])
            for other, k in owned.items():
                short = min(len(other), len(parts))
                if k != c["key"] and other[:short] == tuple(parts)[:short]:
                    return f"{c['key']} and {k} both own {'/'.join(parts[:short]) or '/'}"
    for c in children:
        for a in c.get("after", []):
            if a not in keys or a == c["key"]:
                return f"{c['key']}: after names {a}, which is not another child"
    return "" if order(children) else "the after edges form a cycle"


def digest(c):
    return hashlib.sha256(json.dumps([c["title"], c["body"], c["owns"], c.get("after", [])]).encode()).hexdigest()


def file(children, parent, gh, filed):
    """Create each child issue, blockers first, and link it to its blockers. `filed` maps key ->
    {"issue": number, "sha": digest, "linked": [keys]} and is filled as it goes, so a retry files only
    what is missing. ValueError, before any gh call, when a filed child was dropped or changed."""
    by_key = {c["key"]: c for c in children}
    for key, v in filed.items():
        if key not in by_key or v.get("sha") != digest(by_key[key]):
            raise ValueError(f"{key} was filed as #{v['issue']} and is now {'changed' if key in by_key else 'dropped'};"
                             " put it back as filed, or a person settles the filed issues by hand")
    for key in order(children):
        c = by_key[key]
        if key not in filed:
            body = f"Split from #{parent}.\n\n{c['body']}\n\nOwns: {', '.join(c['owns'])}"
            url = gh("issue", "create", "--title", c["title"], "--body", body).strip()
            filed[key] = {"issue": int(url.rsplit("/", 1)[-1]), "sha": digest(c), "linked": []}
        for a in c.get("after", []):
            if a in filed[key]["linked"]:
                continue
            blocker = gh("api", f"repos/{{owner}}/{{repo}}/issues/{filed[a]['issue']}", "--jq", ".id").strip()
            gh("api", "-X", "POST", f"repos/{{owner}}/{{repo}}/issues/{filed[key]['issue']}/dependencies/blocked_by",
               "-F", f"issue_id={blocker}")
            filed[key]["linked"].append(a)
    return filed
