"""RM-092: factory/bin/dag, the only writer of dag.json: approve a plan and make its issues, release a node when all it
comes after has merged, stop, resume, abandon and finish.

Run from anywhere: python factory/test_dag_script.py. Needs no network: gh and `job advance` are stand-ins (Hub and
job_standin below). Most tests call the script in this process; run as `test_dag_script.py --gh ...` or
`--job ...` this file is the stand-in a child process calls.
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

if not sys.flags.utf8_mode:  # as proc.setup() does when the script loads: re-exec once, before any files are made
    sys.exit(subprocess.call([sys.executable, "-X", "utf8", *sys.argv]))
ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path[:0] = [str(BIN), str(ROOT / "factory")]
import proc  # noqa: E402

PARENT = "014-export"


class Hub:
    """GitHub as gh shows it, for the calls dag makes. Its state is one file, so every process sees the same one. An
    entry of `fail`, {"match", "skip", "after"}, fails one call that holds `match` once, after `skip` that worked;
    with `after`, once GitHub has already done it."""

    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def write(self, state):
        self.path.write_text(json.dumps(state), encoding="utf-8")

    def reset(self):
        self.write({"calls": [], "fail": [], "issues": {}, "next": 42})
        self.add(41, "Export", "We need exports.", labels=["factory", "ready-for-agent", "factory:needs-human"])

    def add(self, number, title, body, user="operator", labels=(), state="open"):
        s = self.read()
        s["issues"][str(number)] = {"number": number, "id": 9000 + number, "title": title, "body": body, "user": user,
                                    "labels": list(labels), "state": state, "reason": None, "comments": [], "blocked_by": []}
        s["next"] = max(s["next"], number + 1)
        self.write(s)

    def call(self, args, data=None):
        with open(self.path.with_suffix(".lock"), "w") as held:
            proc.lock(held)
            s = self.read()
            line, rule = " ".join(args), None
            for f in s["fail"]:
                if f["match"] in line:
                    f["skip"] -= 1
                    rule = f if f["skip"] < 0 else None
                    break
            if rule:
                s["fail"].remove(rule)
            if rule and not rule.get("after"):
                self.write(s)
                raise RuntimeError("gh: stand-in failure")
            s["calls"].append(list(args))
            out = self.answer(s, list(args), data)
            self.write(s)
            if rule:
                raise RuntimeError("gh: stand-in failure after the call")
            return out

    def answer(self, s, a, data):
        flag = lambda name: a[a.index(name) + 1]
        if a[:2] == ["api", "user"]:
            return "operator\n"
        if a[:2] == ["issue", "create"]:
            assert flag("--body-file") == "-", a
            n, s["next"] = s["next"], s["next"] + 1
            s["issues"][str(n)] = {"number": n, "id": 9000 + n, "title": flag("--title"), "body": data, "user": "operator",
                                   "labels": [], "state": "open", "reason": None, "comments": [], "blocked_by": []}
            return f"https://github.com/your-org/project-alpha/issues/{n}\n"
        if a[0] == "issue":
            i = s["issues"][a[2]]
            if a[1] == "edit" and "--add-label" in a:
                i["labels"] += [x for x in flag("--add-label").split(",") if x not in i["labels"]]
            elif a[1] == "edit":
                i["labels"] = [x for x in i["labels"] if x not in flag("--remove-label").split(",")]
            elif a[1] == "comment":
                i["comments"].append(flag("--body"))
            elif a[1] == "close":
                i.update(state="closed", reason=flag("--reason"))
            elif a[1] == "view":
                have = {"comments": [{"body": c} for c in i["comments"]], "labels": [{"name": x} for x in i["labels"]]}
                return json.dumps({flag("--json"): have[flag("--json")]})
            else:
                raise AssertionError(a)
            return ""
        [path] = [x for x in a if x.startswith("repos/{owner}/{repo}/issues")]
        if "?" in path:
            assert "state=open" in path and "creator=operator" in path, path
            rows = [i for i in s["issues"].values() if i["state"] == "open"]  # every author: the caller must check
            return "".join(json.dumps({"number": i["number"], "title": i["title"], "body": i["body"], "user": i["user"],
                                       "pull": False}, ensure_ascii=False) + "\n" for i in rows)  # as jq writes it
        i = s["issues"][path.split("/")[4]]
        if path.endswith("/dependencies/blocked_by"):
            if "POST" in a:
                i["blocked_by"] += [] if s.get("deaf") else [int(flag("-F").removeprefix("issue_id=")) - 9000]
                return ""
            return "".join(f"{n}\n" for n in i["blocked_by"])
        assert flag("--jq") == ".id", a
        return f"{i['id']}\n"


def job_standin(jobs, args):
    """`job advance <parent> split|needs-human`, with the checks the design asks of it (4.5 steps 2.6 and 7)."""
    # The moves factory/bin/job will have once slice 4b is wired; dag reads this table before it makes an issue.
    [_, job_id, stage] = args
    path = Path(jobs) / job_id / "job.json"
    job = json.loads(path.read_text(encoding="utf-8"))
    state = json.loads((Path(jobs).parent / "dags" / job_id / "dag.json").read_text(encoding="utf-8"))["state"]
    if (job["stage"], stage, state) not in (("needs-human", "split", "running"), ("split", "needs-human", "abandoned")):
        raise RuntimeError(f"job: {job['stage']} to {stage} with a {state} DAG is not a legal transition")
    path.write_text(json.dumps({**job, "stage": stage}), encoding="utf-8")


TRANSITIONS = {"needs-human": {"build", "rejected", "split"}, "split": {"needs-human"}}

if __name__ == "__main__" and sys.argv[1:2] in (["--gh"], ["--job"]):
    try:
        if sys.argv[1] == "--gh":
            print(Hub(os.environ["TEST_HUB"]).call(sys.argv[2:], sys.stdin.buffer.read().decode() if "--body-file" in sys.argv
                                                       else None), end="")
        else:
            job_standin(Path(os.environ["FACTORY_HOME"]) / "work" / "demo" / "jobs", sys.argv[2:])
    except RuntimeError as e:
        sys.exit(str(e))
    sys.exit(0)

import claim  # noqa: E402  not above: a stand-in is started for every gh call, and has no use for these two
from test_dagplan import issue, sample  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-dag-test-"))
HOME = TMP / "home"
WORK, CONF = HOME / "work" / "demo", HOME / "projects" / "demo"
JOBS, DAGS = WORK / "jobs", WORK / "dags"
CONF.mkdir(parents=True)
(WORK / "repo").mkdir(parents=True)  # gh runs from the clone
shutil.copy(ROOT / "factory" / "config.json", CONF / "config.json")
(HOME / "config.json").write_text(json.dumps({"dag_enabled": True}), encoding="utf-8")
HUB = Hub(TMP / "hub.json")
ME = [Path(sys.executable).as_posix(), "-S", "-X", "utf8", Path(__file__).resolve().as_posix()]
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="demo", PYTHONUTF8="1", TEST_HUB=str(HUB.path),
                  FACTORY_GH=shlex.join([*ME, "--gh"]), FACTORY_JOB=shlex.join([*ME, "--job"]))
for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
    os.environ.pop(name, None)
spec = importlib.util.spec_from_loader("dag_script", importlib.machinery.SourceFileLoader("dag_script", str(BIN / "dag")))
dag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dag)
CONFIG, KILL, JOB_FAILS = dict(dag.CONFIG), [], []


def in_process(cmd, data=None):
    """dag.call without a child process: the same stand-ins, called here. KILL names a gh call that never returns,
    as when the machine dies once GitHub has done it; JOB_FAILS makes the next `job` call fail, True for after it
    has done its work."""
    try:
        if cmd[:len(dag.GH)] == dag.GH:
            args = cmd[len(dag.GH):]
            out = HUB.call(args, data)
            if KILL and KILL[0] in " ".join(args):
                KILL.pop()
                raise KeyboardInterrupt
            return out
        after = JOB_FAILS.pop() if JOB_FAILS else None
        if after is not False:
            job_standin(JOBS, cmd[len(dag.JOB):])
        if after is not None:
            raise RuntimeError("job: stand-in failure")
        return ""
    except RuntimeError as e:
        raise dag.Refused(str(e)) from None


def setup(plan=None, **job):
    """A parent job a `STATUS: DAG` spec stopped, its plan, and a GitHub with only its issue."""
    for folder in (JOBS, DAGS):
        shutil.rmtree(folder, ignore_errors=True)
    KILL.clear()
    JOB_FAILS.clear()
    HUB.reset()
    dag.call = in_process
    dag.CENTRAL.clear()
    dag.CENTRAL.update(dag_enabled=True)
    dag.CONFIG.clear()
    dag.CONFIG.update(CONFIG)
    folder = JOBS / PARENT
    folder.mkdir(parents=True)
    write_job(PARENT, 41, "needs-human", stopped_in="spec", **job)
    (folder / "spec.md").write_text("STATUS: DAG\n\n## Why\n\nToo big for one PR.\n", encoding="utf-8")
    (folder / "intake.md").write_text("DECISION: ACCEPT\nRESCOPED: no\n\nBody.\n", encoding="utf-8")
    (folder / "issue.md").write_text(issue(), encoding="utf-8")
    write_plan(plan or sample())


def write_plan(plan):
    (JOBS / PARENT / "plan.json").write_text(json.dumps(plan), encoding="utf-8")


def write_job(job_id, number, stage, **more):
    (JOBS / job_id).mkdir(exist_ok=True)
    (JOBS / job_id / "job.json").write_text(json.dumps(
        {"id": job_id, "issue": number, "title": "x", "stage": stage, "round": 1, "pr": None, "cost_usd": 1.5, **more}),
        encoding="utf-8")


def cli(*args):
    """`dag <args>` in this process: (exit code, what it printed)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = dag.main(list(args)) or 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            print(e.code if not isinstance(e.code, int) and e.code is not None else "")
    return code, out.getvalue()


