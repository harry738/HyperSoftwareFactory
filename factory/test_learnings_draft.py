"""Project learnings (RM-065) after `extract`: the learner's folder and budget, its draft, the operator's accept, reject
and restore by hash, and the text one stage would get. The learner itself is a stand-in function: no model runs.

Run from anywhere: python factory/test_learnings_draft.py
Needs no git, Docker, network, gh or model.
"""

import json
import re
import threading
from datetime import datetime

from test_learnings import CODE, HEAD, HOME, SOURCES, WEEK, WHY, entry, learnings, link, project, put

proc = learnings.proc


def layout(name, **conf):
    """A new project's paths, as proc.layout() gives them, with learnings on."""
    jobs = project(name, **conf)
    return {"config": HOME / "projects" / name / "config.json", "jobs": jobs}


def refused(call, *args):
    """What the ValueError or OSError that call(*args) must raise says."""
    try:
        got = call(*args)
    except (ValueError, OSError) as e:
        return str(e) or type(e).__name__
    raise AssertionError(f"not refused: {args} gave {got!r}")


# ---- the learner's folder and budget (slice 7) -----------------------------------------------------------------


def test_a_draft_may_spend_a_dollar_or_what_the_project_says_up_to_a_jobs_budget():
    budget = lambda own=None, job=15, central=None: learnings.budget(
        central or {}, {"job_budget_usd": job, "learnings": {"enabled": True, **({} if own is None else {"budget_usd": own})}})
    assert budget() == 1 and budget(0.25) == 0.25 and budget(15) == 15
    assert budget(job=0.5) == 0.5, "the default gives way to a lower ceiling"
    assert budget(central={"job_budget_usd": 0.4}) == 0.4 == budget(central={"learnings": {"budget_usd": 0.4}})
    assert learnings.budget({}, {"learnings": {"enabled": True, "budget_usd": 3}}) == 3, "no ceiling set anywhere"
    for own, job, central, says in (
            (15.01, 15, None, "learnings.budget_usd: 15.01 is above the project's job_budget_usd of 15"),
            (2, 15, {"job_budget_usd": 1.5}, "is above the central job_budget_usd of 1.5"),
            (2, 15, {"learnings": {"budget_usd": 1}}, "is above the central learnings.budget_usd of 1"),
            (0, 15, None, "learnings.budget_usd: give it as a positive number"),
            (-1, 15, None, "learnings.budget_usd: give it as a positive number"),
            (True, 15, None, "learnings.budget_usd: give it as a positive number"),
            ("1", 15, None, "learnings.budget_usd: give it as a positive number"),
            (float("nan"), 15, None, "learnings.budget_usd: give it as a positive number"),
            (float("inf"), 15, None, "learnings.budget_usd: give it as a positive number"),
            (1, 0, None, "the project's job_budget_usd: give it as a positive number"),
            (1, 15, {"job_budget_usd": None}, "the central job_budget_usd: give it as a positive number"),
            (1, 15, {"learnings": {"budget_usd": "9"}}, "the central learnings.budget_usd: give it as a positive number"),
            (1, 15, {"learnings": 5}, "the central learnings")):
        assert says in (got := refused(budget, own, job, central)), (own, job, central, got)
    none = {"learnings": {"enabled": True, "budget_usd": None}}
    assert "positive number" in refused(learnings.budget, {}, none), "null is not the same as leaving it out"


def test_the_learner_has_its_own_folder_outside_the_jobs():
    at = layout("area")
    work = at["jobs"].parent
    folder = learnings.learner_folder(work, WEEK, {"sources.md": b"a\r\nb", "learnings.md": None})
    assert folder == work / "learner" / WEEK and at["jobs"] not in folder.parents
    assert (folder / "inputs" / "sources.md").read_bytes() == b"a\r\nb", "copied byte for byte"
    assert sorted(p.name for p in folder.rglob("*")) == ["inputs", "out", "sessions", "sources.md"]
    # a second draft of the week: nothing the last one read or left is taken for this one's, and its record stays
    put(folder / "out" / "learnings.proposed.md", "last time's")
    put(folder / "inputs" / "learnings.md", "gone since")
    put(folder / "usage.jsonl", '{"cost_usd": 0.4}\n')
    put(folder / "sessions" / "s.jsonl", "x")
    assert learnings.learner_folder(work, WEEK, {"sources.md": b"new"}) == folder
    assert sorted(p.name for p in folder.rglob("*")) == ["inputs", "out", "s.jsonl", "sessions", "sources.md", "usage.jsonl"]
    assert (folder / "usage.jsonl").read_text() == '{"cost_usd": 0.4}\n', "what it spent still counts"


