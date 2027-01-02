"""The engine's mutation step (RM-090 slice 4b, design reference/design/rm090-assurance.md section 5.1): do the
project's tests notice when a line the job touched is changed?

  step(run, repo, base, commit, gate_dir, round_dir, block, stage_minutes)  -> Outcome(verdict, passed, reason, score)
  settings(block, stage_minutes)                       the `mutation` block with its defaults, or ValueError

Nothing calls it yet: the gate wires it in slice 4c. `run(tree, timeout)` is the gate's: it runs the project's
mutation.sh (checks.sh when there is none) in a container on the folder `tree`, stops it after `timeout` seconds with
exit 124, and returns (started, exit code). `started` must be True only when the launcher says a container started: a
refusal or a lost launcher is not an exit code, and counting it as one would count it as a kill. What `run` raises for
a stop file goes through: no record is written.

First the suite runs on an unchanged copy of gate_dir/pristine, and must pass. Then, for each selected mutant, on a
fresh copy with that one mutant in it. Exit 0 means the mutant survived, 124 or any other failure that it was killed,
and 125 to 127, or a code that no container can end with, that Docker could not run it, which fails the step. The
verdict is one of

  PASS            killed / all is at least min_score
  FAIL            it is below, or the step could not be done: REASON says why, and there is no SCORE
  NO_MUTANTS      eligible files were touched and no mutant could be made; passes only with on_no_mutants "report"
  NOT_APPLICABLE  no eligible file was touched; passes

round_dir gets mutation.json (every selected mutant and its result) and mutation.md (the header, then the survivors),
with a merge- prefix for `gate --merge`. Older ones are deleted first, so a step that never ended leaves no verdict.
The diff and the files are read with git from the engine's clone `repo`, never from a tree a container wrote.
"""

import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from collections import namedtuple
from pathlib import Path

import mutate
import proc
import round_record

Outcome = namedtuple("Outcome", "verdict passed reason score")

DEFAULTS = {"min_score": 0.6, "max_mutants": 20, "extensions": None, "exclude": [], "default_excludes": True,
            "on_no_mutants": "fail", "timeout_seconds": None}
FEWEST = 5  # a budget that cuts the selection to fewer than this fails the step
SHORTEST = 10  # seconds: 3 times a very fast baseline would call a slow container start a kill
LARGEST = 1_000_000  # bytes of a file to mutate; a bigger one is generated, and the project excludes it
LARGEST_IN_ALL = 20_000_000  # bytes of all the files to mutate, so a branch cannot fill the control container
MOST = 20_000_000  # bytes read of what one git command prints: a push of a few kilobytes can unpack to gigabytes
EXTENSION = re.compile(r"(?:\.[A-Za-z0-9_+-]+)+")
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
NOTE = ("The score is evidence against tests that check nothing. It is not proof against a builder that sets out to "
        "cheat: code can notice that it was changed, and fail on purpose.")


class Failed(Exception):
    """The step could not be done: the verdict is FAIL, with this reason."""


def settings(block, stage_minutes):
    """The block with every default filled in. ValueError for a value the design does not allow, so a typo cannot
    switch the check off or make every file ineligible."""
    def need(ok, why):
        if not ok:
            raise ValueError(f"mutation: {why}")
    number = lambda v: type(v) in (int, float) and abs(v) < 1e9  # false for nan, inf and what no float can hold
    need(number(stage_minutes) and stage_minutes * 60 >= 1, "stage_timeout_minutes must be a number, a second or more")
    need(isinstance(block, dict), "give it as an object")
    need(not (unknown := set(block) - set(DEFAULTS)), f"unknown keys: {', '.join(sorted(map(str, unknown)))}")
    conf = {**DEFAULTS, **block}
    strings = lambda v: isinstance(v, list) and all(isinstance(s, str) for s in v)
    need(number(conf["min_score"]) and 0 <= conf["min_score"] <= 1, "min_score: give it as a number from 0 to 1")
    need(type(conf["max_mutants"]) is int and 1 <= conf["max_mutants"] <= 100, "max_mutants: a whole number, 1 to 100")
    need(strings(conf["extensions"]) and conf["extensions"] and all(map(EXTENSION.fullmatch, conf["extensions"])),
         'extensions: required, a list such as [".py", ".ts"]')
    need(strings(conf["exclude"]), "exclude: give it as a list of patterns")
    need(type(conf["default_excludes"]) is bool, "default_excludes: true or false")
    need(conf["on_no_mutants"] in ("fail", "report"), 'on_no_mutants: "fail" or "report"')
    for ext in conf["extensions"]:
        try:  # two names with nothing in common: only patterns that match any name exclude both
            left = [mutate.eligible(f"{name}/{name}{ext}", [ext], conf["exclude"], conf["default_excludes"])
                    for name in ("zqxj", "07")]
        except ValueError as e:
            raise ValueError(f"mutation: {e}") from None
        need(any(left), f"exclude: no {ext} file is left to mutate")
    limit = conf["timeout_seconds"]
    need(limit is None or type(limit) is int and limit > 0, "timeout_seconds: null or a positive whole number")
    need(limit is None or limit * (conf["max_mutants"] + 1) <= stage_minutes * 60,
         "timeout_seconds times max_mutants plus one is more than stage_timeout_minutes")
    return conf


