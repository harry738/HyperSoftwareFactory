"""Scan results (RM-011, design reference/design/rm090-assurance.md section 5.4): read what gitleaks ("secrets"),
osv-scanner ("deps") and semgrep ("sast") reported, and find what is new in the candidate against its base.

  base_counts(kind, run, read)              {fingerprint: [severity of each copy]} of the base tree's findings, which
                                            JSON can hold. Raises ScanError
  judge(policies, base, runs, read, patch)  ("PASS" or "FAIL", problems, {kind: Diff(new, known, blocking)}). An
                                            unreadable scan, a missing one or an unknown policy is a problem, and any
                                            problem is a FAIL
  changed_lines(patch)                      {b"+": added, b"-": removed}, each {row of the patch: (path, line in that
                                            file, text)}. Raises ScanError
  LOG                                       the arguments of git that write range.patch, before <base>..<commit>

A run is Run(exit code, the report's bytes or None). `runs` holds the candidate's, by report name: "secrets",
"secrets-range" (gitleaks on range.patch), "deps" and "sast". `base` is {kind: base_counts()}. `policies` names every
kind: "block", {"block_at": severity}, "report" or "off". `read(path)` gives the bytes of a file in that scan's own
extracted tree, or None. `patch` is range.patch, as LOG writes it with git's default settings.

No scanner or git runs here. A report comes from a container that read branch code, so nothing in it is trusted: an
exit code outside the table, JSON that is not strict, a missing field and a path outside the tree each make the scan
unreadable. So do a patch with a row git log does not write and a base result that is not a whole one. The caller
escapes the paths, rules and package names it writes to a record: the branch chose them.
"""

import bisect
import functools
import hashlib
import json
import re
from collections import Counter, namedtuple

import mutate
import proc

KINDS = ("secrets", "deps", "sast")
RANGE = "secrets-range"
WORK = "/work"  # where the scan container sees candidate/, base/ and range.patch

Run = namedtuple("Run", "code report")
# line: None for deps. severity: None when the tool gives none. package: "npm left-pad 1.0.0" for deps, else None.
Finding = namedtuple("Finding", "kind rule path line severity package fingerprint")
Diff = namedtuple("Diff", "new known blocking")

# The exit codes a report is read on, and whether the code says there are findings. Any other is a tool error.
CODES = {"secrets": {0: False, 3: True},  # 3 is the --exit-code the engine passes; gitleaks uses 1 for errors too
         "deps": {0: False, 1: True, 128: False},
         "sast": {0: False}}  # semgrep without --error: the findings are only in the report
NO_PACKAGES = 128  # osv-scanner found nothing to look up: an empty result, with no report

CVSS = ((9, "critical"), (7, "high"), (4, "medium"), (0.1, "low"))  # the lowest base score of each severity
# For each block_at a kind takes, the severities it lets through. One that is not listed blocks: a severity this file
# does not know, or none at all (osv: an advisory with no score, such as a malicious package).
BELOW = {"deps": {"high": {"low", "medium"}, "critical": {"low", "medium", "high"}},
         "sast": {"error": {"info", "warning", "low", "medium"}}}  # semgrep's low and medium are its info and warning
WORST = (None, *(name for _, name in CVSS))  # an unknown severity could be any

# What the branch could keep out of the patch: --text shows a file its .gitattributes calls binary, --remerge-diff (git
# 2.35) what a merge commit changed that is in neither parent; git log alone shows nothing of a merge.
LOG = ("log", "-p", "--text", "--remerge-diff", "--no-ext-diff", "--no-textconv")
# The rows LOG writes outside a hunk. Any other means that something is not in the patch, or not where it is looked for.
HEADER = re.compile(rb"$|    |commit |Merge: |Author: |Date: |diff --git |index |(?:dis)?similarity index |remerge |"
                    rb"(?:old|new|new file|deleted file) mode |(?:rename|copy) (?:from|to) |\\ No newline")