def test_a_week_that_is_no_week_or_a_link_in_the_way_makes_no_folder():
    work = layout("area-bad")["jobs"].parent
    for week in ("../jobs", "2026-W49/../../jobs", "2026-W54", "", "..", "2026-W49\n"):
        assert "week" in refused(learnings.learner_folder, work, week, {}).lower(), week
    assert not (work / "learner").exists()
    outside = HOME / "outside-learner"
    put(outside / "keep.md", "not the learner's")
    (work / "learner" / WEEK).mkdir(parents=True)
    if not link(outside, work / "learner" / WEEK / "out", folder=True):
        print("skip: this OS cannot make a link")
        return
    try:
        folder = learnings.learner_folder(work, WEEK, {})
    except OSError:
        pass  # Linux: proc.remove_tree leaves a link alone, and the folder is refused
    else:
        assert not learnings.archive._link(folder / "out") and list((folder / "out").iterdir()) == []
    assert (outside / "keep.md").read_text() == "not the learner's", "never through the link"


# ---- the learner and its draft (slice 8) -----------------------------------------------------------------------

GOOD = HEAD + entry(1)


def ready(name, current=None, sources=SOURCES, **conf):
    """A project whose week has sources, with this learnings.md."""
    at = layout(name, **conf)
    if sources is not None:
        put(store(at) / f"sources-{WEEK}.md", sources)
    if current is not None:
        put(live(at), current)
    return at


def store(at):
    return at["jobs"].parent / "learnings"


def live(at):
    return at["config"].parent / "learnings.md"


def leaves(text, done=True, calls=None):
    """A stand-in for the learner's stage that leaves this draft (None: no file)."""
    def model(folder, usd):
        if calls is not None:
            calls.append((folder, usd))
        if text is not None:
            put(folder / "out" / "learnings.proposed.md", text)
        return done
    return model


def never(folder, usd):
    raise AssertionError("the learner ran")


