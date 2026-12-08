"""Mutation testing helpers (RM-090, design reference/design/rm090-assurance.md section 5.1).

  touched_lines(diff_text)   {path: [line, ...]}: the candidate-side lines of each hunk in `git diff --unified=0`
                             output, sorted and de-duplicated; deleted files and pure-deletion hunks give none

The gate writes them to round-N/checks-mutation-lines.json for the project's mutation command, which should mutate
only those lines.
"""

import re

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def unquote(path):
    """A path as git prints it: double-quoted with C-style escapes (octal bytes for UTF-8) when it needs it."""
    if not (len(path) > 1 and path[0] == path[-1] == '"'):
        return path
    out, s, i = bytearray(), path[1:-1], 0
    while i < len(s):
        if s[i] == "\\" and s[i + 1:i + 4].isdigit() and len(s[i + 1:i + 4]) == 3:
            out.append(int(s[i + 1:i + 4], 8) & 0xFF)
            i += 4
        elif s[i] == "\\" and s[i + 1:i + 2] in ESCAPES:
            out.append(ESCAPES[s[i + 1]])
            i += 2
        else:
            out += s[i].encode()
            i += 1
    return out.decode("utf-8", "replace")


def touched_lines(diff_text):
    lines, path, header = {}, None, False
    for row in diff_text.split("\n"):  # git's terminator only: \r, \f, \x85 ... stay inside a content row
        if row.startswith("diff --git "):
            path, header = None, True
        elif header and row.startswith("+++ "):
            # git adds a tab after a path that contains a space; /dev/null is a deleted file
            name = unquote(row[4:].removesuffix("\t"))
            path = name[2:] if name.startswith("b/") else None
        elif m := HUNK.match(row):
            header = False
            start, count = int(m[1]), int(m[2] if m[2] is not None else 1)
            if path is not None and count:
                lines.setdefault(path, set()).update(range(start, start + count))
    return {p: sorted(n) for p, n in sorted(lines.items())}