def ok(*args):
    code, out = cli(*args)
    assert code == 0, (args, out)
    return out


def bad(want, *args):
    code, out = cli(*args)
    assert code == 1 and want in out, (args, code, out)
    return out


def approval(command="approve", target=PARENT):
    """The approval the operator is shown, read from what the command prints."""
    out = ok(command, target)
    return re.search(rf"dag {command} {target} ([0-9a-f]{{16}})\b", out)[1]


def record():
    return json.loads((DAGS / PARENT / "dag.json").read_text(encoding="utf-8"))


def events(kind=None):
    path = JOBS / "events.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return [r for r in rows if kind in (None, r.get("type"))]


def issues():
    return {int(n): i for n, i in HUB.read()["issues"].items()}


def writes():
    """The gh calls that changed something."""
    return [c for c in HUB.read()["calls"] if c[:2] in (["issue", v] for v in ("create", "edit", "comment", "close"))
            or "POST" in c]


def numbers():
    return {k: n["issue"] for k, n in record()["nodes"].items()}


# ---- Slice 4a: check, approve, and the issues ------------------------------


def test_check_shows_everything_and_changes_nothing():
    setup()
    before = sorted(p.name for p in JOBS.rglob("*"))
    out = ok("check", PARENT)
    for want in ("CSV exporter", "Write the CSV exporter.", "<!-- factory-dag: 014-export/csv -->", "4 x $15 = $60",
                 "$15 x 3 = $45", f"dag approve {PARENT} "):
        assert want in out, (want, out)
    assert ok("approve", PARENT).count(approval()) == 1  # the same text and the same approval
    assert not HUB.read()["calls"] and not DAGS.exists() and sorted(p.name for p in JOBS.rglob("*")) == before
    dag.CENTRAL["dag_enabled"] = False
    assert "dag_enabled" in ok("check", PARENT)  # a plan is still checked, and it says why nothing can be made


def test_check_gives_the_reasons_and_fails():
    setup({**sample(), "version": 2})
    assert "dag approve" not in bad("plan: version", "check", PARENT)
    (JOBS / PARENT / "plan.json").unlink()
    bad("plan.json is missing", "check", PARENT)
    setup()
    (JOBS / PARENT / "spec.md").write_text("# A normal spec\n", encoding="utf-8")
    bad("STATUS: DAG", "check", PARENT)  # a plan.json beside a normal spec is not a proposal
    for job_id in ("nobody", "../014-export", "", "claims"):
        bad("no job", "check", job_id)


def test_approve_is_refused_before_anything_is_written():
    setup()
    given = approval()

    def refuses(want, **job):
        write_job(PARENT, 41, **{"stage": "needs-human", **job})
        bad(want, "approve", PARENT, given)
        bad(want, "approve", PARENT)
        assert not writes() and not (DAGS / PARENT / "dag.json").exists(), want
    refuses("not needs-human", stage="spec")
    refuses("PR #7", pr=7)
    refuses("itself a node", dag={"id": "001-x", "node": "a"})
    refuses("already filed", children={"a": {"issue": 50}})
    write_job(PARENT, 41, "needs-human")
    for value in (False, "true", 1, None):
        dag.CENTRAL["dag_enabled"] = value
        bad("dag_enabled", "approve", PARENT, given)
    del dag.CENTRAL["dag_enabled"]
    bad("dag_enabled is not true in the central config.json", "approve", PARENT, given)
    dag.CENTRAL["dag_enabled"] = True
    assert claim.claim(JOBS, PARENT, "run-elsewhere", 60)[0]
    bad("run-elsewhere", "approve", PARENT, given)
    claim.release(JOBS, PARENT, "run-elsewhere")
    assert not writes() and not (DAGS / PARENT / "dag.json").exists()
    ok("approve", PARENT, given)  # and nothing of that stands in its way


def test_an_approval_binds_the_plan_the_bodies_and_the_spend():
    edits = [lambda: write_plan({**sample(), "nodes": sample()["nodes"][::-1]}),  # the same nodes, other bytes
             lambda: write_plan(json.loads(json.dumps(sample()).replace("Write the CSV exporter.", "Write anything."))),
             lambda: dag.CONFIG.update(dag_budget_factor=2), lambda: dag.CONFIG.update(job_budget_usd=14),
             lambda: (JOBS / PARENT / "issue.md").write_text(issue(["Other", "b", "c", "d", "e"]), encoding="utf-8")]
    for edit in edits:
        setup()
        given = approval()
        edit()
        bad("is not what approval", "approve", PARENT, given)
        assert not writes() and not (DAGS / PARENT / "dag.json").exists()
        assert [r["ok"] for r in events() if r.get("approval") == "dag-approve"] == [False]
    setup()
    bad("is not what approval", "approve", PARENT, "0" * 16)


def owning(*paths):
    plan = sample()
    plan["nodes"][1]["owns"] = list(paths)
    return plan


def test_the_projects_path_rules_reach_the_plan():
    """dagplan's own tests cover the rules. These cover that the script hands them the patterns of config.json."""
    none = {"protected_paths": [], "sensitive_paths": []}  # the template's `*.pem` could be in any folder
    for conf in ({"protected_paths": ["RULES.md"]}, {"risk_tiers": {"1": ["RULES.md"]}}):
        setup(owning("rules.md"))
        dag.CONFIG.update({**none, **conf})
        assert "dag approve" not in bad("node csv: owns: rules.md is protected", "check", PARENT), conf
        write_plan(owning("notes/**"))
        assert "contains protected paths" not in ok("check", PARENT), conf
        dag.CONFIG.update(json.loads(json.dumps(conf).replace("RULES.md", "notes/rules.md")))
        assert "contains protected paths" in ok("check", PARENT), conf
    for conf in ({"sensitive_paths": ["infra/*"]}, {"risk_tiers": {"2": ["infra/*"]}}):
        setup(owning("infra/main.tf"))
        dag.CONFIG.update(none)
        assert "marks:" not in ok("check", PARENT)
        dag.CONFIG.update(conf)
        assert "marks: always-stop" in ok("check", PARENT), conf


def test_a_config_that_cannot_be_used_is_refused():
    for want, conf in (("dag_max_nodes: 9 is above the central limit of 8", {"dag_max_nodes": 9}),
                       ("dag_budget_factor: 4 is above", {"dag_budget_factor": 4}),
                       ("dag_enabled: only the central", {"dag_enabled": True}),
                       ("job_budget_usd", {"job_budget_usd": None}), ("job_budget_usd", {"job_budget_usd": "15"}),
                       ("risk_tiers", {"risk_tiers": []}), ("schema_version", {"schema_version": 999}),
                       ("protected_paths", {"protected_paths": None}), ("protected_paths", {"protected_paths": [1]}),
                       ("protected_paths", {"protected_paths": "AGENTS.md"}), ("sensitive_paths", {"sensitive_paths": None}),
                       ("is no budget", {"dag_budget_factor": 0.0001}), ("is no budget", {"job_budget_usd": 1e308})):
        setup()
        given = approval()
        dag.CONFIG.update(conf)
        out = bad(want, "check", PARENT)
        assert "config.json: " in out and "dag approve" not in out, (conf, out)
        bad(want, "approve", PARENT, given)
        assert not writes() and not (DAGS / PARENT / "dag.json").exists(), conf
    setup()
    del dag.CONFIG["protected_paths"]
    bad("protected_paths", "check", PARENT)
    setup()
    dag.CENTRAL["dag_max_nodes"] = 3  # the centre's limit holds for a project that sets none
    bad("2 to 3 nodes", "check", PARENT)


