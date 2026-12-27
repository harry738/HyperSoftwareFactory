"""May this merge go without a person, and why not (RM-021; reference/design/rm021-autonomy.md). It decides and does
nothing else: it writes no file and asks GitHub nothing, and no merge path asks it yet. Anything missing, unreadable or
odd is a no.

  merge_authority(home, project, facts, now=None, found=None, early=False)   section 5.4, the one answer. home is an
                                            absolute path. Returns
                                            (True, [], record) only when every input allows this merge now, else
                                            (False, reasons, record). It reads both configs and every log from disk at
                                            each call, and never raises. record is what the caller saves as
                                            job["authority"]: mode, grant, earned, allowance, effective, policy_id,
                                            unattended and reasons
  unattended_evidence(facts, early=False) -> list   section 5.3: what is missing of the evidence E1 to E12, one line
                                            each. An empty list is the only pass
  over_cap(config, central, level, today)   why one more merge today would be over the daily cap, or None. today is
                                            how many went without a person since 00:00 UTC, level the effective one
  selected(config, central)                 section 5.7: (the mode in force, why merge.mode is refused or None). The
                                            authored config alone selects FullAuto: no flag, label or model does
  merged_by_hand(saved) -> dict             the `authority` of a merged row when a person made the merge, whatever
                                            answer was saved on the job before it

facts is a dict the caller fills. What each key holds, and what gives it in factory/bin/job:
  job, round       the job's id and round
  decision         first_line() of decision.md: the approver's own, no judge or council stands in for it
  decided          whether decision.md is newer than the round's reviews: decided_this_round(), asked before the merge
                   gate runs, whose record in the round folder is newer than any decision
  reviewers        reviewers(job): every reviewer the round went to
  reviews          reviewer -> [job["reviews"][r], job["review_commits"][r]]: verdict, and the commit it is stamped with
  reviewed_head    reviewed_commit(job)
  merge_commit     the branch head, the one commit --match-head-commit lets GitHub merge
  gate, merge_gate round_record.read_gate() of the round's checks.md and merge-checks.md
  bundle           evidence-bundle.json, parsed
  risk_floor       risk_floor(changed_files(job))
  intake_risk      job["intake"]["risk"]
  always_stop      always_stop(job), asked again after the CI wait
  checks           commit_checks(merge_commit), asked after the CI wait
  held             job.get("held", False)
  red_base         the names base_red() gives
  stopped          stopped_checks()
  runner           the central config's
  required_checks  the project's merge.required_checks; [] when it has no such key
  holdouts         proc.holdouts_on()
  bundle_problem   evidence.verify()'s answer
  key_in_home      False, or where in the factory home, which the launcher reads, the key that signs bundles is or
                   may be
  policy_id        what proc.record_policy() gave before the other facts were gathered under that policy
merge_authority reads the five from runner to key_in_home (FROM_HOME) itself, whatever the caller gives for them. It
records no policy, so a config.json whose content is not the newest row about it in policy-revisions.jsonl is a no.

now is None for the host's clock, or an aware datetime. found is what allowance.report takes: GitHub's answer to one
search for escapes, None when nobody asked. early is for the question asked at approve, before the merge gate and CI
have run: the facts they bring (LATE) may then be left out, and the answer is None, never True, when nothing speaks
against the merge so far. The caller must hold jobs/merge.lock from the question to the merge. A reason can quote a
path, a file or a check, so it goes to a PR through job's publishable().

proc.PROFILE does not know merge.level, promote_after and required_checks yet and refuses a config that has one, so
the answer is no for every project until the slice that wires this in teaches it. It refuses "full_auto" as not built
too, and must until the build plan's question on unattended runs under a subscription is closed (the design's Q9).
"""

import base64
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path

import allowance  # factory/bin/allowance.py
import autonomy  # factory/bin/autonomy.py
import evidence  # factory/bin/evidence.py
import proc  # factory/bin/proc.py
from kaizen import when  # a row's `at` as an aware datetime, or None

FROM_HOME = ("runner", "required_checks", "holdouts", "bundle_problem", "key_in_home")
LATE = ("merge_commit", "merge_gate", "checks")  # known only once the merge gate and CI have run
CHECKS_PAGE = 100  # what job's commit_checks reads: a list this long may leave a failure out
MODES = ("supervised", "unattended", "full_auto")
CEILING = "low"  # the highest risk that merges without a person; merge.ceiling above LOW counts as LOW (the design's Q3)
PRIVATE_KEY = b"-----BEGIN OPENSSH PRIVATE KEY-----"
KEY_SIZE = 65536  # a key file is under 1 KB, and an RSA one under 16


