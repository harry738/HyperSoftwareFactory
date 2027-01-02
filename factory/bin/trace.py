"""From each acceptance criterion to its proofs (RM-011, design reference/design/rm090-assurance.md section 5.5).

  matrix(spec_md, holdout_results, preview_json, preview_exit, reviews, commit, unseen=False)  -> dict, for trace.json
  stop_reason(trace, commit, require_proof, preview_counts=False)                              -> "" or why to stop

Pure, and nothing calls it yet: `job` will, after the reviews. It is not acceptance.trace(), the reviewers' verdicts
and cited proofs in the evidence bundle's criteria entry: this one says which deterministic check proves a criterion.

The status of a criterion is the first that applies:

  failed         any proof of it failed
  proven         an unseen holdout check of it passed
  self-reported  a preview entry for it passed, and the whole preview run exited 0
  seen           a holdout check of it passed that was not unseen (local mode)
  reviewed-only  only reviews say PASS
  unproven       nothing

How far each source is trusted. holdout_results is the engine's own holdouts/logs/round-N.json: wrong in any way, or
for another commit, it is a ValueError and there is no matrix. `unseen` is the caller's word that the builder could
not see the checks; without it they are only `seen`. preview_json is the raw file, written where branch code runs: one
wrong entry drops the whole file, a pass counts only as self-reported, and a fail always counts. `ignored` lists what
was dropped, and each proof that names an ID the spec does not have.

This name hides the standard library's `trace` for scripts in this folder; none of them uses it.
"""

import hashlib
import json
import re

import acceptance

NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}")  # as the preview's artifact files are named
AC = re.compile(r"AC-[0-9]+")
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _match(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _holdouts(results, commit):
    """[(id, the AC IDs it proves, passed)]. ValueError unless it is a round-N.json for this commit."""
    if results is None:
        return []
    if not (isinstance(results, dict) and type(results.get("version")) is int and results["version"] == 1
            and isinstance(results.get("checks"), list)):
        raise ValueError("the holdout results are not a version 1 record")
    if results.get("commit") != commit:
        raise ValueError(f"the holdout results are for commit {results.get('commit')!r}, not {commit}")
    out = []
    for c in results["checks"]:
        if not (isinstance(c, dict) and isinstance(c.get("id"), str) and type(c.get("exit")) is int
                and isinstance(c.get("proves"), list) and all(isinstance(ac, str) for ac in c["proves"])):
            raise ValueError(f"the holdout results have a check that cannot be read: {c!r}")
        out.append((c["id"], c["proves"], c["exit"] == 0))
    if len({i for i, *_ in out}) < len(out):
        raise ValueError("the holdout results have a check twice")
    return out


def _preview(raw):
    """(its checks, ""), or ([], why) when any part of the file is not as the design has it."""
    if raw is None:
        return [], ""
    if not isinstance(raw, (str, bytes)):  # the caller's mistake, so not one to blame on the branch and go on
        raise ValueError(f"the preview must be the raw file, not {type(raw).__name__}")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):  # ValueError: not JSON, or not text
        return [], "preview.json is not JSON"
    if not (isinstance(data, dict) and set(data) == {"version", "checks"} and type(data["version"]) is int
            and data["version"] == 1 and isinstance(data["checks"], list)):
        return [], "preview.json is not a version 1 record"
    for n, c in enumerate(data["checks"], 1):
        if not (isinstance(c, dict) and {"id", "ac", "result"} <= set(c) <= {"id", "ac", "result", "artifact"}
                and _match(NAME, c["id"]) and isinstance(c["ac"], list) and c["ac"]
                and all(_match(AC, ac) for ac in c["ac"]) and c["result"] in ("pass", "fail")
                and (c.get("artifact") is None or _match(NAME, c["artifact"]))):
            return [], f"preview.json entry {n} is not valid, so none of them counts"
    return data["checks"], ""


