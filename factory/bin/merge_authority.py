"""May this merge go without a person, and why not (RM-021; reference/design/rm021-autonomy.md). It decides and does
nothing else: it writes no file and asks GitHub nothing, and no merge path asks it yet. Anything missing, unreadable or
odd is a no.

  merge_authority(home, project, facts, now=None, found=None, early=False)   section 5.4, the one answer. Returns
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
  required_checks  the project's merge.required_checks; None or [] when it lists none
  holdouts         proc.holdouts_on()
  bundle_problem   evidence.verify()'s answer
  key_in_home      whether evidence.SIGNING_KEY is in the factory home, which the launcher reads
  policy_id        what proc.record_policy() gave before the other facts were gathered under that policy
merge_authority reads the five from runner to key_in_home (FROM_HOME) itself, whatever the caller gives for them.

found is what allowance.report takes: GitHub's answer to one search for escapes, None when nobody asked. early is for
the question asked at approve, before the merge gate and CI have run: the facts they bring (LATE) may then be left out,
and the answer is None, never True, when nothing speaks against the merge so far. The caller must hold jobs/merge.lock
from the question to the merge. A reason can quote a path, a file or a check, so it goes to a PR through job's
publishable().

proc.PROFILE does not know merge.level, promote_after and required_checks yet and refuses a config that has one, so
the answer is no for every project until the slice that wires this in teaches it. It refuses "full_auto" as not built
too, and must until the build plan's question on unattended runs under a subscription is closed (the design's Q9).
"""

import os
import re
from pathlib import Path

import allowance  # factory/bin/allowance.py
import autonomy  # factory/bin/autonomy.py
import evidence  # factory/bin/evidence.py
import proc  # factory/bin/proc.py

FROM_HOME = ("runner", "required_checks", "holdouts", "bundle_problem", "key_in_home")
LATE = ("merge_commit", "merge_gate", "checks")  # known only once the merge gate and CI have run
CHECKS_PAGE = 100  # what job's commit_checks reads: a list this long may leave a failure out
MODES = ("supervised", "unattended", "full_auto")
CEILING = "low"  # the highest risk that merges without a person; merge.ceiling above LOW counts as LOW (the design's Q3)


# ---- The evidence, item by item ----------------------------------------------
# Each answers True or the reason it does not hold. Nothing but True passes.


def _sha(commit):
    return isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit) is not None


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
    bad = [f"{r} says {verdict} for commit {commit}" for r, (verdict, commit) in reviews.items()
           if (verdict, commit) != ("PASS", head)] + [f"{r} gave no review" for r in names if r not in reviews]
    if not _sha(head) or not names or bad:
        return f"not every reviewer passed the reviewed head {head}: {'; '.join(bad) or 'none on record'}"
    return True


def _bundle(f):
    if f["bundle_problem"] is not None:
        return f"the evidence bundle does not verify: {f['bundle_problem']}"
    if f["key_in_home"] is not False:
        return f"{evidence.SIGNING_KEY} is in the factory home, where the launcher can read it"
    want = (f["job"], f["round"], f["reviewed_head"])
    found = [(e["job"], e["round"], e["commit"]) for e in f["bundle"]["entries"] if e["kind"] == "commit"]
    if f["bundle"]["version"] != evidence.VERSION or found != [want] or not _sha(want[2]):
        return f"the evidence bundle is version {f['bundle']['version']} for {found}, not {evidence.VERSION} for {want}"
    return True


def _risk(f):
    return (f["risk_floor"], f["intake_risk"]) == (CEILING, CEILING) or (
        f"the risk is not {CEILING}: {f['risk_floor']} by the files it changes, {f['intake_risk']} by intake")


def _always_stop(f):
    stops = f["always_stop"]
    return stops == [] or f"an always-stop rule applies: {'; '.join(stops) if isinstance(stops, list) else stops}"


def _ci(f):
    names = [] if f["required_checks"] is None else f["required_checks"]
    if not (isinstance(names, list) and all(isinstance(n, str) and n for n in names)):
        return "merge.required_checks is not a list of check names"
    checks = f["checks"]
    if not isinstance(checks, list) or len(checks) >= CHECKS_PAGE:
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


def _separation(f):
    """RM-089 separates by the family of the model, not by the lab that serves it, and so does this."""
    entries = f["bundle"]["entries"]
    records = [e for e in entries if e["kind"] == "separation"]
    if len(records) != 1:
        return f"not available: the evidence bundle has {len(records)} separation records, not one (RM-089)"
    builder, reviews = records[0]["builder"]["family"], [e for e in entries if e["kind"] == "review"]
    ran = [("builder", builder if builder != "unverified" else None)] + [(e["reviewer"], e["family"]) for e in reviews]
    ran += [(r, None) for r in f["reviewers"] if r not in [e["reviewer"] for e in reviews]]
    ran += [("holdout author", family) for family in records[0]["holdout"]["families"] or [None]]
    unknown = [who for who, family in ran if not (isinstance(family, str) and family)]
    if unknown:
        return f"no known model family for: {', '.join(map(str, unknown))}"
    result, reason = proc.separation_result("required", builder, ran[1:])
    if result != "pass" or records[0]["result"] != "pass":
        return f"the verifiers are not separate from the builder: {reason}; on record: {records[0].get('reason')}"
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
            if early and e.args[0] in LATE:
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


def _read_from_home(home, project, facts, config, central):
    folder = home / "work" / project / "jobs" / str(facts.get("job"))
    return {"runner": central.get("runner", "local"), "required_checks": _merge(config).get("required_checks"),
            "holdouts": proc.holdouts_on(config), "bundle_problem": evidence.verify(home, facts.get("bundle"), folder),
            "key_in_home": os.path.lexists(home / evidence.SIGNING_KEY)}


def _ask(home, project, facts, now, found, early, reasons, record):
    """Adds every reason against the merge to reasons, and what it rests on to record."""
    rep = allowance.report(home, project, found, now)
    reasons += rep["problems"]
    central, config = (autonomy.read_config(path, reasons) for path in (
        home / "config.json", home / "projects" / project / "config.json"))
    policy = ".".join(proc.policy_hash(c)[:12] for c in (central, config))  # as proc.record_policy gives it
    if not policy == rep["policy_id"] == facts.get("policy_id"):
        reasons.append(f"a config.json changed: the facts are from policy {facts.get('policy_id')}, and it is now {policy}")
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
    if (home / "work" / project / "stop").exists():
        reasons.append("the project's stop file is there")
    reasons += unattended_evidence({**facts, **_read_from_home(home, project, facts, config, central)}, early)


def merge_authority(home, project, facts, now=None, found=None, early=False):
    reasons, record = [], dict.fromkeys(("mode", "grant", "earned", "allowance", "effective", "policy_id"))
    try:
        _ask(Path(home), project, facts, now, found, early, reasons, record)
    except Exception as e:  # noqa: BLE001 - fail closed: what cannot be judged does not merge
        reasons.append(f"cannot be judged ({type(e).__name__}: {e})")
    reasons = list(dict.fromkeys(reasons))
    record.update(unattended=not reasons and not early, reasons=reasons)
    return None if early and not reasons else not reasons, reasons, record
