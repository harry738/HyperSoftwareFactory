"""Project learnings (RM-065) after `extract`: the learner's folder and budget, its draft, the operator's accept, reject
and restore by hash, and the text one stage would get. The learner itself is a stand-in function: no model runs.

Run from anywhere: python factory/test_learnings_draft.py
Needs no git, Docker, network, gh or model.
"""

import json

from test_learnings import HOME, WEEK, learnings, link, project, put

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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name, flush=True)
    print("all passed")
