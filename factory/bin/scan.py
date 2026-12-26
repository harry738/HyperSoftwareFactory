"""Scan results (RM-011, design reference/design/rm090-assurance.md section 5.4): read what gitleaks ("secrets"),
osv-scanner ("deps") and semgrep ("sast") reported, and find what is new in the candidate against its base.

  base_counts(kind, run, read)              {fingerprint: count} of the base tree's findings, which JSON can hold.
                                            Raises ScanError
  judge(policies, base, runs, read, patch)  ("PASS" or "FAIL", problems, {kind: Diff(new, known, blocking)}). An
                                            unreadable scan, a missing one or an unknown policy is a problem, and any
                                            problem is a FAIL
  added_lines(patch)                        {row of the patch: (path, line in that file, text)} of its added lines

A run is Run(exit code, the report's bytes or None). `runs` holds the candidate's, by report name: "secrets",
"secrets-range" (gitleaks on range.patch), "deps" and "sast". `base` is {kind: base_counts()}. `policies` names every
kind: "block", {"block_at": severity}, "report" or "off". `read(path)` gives the bytes of a file in that scan's own
extracted tree, or None. `patch` is range.patch: `git log -p` with git's default message format and a/ b/ prefixes.

No scanner or git runs here. A report comes from a container that read branch code, so nothing in it is trusted: an
exit code outside the table, JSON that is not strict, a missing field and a path outside the tree each make the scan
unreadable. The caller escapes the paths, rules and package names it writes to a record: the branch chose them.
"""

import functools
import hashlib
import json
import re
from collections import Counter, namedtuple

import mutate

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