def _git(repo, *args, send=b""):
    """What git prints when given `send`. Failed when it fails, takes 5 minutes or prints more than MOST bytes."""
    why = "could not read touched lines: git"
    # GIT_LITERAL_PATHSPECS, GIT_DIFF_OPTS or GIT_DIR of the engine's own environment would change what is listed
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k.startswith(("GIT_CONFIG", "GIT_EXEC"))}
    with tempfile.TemporaryFile() as given:  # a file and not a pipe, which could fill up while git waits on its output
        given.write(send)
        given.seek(0)
        try:
            p = subprocess.Popen(["git", "-C", str(repo), *args], stdin=given, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, env=env)
        except OSError as e:
            raise Failed(f"{why} {type(e).__name__}") from None
    with p:
        late = threading.Timer(300, p.kill)
        late.start()
        try:
            out = p.stdout.read(MOST + 1)
            if len(out) <= MOST:
                p.wait()
        finally:
            late.cancel()
            p.kill()  # does nothing when it has ended
    if len(out) > MOST:
        raise Failed(f"{why} {args[0]} printed over {MOST} bytes")
    if p.returncode:
        raise Failed(f"{why} exited {p.returncode}")
    return out


def _touched(repo, base, commit, conf):
    """Whether the branch touched an eligible file, and [(path, its blob before, its blob now)] of those it left there
    with another content. The blob before is all zeros for a new file; a moved file has the one it was moved from. A
    name that is not UTF-8 keeps its bytes, as os.fsdecode has them, so it is found in the copy and is no other's."""
    ok = lambda p: mutate.eligible(p, conf["extensions"], conf["exclude"], conf["default_excludes"])
    listed = _git(repo, "diff", "--raw", "-z", "--no-abbrev", "-M", f"{base}...{commit}", "--",
                  *(f":(icase)*{e}" for e in conf["extensions"])).decode("utf-8", "surrogateescape")
    found, files, fields = False, [], iter(listed.split("\0")[:-1])
    for head in fields:
        _, _, old, new, status = head.split(" ")
        paths = [next(fields) for _ in range(2 if status[0] == "R" else 1)]
        found = found or any(map(ok, paths))
        if status != "D" and old != new and ok(paths[-1]):
            files.append((paths[-1], old, new))
    return found, files


def _check_sizes(repo, files):
    """Before any file is read, so that no branch can fill the control container with one."""
    sizes = _git(repo, "cat-file", "--batch-check=%(objecttype) %(objectsize)",
                 send="".join(f"{new}\n" for _, _, new in files).encode()).decode().splitlines() if files else []
    total = 0
    for (path, _, _), row in zip(files, sizes, strict=True):
        kind, _, size = row.partition(" ")
        if kind != "blob":
            raise Failed(f"could not read touched lines: {ascii(path)} is not a file")
        if int(size) > LARGEST:
            raise Failed(f"{ascii(path)} is over {LARGEST} bytes, too large to mutate: exclude it if it is generated")
        total += int(size)
    if total > LARGEST_IN_ALL:
        raise Failed(f"the touched files are over {LARGEST_IN_ALL} bytes together: exclude the generated ones")


def _read(repo, old, new):
    """(the text of the blob `new`, its lines that are not in `old`). Bytes that are not UTF-8 survive the round trip
    through _bytes."""
    text = _git(repo, "cat-file", "blob", new).decode("utf-8", "surrogateescape")
    if not old.strip("0"):
        return text, range(1, text.count("\n") + 2)  # what is after the last line end is a line too, or empty
    # with the gate's options, and --text, so that no NUL byte or attribute hides the lines
    diff = _git(repo, "diff", "--unified=0", "--inter-hunk-context=0", "--no-color", "--no-ext-diff", "--no-textconv",
                "--src-prefix=a/", "--dst-prefix=b/", "--text", old, new)
    return text, mutate.touched_lines(diff.decode("utf-8", "replace")).get(new, [])


def _bytes(text):
    return text.encode("utf-8", "surrogateescape")


