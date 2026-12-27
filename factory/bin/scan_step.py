"""The scans step of the gate (RM-011, design reference/design/rm090-assurance.md section 5.4). Nothing calls it yet.

  step(run, repo, work, job, number, base, commit, policies, image, db, rules, merge)
                           scan a commit and its base, write the record of round <number>, and return "PASS" or "FAIL"
  COMMANDS                 {"candidate" or "base": {report name: command}}: the only commands a scan container runs. Each
                           writes /out/<report name>.json. The exit codes and reports are those scan.py reads
  container(project, job, command, db, image, limits, volume, docker)
                           the `docker run` arguments of one scan, for factory/bin/launcher. ValueError for a command
                           that is not one of COMMANDS, an image without its digest or a name that is not a plain one

step takes the engine's own clone (`repo`), the project's work folder <home>/work/<project> (`work`), two full commit
hashes, the policy of each kind (scan.judge), the scanner image by digest, the version of the vulnerability database and
the project's semgrep/ folder (`rules`). It writes the files of both commits and range.patch itself, so nothing a
container wrote is scanned, and calls run(command, db) once per scan: that starts container() for the two, waits, and
returns its exit code, 124 when it ran too long (db is None for a command that takes no database). An exception that is not an OSError, ValueError or SubprocessError, such
as the gate's own for a stop file, goes through: there is then no record. Every other failure is a FAIL.

  jobs/<job>/round-<n>/scans.md               the record (merge-scans.md with `merge`): counts, and the place of each new
                                              finding that blocks. Never what a scanner matched
  jobs/<job>/assurance/round-<n>/scans/       (merge-scans/) every finding, in scans.json, and the reports. For the engine
                                              and the operator: no stage may be given it, so the slice that calls this
                                              must add "assurance" to proc.ENGINE_RECORDS
  caches/scan/<key>/<kind>.json               the base's findings, for the next job on the same base. Never mounted

A scan container reads the branch's files, so it gets nothing else: no network, no login, no project configuration but
the semgrep rules, and one writable folder, /out. Its mounts, all from the project's part of the work volume:

  /work     runs/<job>/gate/scan          candidate/, base/ and range.patch, which the engine wrote from its own clone
  /out      runs/<job>/scan/out           empty at the start of each run, writable
  /engine   runs/<job>/scan/in/engine     a copy of factory/scan: the scanners' configuration (secrets and deps)
  /rules    runs/<job>/scan/in/rules      a copy of the project's semgrep/ folder (sast)
  /osv      caches/osv/<version>          one version of the vulnerability database (deps)
"""

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import proc
import round_record
import scan

ENGINE = Path(__file__).resolve().parents[1] / "scan"
TREES, RUN, OSV = "runs/{}/gate/scan", "runs/{}/scan", "caches/osv"  # in <home>/work/<project>; {}: the job

GITLEAKS = ("gitleaks", "detect", "--no-git", "--no-banner", "--redact", "--ignore-gitleaks-allow", "--exit-code", "3",
            "--config", "/engine/gitleaks.toml", "--gitleaks-ignore-path", "/engine/empty", "--report-format", "json")
# --offline: no call analysis (it runs build tools) and no lookup on the network. --no-ignore: a .gitignore hides nothing
OSV_SCANNER = "exec osv-scanner scan source --offline --no-ignore --config /engine/osv.toml --format json"
# By default semgrep skips a file over 1 MB, or one its rules are slow on. A run that never ends is the engine's to stop
SEMGREP = ("semgrep", "scan", "--metrics=off", "--disable-version-check", "--disable-nosem", "--no-git-ignore",
           "--max-target-bytes=0", "--timeout=0", "--config", "/rules", "--json")


def commands(tree):
    at = f"{scan.WORK}/{tree}"
    return {"secrets": [*GITLEAKS, "--source", at, "--report-path", "/out/secrets.json"],
            "deps": ["sh", "-c", f"{OSV_SCANNER} --recursive {at} > /out/deps.json"],
            "sast": [*SEMGREP, "--output", "/out/sast.json", at]}


