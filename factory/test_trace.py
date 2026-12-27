"""The proof matrix (RM-011, design reference/design/rm090-assurance.md section 5.5): the status of each acceptance
criterion from its holdout checks, preview checks and reviews, how much each source is trusted, and the stop reason
when the project requires proof. Pure functions on fixed texts: no git, process or file.

Run from anywhere: python factory/test_trace.py
"""

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import trace  # noqa: E402

assert Path(trace.__file__).parent.name == "bin", "the standard library has a trace module too"

COMMIT = "a" * 40
SPEC = "# Spec\n\n## Acceptance criteria\n- AC-1: It adds.\n- AC-2: It *subtracts*.\n\n## Out of scope\n- OOS-1: No.\n"


def holdouts(*checks, commit=COMMIT):
    """checks: (id, exit, AC...)"""
    return {"version": 1, "commit": commit, "checks": [{"id": i, "proves": list(ac), "exit": e} for i, e, *ac in checks]}


def preview(*checks):
    """checks: (id, result, AC...)"""
    return json.dumps({"version": 1, "checks": [{"id": i, "ac": list(ac), "result": r} for i, r, *ac in checks]})


def review(**verdicts):
    return "VERDICT: PASS\n\n## Acceptance\n" + "".join(f"- {k.replace('_', '-')}: {v} test_x\n" for k, v in verdicts.items())


def matrix(held=None, seen=None, code=None, reviews=None, spec=SPEC, unseen=True, commit=COMMIT):
    return trace.matrix(spec, held, seen, code, reviews or {}, commit, unseen=unseen)


def statuses(*a, **kw):
    return {ac: c["status"] for ac, c in matrix(*a, **kw)["criteria"].items()}


def refused(call, word):
    try:
        call()
    except ValueError as e:
        assert word in str(e), e
        return
    raise AssertionError("not refused")


def test_the_whole_matrix():
    m = matrix(holdouts(("H-2", 0, "AC-1")), preview(("nav", "pass", "AC-2")), 0, {"code": review(AC_1="PASS")})
    assert m == {"version": 1, "commit": COMMIT, "criteria": {
        "AC-1": {"text_sha256": hashlib.sha256(b"it adds").hexdigest(), "status": "proven", "proofs": [
            {"kind": "holdout", "id": "H-2", "result": "pass", "unseen": True},
            {"kind": "review", "reviewer": "code", "verdict": "PASS"}]},
        "AC-2": {"text_sha256": hashlib.sha256(b"it subtracts").hexdigest(), "status": "self-reported", "proofs": [
            {"kind": "preview", "id": "nav", "result": "pass"}]}}, "ignored": []}, m
    assert json.loads(json.dumps(m)) == m


def test_each_status():
    held, shown, code = holdouts(("H-1", 0, "AC-1")), preview(("p", "pass", "AC-1")), {"code": review(AC_1="PASS")}
    assert statuses() == {"AC-1": "unproven", "AC-2": "unproven"}, "every criterion is listed"
    assert statuses(reviews=code)["AC-1"] == "reviewed-only"
    assert statuses(held, reviews=code, unseen=False)["AC-1"] == "seen"
    assert statuses(held, shown, 0, code, unseen=False)["AC-1"] == "self-reported"
    assert statuses(held, shown, 0, code)["AC-1"] == "proven"
    assert statuses(held, shown, 0, code)["AC-2"] == "unproven", "a proof is for the criteria it names only"


def test_any_failed_proof_fails_the_criterion():
    good, code = holdouts(("H-1", 0, "AC-1")), {"code": review(AC_1="PASS")}
    assert statuses(holdouts(("H-1", 0, "AC-1"), ("H-2", 1, "AC-1")), reviews=code)["AC-1"] == "failed"
    assert statuses(holdouts(("H-1", 124, "AC-1")), unseen=False)["AC-1"] == "failed"
    assert statuses(good, reviews={"code": review(AC_1="FAIL")})["AC-1"] == "failed"
    assert statuses(good, reviews={**code, "security": review(AC_1="FAIL")})["AC-1"] == "failed"
    assert statuses(good, preview(("p", "fail", "AC-1")), 0, code)["AC-1"] == "failed"
    assert statuses(good, preview(("p", "fail", "AC-1")), 1, code)["AC-1"] == "failed", "whatever the run's exit"


def test_a_preview_pass_counts_only_when_the_whole_run_exited_0():
    for code in (1, 124, None, False, "0", 0.0):
        m = matrix(None, preview(("p", "pass", "AC-1")), code)
        assert m["criteria"]["AC-1"] == {**m["criteria"]["AC-1"], "status": "unproven", "proofs": []}, code
    assert statuses(None, preview(("p", "pass", "AC-1")), 0)["AC-1"] == "self-reported"
    assert statuses(None, preview(("p", "pass", "AC-1")).encode(), 0)["AC-1"] == "self-reported", "bytes, as collected"


