"""The PR policy's `ci` condition (RM-007): a rule's `if` may hold `ci`, one of failing, pending, passing or none,
read from each open PR's statusCheckRollup. A PR whose rollup is missing or malformed stops at its first `ci` rule:
no rule matches it (notify), and later rules are not tried.

Run from anywhere: python factory/test_policy_ci.py
Uses a stand-in for gh; needs no git, Docker, network or model.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-policy-ci-test-"))
HOME = TMP / "factory-home"
STATE = TMP / "gh.json"
STUB = TMP / "gh_stub.py"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

STUB.write_text('''import json, sys
state = json.load(open(sys.argv[1]))
args = sys.argv[2:]
if args[:2] == ["pr", "list"]:
    print(json.dumps(state["prs"]))
elif args[:2] == ["pr", "edit"]:
    state.setdefault("edits", []).append([int(args[2]), args[args.index("--add-label") + 1]])
    json.dump(state, open(sys.argv[1], "w"))
else:
    sys.exit(1)
''')


def run(status, conclusion=None):
    return {"__typename": "CheckRun", "status": status, "conclusion": conclusion}


def ctx(state):
    return {"__typename": "StatusContext", "state": state}


ROLLUPS = {
    1: [run("COMPLETED", "SUCCESS"), run("COMPLETED", "TIMED_OUT")],  # failing
    2: [run("COMPLETED", "SUCCESS"), ctx("ERROR")],  # failing
    3: [run("IN_PROGRESS"), run("COMPLETED", "SUCCESS")],  # pending
    4: [ctx("EXPECTED")],  # pending
    5: [run("COMPLETED", "SUCCESS"), ctx("SUCCESS")],  # passing
    6: [],  # none
    7: None,  # missing
    8: "broken",  # malformed
    9: [{"status": "COMPLETED"}],  # malformed: neither a check run nor a status
}
STATES = ("failing", "pending", "passing", "none")


def policy(rules):
    project = HOME / "projects" / "demo"
    project.mkdir(parents=True, exist_ok=True)
    (project / "config.json").write_text(json.dumps({"pr": {"rules": rules}}))
    (HOME / "work" / "demo" / "repo").mkdir(parents=True, exist_ok=True)
    prs = [{"number": n, "headRefName": f"feature/{n}", "headRefOid": "0" * 40, "isDraft": False,
            "isCrossRepository": False, "labels": [], "author": {"login": "someone"}, "statusCheckRollup": r}
           for n, r in ROLLUPS.items()]
    STATE.write_text(json.dumps({"prs": prs}))
    gh = f'"{Path(sys.executable).as_posix()}" "{STUB.as_posix()}" "{STATE.as_posix()}"'
    res = subprocess.run([sys.executable, str(BIN / "policy")], capture_output=True, text=True,
                         env={**os.environ, "FACTORY_HOME": str(HOME), "FACTORY_PROJECT": "demo", "FACTORY_GH": gh})
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout, json.loads(STATE.read_text()).get("edits", [])


def test_each_ci_state_matches_only_its_prs():
    out, _ = policy([{"if": {"ci": s}, "then": "notify", "why": s} for s in STATES])
    want = {"failing": [1, 2], "pending": [3, 4], "passing": [5], "none": [6]}
    for k, state in enumerate(STATES, 1):
        assert [n for n in ROLLUPS if f"policy: PR #{n} rule {k} " in out] == want[state], out
    assert all(f"policy: PR #{n} no rule matched (notify)" in out for n in (7, 8, 9)), out  # unknown CI: no ci rule


def test_a_failing_pr_gets_the_label_and_a_pending_one_does_not():
    out, edits = policy([{"if": {"ci": "failing", "draft": False}, "then": "label", "label": "ci-red", "why": "red"}])
    assert sorted(edits) == [[1, "ci-red"], [2, "ci-red"]], (edits, out)


def test_an_unreadable_ci_stops_at_the_ci_rule_and_does_not_fall_through():
    out, edits = policy([{"if": {"ci": "passing"}, "then": "notify", "why": "green"},
                         {"then": "label", "label": "seen", "why": "catch-all"}])
    assert sorted(edits) == [[n, "seen"] for n in (1, 2, 3, 4, 6)], (edits, out)
    assert all(f"policy: PR #{n} no rule matched (notify): CI state unreadable" in out for n in (7, 8, 9)), out


def test_the_validator_refuses_a_ci_that_is_not_a_state():
    def rules(ci):
        return {"rules": [{"if": {"ci": ci}, "then": "notify", "why": "x"}]}
    for state in STATES:
        assert proc.pr_rules_problem(rules(state)) is None, state
    for bad in (True, "red", ["failing"]):
        assert proc.pr_rules_problem(rules(bad)) == "pr rule 1: if: ci must be failing, pending, passing or none", bad
    assert proc.pr_rules_problem({"rules": [{"if": {"draft": "yes"}, "then": "notify", "why": "x"}]}) \
        == "pr rule 1: if: draft must be true or false"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