COMMANDS = {"base": commands("base"), "candidate": {
    **commands("candidate"),
    scan.RANGE: [*GITLEAKS, "--source", f"{scan.WORK}/range.patch", "--report-path", f"/out/{scan.RANGE}.json"]}}

# By digest: a tag may name another image tomorrow, and the cached base results are only good for the image they came from
IMAGE = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9._:/-]*@)?sha256:[0-9a-f]{64}")


def plain(name):
    """A plain folder name, so that it neither leaves its folder nor adds an option to a mount."""
    return isinstance(name, str) and re.fullmatch(proc.PROJECT_NAME, name) is not None


def container(project, job, command, db, image, limits, volume, docker=("docker",)):
    """db: the version of the vulnerability database, for a deps command only. limits: as proc.containers gives them."""
    kind = next((name for tree in COMMANDS.values() for name, fixed in tree.items() if fixed == command), None)
    if kind is None:
        raise ValueError("a scan runs only the engine's own commands")
    if not plain(project) or not plain(job):
        raise ValueError(f"the project and the job must be plain folder names, not {project!r} and {job!r}")
    if not isinstance(image, str) or not IMAGE.fullmatch(image):
        raise ValueError(f"the scanner image must be named by its digest, not {image!r}")
    if not plain(db) if kind == "deps" else db is not None:
        raise ValueError(f"a deps scan takes one database version, and no other scan takes any, not {db!r}")

    def mount(target, subpath, readonly=True):  # volume-nocopy: as in the launcher
        return ["--mount", f"type=volume,src={volume},dst={target},volume-subpath={project}/{subpath},volume-nocopy"
                + (",readonly" if readonly else "")]

    run = RUN.format(job)
    return [*docker, "run", "--rm", "--name", f"factory-{project}-{job}-scan-{secrets.token_hex(4)}",
            "--label", f"factory.project={project}", "--label", f"factory.job={job}", "--label", "factory.role=scan",
            "--label", f"factory.volume={volume}",
            "--network", "none", "--user", "10001:10001", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--read-only", "--tmpfs", "/tmp:exec,mode=1777", "--init",
            "--cpus", str(limits["cpus"]), "--memory", f"{limits['memory_mb']}m",
            "--memory-swap", f"{limits['memory_mb']}m", "--pids-limit", str(limits["pids"]),
            *mount("/work", TREES.format(job)), *mount("/out", f"{run}/out", False),
            *(mount("/rules", f"{run}/in/rules") if kind == "sast" else mount("/engine", f"{run}/in/engine")),
            *([*mount("/osv", f"{OSV}/{db}"), "-e", "OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY=/osv"] if kind == "deps" else []),
            "-e", "HOME=/tmp",  # the root is read-only, and semgrep writes its settings to the home folder
            "--workdir", scan.WORK, "--entrypoint", command[0], image, *command[1:]]


GIT_SECONDS = 600
SIZE_LIMIT = 100_000_000  # bytes of one file, as on GitHub, and of range.patch: both are read into memory
REPORT_LIMIT = 50_000_000  # bytes of one report. proc.OUTPUT_LIMIT is too low: osv-scanner writes each advisory whole
ROWS = 50  # of a list in the record, which the builder and the reviewers are given; the engine's own record has them all
SHA = re.compile(r"[0-9a-f]{40}")
SEVERITIES = (None, "critical", "high", "medium", "low", "error", "warning", "info")
SUPPRESSIONS = (".gitleaks.toml", ".gitleaksignore", ".semgrepignore", "osv-scanner.toml")
ALLOW = b"gitleaks" + b":allow"  # in two parts, or a branch that adds this line would add a suppression
LEFT_OUT = {b"120000": "links", b"160000": "submodules"}