def test_a_preview_file_that_is_not_right_gives_no_proofs():
    entry = {"id": "p", "ac": ["AC-1"], "result": "pass"}
    whole = lambda checks, **kw: json.dumps({"version": 1, "checks": checks, **kw})
    for bad in ("", "{", "[]", "null", "[" * 100_000, b"\xff\xfe", json.dumps({"checks": [entry]}), whole([entry], version=2),
                whole([entry], version=True), whole([entry], more=1), whole({"p": entry}), whole(["p"]),
                *(whole([entry, {**entry, **b}]) for b in (
                    {"id": ""}, {"id": "a b"}, {"id": "a\n"}, {"id": "x" * 101}, {"id": 1}, {"ac": "AC-1"}, {"ac": []},
                    {"ac": ["AC-x"]}, {"ac": ["AC-1\n"]}, {"ac": [1]}, {"ac": ["AC-\u0661"]}, {"result": "PASS"},
                    {"result": True}, {"result": ["pass"]}, {"artifact": "../x"}, {"artifact": ".x"}, {"artifact": 3},
                    {"more": 1})),
                whole([{"id": "p", "ac": ["AC-1"]}])):
        m = matrix(holdouts(("H-1", 0, "AC-2")), bad, 0)
        assert [c["status"] for c in m["criteria"].values()] == ["unproven", "proven"], bad[:80]
        assert len(m["ignored"]) == 1 and m["ignored"][0].startswith("preview.json"), (bad[:80], m["ignored"])
    m = matrix(None, whole([{**entry, "artifact": "home.png"}, {**entry, "artifact": None}]), 0)
    assert [p.get("artifact") for p in m["criteria"]["AC-1"]["proofs"]] == ["home.png", None] and m["ignored"] == []


def test_an_unknown_id_is_ignored_and_listed():
    m = matrix(holdouts(("H-1", 0, "AC-9", "AC-1"), ("H-2", 1, "AC-9")), preview(("p", "pass", "AC-7")), 0)
    assert [c["status"] for c in m["criteria"].values()] == ["proven", "unproven"]
    assert m["ignored"] == ["holdout H-1 names AC-9, which is not in the spec", "holdout H-2 names AC-9, which is not in "
                            "the spec", "preview p names AC-7, which is not in the spec"], m["ignored"]
    m = matrix(holdouts(("holdouts.sh", 0)))
    assert set(statuses(holdouts(("holdouts.sh", 0))).values()) == {"unproven"} and m["ignored"] == [], "one unmapped check"


def test_the_engines_own_records_must_be_right():
    good = holdouts(("H-1", 0, "AC-1"))
    refused(lambda: matrix(holdouts(("H-1", 0, "AC-1"), commit="b" * 40)), "commit")
    check = good["checks"][0]
    for bad in ([], "x", {}, {**good, "version": 2}, {**good, "checks": None}, {**good, "checks": ["x"]},
                *({**good, "checks": [{**check, **b}]} for b in (
                    {"exit": None}, {"exit": False}, {"exit": "0"}, {"proves": "AC-1"}, {"proves": [1]}, {"id": 1})),
                {**good, "checks": [{"id": "H-1", "exit": 0}]}, {**good, "checks": [check, {**check, "exit": 1}]}):
        refused(lambda: matrix(bad), "holdout")
    refused(lambda: matrix(spec="no criteria"), "acceptance criteria")
    refused(lambda: matrix(spec=None), "spec")
    refused(lambda: matrix(spec=SPEC.replace("AC-2", "AC-1")), "AC-1")
    refused(lambda: matrix(reviews={"code": None}), "code")
    refused(lambda: matrix({**good, "version": True}), "holdout")
    for bad in (None, [], ["code"], "x", 5, {None: "x"}):
        refused(lambda: trace.matrix(SPEC, None, None, None, bad, COMMIT), "reviews")
    for bad in ({"version": 1, "checks": []}, [], 5, True):  # already parsed: the caller's mistake, not the branch's
        refused(lambda: matrix(seen=bad, code=0), "preview")
    for commit in (None, "", "HEAD", "a" * 39, "a" * 40 + "\n"):
        refused(lambda: matrix(commit=commit), "commit")


def test_unseen_is_never_assumed():
    m = trace.matrix(SPEC, holdouts(("H-1", 0, "AC-1")), None, None, {}, COMMIT)
    assert m["criteria"]["AC-1"]["status"] == "seen" and m["criteria"]["AC-1"]["proofs"][0]["unseen"] is False
    assert statuses(holdouts(("H-1", 0, "AC-1")), unseen="docker")["AC-1"] == "seen", "only True is True"


def test_require_proof_stops_for_what_is_not_accepted():
    both = holdouts(("H-1", 0, "AC-1", "AC-2"))
    stop = lambda m, **kw: trace.stop_reason(m, COMMIT, **{"require_proof": True, **kw})
    assert stop(matrix(both)) == ""
    m = matrix(holdouts(("H-1", 0, "AC-1")), preview(("p", "pass", "AC-2")), 0)
    assert "AC-2 (self-reported)" in stop(m) and "AC-1" not in stop(m)
    assert stop(m, preview_counts=True) == ""
    assert "self-reported" in stop(m, preview_counts="yes"), "only true loosens it"
    for m in (matrix(both, unseen=False), matrix(reviews={"code": review(AC_1="PASS", AC_2="PASS")}), matrix(),
              matrix(holdouts(("H-1", 1, "AC-1", "AC-2")))):
        assert "AC-1 (" in stop(m, preview_counts=True) and "AC-2 (" in stop(m, preview_counts=True), m


def test_require_proof_stops_without_a_matrix_for_this_commit():
    good = matrix(holdouts(("H-1", 0, "AC-1", "AC-2")))
    for bad in (None, {}, "x", {**good, "commit": "b" * 40}, {**good, "criteria": {}}, {**good, "criteria": None},
                {**good, "criteria": {"AC-1": None}}, {**good, "criteria": {"AC-1": {"status": "fine"}}}):
        assert trace.stop_reason(bad, COMMIT, require_proof=True), bad
    assert trace.stop_reason({**good, "commit": None}, None, require_proof=True), "no commit is not a match"


def test_the_rule_is_off_only_when_it_says_so():
    for off in (None, False):
        assert trace.stop_reason(None, COMMIT, require_proof=off) == "", off
    for on in (True, 1, "false", {}, 0):
        assert trace.stop_reason(matrix(), COMMIT, require_proof=on), on


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