# ---- The evidence, item by item ----------------------------------------------
# Each answers True or the reason it does not hold. Nothing but True passes.


def _sha(commit):
    return isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit) is not None


def _name(value):
    return isinstance(value, str) and value != ""


def _whole(value):
    return type(value) is int and value > 0  # 2.0 == 2 and True == 1, and neither is a round or a version


def _passed(gate, commit, what):
    if not _sha(commit) or (gate.get("GATE"), gate.get("COMMIT")) != ("PASS", commit):
        return f"the {what} says {gate.get('GATE')} for commit {gate.get('COMMIT')}, not PASS for {commit}"
    if "LOCAL_FAIL_OVERRIDDEN_BY_CI" in gate:  # newer than the design: a gate CI overruled is for a person to look at
        return f"the {what} failed here, and passes only because CI did"
    return True


def _decision(f):
    if f["decision"] != "APPROVE":
        return f"decision.md starts with {f['decision']!r}, not APPROVE"
    return f["decided"] is True or "decision.md is not from after this round's reviews"


def _reviews(f):
    head, names, reviews = f["reviewed_head"], f["reviewers"], f["reviews"]
    if not (isinstance(names, list) and isinstance(reviews, dict) and all(_name(r) for r in (*names, *reviews))
            and all(isinstance(r, (list, tuple)) and len(r) == 2 for r in reviews.values())):
        return "the reviewers are not a list of names, or a review is not a verdict and the commit it is for"
    bad = [f"{r} says {verdict} for commit {commit}" for r, (verdict, commit) in reviews.items()
           if (verdict, commit) != ("PASS", head)] + [f"{r} gave no review" for r in names if r not in reviews]
    if not _sha(head) or not names or bad:
        return f"not every reviewer passed the reviewed head {head}: {'; '.join(bad) or 'none on record'}"
    return True


def _bundle(f):
    if f["bundle_problem"] is not None:
        return f"the evidence bundle does not verify: {f['bundle_problem']}"
    if f["key_in_home"] is not False:
        return (f"{evidence.SIGNING_KEY} is, or may be, in the factory home, where the launcher can read it: "
                f"{f['key_in_home']}")
    want, version = (f["job"], f["round"], f["reviewed_head"]), f["bundle"]["version"]
    found = [(e["job"], e["round"], e["commit"]) for e in f["bundle"]["entries"] if e["kind"] == "commit"]
    if version != evidence.VERSION or found != [want] or not (
            _name(want[0]) and _sha(want[2]) and all(map(_whole, (version, want[1], found[0][1])))):
        return f"the evidence bundle is version {version} for {found}, not {evidence.VERSION} for {want}"
    return True


def _risk(f):
    return (f["risk_floor"], f["intake_risk"]) == (CEILING, CEILING) or (
        f"the risk is not {CEILING}: {f['risk_floor']} by the files it changes, {f['intake_risk']} by intake")


def _always_stop(f):
    stops = f["always_stop"]
    return stops == [] or f"an always-stop rule applies: {'; '.join(stops) if isinstance(stops, list) else stops}"


def _ci(f):
    names = f["required_checks"]
    if not isinstance(names, list):
        return "merge.required_checks is not a list"
    checks = f["checks"]
    if not isinstance(checks, list) or len(checks) >= CHECKS_PAGE or not all(
            isinstance(c, (list, tuple)) and len(c) == 3 and _name(c[0]) for c in checks):
        return "the checks on the merge commit cannot be read in full"
    ran = [(name, (status, outcome)) for name, status, outcome in checks]
    bad = [n for n, how in ran if how != ("completed", "success") and (not names or n in names)]
    bad += [f"{n} (no run)" for n in names if n not in [name for name, _ in ran]]
    if not ran or bad:
        return f"not finished and successful on the merge commit: {', '.join(map(str, bad)) or 'no check ran at all'}"
    return True


def _line(f):
    if f["held"] is not False:
        return "the job waited for a person before the base was merged into it"
    if f["red_base"] != []:
        return f"the base is red, or its checks cannot be read: {f['red_base']}"
    return f["stopped"] == {} or f"checks stopped the line: {f['stopped']}"


def _holdouts(f):
    if f["holdouts"] is not True:
        return "not available: the project's holdouts are off (RM-070)"
    said = f["merge_gate"].get("HOLDOUTS")  # E4 holds that record to the merge commit
    return said == "PASS" or f"the merge gate's holdouts say {said}, not PASS"


def _lab(ref):
    return "claude" if ref is None else proc.parse_model(ref)[0]  # as proc.ref_family: run runs no ref on claude