HUNK = re.compile(rb"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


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
    if run is None:
        raise ScanError("it did not run")
    if run.code not in CODES[kind]:
        raise ScanError(f"the tool failed, exit {run.code}")
    if (kind, run.code) == ("deps", NO_PACKAGES):
        return []
    if run.report is None:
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
    if rel == path or any(part in ("", ".", "..") for part in rel.split("/")):
        raise ScanError(f"the report names a path outside {root}: {path!r}")
    return rel


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def on_line(kind, rule, path, line, severity, text):
    """A finding on a line, known by the line's text and not its number. Whitespace does not count."""
    normal = hashlib.sha256(b" ".join(text.split())).hexdigest()
    return Finding(kind, rule, path, line, severity, None, fingerprint(kind, rule, path, normal))


def secrets(report, root, text):
    if not isinstance(report, list):
        raise ScanError("the report is not a list")
    for f in report:
        rule, path, line = field(f, "RuleID", str), relative(field(f, "File", str), root), field(f, "StartLine", int)
        yield on_line("secrets", rule, path, line, None, text(path, line))


def deps(report, root, text):
    for result in field(report, "results", list):
        path = relative(field(field(result, "source", dict), "path", str), root)
        for found in field(result, "packages", list):
            package = field(found, "package", dict)
            ecosystem, name, version = (field(package, k, str) for k in ("ecosystem", "name", "version"))
            found = {"vulnerabilities": [], "groups": [], **found}  # osv-scanner leaves an empty list out
            severity = {vuln: cvss(group.get("max_severity")) for group in field(found, "groups", list)
                        for vuln in field(group, "ids", list) if isinstance(vuln, str)}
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


def sast(report, root, text):
    for error in field(report, "errors", list):
        if field(error, "level", str) not in ("warn", "info"):
            raise ScanError("semgrep reports an error")
    for f in field(report, "results", list):
        rule, path = field(f, "check_id", str), relative(field(f, "path", str), root)
        line = field(field(f, "start", dict), "line", int)
        severity = field(field(f, "extra", dict), "severity", str).lower()
        yield on_line("sast", rule, path, line, severity, text(path, line))


READERS = {"secrets": secrets, "deps": deps, "sast": sast}


def parse(kind, run, tree, read):
    """The findings of a run on /work/<tree>, with their lines read from the engine's own copy of that tree."""
    @functools.lru_cache(maxsize=1)  # a report lists a file's findings together
    def rows(path):
        try:
            data = read(path)
        except (OSError, ValueError):  # ValueError: a name the system cannot take, such as one with a NUL
            data = None
        if data is None:
            raise ScanError(f"cannot read the file the report names: {path!r}")
        return data.split(b"\n")

    def text(path, line):
        if line == 0:  # a gitleaks rule on the path alone, such as a .p12 file: the finding is the whole file
            return b"\n".join(rows(path))
        if not 1 <= line <= len(rows(path)):
            raise ScanError(f"{path!r} has no line {line}")
        return rows(path)[line - 1]
    return findings(kind, run, lambda report: READERS[kind](report, f"{WORK}/{tree}", text))


def base_counts(kind, run, read):
    return dict(Counter(f.fingerprint for f in parse(kind, run, "base", read)))


def added_lines(patch):
    added, path, line, old, new = {}, None, 0, 0, 0  # old, new: the rows left in this hunk
    for n, row in enumerate(patch.split(b"\n"), 1):  # git's terminator only, which is what gitleaks counts
        if old or new:
            mark = row[:1] or b" "  # diff.suppressBlankEmpty writes an empty context line with no space
            if mark == b"\\":  # "\ No newline at end of file"
                continue
            if mark not in b" -+":
                raise ScanError(f"range.patch does not parse at row {n}")
            old, new = old - (mark in b" -"), new - (mark in b" +")  # one below 0 stays there: caught at the end
            if mark == b"+":
                added[n] = (path, line, row[1:])
            line += mark != b"-"
        elif m := HUNK.match(row):
            old, line, new = int(m[1] or 1), int(m[2]), int(m[3] or 1)
        elif row.startswith(b"+++ "):  # git adds a tab after a path that contains a space
            path = mutate.unquote(row[4:].decode("utf-8", "replace").removesuffix("\t")).removeprefix("b/")
        elif row.startswith(b"@@@"):
            raise ScanError(f"range.patch has a combined merge diff at row {n}")  # its added lines are marked otherwise
    if old or new:
        raise ScanError("range.patch ends inside a hunk")
    return added


def parse_range(run, patch):
    """The findings of gitleaks on range.patch that touch a line it adds, placed where that commit put the line."""
    if patch is None:
        raise ScanError("there is no range.patch")
    added, total = added_lines(patch), patch.count(b"\n") + 1

    def reader(report):
        if not isinstance(report, list):
            raise ScanError("the report is not a list")
        for f in report:
            rule, start, end = field(f, "RuleID", str), field(f, "StartLine", int), field(f, "EndLine", int)
            if field(f, "File", str) != f"{WORK}/range.patch" or not 1 <= start <= end <= total:
                raise ScanError("the report names a place outside range.patch")
            place = next((added[n] for n in range(start, end + 1) if n in added), None)
            yield place and on_line("secrets", rule, *place[:2], None, place[2])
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
    if base is None:  # without a base every finding would be new, or none
        raise ScanError("there is no base result")
    left, new, known = Counter(base), [], []
    for f in parse(kind, runs.get(kind), "candidate", read):
        (known if left[f.fingerprint] > 0 else new).append(f)  # one more copy than the base has is new
        left[f.fingerprint] -= 1
    if kind == "secrets":  # a secret added and removed again is still in the history
        listed = {f.fingerprint for f in new}
        new += [f for f in parse_range(runs.get(RANGE), patch) if f.fingerprint not in listed]
    return Diff(new, known, [f for f in new if blocks(f.severity)])


def judge(policies, base, runs, read, patch):
    if not isinstance(policies, dict) or set(policies) != set(KINDS):
        return "FAIL", [f"scans: give one policy for each of {', '.join(KINDS)}"], {}
    problems, diffs = [], {}
    for kind in KINDS:
        if policies[kind] != "off":
            try:
                diffs[kind] = compare(kind, policies[kind], base.get(kind), runs, read, patch)
            except ScanError as e:
                problems.append(f"{kind}: scan could not be read: {e}")
    return "FAIL" if problems or any(d.blocking for d in diffs.values()) else "PASS", problems, diffs
