"""Declared paths, and whether two jobs may run at once (RM-049, slice 1).

  declared(issue_md)   the repo paths the issue body declares, one `- path` bullet each under a `## Paths` heading;
                       an empty set when it declares none, or when any bullet is absolute, climbs out (`..`), is the
                       whole repo (`.`) or is a glob: those cannot be compared, so the job runs alone
  disjoint(a, b)       True only when both sets are non-empty and no path in one is, or lies under, a path in the other

Only the issue's body counts, not its comments. Paths compare without case, so a clash on a case-blind disk is one.
# ponytail: declared paths are the issue author's prediction; a builder that strays outside them meets the other
# job at merge, which stays one at a time (RM-009), and a conflict sends it back for a merge-main round.
"""

import re


def declared(issue_md):
    body = issue_md.split("\n## Body\n", 1)[1] if "\n## Body\n" in issue_md else ""
    paths, inside = set(), False
    for line in body.split("\n## Comments\n", 1)[0].splitlines():
        line = re.sub(r"^> ?", "", line).strip()  # issue.md quotes the body
        if re.fullmatch(r"(#+\s*)?paths:?", line, re.I):
            inside = True
        elif inside and line[:2] in ("- ", "* "):
            p = line[2:].strip().strip("`").strip().replace("\\", "/").removeprefix("./").rstrip("/")
            if p in ("", ".") or p.startswith("/") or ":" in p or ".." in p.split("/") or re.search(r"[*?\[]", p):
                return set()
            paths.add(p.lower())
        elif inside and line:
            break
    return paths


def disjoint(a, b):
    under = lambda x, y: x == y or x.startswith(y + "/")
    return bool(a and b) and not any(under(x, y) or under(y, x) for x in a for y in b)