def test_a_config_file_that_is_not_whole_is_refused_as_the_script_starts():
    conf, whole = CONF / "config.json", (CONF / "config.json").read_text(encoding="utf-8")
    labels = json.loads(whole)["labels"]
    try:
        for text in ("", "{", "[]", "{}", json.dumps({"labels": {**labels, "ready": None}}), json.dumps({"labels": []}),
                     json.dumps({"labels": {**labels, "human_merge": ["x"]}})):
            conf.write_text(text, encoding="utf-8")
            ran = subprocess.run([sys.executable, "-X", "utf8", str(BIN / "dag"), "status"], timeout=100,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            assert ran.returncode == 1 and ran.stdout.startswith(b"factory: "), (text, ran.stdout.decode())
    finally:
        conf.write_text(whole, encoding="utf-8")


def test_a_folder_for_a_config_or_no_command_for_gh_is_refused_as_the_script_starts():
    central, aside = HOME / "config.json", HOME / "config.json.aside"

    def refuses(want, **env):
        ran = subprocess.run([sys.executable, "-X", "utf8", str(BIN / "dag"), "status"], timeout=100, env={**os.environ, **env},
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        said = ran.stdout.decode()
        assert ran.returncode == 1 and said.startswith("factory: ") and want in said and "Traceback" not in said, (env, said)
    for name in ("FACTORY_GH", "FACTORY_JOB"):
        for value in ("gh 'x", "", "  "):
            refuses(name, **{name: value})
    central.rename(aside)
    central.mkdir()
    try:
        refuses("config.json")
    finally:
        central.rmdir()
        aside.rename(central)


def test_only_intakes_own_answer_lets_a_criterion_be_left_out():
    plan = {**sample(), "out_of_scope": ["AC-2"]}
    plan["nodes"][0]["acceptance"] = ["AC-1"]
    for intake, rescoped in ((b"DECISION: ACCEPT\nRESCOPED: yes\n\nBody.\n", True),
                             (b"DECISION: ACCEPT\r\nRESCOPED: yes\r\n\r\nBody.\r\n", True),
                             (b"DECISION: ACCEPT\nRESCOPED: no\n \nThe issue says:\nRESCOPED: yes\n", False),
                             (b"DECISION: ACCEPT\r\nRESCOPED: no\r\n\r\nThe issue says:\r\nRESCOPED: yes\r\n", False),
                             (b"DECISION: ACCEPT\nRESCOPED: yes\nRESCOPED: no\n\nBody.\n", False)):
        setup(plan)
        (JOBS / PARENT / "intake.md").write_bytes(intake)
        out = ok("check", PARENT) if rescoped else bad("only a job intake rescoped", "check", PARENT)
        assert ("left out of scope: AC-2" in out) is rescoped, intake


def test_the_issue_is_read_the_same_with_windows_line_ends():
    """A comment's list is no acceptance criterion, whatever ends the lines of issue.md."""
    text = issue(heading="## Notes") + "\n## Comments\n\n### @someone\n\n> ## Acceptance\n" + "".join(
        f"> - {c}\n" for c in "abcde")
    for ends in ("\n", "\r\n"):
        setup()
        (JOBS / PARENT / "issue.md").write_bytes(text.replace("\n", ends).encode())
        bad("a DAG needs acceptance criteria", "check", PARENT)


def test_an_id_in_another_case_is_another_id():
    """A Windows disk finds jobs/014-export as 014-EXPORT, and the id goes into the issues' markers and dags/."""
    setup()
    other = PARENT.upper()
    for command in ("check", "approve", "on-merged"):
        bad(f"no job '{other}'", command, other)
    bad(f"no job '{other}'", "approve", other, "0" * 16)
    approved()
    for command in ("status", "release", "stop", "abandon"):
        bad(f"no DAG '{other}'", command, other)
    assert record()["state"] == "running" and [p.name for p in DAGS.iterdir()] == [PARENT]


def test_issues_are_made_in_order_as_approved_and_recorded():
    setup()
    shown, given = ok("check", PARENT), approval()
    ok("approve", PARENT, given)
    made = [i for n, i in issues().items() if n != 41]
    assert [i["title"] for i in made] == [n["title"] for n in sample()["nodes"]]
    for i in made:  # what was posted is what was shown, to the character
        assert "\n".join("  | " + line for line in i["body"].splitlines()) in shown, i["body"]
    d = record()
    assert numbers() == {"contract": 42, "csv": 43, "pdf": 44, "wire": 45}
    assert d["issues"] == {"42": "contract", "43": "csv", "44": "pdf", "45": "wire"} and d["creating"] is None
    assert d["parent"]["job"] == PARENT and d["parent"]["issue"] == 41 and d["budget_usd"] == 45
    assert d["approved"]["hash"] == given and re.fullmatch(r"[0-9a-f]{64}", d["plan_sha256"])
    assert d["nodes"]["csv"]["owns"] == ["src/export/csv/**", "changelog.d/csv.md"]  # ownership and the criteria are
    assert d["nodes"]["wire"]["after"] == ["csv", "pdf"] and d["nodes"]["wire"]["acceptance"] == ["AC-5"]  # read here later
    assert [r["node"] for r in events("dag-issue-created")] == ["contract", "csv", "pdf", "wire"]
    [row] = events("dag-approved")
    assert row["job"] == PARENT and row["policy_id"] and row["hsf"]
    assert not (JOBS / "claims" / f"{PARENT}.json").exists()  # the claim is let go


def test_a_run_that_died_making_issues_resumes_without_duplicates():
    for how in ("killed", "failed after", "failed before"):
        setup()
        given = approval()
        if how == "killed":  # GitHub made pdf's issue; the number was never written down
            KILL.append("PDF exporter")
            try:
                cli("approve", PARENT, given)
                assert False, "it should have been killed"
            except KeyboardInterrupt:
                pass
        else:
            s = HUB.read()
            s["fail"] = [{"match": "PDF exporter", "skip": 0, "after": how == "failed after"}]
            HUB.write(s)
            bad("stand-in failure", "approve", PARENT, given)
        d = record()
        assert d["state"] == "creating" and d["creating"] == "pdf" and numbers()["csv"] == 43 and numbers()["pdf"] is None
        assert not any(i["labels"] for n, i in issues().items() if n != 41)  # nothing can start meanwhile
        ok("approve", PARENT, given)  # the same approval
        titles = [i["title"] for n, i in issues().items() if n != 41]
        assert sorted(titles) == sorted(n["title"] for n in sample()["nodes"]), (how, titles)
        assert numbers() == {"contract": 42, "csv": 43, "pdf": 44, "wire": 45}, how
        assert [r["node"] for r in events("dag-issue-adopted")] == ([] if how == "failed before" else ["pdf"]), how


def test_a_half_made_dag_resumes_only_as_it_was_approved():
    setup()
    given = approval()
    s = HUB.read()
    s["fail"] = [{"match": "PDF exporter", "skip": 0}]
    HUB.write(s)
    bad("stand-in failure", "approve", PARENT, given)
    write_plan(json.loads(json.dumps(sample()).replace("Write the PDF exporter.", "Write anything.")))
    bad("is not what approval", "approve", PARENT, given)
    out = bad("dag stop", "approve", PARENT)  # and there is no fresh approval for half of one plan and half of another
    assert "dag approve" not in out.replace("dag approve <job>", "")
    write_plan(sample())
    dag.CONFIG["dag_budget_factor"] = 2
    bad("is not what approval", "approve", PARENT, given)
    assert len(issues()) == 3


def crashed_before(node_title):
    """A DAG whose creation failed just before the issue titled node_title, and its approval."""
    setup()
    given = approval()
    s = HUB.read()
    s["fail"] = [{"match": node_title, "skip": 0}]
    HUB.write(s)
    bad("stand-in failure", "approve", PARENT, given)
    return given, next(n for n in dag.propose(PARENT)["nodes"] if n["title"] == node_title)


def test_the_commands_work_as_programs():
    """The other tests call gh and job in this process. Here all of it runs as it is installed, and what GitHub gets is
    byte for byte what was approved."""
    plan = {**sample(), "nodes": sample()["nodes"][:2]}
    plan["nodes"][1].update(title="CSV für alle", brief="Zeile eins\n\tZeile zwei: naïve “quotes” \U0001f4c4\n\nEnde",
                            acceptance=["AC-3", "AC-4", "AC-5"])
    setup(plan)
    program = lambda *args: subprocess.run([sys.executable, "-X", "utf8", str(BIN / "dag"), *args], timeout=100,
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    checked = program("check", PARENT)
    given = re.search(rb"dag approve 014-export ([0-9a-f]{16})", checked.stdout)[1].decode()
    assert checked.returncode == 0 and given == approval()
    assert program("approve", PARENT, "0" * 16).returncode == 1 and len(issues()) == 1
    ran = program("approve", PARENT, given)
    assert ran.returncode == 0, ran.stdout.decode()
    wanted = [(n["title"], n["body"]) for n in dag.propose(PARENT)["nodes"]]
    assert [(i["title"], i["body"]) for n, i in issues().items() if n != 41] == wanted
    assert dag.read_job(PARENT)["stage"] == "split" and released() == ["contract"]
    assert b"014-export: running" in program("status").stdout
    assert program().returncode == 0 and program("approve").returncode == 1 and program("release", "a", "b").returncode == 1


def test_only_the_operators_own_open_issue_is_adopted():
    given, pdf = crashed_before("PDF exporter")
    HUB.add(59, "A line separator", "one\u2028two\x85three")  # must not end a line of gh's answer
    HUB.add(60, pdf["title"], pdf["body"], user="attacker")
    HUB.add(61, pdf["title"], pdf["body"], state="closed")
    HUB.add(62, "Quoting it", f"See {pdf['body'].splitlines()[1].replace('pdf', 'other')} and\n{pdf['body']}")
    HUB.add(63, pdf["title"], pdf["body"].replace("014-export/pdf", "013-other/pdf"))  # the pdf node of another DAG
    HUB.add(64, pdf["title"], pdf["body"].replace("014-export/pdf", "014-export/pdf2"))
    ok("approve", PARENT, given)
    assert numbers()["pdf"] == 65 and not events("dag-issue-adopted"), numbers()
    ok("abandon", PARENT, approval("abandon"))
    assert issues()[63]["state"] == "open" and issues()[60]["state"] == "open"


def test_two_matching_issues_or_an_edited_one_stop_the_dag():
    for extra, want in (([(60, None), (61, None)], "#60, #61"), ([(60, "Now it says something else.")], "#60")):
        given, pdf = crashed_before("PDF exporter")
        for number, more in extra:
            HUB.add(number, pdf["title"], pdf["body"] + ("\n" + more if more else ""))
        out = bad(want, "approve", PARENT, given)
        d = record()
        assert d["state"] == "stopped" and want in d["stopped"] and d["nodes"]["pdf"]["issue"] is None, (out, d)
        assert len(events("dag-stopped")) == 1 and not events("dag-issue-adopted")
        assert not any(i["labels"] for n, i in issues().items() if n != 41)
        bad("is not what approval", "approve", PARENT, given)  # a stopped DAG needs a fresh approval


def test_text_with_a_token_or_a_local_path_is_never_posted():
    os.environ["ANTHROPIC_API_KEY"] = "opaque-value-1234"
    try:
        for leak in ("ghp_" + "a1b2c3d4e5f6g7h8", "opaque-value-1234", str(HOME), HOME.as_posix().upper(),
                     str(JOBS / PARENT / "spec.md")):
            setup(json.loads(json.dumps(sample()).replace("Write the CSV exporter.", json.dumps(f"See {leak} now")[1:-1])))
            out = bad("node csv", "check", PARENT)
            assert leak not in out and "dag approve" not in out, out
        setup(json.loads(json.dumps(sample()).replace("Write the CSV exporter.", "See /srv/factory-home2 and src/home.")))
        ok("check", PARENT)
    finally:
        del os.environ["ANTHROPIC_API_KEY"]


def test_a_path_is_found_however_its_slashes_are_doubled():
    pattern = dag.path_pattern("/home/someone")
    for text in ("/home/someone", "see /home/someone/x", "//home//someone", "C:/home/someone", "https://home/someone",
                 "\\\\home\\\\someone", "src//home/someone", "(/HOME/someone)", "a /home\\someone.", "////home/someone"):
        assert pattern.search(text), text
    for text in ("src/home/someone", "/home/someone2", "/home/someone-else", "~/home/someone", "home/someone", "./home/someone"):
        assert not pattern.search(text), text


def test_a_long_run_in_the_issue_is_checked_in_seconds():
    """The issue's text is anyone's, and approve checks it while it holds the DAG's locks. From each slash of a run the
    path pattern went over the rest of it: over a minute for one that fits in an issue."""
    pattern, began = dag.path_pattern("/home/someone"), time.monotonic()
    for run in ("/", "\\", "/home/", "//home/", "/home//", "/home/someone-", "/ "):
        assert not pattern.search("see " + run * (60_000 // len(run)))
    setup()
    path = JOBS / PARENT / "issue.md"
    path.write_text(issue(scope=["see " + "/" * 25_000, "and " + "\\" * 25_000]), encoding="utf-8")
    ok("check", PARENT)
    path.write_text(issue(scope=["/c" * 12_000, "~" * 25_000]), encoding="utf-8")
    ok("check", PARENT)
    assert time.monotonic() - began < 15, time.monotonic() - began  # under 1 s on an idle machine


def test_a_long_run_in_a_comment_is_read_in_seconds():
    approved()
    s = HUB.read()
    s["issues"]["41"]["comments"] += ["<!-- factory -->" + "\n" * 60_000 + "x"] * 3
    HUB.write(s)
    began = time.monotonic()
    ok("stop", PARENT)
    assert time.monotonic() - began < 10 and "is stopped" in issues()[41]["comments"][-1]


def test_a_term_on_the_denylist_is_refused_before_the_first_issue():
    setup()
    given = approval()
    (HOME / "denylist.txt").write_text("CSV exporter\n", encoding="utf-8")
    try:
        bad("publish refused", "approve", PARENT, given)
        assert not writes() and not (DAGS / PARENT / "dag.json").exists()
    finally:
        (HOME / "denylist.txt").unlink()


def test_no_issue_is_made_by_an_engine_whose_job_cannot_split():
    """factory/bin/job has no needs-human to split move yet. Until it has, even dag_enabled opens nothing."""
    setup()
    given, standin = approval(), dag.JOB
    script = TMP / "job"
    try:
        for text, can in (('TRANSITIONS = {"needs-human": {"build"}}', False), ("X = 1", False),
                          ("TRANSITIONS = [1]", False), ("TRANSITIONS = moves()", False), ("not python (", False), (None, False),
                          ('TRANSITIONS = {"needs-human": {"build", "split"}}', True)):
            script.write_text(text or "", encoding="utf-8")
            dag.JOB = [str(script)] if text else ["job", "advance-stand-in"]  # that names no file
            assert dag.job_can_split() is can, text
            if not can:
                bad("no needs-human to split move", "approve", PARENT, given)
        dag.JOB = [sys.executable, str(BIN / "job")]
        assert isinstance(dag.job_can_split(), bool)  # the real table is one it can read
    finally:
        dag.JOB = standin
    assert not writes() and not (DAGS / PARENT / "dag.json").exists()


def test_a_lost_claim_stops_before_the_next_issue_and_before_the_start():
    real = dag.claim.heartbeat
    for at, made in (("CSV exporter", 3), ("issues/45/dependencies", 5)):
        setup()
        given = approval()

        @contextlib.contextmanager
        def lost_there(*args):
            with real(*args) as lost:
                def watch(cmd, data=None):
                    out = in_process(cmd, data)
                    if at in " ".join(cmd):
                        lost.set()
                    return out
                dag.call = watch
                yield lost
        dag.claim.heartbeat = lost_there
        try:
            bad("lost the claim", "approve", PARENT, given)
        finally:
            dag.claim.heartbeat, dag.call = real, in_process
        assert len(issues()) == made and record()["state"] == "creating", at
        assert "factory" in issues()[41]["labels"] and not issues()[42]["labels"]  # nothing has started
        ok("approve", PARENT, given)
        assert len(issues()) == 5 and released() == ["contract"]


def test_an_approval_waits_for_a_command_that_holds_the_parent():
    """`job retry` and `job feedback` hold the parent's lock while they move it."""
    setup()
    given, real = approval(), dag.job_locked
    dag.job_locked = lambda job_id: real(job_id, wait=0)
    try:
        with (JOBS / PARENT / ".lock").open("w") as f:
            proc.lock(f)
            bad(f"{PARENT} is busy", "approve", PARENT, given)
        assert not writes() and not (DAGS / PARENT / "dag.json").exists()
        ok("approve", PARENT, given)
    finally:
        dag.job_locked = real


def test_what_was_done_is_logged_after_a_crash_in_between():
    """dag.json is written before events.jsonl. A process that dies in between has done it and not said it."""
    def start():
        setup()
        return "approve", PARENT, approval()

    def merge():
        approved()
        node_job("contract", "merged")
        return ("release",)

    def finish():
        approved()
        all_merged()
        return ("release",)

    def end(command):
        half_way()
        return (command, PARENT, *([approval(command)] if command == "abandon" else []))
    real = dag.claim._log
    for kind, times, prepare in (("dag-approved", 1, start), ("dag-issue-created", 4, start), ("dag-released", 3, merge),
                                 ("dag-edge-mirrored", 4, start), ("dag-done", 1, finish),
                                 ("dag-stopped", 1, lambda: end("stop")), ("dag-abandoned", 1, lambda: end("abandon"))):
        args = prepare()

        def dies(jobs, row):
            if row.get("type") == kind and len(events(kind)) == times - 1:  # at the last one: little is left to do
                raise KeyboardInterrupt
            real(jobs, row)
        dag.claim._log = dies
        try:
            cli(*args)
            assert False, f"{kind}: it should have been killed"
        except KeyboardInterrupt:
            pass
        finally:
            dag.claim._log = real
        ok(*args)
        ok("release")
        rows = events(kind)
        assert len(rows) == times and all(r["policy_id"] and r["hsf"] and r["dag"] == PARENT for r in rows), (kind, rows)
        assert not record()["unlogged"]


@contextlib.contextmanager
def unloggable():
    """events.jsonl cannot be written, as when another program has it open on Windows."""
    def refused(jobs, row):
        raise PermissionError(13, "Permission denied", str(jobs / "events.jsonl"))
    real, dag.claim._log = dag.claim._log, refused
    try:
        yield
    finally:
        dag.claim._log = real


def test_a_stop_or_an_abandon_does_not_wait_for_the_log():
    for command, state in (("stop", "stopped"), ("abandon", "abandoned")):
        half_way()
        label(45, *QUEUED)  # by hand
        args = (command, PARENT, *([approval(command)] if command == "abandon" else []))
        assert queued() == [42, 43, 44, 45]
        with unloggable():
            for again in (args, args, ("release", PARENT)):  # it says so until it is logged
                bad("events.jsonl", *again)
                assert queued() == ([42] if command == "abandon" else [42, 43]), (command, queued())
        assert record()["state"] == state and not events(f"dag-{state}")
        ok("release", PARENT)
        [row] = events(f"dag-{state}")
        assert row["dag"] == PARENT and record()["reported"] and not record()["unlogged"]
        assert len([c for c in issues()[41]["comments"] if f"this DAG is {state}" in c]) == 1
        assert dag.read_job(PARENT)["stage"] == ("split" if command == "stop" else "needs-human")


def test_nothing_is_released_that_cannot_be_logged():
    approved()
    node_job("contract", "merged")
    d = record()
    dag.log("dag-order-violation", d, node="csv", waiting_for=[])
    dag.write(d)
    with unloggable():
        bad("events.jsonl", "release", PARENT)
        assert queued() == [42]
    ok("release", PARENT)
    assert queued() == [42, 43, 44] and len(events("dag-order-violation")) == 1


def test_a_reader_does_not_get_in_the_way_of_a_writer():
    """`dag status` takes no lock. On Windows its open file would fail the writer's replace, and the replace its read."""
    approved()
    d, said, over = record(), [], threading.Event()

    def read():
        while not over.is_set():
            try:
                said.append(dag.load(PARENT) == d)
            except dag.Refused as e:
                said.append(str(e))
    reader = threading.Thread(target=read)
    reader.start()
    try:
        for _ in range(300):
            dag.save(d)
    finally:
        over.set()
        reader.join()
    assert said and set(said) == {True}, (len(said), {s for s in said if s is not True})


def test_an_unreadable_dag_json_is_never_written_over():
    setup()
    given = approval()
    (DAGS / PARENT).mkdir(parents=True)
    path = DAGS / PARENT / "dag.json"
    node = {"issue": None, "text_sha256": None, "after": [], "owns": ["a"], "kind": "contract", "acceptance": [],
            "title": "x", "released": False, "unmirrored": [], "closed": False}
    b = {**node, "after": ["a"], "owns": ["b"], "kind": "child"}
    whole = {"version": 1, "dag": PARENT, "run": "x", "parent": {"job": PARENT, "issue": 41}, "plan_sha256": "x", "budget_usd": 45,
             "approved": {"hash": given, "at": "x", "over": None}, "creating": None, "issues": {}, "state": "creating",
             "reported": False, "strays": [], "stops": 0, "unlogged": [], "nodes": {"a": node, "b": b}}
    path.write_text(json.dumps(whole), encoding="utf-8")
    assert dag.load(PARENT) == whole  # so each of these is refused for its own fault
    for broken in ("", "{", "null", "[]", "{}", {"state": "other"}, {"dag": "x"}, {"issues": {"42": "a"}}, {"nodes": {}},
                   {"state": "running"}, {"version": 2}, {"budget_usd": 0}, {"creating": "c"}, {"approved": None},
                   {"state": "stopped"}, {"state": "stopped", "stopped": None}, {"stops": None}, {"unlogged": {}},
                   {"unlogged": ["x"]}, {"run": None}, {"version": True}, {"strays": [-1]}, "[" * 100_000, {"nodes": {"a": node, "b": {**b, "after": "a"}}},
                   {"nodes": {"a": node, "b": {**b, "after": ["c"]}}}, {"nodes": {"a": {**node, "after": ["b"]}, "b": b}},
                   {"nodes": {"a": {**node, "issue": 42}, "b": b}, "issues": {"42": "a"}},  # and no text_sha256
                   {"nodes": {"a": {**node, "issue": -4, "text_sha256": "x"}, "b": b}, "issues": {"-4": "a"}},
                   {"nodes": {"a": node, "../b": b}}, {"parent": {"job": PARENT, "issue": 0}},
                   {"nodes": {"a": {**node, "issue": 42}, "b": {**b, "issue": 42}}, "issues": {"42": "b"}}):
        text = broken if isinstance(broken, str) else json.dumps({**whole, **broken})
        path.write_text(text, encoding="utf-8")
        for args in (("approve", PARENT, given), ("approve", PARENT), ("check", PARENT), ("status",), ("release",),
                     ("stop", PARENT), ("abandon", PARENT)):
            bad("dag.json cannot be read", *args)
        assert path.read_text(encoding="utf-8") == text and not writes()


def test_a_broken_job_json_is_refused_by_name():
    approved()
    node_job("contract", "review")
    path = JOBS / JOB_OF["contract"] / "job.json"
    whole = json.loads(path.read_text(encoding="utf-8"))
    broken = ["", "{", "null", "[]", "[" * 100_000, json.dumps(whole).replace("142", "1e400"),
              *(json.dumps({**whole, **more}) for more in (
                  {"issue": float("inf")}, {"issue": 42.9}, {"issue": 42.0}, {"issue": True}, {"issue": "42"}, {"issue": "\uff14\uff12"},
                  {"issue": None}, {"issue": -42}, {"stage": None}, {"stage": ["merged"]}, {"pr": "142"}, {"pr": []}, {"cost_usd": "1.5"},
                  {"cost_usd": [1]}, {"cost_usd": float("nan")}, {"cost_usd": float("inf")}, {"cost_usd": -1},
                  {"cost_usd": True}, {"cost_usd": 10**400}))]
    for text in broken:
        path.write_text(text, encoding="utf-8")
        for args in (("status",), ("status", PARENT), ("release",)):
            bad(f"{JOB_OF['contract']}: job.json cannot be read", *args)
    assert record()["state"] == "running"
    bad(f"{JOB_OF['contract']}: job.json cannot be read", "stop", PARENT)
    assert record()["state"] == "stopped"
    path.write_text(json.dumps({k: v for k, v in whole.items() if k not in ("pr", "cost_usd")}), encoding="utf-8")
    ok("status")  # an old job may have neither


# ---- Slice 4b: the links GitHub shows, and the parent leaves the queue ------


def approved(plan=None):
    """An approved DAG of the design's four nodes, #42 to #45, as `dag approve` leaves it."""
    setup(plan)
    ok("approve", PARENT, approval())


def failing(match, skip=0, after=False):
    s = HUB.read()
    s["fail"].append({"match": match, "skip": skip, "after": after})
    HUB.write(s)


def test_the_edges_are_shown_on_github_as_blocked_by_links():
    approved()
    assert {n: i["blocked_by"] for n, i in issues().items()} == {41: [], 42: [], 43: [42], 44: [42], 45: [43, 44]}
    posts = [c for c in HUB.read()["calls"] if "POST" in c]
    path = "repos/{owner}/{repo}/issues/43/dependencies/blocked_by"
    assert ["api", "-X", "POST", path, "-F", "issue_id=9042"] in posts, posts  # the blocker's id, not its number
    assert [(r["node"], r["after"]) for r in events("dag-edge-mirrored")] == [
        ("csv", "contract"), ("pdf", "contract"), ("wire", "csv"), ("wire", "pdf")]
    assert not events("dag-edge-mirror-failed") and not any(n["unmirrored"] for n in record()["nodes"].values())


def test_a_link_that_cannot_be_written_stops_nothing():
    for deaf in (False, True):
        setup()
        given = approval()
        s = HUB.read()
        s["deaf"] = deaf  # GitHub says yes and keeps nothing
        HUB.write(s)
        if not deaf:
            failing("POST repos/{owner}/{repo}/issues/45", skip=1)
        ok("approve", PARENT, given)
        d = record()
        assert d["state"] == "running" and d["nodes"]["wire"]["unmirrored"] == (["csv", "pdf"] if deaf else ["pdf"]), d
        assert len(events("dag-edge-mirror-failed")) == (4 if deaf else 1)


def test_the_parent_leaves_the_queue():
    approved()
    d, parent = record(), issues()[41]
    assert d["state"] == "running" and parent["labels"] == ["factory:needs-human"]  # that one is job's to remove
    assert dag.read_job(PARENT)["stage"] == "split"
    [text] = parent["comments"]
    assert text.startswith("<!-- factory -->\n") and "| csv | #43 | contract |" in text and "HSF " in text
    assert "| wire | #45 | csv, pdf |" in text and parent["state"] == "open"


def test_a_start_that_failed_half_way_is_finished_by_release():
    for match in ("--remove-label", "issue comment", "issue view", "job"):
        for after in (False, True):
            setup()
            given = approval()
            if match == "job":
                JOB_FAILS.append(after)
            else:
                failing(match, after=after)
            bad("stand-in failure", "approve", PARENT, given)
            assert record()["state"] == "running" and not any(n["released"] for n in record()["nodes"].values()), match
            bad("it is running", "approve", PARENT, given)
            ok("release", PARENT)
            assert dag.read_job(PARENT)["stage"] == "split" and "factory" not in issues()[41]["labels"], match
            assert len(issues()[41]["comments"]) == 1 and len(issues()) == 5, (match, after)


def test_a_parent_that_went_elsewhere_stops_the_dag():
    setup()
    given = approval()
    failing("--remove-label")
    bad("stand-in failure", "approve", PARENT, given)
    write_job(PARENT, 41, "rejected")
    assert "is in rejected, not split" in ok("release", PARENT)
    assert record()["state"] == "stopped" and not any(n["released"] for n in record()["nodes"].values())


# ---- Slice 5: a node is released when all it comes after has merged ---------

QUEUED = {"factory", "ready-for-agent"}
JOB_OF = {"contract": "015-contract", "csv": "016-csv", "pdf": "017-pdf", "wire": "018-wire"}


def node_job(node, stage, **more):
    """The job `job create` would make for a node's issue."""
    n = numbers()[node]
    write_job(JOB_OF[node], n, stage, **{"dag": {"id": PARENT, "node": node}, "pr": 100 + n, **more})


def released():
    """The released nodes, which dag.json and the labels on GitHub must agree on."""
    d = record()
    seen = [i for i, n in d["nodes"].items() if n["released"]]
    assert seen == [i for i, n in d["nodes"].items() if set(issues()[n["issue"]]["labels"]) == QUEUED], (seen, issues())
    return seen


def test_only_the_contract_is_released_at_first():
    approved()
    assert released() == ["contract"] and [r["node"] for r in events("dag-released")] == ["contract"]
    before = len(writes())
    ok("release", PARENT)
    ok("release")
    assert len(writes()) == before and len(events("dag-released")) == 1  # a second call changes nothing


def test_a_node_waits_for_every_node_it_comes_after_to_have_merged():
    approved()
    for stage in ("intake", "review", "needs-human", "merging"):
        node_job("contract", stage)
        ok("release")
        assert released() == ["contract"], stage
    node_job("contract", "merged")
    ok("release")
    assert released() == ["contract", "csv", "pdf"]
    node_job("csv", "merged")
    ok("release")
    assert "wire" not in released()
    node_job("pdf", "merged")
    ok("release")
    assert released() == ["contract", "csv", "pdf", "wire"]


def test_nothing_on_github_and_no_other_job_counts_as_merged():
    approved()
    s = HUB.read()
    s["issues"]["42"].update(state="closed", reason="completed")  # closed by hand
    s["issues"]["43"]["blocked_by"] = []  # and its link taken off
    HUB.write(s)
    ok("release")
    assert not record()["nodes"]["csv"]["released"]
    for more in ({"dag": None}, {"dag": {"id": "013-other", "node": "contract"}}, {"dag": {"id": PARENT, "node": "csv"}}):
        node_job("contract", "merged", **more)
        ok("release")
        assert record()["state"] == "running" and not record()["nodes"]["csv"]["released"], more
    write_job(JOB_OF["contract"], 99, "merged", dag={"id": PARENT, "node": "contract"}, pr=7)  # not the node's issue
    ok("release")
    assert record()["state"] == "running" and not record()["nodes"]["csv"]["released"]


def test_a_label_the_parent_carries_for_a_person_goes_to_every_node():
    setup()
    s = HUB.read()
    s["issues"]["41"]["labels"].append("human-merge")
    HUB.write(s)
    ok("approve", PARENT, approval())
    assert set(issues()[42]["labels"]) == {*QUEUED, "human-merge"}


def test_nothing_is_released_while_dags_are_off():
    approved()
    node_job("contract", "merged")
    dag.CENTRAL["dag_enabled"] = False
    assert "dag_enabled" in ok("release")
    assert released() == ["contract"]
    dag.CENTRAL["dag_enabled"] = True
    ok("release")
    assert released() == ["contract", "csv", "pdf"]


def test_one_bad_dag_does_not_hold_up_the_others():
    approved()
    node_job("contract", "merged")
    (DAGS / "001-broken").mkdir()
    (DAGS / "001-broken" / "dag.json").write_text("{", encoding="utf-8")
    bad("001-broken", "release")
    assert released() == ["contract", "csv", "pdf"]
    for name in ("nobody", "../jobs", ""):
        bad("no DAG", "release", name)
        assert not (DAGS / "nobody").exists()


def test_a_release_that_died_half_way_is_finished():
    approved()
    node_job("contract", "merged")
    failing("issue edit 44", after=True)  # GitHub labelled it; dag.json does not know
    bad("stand-in failure", "release")
    assert record()["nodes"]["csv"]["released"] and not record()["nodes"]["pdf"]["released"]
    ok("release")
    assert released() == ["contract", "csv", "pdf"] and len(events("dag-released")) == 3


def test_the_newest_job_of_a_node_counts_whatever_its_number():
    for old, new in (("099-contract", "100-contract"), ("999-contract", "1000-contract"), ("9999-a", "10000-b")):
        approved()
        for job_id, stage in ((old, "rejected"), (new, "merged")):
            write_job(job_id, 42, stage, dag={"id": PARENT, "node": "contract"}, pr=70)
        ok("on-merged", new)
        assert record()["state"] == "running" and released() == ["contract", "csv", "pdf"], new
        write_job(new, 42, "rejected", dag={"id": PARENT, "node": "contract"}, pr=70)
        write_job(old, 42, "merged", dag={"id": PARENT, "node": "contract"}, pr=70)
        assert "the job of node contract was rejected" in ok("release"), new


# ---- Slice 8, the dag half: what `job` calls when a node ends --------------


def test_a_merged_node_closes_its_issue_and_releases_what_comes_after():
    approved()
    node_job("contract", "merged")
    ok("on-merged", JOB_OF["contract"])
    done = issues()[42]
    assert (done["state"], done["reason"]) == ("closed", "completed")  # `Closes #n` does nothing on another base
    assert record()["nodes"]["csv"]["released"] and record()["nodes"]["pdf"]["released"]
    assert issues()[41]["state"] == "open"
    before = len(writes())
    ok("on-merged", JOB_OF["contract"])
    assert len(writes()) == before


def test_an_issue_that_cannot_be_closed_holds_up_nothing():
    approved()
    node_job("contract", "merged")
    failing("issue close 42")
    ok("on-merged", JOB_OF["contract"])
    assert record()["nodes"]["csv"]["released"] and issues()[42]["state"] == "open"
    ok("release")
    assert issues()[42]["state"] == "closed"  # the next call tries again


def test_a_rejected_node_stops_the_dag():
    approved()
    node_job("contract", "merged")
    ok("on-merged", JOB_OF["contract"])
    node_job("csv", "rejected")
    out = ok("on-rejected", JOB_OF["csv"])
    d = record()
    assert d["state"] == "stopped" and "csv" in d["stopped"] and "csv" in out
    assert not set(issues()[44]["labels"]) & QUEUED and not d["nodes"]["pdf"]["released"]  # no job had started on it
    assert "stopped" in issues()[41]["comments"][-1] and len(events("dag-stopped")) == 1
    node_job("pdf", "merged")
    before = len(writes())
    ok("on-merged", JOB_OF["pdf"])
    ok("on-rejected", JOB_OF["csv"])
    ok("release")
    assert len(writes()) == before and not d["nodes"]["wire"]["released"]


def test_a_merge_out_of_order_is_logged_and_stops_the_dag():
    approved()
    node_job("contract", "needs-human")
    node_job("csv", "merged")  # made by hand, or forced
    ok("on-merged", JOB_OF["csv"])
    [row] = events("dag-order-violation")
    assert (row["node"], row["waiting_for"]) == ("csv", ["contract"])
    assert record()["state"] == "stopped" and not record()["nodes"]["pdf"]["released"]


def test_a_call_from_job_never_waits_for_the_parents_job():
    """`job` calls on-merged while it holds job locks, the parent's perhaps, so on-merged may not ask `job` to move
    the parent: each would wait for the other."""
    setup()
    given = approval()
    failing("--remove-label")
    bad("stand-in failure", "approve", PARENT, given)
    node_job("contract", "merged")
    JOB_FAILS.append(False)
    ok("on-merged", JOB_OF["contract"])
    assert JOB_FAILS and dag.read_job(PARENT)["stage"] == "needs-human" and not record()["nodes"]["csv"]["released"]
    JOB_FAILS.clear()
    ok("release")
    assert record()["nodes"]["csv"]["released"] and not issues()[42]["labels"]  # what has a job is not queued again


def test_only_a_nodes_job_can_report():
    approved()
    write_job("020-other", 70, "merged")
    for command in ("on-merged", "on-rejected"):
        bad("not a node", command, "020-other")
        bad("no job", command, "nobody")


# ---- Slice 10: finish and status --------------------------------------------


def all_merged(but=()):
    for node in record()["nodes"]:
        if node not in but:
            node_job(node, "merged")


def closing_comments():
    return [c for c in issues()[41]["comments"] if "All 4 issues" in c or "All 3 issues" in c]


def test_the_last_merge_finishes_the_dag():
    approved()
    all_merged(but=["wire"])
    ok("release")
    assert record()["state"] == "running" and issues()[41]["state"] == "open"
    node_job("wire", "merged")
    ok("on-merged", JOB_OF["wire"])
    parent = issues()[41]
    assert record()["state"] == "done" and (parent["state"], parent["reason"]) == ("closed", "completed")
    [text] = closing_comments()
    assert "| csv | #43 | #143 |" in text and all(i["state"] == "closed" for i in issues().values())
    before = len(writes())
    ok("on-merged", JOB_OF["csv"])
    ok("release")
    assert len(writes()) == before and len(events("dag-done")) == 1


def test_a_finish_that_died_half_way_is_completed_once():
    for match, after in (("issue comment 41", False), ("issue comment 41", True), ("issue close 41", False),
                         ("issue close 41", True), ("issue close 45", False)):
        approved()
        all_merged()
        failing(match, after=after)
        assert "stand-in failure" in cli("release")[1]
        assert record()["state"] == "done"  # written before anything is said
        ok("release")
        assert len(closing_comments()) == 1 and all(i["state"] == "closed" for i in issues().values()), (match, after)
        assert len(events("dag-done")) == 1


def test_two_processes_that_merge_the_last_two_nodes_finish_it_once():
    plan = sample()
    plan["nodes"].pop()
    plan["nodes"][-1]["acceptance"] = ["AC-4", "AC-5"]
    approved(plan)
    all_merged()
    both = [subprocess.Popen([sys.executable, "-X", "utf8", str(BIN / "dag"), "on-merged", JOB_OF[n]],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for n in ("csv", "pdf")]
    said = [p.communicate(timeout=100)[0].decode() for p in both]
    assert [p.returncode for p in both] == [0, 0], ([p.returncode for p in both], said)
    assert record()["state"] == "done" and len(closing_comments()) == 1 and issues()[41]["state"] == "closed", said
    assert len(events("dag-done")) == 1
    assert sum(c[:3] == ["issue", "close", "41"] for c in HUB.read()["calls"]) == 1


def test_status_shows_where_each_node_is_and_writes_nothing():
    approved()
    node_job("contract", "merged")
    ok("release")
    node_job("csv", "review", cost_usd=2.25)
    d = record()
    d["nodes"]["wire"]["unmirrored"] = ["pdf"]
    dag.save(d)
    path = DAGS / PARENT / "dag.json"
    before = path.read_bytes(), path.stat().st_mtime_ns, len(HUB.read()["calls"]), len(events())
    with (DAGS / PARENT / "dag.lock").open("w") as f:  # and it waits for nobody
        proc.lock(f)
        out = ok("status", PARENT)
        assert ok("status") == out
    assert before == (path.read_bytes(), path.stat().st_mtime_ns, len(HUB.read()["calls"]), len(events()))
    lines = {line.split()[0]: line for line in out.splitlines()}
    assert "running" in out and "#41" in out and "split" in out and "$3.75 of $45" in out, out
    assert "#42" in lines["contract"] and "merged" in lines["contract"] and "PR #142" in lines["contract"]
    assert "review" in lines["csv"] and "queued" in lines["pdf"]
    assert "waiting for csv, pdf" in lines["wire"] and "no blocked_by link to pdf" in lines["wire"], out


def test_status_says_what_it_cannot_read():
    setup()
    assert "no DAGs" in ok("status")
    approved()
    (DAGS / "001-broken").mkdir()
    (DAGS / "001-broken" / "dag.json").write_text("{", encoding="utf-8")
    out = bad("001-broken: dag.json cannot be read", "status")
    assert f"{PARENT}: running" in out
    bad("no DAG", "status", "nobody")


# ---- Slice 11: stop, resume and abandon -------------------------------------


def half_way():
    """A running DAG: the contract merged, csv under review, pdf released and not started, wire waiting."""
    approved()
    node_job("contract", "merged")
    ok("release")
    node_job("csv", "review")


def test_stop_takes_back_only_what_has_not_started():
    half_way()
    ok("stop", PARENT)
    d = record()
    assert d["state"] == "stopped" and [i for i, n in d["nodes"].items() if n["released"]] == ["contract", "csv"]
    assert set(issues()[43]["labels"]) == QUEUED and not issues()[44]["labels"] and issues()[44]["state"] == "open"
    assert "is stopped" in issues()[41]["comments"][-1]
    before = len(writes())
    ok("stop", PARENT)
    ok("release")
    node_job("csv", "merged")
    ok("on-merged", JOB_OF["csv"])
    assert len(writes()) == before and len(events("dag-stopped")) == 1 and not record()["nodes"]["wire"]["released"]
    bad("no DAG", "stop", "nobody")


def test_stop_works_when_little_else_does():
    half_way()
    dag.CENTRAL["dag_enabled"] = False
    (JOBS / JOB_OF["csv"] / "job.json").write_text("{", encoding="utf-8")
    bad("job.json cannot be read", "stop", PARENT)
    assert record()["state"] == "stopped"  # said first, whatever comes after
    node_job("csv", "review")
    ok("stop", PARENT)
    assert not issues()[44]["labels"] and "is stopped" in issues()[41]["comments"][-1]
    node_job("csv", "merged")  # after the stop, so nothing has closed its issue yet
    ok("abandon", PARENT, approval("abandon"))
    assert issues()[43]["reason"] == "completed" and issues()[44]["reason"] == "not planned"
    given, _ = crashed_before("PDF exporter")
    ok("stop", PARENT)
    assert record()["state"] == "stopped" and record()["creating"] is None
    bad("is not what approval", "approve", PARENT, given)


def label(number, *names):
    s = HUB.read()
    s["issues"][str(number)]["labels"] += names
    HUB.write(s)


def queued():
    """The nodes' issues that still carry a label the factory works on."""
    return [n for n, i in issues().items() if n != 41 and set(i["labels"]) & QUEUED]


def test_a_stop_takes_back_labels_dag_json_does_not_know_of():
    approved()
    node_job("contract", "merged")
    failing("issue edit 44", after=True)  # labelled, and the release died before it was written down
    bad("stand-in failure", "release")
    assert queued() == [42, 43, 44] and not record()["nodes"]["pdf"]["released"]
    ok("stop", PARENT)
    ok("release")
    assert queued() == [42] and record()["reported"]  # that one has a job
    half_way()
    label(45, *QUEUED)  # by hand
    node_job("csv", "rejected")
    ok("on-rejected", JOB_OF["csv"])
    assert queued() == [42, 43] and record()["state"] == "stopped"


def test_a_stop_that_died_does_not_strand_a_node_of_a_dag_that_goes_on():
    half_way()
    failing("issue edit 44 --remove-label", after=True)  # unlabelled, and dag.json still says it is released
    bad("stand-in failure", "stop", PARENT)
    assert record()["nodes"]["pdf"]["released"] and not record()["reported"] and queued() == [42, 43]
    given = approval()
    failing("issue edit 44 --remove-label")
    bad("stand-in failure", "approve", PARENT, given)
    ok("approve", PARENT, given)  # the same approval goes on with it
    assert record()["state"] == "running" and released() == ["contract", "csv", "pdf"]
    ok("stop", PARENT)
    label(45, *QUEUED)  # by hand, while it is stopped
    ok("approve", PARENT, approval())
    assert released() == ["contract", "csv", "pdf"]


def test_every_stop_is_said_on_the_parent_issue():
    half_way()
    said = lambda: [c for c in issues()[41]["comments"] if "this DAG is stopped" in c]
    for stops in (1, 2, 3):
        ok("stop", PARENT)
        ok("stop", PARENT)
        ok("release")
        assert len(said()) == stops and said()[-1] == issues()[41]["comments"][-1], stops
        ok("approve", PARENT, approval())
    ok("stop", PARENT)
    ok("abandon", PARENT, approval("abandon"))
    shutil.move(DAGS / PARENT, TMP / "aside")  # and so is what becomes of another DAG of the same parent
    try:
        ok("approve", PARENT, approval())
        ok("stop", PARENT)
        assert len(said()) == 5
        ok("abandon", PARENT, approval("abandon"))
        assert len([c for c in issues()[41]["comments"] if "this DAG is abandoned" in c]) == 2
    finally:
        shutil.rmtree(TMP / "aside")


def test_a_second_dag_that_made_no_issue_is_said_on_the_parent_too():
    said = lambda what: len([c for c in issues()[41]["comments"] if f"this DAG is {what}" in c])
    setup()
    try:
        for dags in (1, 2):
            given = approval()
            failing("issue create")
            bad("stand-in failure", "approve", PARENT, given)
            for _ in "twice":
                ok("stop", PARENT)
            assert not record()["issues"] and said("stopped") == dags
            given = approval("abandon")
            for _ in "twice":
                ok("abandon", PARENT, given)
            assert said("abandoned") == dags
            shutil.move(DAGS / PARENT, TMP / f"aside{dags}")
    finally:
        for dags in (1, 2):
            shutil.rmtree(TMP / f"aside{dags}", ignore_errors=True)


def test_an_issue_gh_cannot_edit_keeps_no_other_in_the_queue():
    """An issue that was deleted or moved away. The command goes on to fail, and says which one it is."""
    for command in ("stop", "abandon"):
        half_way()
        (JOBS / JOB_OF["csv"] / "job.json").unlink()
        label(45, *QUEUED)  # by hand
        args = (command, PARENT, *([approval(command)] if command == "abandon" else []))
        real = dag.call

        def gone(cmd, data=None):
            if cmd[len(dag.GH):][:3] == ["issue", "edit", "43"]:
                raise dag.Refused("gh: could not resolve #43 to an issue")
            return real(cmd, data)
        dag.call = gone
        try:
            for _ in "twice":
                bad("could not resolve #43", *args)
                assert queued() == [42, 43], (command, queued())
                assert len(events("dag-stopped") + events("dag-abandoned")) == 1
            assert command == "stop" or [issues()[n]["state"] for n in (43, 44, 45)] == ["open", "closed", "closed"]
            assert not record()["reported"] and dag.read_job(PARENT)["stage"] == "split"  # not finished while one is open
        finally:
            dag.call = real
        ok("release")
        assert queued() == [42] and record()["reported"]


def test_an_answer_of_gh_that_has_another_shape_is_refused():
    odd = ("null", "[]", "{}", "7", '"x"', "[" * 100_000, "{")
    views = [*odd, *(json.dumps({k: v for k in ("comments", "labels")}) for v in (
        None, {}, 7, [{}], [None], [{"body": None, "name": None}], [{"body": 1, "name": ["x"]}], "ab"))]
    rows = [*odd, '{"number": 5}', *(json.dumps({"number": 60, "title": "x", "body": "x", "user": "operator", "pull": False, **more})
                                     for more in ({"number": "60"}, {"number": -1}, {"title": None}, {"body": 7}, {"user": []},
                                                  {"pull": None}))]

    def answers(match, text, *args):
        real = dag.call
        dag.call = lambda cmd, data=None: text if match in " ".join(cmd) else real(cmd, data)
        try:
            return bad("gh did not list", *args)
        finally:
            dag.call = real
    for text in views:
        approved()
        node_job("contract", "merged")
        answers("--json labels", text, "on-merged", JOB_OF["contract"])
        assert queued() == [42], text
        answers("--json comments", text, "stop", PARENT)
        assert record()["state"] == "stopped" and not record()["reported"], text
    for text in rows:
        setup()
        answers("issues?state=open", text, "approve", PARENT, approval())
        assert not [c for c in writes() if c[:2] == ["issue", "create"]], text
    real, dag.call = dag.call, lambda cmd, data=None: "null\n"
    dag.operator.cache_clear()
    try:
        bad("whose account", "approve", PARENT, approval())
    finally:
        dag.call = real
    HUB.add(70, "x", None)  # an issue with no text at all is a whole answer
    ok("approve", PARENT, approval())


def test_a_resume_finishes_a_dag_whose_last_node_merged_meanwhile():
    half_way()
    for node in ("csv", "pdf"):
        node_job(node, "merged")
    ok("release")
    node_job("wire", "review")
    ok("stop", PARENT)
    node_job("wire", "merged")
    ok("approve", PARENT, approval())
    assert record()["state"] == "done" and issues()[41]["state"] == "closed" and len(closing_comments()) == 1


def test_a_resume_is_refused_when_an_open_issue_says_something_else():
    half_way()
    ok("stop", PARENT)
    given = approval()
    path = JOBS / PARENT / "issue.md"
    path.write_text(issue(["Types are exported", "The stubs exist", "CSV has a `Header` row", "PDF opens", "e"]), encoding="utf-8")
    out = bad("#45 was opened for wire with another text", "check", PARENT)  # nobody would write #45 again
    assert "To open these issues" not in out
    bad("#45 was opened for wire with another text", "approve", PARENT, given)
    assert record()["state"] == "stopped"
    path.write_text(issue(), encoding="utf-8")
    ok("approve", PARENT, given)
    crashed_before("PDF exporter")  # but an issue that is not there yet takes the text that is approved now
    ok("stop", PARENT)
    path.write_text(issue(["Types are exported", "The stubs exist", "CSV has a `Header` row", "PDF opens well", "e"]),
                    encoding="utf-8")
    ok("approve", PARENT, approval())
    assert "PDF opens well" in issues()[44]["body"] and record()["state"] == "running"


def test_a_stopped_dag_goes_on_only_with_a_fresh_approval():
    setup()
    first = approval()
    ok("approve", PARENT, first)
    node_job("contract", "merged")
    ok("release")
    node_job("csv", "review")
    ok("stop", PARENT)
    bad("is not what approval", "approve", PARENT, first)
    out = ok("check", PARENT)
    assert "This DAG is stopped" in out and "contract #42" in out
    second = approval()
    assert second != first
    ok("approve", PARENT, second)
    d = record()
    assert d["state"] == "running" and released() == ["contract", "csv", "pdf"] and len(issues()) == 5
    assert "stopped" not in d and dag.read_job(PARENT)["stage"] == "split"
    bad("it is running", "approve", PARENT, second)
    ok("stop", PARENT)
    for old in (first, second):
        bad("is not what approval", "approve", PARENT, old)
    third = approval()
    d = record()
    d["nodes"]["wire"]["owns"] = ["elsewhere/**"]  # what is approved is dag.json as it was shown
    dag.save(d)
    bad("is not what approval", "approve", PARENT, third)


def test_a_resume_that_was_killed_goes_on_with_the_same_approval():
    half_way()
    ok("stop", PARENT)
    given = approval()
    KILL.append("issues/43/dependencies")
    try:
        cli("approve", PARENT, given)
        assert False, "it should have been killed"
    except KeyboardInterrupt:
        pass
    assert record()["state"] == "creating" and dag.read_job(PARENT)["stage"] == "split"
    ok("approve", PARENT, given)
    assert record()["state"] == "running" and released() == ["contract", "csv", "pdf"] and len(issues()) == 5


def test_a_dag_stopped_by_a_double_issue_goes_on_once_one_is_closed():
    given, pdf = crashed_before("PDF exporter")
    for number in (60, 61):
        HUB.add(number, pdf["title"], pdf["body"])
    bad("#60, #61", "approve", PARENT, given)
    bad("#60, #61", "approve", PARENT, approval())  # still two
    s = HUB.read()
    s["issues"]["60"]["state"] = "closed"
    HUB.write(s)
    ok("approve", PARENT, approval())
    assert numbers()["pdf"] == 61 and record()["state"] == "running" and released() == ["contract"]


def test_a_dag_that_cannot_go_on_is_not_resumed():
    half_way()
    node_job("csv", "rejected")
    ok("on-rejected", JOB_OF["csv"])
    bad("the job of node csv was rejected", "approve", PARENT)
    bad("the job of node csv was rejected", "approve", PARENT, "0" * 16)
    half_way()
    ok("stop", PARENT)
    write_plan({**sample(), "nodes": sample()["nodes"][::-1]})  # one DAG has one plan
    bad("plan.json is not what approval", "approve", PARENT)


def test_abandon_closes_what_has_not_merged_and_frees_the_parent():
    half_way()
    shown = ok("abandon", PARENT)
    assert "#43" in shown and "#44" in shown and "#45" in shown and "#42" not in shown and JOB_OF["csv"] in shown
    assert record()["state"] == "running" and issues()[43]["state"] == "open"
    given = approval("abandon")
    node_job("pdf", "intake")
    node_job("pdf", "merged")
    bad("is not what approval", "abandon", PARENT, given)  # pdf's issue would have been closed as not planned
    shutil.rmtree(JOBS / JOB_OF["pdf"])
    d = record()
    dag.save({**d, "budget_usd": 46})  # the approval is for dag.json as it was shown, not for the list of issues alone
    bad("is not what approval", "abandon", PARENT, given)
    dag.save(d)
    ok("abandon", PARENT, given)
    d, hub = record(), issues()
    assert d["state"] == "abandoned" and len(events("dag-abandoned")) == 1
    assert (hub[42]["state"], hub[42]["reason"]) == ("closed", "completed") and len(hub[42]["comments"]) == 0
    for n in (43, 44, 45):
        assert (hub[n]["state"], hub[n]["reason"]) == ("closed", "not planned") and not hub[n]["labels"], hub[n]
        assert "#41" in hub[n]["comments"][-1]
    assert dag.read_job(PARENT)["stage"] == "needs-human" and hub[41]["state"] == "open"
    assert "abandoned" in hub[41]["comments"][-1]
    before = len(writes())
    ok("release")
    ok("abandon", PARENT, given)
    assert len(writes()) == before
    bad("it is abandoned", "approve", PARENT, given)
    bad("abandoned", "stop", PARENT)


def test_an_abandoned_dag_is_moved_out_of_the_way_for_a_new_plan():
    half_way()
    ok("abandon", PARENT, approval("abandon"))
    assert f"move {DAGS / PARENT} out of {DAGS}" in bad("it is abandoned", "approve", PARENT)
    old = DAGS / f"{PARENT}.old"
    (DAGS / PARENT).rename(old)
    for command in ("release", "status"):  # renamed is not moved: nothing passes over a DAG in silence
        out = bad(f"{PARENT}.old: this folder holds the DAG {PARENT}", command)
        assert f"out of {DAGS}" in out and "whole copy" not in out, out
    shutil.move(old, TMP / "aside")
    try:
        ok("release")
        ok("approve", PARENT, approval())
        assert record()["state"] == "running" and numbers()["contract"] == 46
    finally:
        shutil.rmtree(TMP / "aside")


def test_an_abandon_that_died_half_way_is_finished():
    for match, skip in (("issue edit 44", 0), ("issue comment 44", 0), ("issue close 44", 0), ("issue comment 41", 0),
                        ("job", 0)):
        half_way()
        given = approval("abandon")
        if match == "job":
            JOB_FAILS.append(False)
        else:
            failing(match, skip)
        bad("stand-in failure", "abandon", PARENT, given)
        assert record()["state"] == "abandoned", match
        ok("release")
        assert all(issues()[n]["state"] == "closed" for n in (43, 44, 45)), match
        assert all(len(issues()[n]["comments"]) == 1 for n in (43, 44, 45)), match
        assert dag.read_job(PARENT)["stage"] == "needs-human" and len(events("dag-abandoned")) == 1, match


def test_abandon_also_closes_the_issues_dag_json_does_not_know():
    given, pdf = crashed_before("PDF exporter")
    for number in (60, 61):
        HUB.add(number, pdf["title"], pdf["body"])
    HUB.add(62, pdf["title"], pdf["body"], user="attacker")
    bad("#60, #61", "approve", PARENT, given)
    shown = ok("abandon", PARENT)
    assert "#60" in shown and "#61" in shown and "#62" not in shown
    ok("abandon", PARENT, approval("abandon"))
    assert [n for n, i in issues().items() if i["state"] == "open"] == [41, 62]
    assert dag.read_job(PARENT)["stage"] == "needs-human"  # where it still was


def test_a_done_dag_is_neither_stopped_nor_abandoned():
    approved()
    all_merged()
    ok("release")
    before = len(writes())
    bad("it is done", "stop", PARENT)
    bad("it is done", "abandon", PARENT)
    bad("it is done", "abandon", PARENT, "0" * 16)
    assert len(writes()) == before and record()["state"] == "done"


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print("ok", name, flush=True)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