def git(repo, *args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE):
    """What git writes. ScanError when it fails: what it wrote until then can read as a whole answer."""
    done = subprocess.run(["git", "--no-replace-objects", *args], cwd=repo, stdin=stdin, stdout=stdout,
                          stderr=subprocess.PIPE, timeout=GIT_SECONDS)
    if done.returncode:
        word = next(arg for arg in args if arg[0] != "-" and "=" not in arg)  # scan.LOG has options before it
        raise scan.ScanError(f"git {word} failed, exit {done.returncode}: "
                             + done.stderr.decode("utf-8", "replace").strip()[-200:])
    return done.stdout


def suppression(path):
    """Is it, or is it in, something a scanner reads as a list of what to leave out?"""
    return any(part.lower() in SUPPRESSIONS for part in path.split("/"))


def write_tree(repo, commit, folder):
    """Write the files of a commit as git stores them, but for the suppressions, and return how many links and submodules
    it has: those are left out. Not with git archive, which leaves out what the branch's .gitattributes marks
    export-ignore and rewrites what it marks export-subst, eol or working-tree-encoding. A link's text is in range.patch,
    and what it points to is scanned where it is; what a submodule holds is not in the clone."""
    files, left_out = [], dict.fromkeys(LEFT_OUT.values(), 0)
    for entry in git(repo, "ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0")[:-1]:
        meta, path = entry.split(b"\t", 1)
        (mode, _, oid), path = meta.split(b" "), os.fsdecode(path)
        # a tree git itself would not check out: it leaves the folder, or is in one the scanners skip
        if any(part in ("", ".", "..") or part.lower() == ".git" for part in path.split("/")) or (
                proc.WINDOWS and ("\\" in path or ":" in path)):  # Windows: a folder, a drive or a stream
            raise scan.ScanError(f"a path of {commit} cannot be scanned: {path!r}")
        if mode in LEFT_OUT:
            left_out[LEFT_OUT[mode]] += 1
        elif not suppression(path):
            files.append((oid, path))
    folder.mkdir()
    with tempfile.TemporaryFile() as names, tempfile.TemporaryFile() as blobs:
        names.write(b"".join(oid + b"\n" for oid, _ in files))
        names.seek(0)
        git(repo, "cat-file", "--batch", stdin=names, stdout=blobs)
        blobs.seek(0)
        for oid, path in files:
            head = blobs.readline().split()  # "<object> blob <size>", or "<object> missing" and exit 0
            if head[:2] != [oid, b"blob"]:
                raise scan.ScanError(f"git cat-file did not give {path!r}")
            if int(head[2]) > SIZE_LIMIT:
                raise scan.ScanError(f"too large to scan: {path!r}")
            data = blobs.read(int(head[2]) + 1)  # git ends each with a newline of its own
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            with open(folder / path, "xb") as f:  # x: two names that are one file here fail
                f.write(data[:-1])
    # With none, semgrep skips what its own list names: tests/, vendor/ and more. An empty one leaves nothing out.
    with open(folder / ".semgrepignore", "xb"):
        pass
    return left_out


def suppressions(repo, base, commit, patch):
    """What the branch adds that could keep a finding out of a scan. The files are not in the trees and the marker is
    ignored, so none of it works; it is a failure because it was tried."""
    changed = git(repo, "diff", "--name-only", "-z", "--diff-filter=d", f"{base}...{commit}")
    found = [path for path in map(os.fsdecode, changed.split(b"\0")[:-1]) if suppression(path)]
    found += [f"{path}:{line}" for path, line, text in scan.added_lines(patch).values() if ALLOW in text]
    return [f"scanner suppression added: {shown(where)}" for where in found]


def digest(folder):
    return [(f.relative_to(folder).as_posix(), proc.file_sha256(f)) for f in sorted(folder.rglob("*")) if f.is_file()]


def cached(file):
    """The base result in a file of the cache, or None for one that is missing or not whole."""
    try:
        counts = scan.strict_json(file.read_bytes())
    except (OSError, ValueError, RecursionError):
        return None
    return counts if scan.whole(counts) else None