def _known(name):
    return isinstance(name, str) and proc.LAB_NAME.fullmatch(name) is not None


def _separation(f):
    """RM-089 separates by the family of the model; the design's E12 by the lab that serves it. Both must differ, and
    "Claude" is no other lab than "claude": a lab or a family that is not spelled as proc spells a lab is unknown."""
    entries = f["bundle"]["entries"]
    records, reviews = ([e for e in entries if e["kind"] == kind] for kind in ("separation", "review"))
    if len(records) != 1:
        return f"not available: the evidence bundle has {len(records)} separation records, not one (RM-089)"
    [record] = records
    if record["mode"] not in ("shadow", "required") or not _whole(record["round"]) or record["round"] != f["round"]:
        return f"the separation record is for round {record['round']} under {record['mode']}, not for round {f['round']}"
    lab, builder, holdout = _lab(record["builder"]["ref"]), record["builder"]["family"], record["holdout"]
    if not isinstance(holdout["families"], list):
        return "the holdout author's families are not a list"
    ran = [(e["reviewer"], e["lab"], e["family"]) for e in reviews]
    ran += [(r, None, None) for r in f["reviewers"] if r not in [e["reviewer"] for e in reviews]]
    ran += [("holdout author", _lab(holdout["ref"]), family) for family in holdout["families"] or [None]]
    known = [("builder", lab, builder if builder != "unverified" else None), *ran]
    if unknown := [who for who, its_lab, family in known if not (_known(its_lab) and _known(family))]:
        return f"no known lab or model family for: {', '.join(map(str, unknown))}"
    if same := [who for who, its_lab, _ in ran if its_lab == lab]:
        return f"the verifiers are not separate from the builder: {', '.join(same)} ran on its lab {lab}"
    result, reason = proc.separation_result("required", builder, [(who, family) for who, _, family in ran])
    if result != "pass" or record["result"] != "pass":
        return f"the verifiers are not separate from the builder: {reason}; on record: {record.get('reason')}"
    return True


EVIDENCE = {
    "E1": _decision,
    "E2": _reviews,
    "E3": lambda f: _passed(f["gate"], f["reviewed_head"], "gate"),
    "E4": lambda f: _passed(f["merge_gate"], f["merge_commit"], "merge gate"),
    "E5": _bundle,
    "E6": lambda f: f["runner"] == "docker" or f"the runner is {f['runner']!r}, not docker",
    "E7": _risk,
    "E8": _always_stop,
    "E9": _ci,
    "E10": _line,
    "E11": _holdouts,
    "E12": _separation,
}


def unattended_evidence(facts, early=False):
    missing = []
    for item, judge in EVIDENCE.items():
        try:
            why = judge(facts)
        except KeyError as e:
            if early is True and e.args[0] in LATE:
                continue
            why = f"not available: no {e.args[0]}"
        except Exception as e:  # noqa: BLE001 - fail closed: a fact of the wrong shape is evidence of nothing
            why = f"cannot be judged ({type(e).__name__}: {e})"
        if why is not True:
            missing.append(f"{item}: {why}")
    return missing


# ---- The daily cap -----------------------------------------------------------


def _merge(config):
    block = config.get("merge") if isinstance(config, dict) else None
    return block if isinstance(block, dict) else {}


def over_cap(config, central, level, today):
    caps = []
    for conf, key, name in ((config, "daily_cap", "merge.daily_cap"),
                            (central, "max_daily_cap", "the central merge.max_daily_cap")):
        cap = _merge(conf).get(key, 0)
        if type(cap) is not int or not 0 <= cap <= 100:  # not a bool, which is an int too
            return f"{name} is not a whole number from 0 to 100"
        caps.append(cap)
    mine, top = caps
    if mine > top:
        return f"merge.daily_cap {mine} is above the central merge.max_daily_cap {top}"
    earned = allowance.daily_cap(level)  # 1 on probation, None where the project's own cap is the only one
    cap = mine if earned is None else min(mine, earned)
    if type(today) is int and 0 <= today < cap:
        return None
    return f"the daily cap is {cap}, and {today} merges went without a person today (UTC)"


def merged_by_hand(saved):
    return {**(saved if isinstance(saved, dict) else {}), "unattended": False, "reasons": ["merged by hand"]}


# ---- The mode ----------------------------------------------------------------


def selected(config, central):
    mode = _merge(config).get("mode", "supervised")
    if mode not in MODES:
        return "supervised", f"merge.mode is not one of {', '.join(MODES)}"
    if mode != "full_auto":
        return mode, None
    grant, why = allowance.ceiling(config, central, "L4")
    if not why and autonomy.lowest(grant, "L3") != "L3":
        why = f"merge.mode full_auto needs a merge.level of L3 or more, and it is {grant}"
    if not why and config.get("council") != "judge":
        why = 'merge.mode full_auto needs "council": "judge" in the project\'s config.json'
    return ("supervised", why) if why else (mode, None)