def place(tree, path, data):
    """Write data over the file `path` in the copy, and keep its mode. Failed when it is not a regular file there:
    missing, a folder, a link, or reached through a link or `..`; or when it cannot be written. Nothing runs in the copy
    while this looks, so it cannot change under it."""
    at, linked = Path(tree), False
    try:
        for part in path.split("/"):
            at = at / part
            linked = linked or at.is_symlink()
        if linked or not at.is_file() or not at.resolve().is_relative_to(Path(tree).resolve()):
            raise Failed(f"refused to write a mutant: {ascii(path)} is not a regular file inside the copy")
        mode = stat.S_IMODE(at.stat().st_mode)
        at.chmod(mode | stat.S_IWUSR)  # setup.sh may leave it read-only
        at.write_bytes(data)
        at.chmod(mode)
    except (OSError, ValueError) as e:  # ValueError: a name this system cannot have
        raise Failed(f"refused to write a mutant: {ascii(path)}: {type(e).__name__}") from None


def _attempt(run, tree, timeout, what):
    """One run's exit code. Failed when there was no run, or none that says anything about the code."""
    try:
        started, code = run(tree, timeout)
    except OSError as e:
        raise Failed(f"the {what} run could not start: {type(e).__name__}") from None
    if started is not True:
        raise Failed(f"launcher refused a {what} run")
    if type(code) is not int:
        raise Failed(f"the {what} run gave no exit code")
    if code in (125, 126, 127) or not 0 <= code <= 255:  # no container ends with the others: docker itself was killed
        raise Failed(f"docker error: the {what} run exited {code}")
    return code