HUNK = re.compile(rb"@@ -(\d{1,9})(?:,(\d{1,9}))? \+(\d{1,9})(?:,(\d{1,9}))? @@")
# git quotes a path with a quote, a backslash or a control character in it, and adds a tab after one with a space
PATH = re.compile(rb'(?:--- (?=/dev/null|"?a/)|\+\+\+ (?=/dev/null|"?b/))'
                  rb'([^"\\\x00-\x1f]*|"(?:[^"\\\x00-\x1f]|\\(?:[abfnrtv"\\]|[0-3][0-7]{2}))*")\t?')


class ScanError(ValueError):
    """A scan that says nothing about the code: the scans step FAILs. The text may name a path, never what matched."""


def field(obj, name, want):
    value = obj.get(name) if isinstance(obj, dict) else None
    if type(value) is not want:  # not isinstance: true is not a line number
        raise ScanError(f"{name} is missing or is not {want.__name__}")
    return value


def strict_json(data):
    def once(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("a key is there twice")  # which one counts is not the reader's to pick
        return dict(pairs)

    def constant(name):
        raise ValueError(f"{name} is not JSON")
    return json.loads(data.decode("utf-8"), object_pairs_hook=once, parse_constant=constant)


def findings(kind, run, reader):
    """list(reader(the report)), when the exit code is one of the kind's and the two agree."""
    if not isinstance(run, Run):
        raise ScanError("it did not run")
    if type(run.code) is not int or run.code not in CODES[kind]:  # False == 0.0 == 0
        raise ScanError(f"the tool failed, exit {run.code}")
    if (kind, run.code) == ("deps", NO_PACKAGES):
        return []
    if not isinstance(run.report, bytes):
        raise ScanError("there is no report")
    try:
        report = strict_json(run.report)
    except (ValueError, RecursionError) as e:
        # a JSONDecodeError's text has a position, no content; a UnicodeDecodeError's has the byte
        raise ScanError(f"the report is not JSON: {e}") from None
    found = list(reader(report))
    if CODES[kind][run.code] and not found:
        raise ScanError(f"exit {run.code} says there are findings and the report lists none")
    return found


def relative(path, root):
    rel = path.removeprefix(root + "/")
    if rel == path or any(part in ("", ".", "..") for part in rel.split("/")) or (
            proc.WINDOWS and ("\\" in rel or ":" in rel)):  # there a folder, a drive or a stream; elsewhere a letter
        raise ScanError(f"the report names a path outside {root}: {path!r}")
    return rel


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def normalised(text):
    """The sha256 of a line, in which whitespace does not count."""
    return hashlib.sha256(b" ".join(text.split())).hexdigest()


def on_line(kind, rule, path, line, severity, sha):
    """A finding on a line, known by the line's text (sha: normalised() of it) and not its number."""
    return Finding(kind, rule, path, line, severity, None, fingerprint(kind, rule, path, sha))


def secrets(report, root, sha):
    if not isinstance(report, list):
        raise ScanError("the report is not a list")
    for f in sorted(report, key=lambda f: field(f, "File", str)):  # file by file: sha() keeps one open
        rule, path, line = field(f, "RuleID", str), relative(f["File"], root), field(f, "StartLine", int)
        yield on_line("secrets", rule, path, line, None, sha(path, line))


def deps(report, root, sha):
    for result in field(report, "results", list):
        path = relative(field(field(result, "source", dict), "path", str), root)
        for found in field(result, "packages", list):
            package = field(found, "package", dict)
            ecosystem, name, version = (field(package, k, str) for k in ("ecosystem", "name", "version"))
            found = {"vulnerabilities": [], "groups": [], **found}  # osv-scanner leaves an empty list out
            severity = {}
            for group in field(found, "groups", list):
                for vuln in field(group, "ids", list):
                    if isinstance(vuln, str):
                        score = cvss(group.get("max_severity"))
                        severity[vuln] = min(severity.get(vuln, score), score, key=WORST.index)
            for vuln in field(found, "vulnerabilities", list):
                rule = field(vuln, "id", str)
                yield Finding("deps", rule, path, None, severity.get(rule), f"{ecosystem} {name} {version}",
                              fingerprint("deps", ecosystem, name, rule, path))


def cvss(score):
    """The severity of a CVSS base score, which osv-scanner writes as text; None when it is not a score above 0."""
    try:
        score = float(score) if isinstance(score, str) else 0
    except ValueError:
        return None
    return next((name for low, name in CVSS if score >= low), None)


def sast(report, root, sha):
    for error in field(report, "errors", list):
        if field(error, "level", str) not in ("warn", "info"):
            raise ScanError("semgrep reports an error")
    for f in sorted(field(report, "results", list), key=lambda f: field(f, "path", str)):  # as in secrets()
        rule, path = field(f, "check_id", str), relative(f["path"], root)
        line = field(field(f, "start", dict), "line", int)
        severity = field(field(f, "extra", dict), "severity", str).lower()
        yield on_line("sast", rule, path, line, severity, sha(path, line))


READERS = {"secrets": secrets, "deps": deps, "sast": sast}


def parse(kind, run, tree, read):
    """The findings of a run on /work/<tree>, with their lines read from the engine's own copy of that tree."""
    @functools.lru_cache(maxsize=1)
    def rows(path):
        try:
            data = read(path)
        except (OSError, ValueError):  # ValueError: a name the system cannot take, such as one with a NUL
            data = None
        if not isinstance(data, bytes):
            raise ScanError(f"cannot read the file the report names: {path!r}")
        return data.split(b"\n")

    @functools.cache  # a report may name one long line many times
    def sha(path, line):
        if line == 0:  # a gitleaks rule on the path alone, such as a .p12 file: the finding is the whole file
            return normalised(b"\n".join(rows(path)))
        if not 1 <= line <= len(rows(path)):
            raise ScanError(f"{path!r} has no line {line}")
        return normalised(rows(path)[line - 1])
    return findings(kind, run, lambda report: READERS[kind](report, f"{WORK}/{tree}", sha))


def base_counts(kind, run, read):
    counts = {}
    for f in parse(kind, run, "base", read):
        counts.setdefault(f.fingerprint, []).append(f.severity)
    return counts


def whole(base):
    """Is this what base_counts() gives? It may come from a cache."""
    return isinstance(base, dict) and all(isinstance(copies, list) and copies and all(
        severity is None or isinstance(severity, str) for severity in copies) for copies in base.values())


def changed_lines(patch):
    changed, path, line, left = {b"-": {}, b"+": {}}, {}, {}, {b"-": 0, b"+": 0}  # left: the rows left in this hunk
    *rows, rest = patch.split(b"\n")  # git's terminator only, which is what gitleaks counts
    if rest:
        raise ScanError("range.patch ends inside a row")
    for n, row in enumerate(rows, 1):
        if left[b"-"] or left[b"+"]:
            mark = row[:1] or b" "  # diff.suppressBlankEmpty writes an empty context line with no space
            if mark == b"\\":  # "\ No newline at end of file"
                continue
            if mark not in b" -+":
                raise ScanError(f"range.patch does not parse at row {n}")
            for side in (b"-", b"+") if mark == b" " else (mark,):
                if mark == side:
                    changed[side][n] = (path[side], line[side], row[1:])
                line[side] += 1
                left[side] -= 1  # one below 0 stays there: caught at the end
        elif (m := HUNK.match(row)) and len(path) == 2:
            line = {b"-": int(m[1]), b"+": int(m[3])}
            left = {b"-": int(m[2] or 1), b"+": int(m[4] or 1)}
        elif m := PATH.fullmatch(row):
            path[row[:1]] = mutate.unquote(m[1].decode("utf-8", "replace"))[2:]  # no row is in /dev/null
        elif not HEADER.match(row):
            raise ScanError(f"range.patch does not parse at row {n}")
        elif row.startswith(b"diff "):
            path = {}
    if left[b"-"] or left[b"+"]:
        raise ScanError("range.patch ends inside a hunk")
    return changed


def parse_range(run, patch, base):
    """The new findings of gitleaks on range.patch: those that touch a line it adds, placed where that commit put the
    line. With a merge commit in the range, also those on a line it removes that it never added and the base does not
    have: a patch not made by LOG leaves out what the merge added."""
    if not isinstance(patch, bytes):
        raise ScanError("there is no range.patch")
    changed, rows = changed_lines(patch), patch.split(b"\n")
    merged = any(row.startswith(b"Merge: ") for row in rows)
    came = {(path, text) for path, _, text in changed[b"+"].values()}
    numbers = {mark: list(lines) for mark, lines in changed.items()}

    def first(mark, start, end):
        at = bisect.bisect_left(numbers[mark], start)
        return next((n for n in numbers[mark][at:at + 1] if n <= end), None)

    @functools.cache
    def sha(n):
        return normalised(rows[n - 1][1:])

    def new(rule, start, end):
        if n := first(b"+", start, end):
            return on_line("secrets", rule, *changed[b"+"][n][:2], None, sha(n))
        if merged and (n := first(b"-", start, end)):
            path, line, text = changed[b"-"][n]
            gone = on_line("secrets", rule, path, line, None, sha(start))  # by its first line, as the base has it
            return None if gone.fingerprint in base or (path, text) in came else gone
        return None

    def reader(report):
        if not isinstance(report, list):
            raise ScanError("the report is not a list")
        for f in report:
            rule, start, end = field(f, "RuleID", str), field(f, "StartLine", int), field(f, "EndLine", int)
            if field(f, "File", str) != f"{WORK}/range.patch" or not 1 <= start <= end <= len(rows):
                raise ScanError("the report names a place outside range.patch")
            yield new(rule, start, end)
    return [f for f in findings("secrets", run, reader) if f]


def blocker(kind, policy):
    """The question the policy asks of a new finding: does this severity block?"""
    if policy in ("block", "report"):
        return lambda severity: policy == "block"
    at = policy["block_at"] if isinstance(policy, dict) and set(policy) == {"block_at"} else None
    if not isinstance(at, str) or at not in BELOW.get(kind, {}):
        raise ScanError(f"unknown policy {policy!r}")
    return lambda severity: severity not in BELOW[kind][at]


def compare(kind, policy, base, runs, read, patch):
    blocks = blocker(kind, policy)
    if not whole(base):  # without a base every finding would be new, or none
        raise ScanError("there is no base result, or not a whole one")
    left, new, known = Counter({key: len(copies) for key, copies in base.items()}), [], []
    # the ones that block come last: when copies of a finding differ in severity, the new copy is the worse one
    for f in sorted(parse(kind, runs.get(kind), "candidate", read), key=lambda f: blocks(f.severity)):
        (known if left[f.fingerprint] > 0 else new).append(f)  # one more copy than the base has is new
        left[f.fingerprint] -= 1
    if kind == "secrets":  # a secret added and removed again is still in the history
        listed = {f.fingerprint for f in new}
        new += [f for f in parse_range(runs.get(RANGE), patch, base) if f.fingerprint not in listed]
    return Diff(new, known, [f for f in new if blocks(f.severity)])


def judge(policies, base, runs, read, patch):
    if not isinstance(policies, dict) or set(policies) != set(KINDS):
        return "FAIL", [f"scans: give one policy for each of {', '.join(KINDS)}"], {}
    base, runs = (given if isinstance(given, dict) else {} for given in (base, runs))  # {}: every kind lacks its own
    problems, diffs = [], {}
    for kind in KINDS:
        if policies[kind] != "off":
            try:
                diffs[kind] = compare(kind, policies[kind], base.get(kind), runs, read, patch)
            except ScanError as e:
                problems.append(f"{kind}: scan could not be read: {e}")
    return "FAIL" if problems or any(d.blocking for d in diffs.values()) else "PASS", problems, diffs
