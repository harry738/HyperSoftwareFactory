"""RM-074 design slice 7c part 2: `run` runs the builder and holdout stages of a version 2 job on the models route
recorded in agents.builder and agents.holdout, read through proc.parse_model(). A ref that cannot be parsed, or names
a lab with no adapter, stops the job naming the field, before the stage runs. A version 1 job runs as before. Runs
`factory run` end to end with the test_run stand-ins: no model calls, no network.

Run from anywhere: python factory/test_run_route.py
"""

import json

import test_run as tr  # the stand-in project, gh and claude, in a home of this test's own


def rows(n):
    return [json.loads(line) for line in (tr.folder(n) / "usage.jsonl").read_text().splitlines()]


def models(n, agent):
    """The --model of each stand-in call the agent made for issue n."""
    return [c["args"][c["args"].index("--model") + 1] for c in tr.calls()
            if c["agent"] == agent and f"Issue: #{n}." in c["args"][c["args"].index("-p") + 1]]


def routed(n, agents, **extra):
    """Issue n taken through intake and route, held at spec, then its agents seeded into job.json as given (a ref
    `job agents` would refuse included), and run on."""
    tr.label(n)
    assert tr.factory("run", "demo", FAKE_FAIL="spec-writer").returncode == 1
    j = tr.job(n)
    assert j["stage"] == "spec", j
    j["agents"] = agents
    (tr.folder(n) / "job.json").write_text(json.dumps(j, indent=2) + "\n")
    res = tr.factory("run", "demo", **extra)
    assert res.returncode == 0, res.stdout + res.stderr
    return tr.job(n)


def v2(**changes):
    return {"version": 2, "builder": "sonnet", "holdout": None, "reviewers": {"code": "sonnet"}, "grade": "medium",
            "grade_source": "intake", **changes}


def refused(n, field, agents):
    j = routed(n, agents)
    assert j["stage"] == "needs-human" and j.get("stopped_in") == "build", j
    why = (tr.folder(n) / "decision.md").read_text()
    assert f"agents.{field}" in why, why
    assert models(n, "builder") == [] and models(n, "holdout") == [], tr.stages_run(n)
    assert not [r for r in rows(n) if r["agent"] in ("builder", "holdout")], rows(n)
    return why


def test_set_up():
    tr.set_up()
    tr.test_onboard_registers_clones_and_reports()
    # a version 2 job needs the central labs block (proc.agents_problem), which run checks again at use (#503)
    models = {m: "anthropic" for m in ("fable", "opus", "sonnet", "haiku")}
    (tr.HOME / "config.json").write_text(json.dumps({"runner": "local", "labs": {"claude": {"family": "anthropic", "models": models,
                                                                          "roles": "*"}}}))


def test_v1_job_runs_the_agent_files_model():
    assert tr.factory("run", "demo").returncode == 0
    assert tr.job(1)["agents"].get("version") is None, tr.job(1)["agents"]
    assert models(1, "builder") == ["opus"], models(1, "builder")  # .claude/agents/builder.md


def test_v2_builder_and_holdout_run_on_the_recorded_models():
    tr.config(holdouts=True)
    try:
        j = routed(2, v2(builder="claude:sonnet", holdout="haiku"))
    finally:
        tr.config(holdouts=False)
    assert j["stage"] == "needs-human", j
    assert models(2, "builder") == ["sonnet"], models(2, "builder")  # a claude: ref runs as the bare name
    assert models(2, "holdout") == ["haiku"], models(2, "holdout")  # not holdout.md's fable
    made = [(r["agent"], r["model"]) for r in rows(2) if r["agent"] in ("builder", "holdout")]
    assert made == [("holdout", "haiku"), ("builder", "sonnet")], made


def test_v2_ladder_starts_at_the_recorded_model():
    j = routed(3, v2(builder="sonnet"), FAKE_UNAVAILABLE="sonnet")
    assert j["stage"] == "needs-human", j
    tried = [(r["model"], r["how"]) for r in rows(3) if r["agent"] == "builder"]
    assert tried == [("sonnet", "failed"), ("haiku", "ok")], tried  # down the ladder, never up to opus or fable


def test_a_builder_ref_with_no_adapter_stops_the_job():
    why = refused(4, "builder", v2(builder="codex:gpt-x"))
    assert "no adapter for lab codex" in why, why


def test_an_unparsable_builder_ref_stops_the_job():
    refused(5, "builder", v2(builder="Bad Lab:x"))
    refused(6, "builder", {k: v for k, v in v2().items() if k != "builder"})


def test_a_holdout_ref_with_no_adapter_stops_the_job():
    tr.config(holdouts=True)
    try:
        why = refused(7, "holdout", v2(holdout="codex:gpt-x"))
    finally:
        tr.config(holdouts=False)
    assert "lab codex" in why, why  # caught by the whole-object check before the builder runs


def test_a_hand_edited_model_the_lab_does_not_list_stops_the_job():
    why = refused(8, "builder", v2(builder="claude:mythos"))  # #503: job.json edited after `job agents` saved it
    assert "lab claude does not list mythos" in why, why


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name, flush=True)