def _remove(tree):
    """Delete the copy, whatever a run left in it. Links are not followed. It never raises: _fresh looks if it is gone."""
    if proc.WINDOWS:
        return proc.remove_tree(tree)
    # not remove_tree: a folder without write permission, as Go's module cache has, or a very deep one stops rmtree
    for command in (["rm", "-rf"], ["chmod", "-R", "u+rwx"], ["rm", "-rf"]):
        if os.path.lexists(tree):
            with contextlib.suppress(OSError):
                subprocess.run([*command, "--", str(tree)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _fresh(gate_dir):
    """A new copy of the tree as setup.sh left it, before any check ran."""
    tree = gate_dir / "mutant"
    _remove(tree)
    if os.path.lexists(tree):
        raise Failed("could not delete the last copy of the tree")
    try:
        shutil.copytree(gate_dir / "pristine", tree, symlinks=True)
    # shutil.Error too: a pipe or socket setup.sh left, a full disk; RecursionError: folders nested too deep
    except (OSError, RecursionError) as e:
        raise Failed(f"could not copy the tree: {type(e).__name__}") from None
    return tree


def _judge(run, repo, base, commit, gate_dir, conf, budget, clock, note):
    """The verdict and the reason for it. What the records need goes in `note` as it is known."""
    deadline = clock() + budget
    touched, files = _touched(repo, base, commit, conf)
    if not touched:
        return "NOT_APPLICABLE", "the diff touches no eligible file"
    _check_sizes(repo, files)
    texts, chosen = {}, []
    for path, old, new in files:
        if clock() > deadline:
            raise Failed("the mutation step ran past its budget")
        texts[path], lines = _read(repo, old, new)
        try:
            found = mutate.mutants(path, texts[path], lines, commit)
        except ValueError as e:
            raise Failed(f"could not read touched lines: {e}") from None
        note["skipped"] += len(found)
        chosen = mutate.select(chosen + found, conf["max_mutants"])  # only these are kept
    if not chosen:
        return "NO_MUTANTS", "the diff touches eligible files, and no operator matches a touched line"

    start = clock()
    tree = _fresh(gate_dir)
    copied, start = clock() - start, clock()
    code = _attempt(run, tree, conf["timeout_seconds"] or math.floor(budget), "baseline")
    seconds = clock() - start
    note["baseline"] = seconds
    if code:
        raise Failed(f"mutation.sh fails on the unmutated tree (exit {code})")

    limit = conf["timeout_seconds"] or min(max(SHORTEST, math.ceil(3 * seconds)), math.floor(budget))
    fits = max(0, int(budget // limit) - 1)  # one less, for the baseline
    if not conf["timeout_seconds"]:  # one that settings() took as fitting cuts nothing; else a slow copy counts too
        fits = min(fits, max(FEWEST, int((deadline - clock()) // (limit + copied))))
    if fits < len(chosen):
        note["reduced_from"] = len(chosen)
        if fits < FEWEST:
            raise Failed("mutation.sh too slow for the budget; add a faster mutation.sh or raise stage_timeout_minutes")
        chosen = chosen[:fits]
    note["selected"] = [[m, None] for m in chosen]
    note["skipped"] -= len(chosen)

    for entry in note["selected"]:
        mutant = entry[0]
        tree = _fresh(gate_dir)
        try:
            place(tree, mutant.path, _bytes(mutate.apply(texts[mutant.path], mutant)))
        except (Failed, ValueError) as e:  # ValueError: the swap is not in the text
            entry[1] = "refused"
            raise Failed(str(e)) from None
        left = min(limit, math.floor(deadline - clock()))
        code = _attempt(run, tree, left, "mutant") if left > 0 else 124
        if left < limit and (code == 124 or deadline - clock() < 1):  # stopped by the budget and not by its own limit
            raise Failed("the mutation step ran past its budget")
        entry[1] = "killed" if code else "survived"
        note["timeouts"] += code == 124
    note["score"] = mutate.score(result for _, result in note["selected"])
    score = note["score"]["score"]
    if score < conf["min_score"]:
        return "FAIL", f"score {round(score, 4)} is below min_score {conf['min_score']}"
    return "PASS", ""


def step(run, repo, base, commit, gate_dir, round_dir, block, stage_minutes, merge=False, clock=time.monotonic):
    """Judge `commit` against `base` and write the two records. ValueError, before anything runs or is deleted, for a
    block that is not valid or a commit that is not a full sha: the gate stops with exit 2."""
    conf = settings(block, stage_minutes)
    for sha in (base, commit):
        if not (isinstance(sha, str) and SHA.fullmatch(sha)):
            raise ValueError(f"not a full commit sha: {sha!r}")
    gate_dir, name = Path(gate_dir), "merge-mutation" if merge else "mutation"
    md, data = Path(round_dir) / f"{name}.md", Path(round_dir) / f"{name}.json"
    for old in (md, data):
        old.unlink(missing_ok=True)
    note = {"selected": [], "skipped": 0, "baseline": None, "reduced_from": None, "timeouts": 0, "score": None}
    try:
        verdict, reason = _judge(run, repo, base, commit, gate_dir, conf, stage_minutes * 60, clock, note)
    except Failed as e:
        verdict, reason = "FAIL", str(e)
    finally:
        _remove(gate_dir / "mutant")
    raw = json.dumps({"version": 1, "commit": commit, "base": base, "operators": list(mutate.OPERATORS),
                      "selected": [{**m._asdict(), "result": result} for m, result in note["selected"]],
                      "skipped": note["skipped"]}, indent=1).encode()
    data.write_bytes(raw)
    md.write_bytes(_record(verdict, reason, base, commit, conf, note, hashlib.sha256(raw).hexdigest()).encode())
    passed = verdict in ("PASS", "NOT_APPLICABLE") or verdict == "NO_MUTANTS" and conf["on_no_mutants"] == "report"
    return Outcome(verdict, passed, reason, note["score"] and note["score"]["score"])


def _record(verdict, reason, base, commit, conf, note, digest):
    score = note["score"]
    fields = {"MUTATION": verdict, "REASON": reason or None, "COMMIT": commit, "BASE": base,
              **({"SCORE": round(score["score"], 4), "KILLED": score["killed"], "SURVIVED": score["survived"],
                  "TIMEOUTS": note["timeouts"]} if score else {}),
              "MIN_SCORE": conf["min_score"],
              "BASELINE_SECONDS": None if note["baseline"] is None else int(note["baseline"]),
              "REDUCED_FROM": note["reduced_from"], "MUTANTS_SHA256": digest}
    lines = [NOTE]
    if score and note["timeouts"] == len(note["selected"]):
        lines.append("All timeouts: every mutant ran past its time limit, so no test failed on one. Check that "
                     "mutation.sh ends well inside the limit.")
    if survived := [m for m, result in note["selected"] if result == "survived"]:
        lines += ["", "## Survived mutants", "No test failed with these changes in place.", "",
                  "| Path | Line | Operator | Occurrence | Before | After |", "|---|---|---|---|---|---|",
                  *("| " + " | ".join([_cell(m.path), str(m.line), m.operator, str(m.occurrence), _cell(m.before),
                                       _cell(m.after)]) + " |" for m in survived)]
    return round_record.gate_header({k: str(v) for k, v in fields.items() if v is not None}) + "\n".join(lines) + "\n"


def _cell(text):
    """Branch text as code in one table cell: no line break, control character or bare `|` gets out of it."""
    text = "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text).replace("|", "\\|")
    ticks = "`" * (max(map(len, re.findall("`+", text)), default=0) + 1)
    return f"{ticks} {text} {ticks}"