def keep(file, counts):
    # ponytail: nothing deletes old keys; each is a few small files
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=file.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(counts, f)
    os.replace(temp, file)  # a job that reads it meanwhile sees all of it or nothing


def scanned(run, repo, work, job, base, commit, policies, kinds, image, db, rules, raw):
    """(verdict, problems, {kind: scan.Diff}, what write_tree left out of the candidate)."""
    trees, folder = work / TREES.format(job), work / RUN.format(job)
    if not isinstance(image, str) or not IMAGE.fullmatch(image):
        raise scan.ScanError("the scanner image is not named by its digest")
    if "deps" in kinds and db is None:
        raise scan.ScanError("there is no such version of the vulnerability database: refresh the scan database")
    if "sast" in kinds and not (rules and Path(rules).is_dir()):
        raise scan.ScanError("sast is on and the project has no semgrep/ folder")
    for path in (trees, folder / "in"):
        path.mkdir(parents=True)
    (trees / ".semgrepignore").touch()  # as in write_tree: semgrep may look for it in the folder it starts in
    shutil.copytree(ENGINE, folder / "in" / "engine")
    if "sast" in kinds:
        shutil.copytree(rules, folder / "in" / "rules")

    def runs(tree, names):
        done, out = {}, folder / "out"
        for name in names:
            proc.remove_tree(out)
            out.mkdir()  # fails if anything is left of the run before
            code = run(COMMANDS[tree][name], db if name == "deps" else None)
            report = proc.read_output(out, f"{name}.json", REPORT_LIMIT)
            if report is not None:
                (raw / f"{tree}-{name}.json").write_bytes(report)
            done[name] = scan.Run(code, report)
        return done

    def reader(tree):
        return lambda path: (trees / tree / path).read_bytes()

    # what a base result depends on; the code too, which has the commands and makes the fingerprints
    key = [base, image, db, digest(folder / "in"), [proc.file_sha256(module) for module in (scan.__file__, __file__)]]
    cache = work / "caches" / "scan" / hashlib.sha256(json.dumps(key).encode()).hexdigest()
    counts, problems = {kind: cached(cache / f"{kind}.json") for kind in kinds}, []
    if missing := [kind for kind in kinds if counts[kind] is None]:
        # before the candidate's files are there: later jobs read this result
        write_tree(repo, base, trees / "base")
        for kind, result in runs("base", missing).items():
            try:
                counts[kind] = scan.base_counts(kind, result, reader("base"))
            except scan.ScanError as e:
                problems.append(shown(f"{kind}: the base scan could not be read: {e}"))
            else:
                keep(cache / f"{kind}.json", counts[kind])
    left_out = write_tree(repo, commit, trees / "candidate")
    with open(trees / "range.patch", "wb") as f:
        git(repo, *scan.LOG, f"{base}..{commit}", stdout=f)
        if f.tell() > SIZE_LIMIT:
            raise scan.ScanError("range.patch is too large to scan")
    patch = (trees / "range.patch").read_bytes()
    problems += suppressions(repo, base, commit, patch)
    names = [name for kind in kinds for name in ((kind, scan.RANGE) if kind == "secrets" else (kind,))]
    verdict, found, diffs = scan.judge(policies, counts, runs("candidate", names), reader("candidate"), patch)
    return "FAIL" if problems else verdict, problems + [shown(p) for p in found], diffs, left_out


def shown(text):
    """Text the branch may have chosen, as one short code span: it cannot end the line, the table cell or the span."""
    text = str(text)
    text = json.dumps(text if len(text) <= 300 else text[:300] + "...")[1:-1]
    return "`" + text.replace("`", "\\u0060").replace("|", "\\u007c") + "`"


def listed(rows, what):
    return rows[:ROWS] + ([f"\n{len(rows) - ROWS} more {what}, in the engine's own record."] if len(rows) > ROWS else [])