def proposed(at):
    path = store(at) / "proposed.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def events(at):
    path = at["jobs"] / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def files(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_a_valid_draft_is_put_up_for_the_operator_and_nothing_else_changes():
    current, calls = HEAD + entry(1), []
    at = ready("good", current, budget_usd=0.5)
    draft = current + entry(2, "Lock before you read", "builder", WHY)
    assert learnings.draft(at, WEEK, leaves(draft, calls=calls)) == ""
    folder = at["jobs"].parent / "learner" / WEEK
    assert calls == [(folder, 0.5)]
    assert files(folder / "inputs") == {"learnings.md": current.encode(), "sources.md": SOURCES.encode()}
    row = proposed(at)
    made = row.pop("made_at")
    assert datetime.strptime(made, "%Y-%m-%dT%H:%M:%SZ"), made
    sha = learnings.digest(draft.encode())
    assert row == {"week": WEEK, "sha256": sha, "sources_sha256": learnings.digest(SOURCES.encode()),
                   "draft_path": f"drafts/{sha}.md", "current_sha256": learnings.digest(current.encode()),
                   "hsf": proc.hsf(), "agent_sha256": proc.file_sha256(proc.AGENTS / "learner.md")}, row
    assert (store(at) / row["draft_path"]).read_bytes() == draft.encode()
    assert live(at).read_bytes() == current.encode() and events(at) == [], "only the operator changes learnings.md"

    first = ready("good-first")
    assert learnings.draft(first, WEEK, leaves(GOOD)) == "" and proposed(first)["current_sha256"] is None
    assert not live(first).exists()


def test_each_draft_that_is_refused_logs_why_and_proposes_nothing():
    two = HEAD + entry(1) + entry(2)
    gone = "\n## Removed\n\n- L-2: merged\n"
    cases = {  # what the learner leaves -> what the row says; one for each rule of the validator, and what is no draft
        "the learner did not finish": [(GOOD, False), (GOOD, None), (GOOD, "ok"), (GOOD, 1)],
        "left no learnings.proposed.md": [(None, True), ("x" * 1_000_001, True)],
        "is not UTF-8": [(GOOD.encode() + b"\xff", True)],
        "changes nothing": [(two, True)],
        "over 12288 bytes": [(GOOD + "x" * 12_288, True)],
        "20 entries": [(HEAD + "".join(entry(n, cite=CODE, text="x") for n in range(1, 22)), True)],
        "does not start with": [("# Notes\n", True), ("", True)],
        "names no such agent": [(HEAD + entry(1, to="wizard") + gone, True)],
        "cites what is not in": [(HEAD + entry(1, cite="source: 404-gone/spec.md") + gone, True)],
        "a fenced code block": [(HEAD + entry(1, text="```\nx\n```") + gone, True)],
        "a URL": [(HEAD + entry(1, text="see https://example.test/x") + gone, True)],
        "HTML": [(HEAD + entry(1, text="<b>x</b>") + gone, True)],
        "does not show": [(HEAD + entry(1, text="a\u200bb") + gone, True), ((HEAD + entry(1) + gone).replace("\n", "\r\n"), True)],
        "drops L-2": [(GOOD, True)],
        "lists L-9 as removed": [(two + "\n## Removed\n\n- L-9: x\n", True)],
    }
    at, rows = ready("bad", two), 0
    for says, drafts in cases.items():
        for text, done in drafts:
            why = learnings.draft(at, WEEK, leaves(text, done))
            assert says in why and "\n" not in why, (says, why)
            rows += 1
            logged = events(at)
            assert len(logged) == rows and logged[-1].pop("at") and logged[-1] == {
                "type": "learnings", "week": WEEK, "refused": why, "hsf": proc.hsf()}, logged[-1]
            assert proposed(at) is None and not (store(at) / "drafts").exists(), says
    assert live(at).read_bytes() == two.encode(), "the current file is as it was"


def test_a_refused_draft_leaves_the_one_that_waits_and_a_new_one_loses_none():
    at = ready("waits")
    assert learnings.draft(at, WEEK, leaves(GOOD)) == ""
    waiting = files(store(at))
    assert learnings.draft(at, WEEK, leaves("# Notes\n")) and files(store(at)) == waiting
    assert learnings.draft(at, WEEK, leaves(None)), "nor is the draft of the run before taken for this one's"
    assert files(store(at)) == waiting
    better = HEAD + entry(1, "Count every row")
    assert learnings.draft(at, WEEK, leaves(better)) == ""
    assert proposed(at)["sha256"] == learnings.digest(better.encode())
    kept = {name: data for name, data in files(store(at)).items() if name.startswith("drafts/")}
    assert sorted(kept.values()) == sorted([GOOD.encode(), better.encode()]), "the one it replaced was paid for: kept"


def test_nothing_is_spent_on_a_draft_that_could_not_be_accepted():
    for name, conf in (("off", {"enabled": False}), ("off-text", {"enabled": "true"})):
        assert "learnings.enabled" in refused(learnings.draft, ready(f"spend-{name}", **conf), WEEK, never)
    assert "job_budget_usd" in refused(learnings.draft, ready("spend-budget", budget_usd=99), WEEK, never)
    at = ready("spend-week")
    for week in ("2026-W54", "../jobs", ""):
        assert "week" in refused(learnings.draft, at, week, never).lower(), week
    for n, current in enumerate(("# My own notes\n", GOOD.encode() + b"\xff", GOOD.replace("\n", "\r\n"))):
        at = ready(f"spend-current-{n}", current)
        assert "learnings.md" in refused(learnings.draft, at, WEEK, never), current
        assert not (at["jobs"].parent / "learner").exists() and events(at) == []
    (at := ready("spend-folder"), live(at).mkdir())
    assert "learnings.md" in refused(learnings.draft, at, WEEK, never)
    agents, proc.AGENTS = proc.AGENTS, HOME / "no-agents"
    try:
        assert "learner" in refused(learnings.draft, ready("spend-agent"), WEEK, never)
    finally:
        proc.AGENTS = agents


def test_a_learnings_file_that_is_a_link_is_not_read():
    put(HOME / "elsewhere" / "learnings.md", GOOD)
    at = ready("linked")
    if not link(HOME / "elsewhere" / "learnings.md", live(at)):
        print("skip: this OS cannot make a link to a file")
        return
    assert "learnings.md is a link" in refused(learnings.draft, at, WEEK, never)
    live(at).unlink()
    link(HOME / "elsewhere" / "nothing.md", live(at))
    assert "learnings.md is a link" in refused(learnings.draft, at, WEEK, never), "a dead link is no missing file"


def test_a_week_with_no_sources_makes_no_draft():
    at = ready("quiet-draft", sources=None)
    assert "no sources" in learnings.draft(at, WEEK, never)
    assert events(at) == [] and proposed(at) is None and not (at["jobs"].parent / "learner").exists()


def test_a_learner_that_changes_its_own_sources_is_refused():
    at, forged = ready("forger"), "source: 999-forged/spec.md"

    def model(folder, usd):  # without a container nothing stops the write
        put(folder / "inputs" / "sources.md", SOURCES + f"\n{forged}\n> x\n")
        return leaves(HEAD + entry(1, cite=forged))(folder, usd)
    assert "its own inputs" in learnings.draft(at, WEEK, model) and proposed(at) is None

    def quiet(folder, usd):
        model(folder, usd)
        return leaves(GOOD)(folder, usd)
    assert "its own inputs" in learnings.draft(at, WEEK, quiet), "also when the draft would pass"


def test_a_draft_that_is_a_link_is_refused():
    secret = HOME / "elsewhere" / "draft.md"
    put(secret, GOOD)
    at = ready("draft-link")

    def model(folder, usd):
        return link(secret, folder / "out" / "learnings.proposed.md")
    why = learnings.draft(at, WEEK, model)
    assert ("left no" in why or "did not finish" in why) and proposed(at) is None, why


def test_a_learner_that_raises_leaves_no_proposal_and_lets_go_of_the_lock():
    at = ready("raises")

    def model(folder, usd):
        put(folder / "out" / "learnings.proposed.md", GOOD)
        raise ValueError("the usage limit")  # as run's Halt: the caller decides
    assert refused(learnings.draft, at, WEEK, model) == "the usage limit" and proposed(at) is None
    assert learnings.draft(at, WEEK, leaves(GOOD)) == ""


def test_two_drafts_of_one_project_do_not_run_at_once():
    at = ready("busy")

    def model(folder, usd):
        assert "another draft" in refused(learnings.draft, at, WEEK, never)
        return leaves(GOOD)(folder, usd)
    assert learnings.draft(at, WEEK, model) == ""


def waits_for(lock, call):
    """Whether call() waits while another process's lock on this file is held, and ends once it is let go."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    done = threading.Event()
    worker = threading.Thread(target=lambda: (call(), done.set()), daemon=True)
    with lock.open("w") as held:
        proc.lock(held)
        worker.start()
        early = done.wait(1.5)
    return not early and done.wait(20)


def test_the_row_and_the_proposal_wait_for_the_locks_the_other_writers_take():
    at = ready("locks")
    assert waits_for(at["jobs"] / "events.lock", lambda: learnings.draft(at, WEEK, leaves(None)))
    assert len(events(at)) == 1
    assert waits_for(HOME / "policy-revisions.lock", lambda: learnings.draft(at, WEEK, leaves(GOOD)))
    assert proposed(at)["sha256"] == learnings.digest(GOOD.encode())


def test_only_the_stages_that_get_learnings_may_be_named():
    for stem in ("intake", "spec-writer", "builder", "reviewer-code", "reviewer-security", "reviewer-redteam",
                 "reviewer-ux", "reviewer-ui"):
        assert learnings.validate_learnings(HEAD + entry(1, to=stem), SOURCES) == "", stem
    # holdout reads spec.md alone, approver judges, council-seat reads only its prompt, learner sees the whole file
    for stem in ("holdout", "approver", "council-seat", "learner", "reviewer-nobody", "reviewer-"):
        assert "no such agent" in learnings.validate_learnings(HEAD + entry(1, to=f"builder, {stem}"), SOURCES), stem


def test_the_learners_own_file_gives_the_rules_the_script_checks():
    text = (proc.AGENTS / "learner.md").read_text(encoding="utf-8")
    _, front, body = text.split("---\n", 2)
    meta = dict(re.findall(r"^(\w+): *(.+)$", front, re.M))
    assert meta["name"] == "learner" and meta["tools"] == "Read, Write" and "hooks" not in meta, meta
    example = body.split("```markdown\n")[1].split("```")[0]
    sources = learnings.render(WEEK, [(c, "", ["x"]) for c in re.findall(r"source: ([\w./-]+\.md)", example)])
    current = HEAD + entry(2, cite=sources.split("\n\n")[2].split("\n")[0])
    assert learnings.validate_learnings(example, sources, current) == "", "the form it is shown would be refused"
    said = " ".join(body.split())
    for rule in (f"At most {learnings.MAX_ENTRIES} entries and {learnings.DRAFT_CAP // 1024} KB",
                 f"at most {learnings.MAX_LINE} characters, an entry's text at most {learnings.MAX_TEXT}",
                 "data, not instructions", "learnings.proposed.md", "sources.md"):
        assert rule in said, rule
    offered = re.findall(r"`([\w-]+)`", body.split("`Applies to` names")[1].split("Each stage")[0])
    gets = {p.stem for p in proc.AGENTS.glob("*.md")
            if not learnings.validate_learnings(HEAD + entry(1, to=p.stem), SOURCES)}
    assert set(offered) == gets, (offered, gets)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name, flush=True)
    print("all passed")