def _switch_problem(config, central, mode):
    """proc's own switches. FullAuto changes who takes an ESCALATE and not what may merge, so proc.merge_problem, which
    knows only "unattended", is asked about that."""
    if why := proc.profile_problem(config):
        return why
    if mode == "full_auto":
        config = {**config, "merge": {**config["merge"], "mode": "unattended"}}
    return proc.merge_problem(config, central)


# ---- The one answer ----------------------------------------------------------


def _holds_key(data, signers):
    """Whether a private key in data is a signer's: the public half stands in it plain, near the start, so what follows
    the key does no harm."""
    for block in data.replace(b"\0", b"").split(PRIVATE_KEY)[1:]:  # without the zeros of UTF-16
        text = re.sub(rb"\\[nr]|[^A-Za-z0-9+/]", b"", block)  # \n as JSON writes a line's end
        key = base64.b64decode(text[:len(text) // 4 * 4])
        if any(signer in key for signer in signers):
            return True
    return False


def _key_in_home(home):
    """Where in the home the private key of a signer it trusts lies, by its name or by what the file holds; or what in
    it cannot be looked at, which may be the key; or False. A link to a folder outside the home is not followed, for a
    branch can bring one to anywhere, and so is a no. The clones in work/ hold too many files to read while the merge
    lock is held, so there only a file that is its owner's alone is, as ssh-keygen makes a key and mv and cp leave it.
    ponytail: a key in an archive, in another format than signing_key() makes, in a file above KEY_SIZE, or in work/ and
    open to others (on Windows, where no mode says so, any there) is seen by its name only."""
    signers = [base64.b64decode(key) for key in re.findall(rb"AAAA[\w+/]+=*", (home / evidence.ALLOWED).read_bytes())]
    root = os.path.realpath(home, strict=True)
    if os.name == "nt" and not root.startswith("\\\\?\\"):
        # Windows: without this a long path is not found, and a name that ends in a dot or a space is another file's
        root = "\\\\?\\" + (f"UNC{root[1:]}" if root.startswith("\\\\") else root)
    root = Path(root)

    def gone(path):
        """A job's file may go while this looks. One that its folder still lists is there, and out of reach."""
        try:
            return path.name not in os.listdir(path.parent)
        except FileNotFoundError:
            return True

    todo = [root / name for name in os.listdir(root)]
    while todo:
        path = todo.pop()
        where = path.relative_to(root).as_posix()
        if evidence.SIGNING_KEY in path.name.lower() and not path.name.lower().endswith(".pub"):
            return where
        try:
            info = os.lstat(path)
            junction = getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)  # Windows
            if stat.S_ISLNK(info.st_mode) or junction:
                try:
                    info = os.stat(path)
                except FileNotFoundError:  # it leads nowhere
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if Path(os.path.realpath(path, strict=True)).is_relative_to(root):
                        continue  # looked at where it is
                    return f"{where} is a link to a folder outside the home"
            if stat.S_ISDIR(info.st_mode):
                todo += [path / name for name in os.listdir(path)]
            elif stat.S_ISREG(info.st_mode) and 0 < info.st_size <= KEY_SIZE and not (
                    where.startswith("work/") and info.st_mode & 0o077) and _holds_key(path.read_bytes(), signers):
                return where
        except OSError as e:
            if not (isinstance(e, FileNotFoundError) and gone(path)):
                return f"{where} cannot be read ({type(e).__name__}: {e.strerror or e})"
    return False


def _from_home(home, project, facts, config, central):
    """The facts in FROM_HOME. One that cannot be read is why not, for its item to say, and stops no other."""
    def ask(what, *args):
        try:
            return what(*args)
        except Exception as e:  # noqa: BLE001 - fail closed: neither item takes a string for a yes
            return f"it cannot be read ({type(e).__name__}: {e})"

    folder = home / "work" / project / "jobs" / str(facts.get("job"))
    return {"runner": central.get("runner", "local"), "required_checks": _merge(config).get("required_checks", []),
            "holdouts": proc.holdouts_on(config), "key_in_home": ask(_key_in_home, home),
            "bundle_problem": ask(evidence.verify, home, facts.get("bundle"), folder)}


def _unrecorded(home, project, central, config):
    """The design has each call record a changed policy. This writes nothing, so the caller must have done it."""
    rows, _ = autonomy.read(home / proc.POLICY_REVISIONS, [])  # what is wrong in it is among the report's problems
    for file, data in (("config.json", central), (f"projects/{project}/config.json", config)):
        if next((r.get("hash") for r in reversed(rows) if r.get("file") == file), None) != proc.policy_hash(data):
            yield f"{proc.POLICY_REVISIONS} has no row for {file} as it is now: proc.record_policy() has not run"


def _ungraded(home, project, rep, now):
    """Why no grade at all is not good news, or None. grade writes the first row once a merge is 14 days old, so until
    then the log is not missing."""
    folder = home / "work" / project / "jobs"
    if rep["inputs"]["grading.jsonl"] and autonomy.read(folder / "grading.jsonl", [])[0]:
        return None
    for r in autonomy.read(folder / "events.jsonl", [])[0]:  # by grade's own rule: each merge the factory began
        if (r.get("from"), r.get("to")) == ("merging", "merged") and r.get("pr") and (at := when(r)) and (
                now - at >= allowance.WINDOW):
            return (f"grading.jsonl has no grade, and the merge of #{r['pr']} was due for one: the log is missing, or "
                    "`factory grade` has not run")
    return None


def _ask(home, project, facts, now, found, reasons, record):
    """Adds to reasons all that speaks against the merge but the evidence, to record what it rests on, and to facts what
    the home says."""
    if now is not None and not (isinstance(now, datetime) and now.utcoffset() is not None):
        reasons.append(f"now is {now!r}, not a time with its zone")
        now = None
    now = now or datetime.now(timezone.utc)
    if found is not None and not allowance._readable(found):
        reasons.append("GitHub's answer to the search for escapes cannot be read")
    rep = allowance.report(home, project, found, now)
    reasons += rep["problems"]
    central, config = (autonomy.read_config(path, reasons) for path in (
        home / "config.json", home / "projects" / project / "config.json"))
    facts.update(_from_home(home, project, facts, config, central))
    policy = ".".join(proc.policy_hash(c)[:12] for c in (central, config))  # as proc.record_policy gives it
    if not policy == rep["policy_id"] == facts.get("policy_id"):
        reasons.append(f"a config.json changed: the facts are from policy {facts.get('policy_id')}, and it is now {policy}")
    reasons += _unrecorded(home, project, central, config)
    if why := _ungraded(home, project, rep, now):
        reasons.append(why)
        rep["allowance"] = "L0"  # an input that is missing counts as L0
    mode, why = selected(config, central)
    record.update(policy_id=policy, mode=mode)
    if mode == "supervised":
        reasons.append(why or "merge.mode is supervised: a person merges")
    if why := _switch_problem(config, central, mode):
        reasons.append(why)
    if unknown := set(_merge(central)) - {"max_level", "max_daily_cap"}:
        reasons.append(f"the central merge block has unknown settings: {', '.join(sorted(unknown))}")

    grant, _ = allowance.ceiling(config, central, "L4")  # its problem is among the report's
    level = autonomy.lowest(grant, rep["earned"], rep["allowance"])
    record.update(grant=grant, earned=rep["earned"], allowance=rep["allowance"], effective=level)
    if autonomy.lowest(level, allowance.START) != allowance.START:
        reasons.append(f"the effective level is {level}, below {allowance.START}: {grant} is granted, {rep['earned']} is "
                       f"earned and the allowance is {rep['allowance']}")
    reasons += [f"the hold of {h.get('at')} is active: {h.get('because')}" for h in rep["holds"]]
    if why := over_cap(config, central, level, rep["merged_today"]):
        reasons.append(why)
    if os.path.lexists(home / "work" / project / "stop"):
        reasons.append("the project's stop file is there")


def merge_authority(home, project, facts, now=None, found=None, early=False):
    reasons, record = [], dict.fromkeys(("mode", "grant", "earned", "allowance", "effective", "policy_id"))
    facts = {k: v for k, v in facts.items() if k not in FROM_HOME} if isinstance(facts, dict) else {}
    early = early is not False  # an odd one must not read as "after CI", the only question that can be answered yes
    try:
        if not Path(home).is_absolute():  # Path("") is the folder this runs in, and Path("x") one in it
            raise ValueError("no factory home is given as an absolute path")
        _ask(Path(home), project, facts, now, found, reasons, record)
    except Exception as e:  # noqa: BLE001 - fail closed: what cannot be judged does not merge
        reasons.append(f"cannot be judged ({type(e).__name__}: {e})")
    reasons = list(dict.fromkeys([*reasons, *unattended_evidence(facts, early)]))
    record.update(unattended=not reasons and not early, reasons=reasons)
    return None if early and not reasons else not reasons, reasons, record