def body(policies, problems, diffs, left_out):
    """The record below its header: a count of every finding, and only the new blocking ones by name."""
    rows = ["| Kind | Policy | Severity | New | Blocking | Already in the base |", "|---|---|---|---|---|---|"]
    for kind in scan.KINDS:
        policy = policies.get(kind) if isinstance(policies, dict) else None
        if kind not in diffs:
            rows.append(f"| {kind} | off | not scanned | | | |" if policy == "off" else f"| {kind} | | not read | | | |")
            continue
        counts = [Counter(f.severity if f.severity in SEVERITIES else "other" for f in found)
                  for found in (diffs[kind].new, diffs[kind].blocking, diffs[kind].known)]
        policy = f"block_at {policy['block_at']}" if isinstance(policy, dict) else policy
        rows += [f"| {kind} | {policy} | {severity or 'none given'} | " + " | ".join(str(c[severity]) for c in counts) + " |"
                 for severity in (*SEVERITIES, "other") if any(c[severity] for c in counts)
                 ] or [f"| {kind} | {policy} | | 0 | 0 | 0 |"]
    text = "## Findings\n" + "\n".join(rows) + "\n"
    if left_out and any(left_out.values()):
        text += "\nNot scanned in the candidate: " + " and ".join(f"{n} {what}" for what, n in left_out.items()) + ".\n"
    if problems:
        text += "\n## Problems\n" + "\n".join(listed([f"- {p}" for p in problems], "problems")) + "\n"
    if blocking := [f for diff in diffs.values() for f in diff.blocking]:
        rows = [f"| {f.kind} | " + " | ".join("" if cell is None else str(cell) if type(cell) is int else shown(cell)
                                              for cell in (f.rule, f.path, f.line, f.severity, f.package)) + " |"
                for f in blocking]
        text += ("\n## New blocking findings\n| Kind | Rule | Path | Line | Severity | Package |\n|---|---|---|---|---|---|\n"
                 + "\n".join(listed(rows, "findings")) + "\n")
    return text


def step(run, *, repo, work, job, number, base, commit, policies, image, db, rules, merge=False):
    if not plain(job) or not all(isinstance(sha, str) and SHA.fullmatch(sha) for sha in (base, commit)):
        raise ValueError(f"the scans step takes a plain job name and two full hashes, not {job!r}, {base!r} and {commit!r}")
    work, name = Path(work), "merge-scans" if merge else "scans"
    record = work / "jobs" / job / f"round-{number}" / f"{name}.md"
    raw = work / "jobs" / job / "assurance" / f"round-{number}" / name
    record.unlink(missing_ok=True)  # a step that does not get to its end leaves no verdict, and not an earlier one
    kinds = [kind for kind in scan.KINDS if policies.get(kind) != "off"] if isinstance(policies, dict) else []
    db = db if "deps" in kinds and plain(db) and (work / OSV / db).is_dir() else None
    ours = work / TREES.format(job), work / RUN.format(job)
    for old in (raw, *ours):
        proc.remove_tree(old)
    raw.mkdir(parents=True)
    try:
        verdict, problems, diffs, left_out = scanned(run, Path(repo), work, job, base, commit, policies, kinds, image, db,
                                                     rules, raw)
    except (OSError, ValueError, subprocess.SubprocessError) as e:  # ValueError: a ScanError, or a name the system refuses
        verdict, problems, diffs, left_out = "FAIL", [shown(f"the scans did not finish: {e}")], {}, None
    finally:
        for old in ours:
            proc.remove_tree(old)
    (raw / "scans.json").write_text(json.dumps({
        "version": 1, "verdict": verdict, "commit": commit, "base": base, "db_version": db, "image": image,
        "policies": policies, "problems": problems,
        "findings": {kind: {part: [f._asdict() for f in found] for part, found in diff._asdict().items()}
                     for kind, diff in diffs.items()}}, indent=1), encoding="utf-8", newline="\n")
    header = {"SCANS": verdict, "COMMIT": commit, "BASE": base, "DB_VERSION": db or "none"}
    record.write_text(round_record.gate_header(header) + body(policies, problems, diffs, left_out), encoding="utf-8",
                      newline="\n")
    return verdict