def _status(proofs):
    results = {(p["kind"], p.get("unseen"), p.get("result") or p["verdict"].lower()) for p in proofs}
    if any(result == "fail" for *_, result in results):
        return "failed"
    for status, passed in (("proven", ("holdout", True, "pass")), ("self-reported", ("preview", None, "pass")),
                           ("seen", ("holdout", False, "pass")), ("reviewed-only", ("review", None, "pass"))):
        if passed in results:
            return status
    return "unproven"


def matrix(spec_md, holdout_results, preview_json, preview_exit, reviews, commit, unseen=False):
    """The proof matrix of `commit`. reviews is {reviewer: the text of its review}. text_sha256 is of the criterion as
    acceptance.spec_entries gives it: no markdown marks, lower case. ValueError when the spec has no criteria or has
    one twice, or an engine record cannot be trusted: no matrix, rather than an empty one that proves everything."""
    if not _match(SHA, commit):
        raise ValueError(f"not a full commit sha: {commit!r}")
    if not isinstance(spec_md, str):
        raise ValueError("the spec could not be read")
    if not (isinstance(reviews, dict) and all(isinstance(reviewer, str) for reviewer in reviews)):
        raise ValueError("the reviews must be {reviewer: text}")
    criteria, twice = acceptance.spec_entries(spec_md)
    if not criteria or twice:
        raise ValueError(f"the spec has {', '.join(twice)} twice" if twice else "the spec has no acceptance criteria")
    proofs, ignored = {ac: [] for ac in criteria}, []

    def add(kind, name, acs, proof):
        for ac in dict.fromkeys(acs):
            if ac in proofs:
                proofs[ac].append({"kind": kind, "id": name, **proof})
            else:
                ignored.append(f"{kind} {name} names {ac}, which is not in the spec")

    for name, acs, passed in _holdouts(holdout_results, commit):
        add("holdout", name, acs, {"result": "pass" if passed else "fail", "unseen": unseen is True})
    checks, problem = _preview(preview_json)
    if problem:
        ignored.append(problem)
    ran = type(preview_exit) is int and preview_exit == 0
    for c in checks:
        if ran or c["result"] == "fail":
            add("preview", c["id"], c["ac"], {"result": c["result"],
                                              **({"artifact": c["artifact"]} if c.get("artifact") else {})})
    for reviewer, text in reviews.items():
        if not isinstance(text, str):
            raise ValueError(f"the {reviewer} review could not be read")
        for ac, verdict in acceptance.verdicts(text).items():
            if ac in proofs:
                proofs[ac].append({"kind": "review", "reviewer": reviewer, "verdict": verdict})
    return {"version": 1, "commit": commit, "criteria": {
        ac: {"text_sha256": hashlib.sha256(text.encode()).hexdigest(), "status": _status(proofs[ac]),
             "proofs": proofs[ac]} for ac, text in criteria.items()}, "ignored": ignored}


def stop_reason(trace, commit, require_proof, preview_counts=False):
    """The `require_proof` rule: why the job must stop for the operator, or "". It can only stop a job. Any value but
    None or False turns it on, and then no matrix, or one for another commit, is itself the reason. Accepted is
    `proven`, and `self-reported` only with preview_counts True."""
    if require_proof is None or require_proof is False:
        return ""
    criteria = trace.get("criteria") if isinstance(trace, dict) and trace.get("commit") == commit else None
    if not _match(SHA, commit) or not isinstance(criteria, dict) or not criteria:
        return "proof is required, and there is no proof matrix for this commit"
    accepted = ("proven", "self-reported") if preview_counts is True else ("proven",)
    status = {ac: c.get("status") if isinstance(c, dict) else None for ac, c in criteria.items()}
    lacking = [f"{ac} ({s})" for ac, s in status.items() if s not in accepted]
    return f"proof is required, and these criteria have none that counts: {', '.join(lacking)}" if lacking else ""
