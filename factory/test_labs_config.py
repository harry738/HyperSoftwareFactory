"""The central `labs` block (RM-088, multi-lab design slice 3): proc.labs_problem() refuses, with the setting named, a
labs config a run cannot use, and a project config that loosens it. No `labs` block anywhere is today's single lab.
Every refusal is first shown failing against a stub that accepts everything, then passing against the real check.

Run from anywhere: python factory/test_labs_config.py
In-memory dicts only: no FACTORY_HOME, no subprocess, no model, no network.
"""

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import proc  # noqa: E402

PROJECT = "project-alpha"
CLAUDE = {"family": "anthropic", "models": {"fable": "anthropic", "opus": "anthropic", "sonnet": "anthropic",
                                            "haiku": "anthropic"}, "roles": "*"}
CODEX = {"family": "openai", "models": {"gpt-x": "openai", "gpt-y": "openai"}, "ladder": ["gpt-x", "gpt-y"],
         "roles": ["holdout", "reviewer-code"], "projects": [PROJECT], "credential": "static",
         "max_stages_5h": 20, "max_stages_7d": 200, "max_stages_per_job": 20,
         "quota_5h_pct": 90, "quota_7d_pct": 90, "max_wait_hours": 24}
# A valid two-lab config: codex is defined, but every ref routes to claude (no codex adapter in this version).
VALID = {"runner": "docker", "labs": {"claude": CLAUDE, "codex": CODEX}}
PROJECT_CONFIG = {"model_ladder": ["fable", "opus", "sonnet", "haiku"],
                  "routing": {"low": {"code": "haiku"}, "medium": {"code": "sonnet"}, "high": {"code": "sonnet"}},
                  "surface_reviewers": {"ui": {"ux": "sonnet", "ui": "haiku"}, "security": {"security": "opus"}},
                  "sensitive_reviewers": {"code": "sonnet", "security": "opus"}}
STUB = lambda central, project, name: None  # noqa: E731  (accepts everything)


def central(**labs):
    """VALID with labs replaced or removed (None) by name."""
    c = copy.deepcopy(VALID)
    for name, lab in labs.items():
        if lab is None:
            c["labs"].pop(name)
        else:
            c["labs"][name] = lab
    return c


def lab(base, **changes):
    """A copy of a lab entry with keys changed, or removed when the value is ...."""
    out = copy.deepcopy(base)
    for k, v in changes.items():
        if v is ...:
            out.pop(k, None)
        else:
            out[k] = v
    return out


def project(**changes):
    p = copy.deepcopy(PROJECT_CONFIG)
    p.update(changes)
    return p


def refused(c, p, expect, name=PROJECT):
    """The stub accepts this config, so the check below would fail against it; the real check refuses it, naming
    expect."""
    for check, stub in ((STUB, True), (proc.labs_problem, False)):
        why = check(c, p, name)
        ok = why is not None and expect in why
        if stub:
            assert not ok, f"the stub refused {expect!r}"
        else:
            assert ok, f"expected a refusal naming {expect!r}, got {why!r}"


# Criterion 2: no labs block anywhere is today; a project labs block with no central one is refused.

def test_no_labs_anywhere_is_today():
    assert proc.labs_problem({}, PROJECT_CONFIG, PROJECT) is None
    assert proc.labs_problem({"runner": "local"}, {}, PROJECT) is None
    # Today's configs are not checked at all without labs: even a prefixed ref passes through untouched.
    assert proc.labs_problem({}, project(routing={"low": {"code": "x:y"}}), PROJECT) is None


def test_project_labs_without_central_labs_is_refused():
    refused({}, project(labs={"claude": {"roles": ["builder"]}}), "the central config has no labs to tighten")


def test_valid_two_lab_config_passes():
    assert proc.labs_problem(VALID, PROJECT_CONFIG, PROJECT) is None
    assert proc.labs_problem({"labs": {"claude": CLAUDE}}, PROJECT_CONFIG, PROJECT) is None  # claude only, local mode
    assert proc.labs_problem(VALID, {}, PROJECT) is None


# Criterion 3: labs is an object holding claude.

def test_labs_not_an_object():
    refused({"labs": ["claude"]}, PROJECT_CONFIG, "central labs: give it as an object")


def test_labs_without_claude():
    refused(central(claude=None), PROJECT_CONFIG, "central labs: add claude")


# Criterion 4: lab names, family, models.

def test_lab_names():
    for bad in ("1codex", "Codex", "co_dex", "a" * 32, ""):
        refused(central(**{bad: CODEX}) if bad else {**VALID, "labs": {**VALID["labs"], "": CODEX}},
                PROJECT_CONFIG, f"central labs.{bad}: a lab name")
    assert proc.LAB_NAME.fullmatch("a" + "b" * 30) and not proc.LAB_NAME.fullmatch("a" + "b" * 31)


def test_lab_not_an_object():
    refused(central(codex="yes"), PROJECT_CONFIG, "central labs.codex: give it as an object")


def test_family():
    refused(central(codex=lab(CODEX, family=...)), PROJECT_CONFIG, "central labs.codex.family")
    refused(central(codex=lab(CODEX, family=" ")), PROJECT_CONFIG, "central labs.codex.family")
    refused(central(claude=lab(CLAUDE, family="openai")), PROJECT_CONFIG, "claude's family is anthropic")


def test_models():
    for bad in (..., {}, ["gpt-x"], {"gpt-x": ""}, {"gpt-x": 1}):
        refused(central(codex=lab(CODEX, models=bad)), PROJECT_CONFIG, "central labs.codex.models")


def test_unknown_central_lab_key():
    refused(central(codex=lab(CODEX, endpoint="https://example.com")), PROJECT_CONFIG,
            "central labs.codex.endpoint: unknown setting")


# Criterion 5: roles.

def test_roles():
    refused(central(codex=lab(CODEX, roles=...)), PROJECT_CONFIG, "central labs.codex.roles")
    refused(central(codex=lab(CODEX, roles="holdout")), PROJECT_CONFIG, "central labs.codex.roles")
    refused(central(codex=lab(CODEX, roles=["reviewer-redteams"])), PROJECT_CONFIG, "unknown agent reviewer-redteams")
    assert proc.labs_problem(central(codex=lab(CODEX, roles=["reviewer-redteam"])), PROJECT_CONFIG, PROJECT) is None
    refused(central(codex=lab(CODEX, roles="*")), PROJECT_CONFIG, "only claude may use \"*\"")
    refused(central(claude=lab(CLAUDE, roles=["builder", "no-such-agent"])), PROJECT_CONFIG, "unknown agent no-such-agent")
    for odd in ("../../CLAUDE", "BUILDER", "../agents/builder"):
        refused(central(codex=lab(CODEX, roles=[odd])), PROJECT_CONFIG, f"unknown agent {odd}")


# Criterion 6: a non-Claude lab's limits, projects and credential; limit types for every lab.

def test_non_claude_stage_limits():
    for key in proc.LAB_STAGES:
        refused(central(codex=lab(CODEX, **{key: ...})), PROJECT_CONFIG, f"central labs.codex.{key}: a non-Claude lab")
        for bad in (0, -1, 2.5, True, "20"):
            refused(central(codex=lab(CODEX, **{key: bad})), PROJECT_CONFIG, f"central labs.codex.{key}: give it")


def test_wait_and_quota_types():
    for bad in (0, 1.5, True):
        refused(central(codex=lab(CODEX, max_wait_hours=bad)), PROJECT_CONFIG, "central labs.codex.max_wait_hours")
    for bad in (0, 101, True, "90"):
        refused(central(codex=lab(CODEX, quota_5h_pct=bad)), PROJECT_CONFIG, "central labs.codex.quota_5h_pct")
    refused(central(claude=lab(CLAUDE, max_stages_5h=True)), PROJECT_CONFIG, "central labs.claude.max_stages_5h")


def test_projects():
    for bad in (..., "project-alpha", ["../etc"], [1]):
        refused(central(codex=lab(CODEX, projects=bad)), PROJECT_CONFIG, "central labs.codex.projects")


def test_credential():
    for bad in (..., "oauth", None):
        refused(central(codex=lab(CODEX, credential=bad)), PROJECT_CONFIG, "central labs.codex.credential")


def test_claude_keys_that_mean_nothing_are_refused():
    refused(central(claude=lab(CLAUDE, ladder=["opus"])), PROJECT_CONFIG, "claude's ladder is model_ladder")
    refused(central(claude=lab(CLAUDE, projects=[PROJECT])), PROJECT_CONFIG, "claude serves every project")
    refused(central(claude=lab(CLAUDE, credential="static")), PROJECT_CONFIG, "central labs.claude.credential")


# Criterion 7: local mode is Claude-only.

def test_non_claude_lab_needs_docker():
    for runner in ("local", None, "podman"):
        c = central()
        if runner is None:
            c.pop("runner")
        else:
            c["runner"] = runner
        refused(c, PROJECT_CONFIG, "needs runner \"docker\"")


# Criterion 8: ladders.

def test_ladder_crosses_labs():
    refused(central(codex=lab(CODEX, ladder=["claude:opus"])), PROJECT_CONFIG, "ladder crosses labs")


def test_ladder_unlisted_or_other_family():
    refused(central(codex=lab(CODEX, ladder=["gpt-z"])), PROJECT_CONFIG,
            "gpt-z is not a model codex lists; ladder crosses labs")
    mixed = lab(CODEX, models={"gpt-x": "openai", "claude-via-codex": "anthropic"}, ladder=["gpt-x", "claude-via-codex"])
    refused(central(codex=mixed), PROJECT_CONFIG, "ladder crosses families")
    refused(central(codex=lab(CODEX, ladder="gpt-x")), PROJECT_CONFIG, "central labs.codex.ladder")


def test_project_model_ladder():
    refused(VALID, project(model_ladder=["opus", "mythos"]), "model_ladder: mythos is not a model claude lists")
    refused(VALID, project(model_ladder=["claude:opus"]), "model_ladder: write bare model names")
    refused(VALID, project(model_ladder=["codex:gpt-x"]), "model_ladder: write bare model names")
    refused(VALID, project(model_ladder="opus"), "model_ladder: give it as a list")
    narrowed = central(claude=lab(CLAUDE, models={"opus": "anthropic"}))
    refused(narrowed, PROJECT_CONFIG, "model_ladder: fable is not a model claude lists")


# Criterion 9: parse_model and refs.

def test_parse_model():
    assert proc.parse_model("opus") == ("claude", "opus")
    assert proc.parse_model("codex:gpt-x") == ("codex", "gpt-x")
    assert proc.parse_model("claude:opus") == ("claude", "opus")
    assert proc.parse_model("a:b:c") == ("a", "b:c")  # split on the first ":"
    for bad in ("", "a:", ":b", "Codex:x", "1lab:x", None, 3, ["opus"]):
        try:
            proc.parse_model(bad)
        except ValueError:
            continue
        raise AssertionError(f"parse_model accepted {bad!r}")


def test_malformed_ref_is_refused_not_raised():
    refused(VALID, project(routing={"low": {"code": ":b"}}), "routing.low.code: unknown model ref")
    refused(VALID, project(routing={"low": {"code": 3}}), "routing.low.code: unknown model ref")
    refused(VALID, project(routing={"low": "haiku"}), "routing.low: give it as an object")
    refused(VALID, project(routing=["haiku"]), "routing: give it as an object")
    refused(VALID, project(sensitive_reviewers="opus"), "sensitive_reviewers: give it as an object")


def test_ref_to_unknown_lab_or_model():
    refused(VALID, project(routing={"low": {"code": "gemini:g1"}}), "routing.low.code: unknown model ref gemini:g1")
    refused(VALID, project(routing={"low": {"code": "mythos"}}), "unknown model ref mythos")
    refused(VALID, project(surface_reviewers={"ui": {"ux": "codex:gpt-z"}}), "surface_reviewers.ui.ux: unknown")


def test_ref_to_unlisted_role():
    refused(VALID, project(sensitive_reviewers={"security": "codex:gpt-x"}), "does not list the role reviewer-security")
    narrowed = central(claude=lab(CLAUDE, roles=["builder", "reviewer-code"]))
    refused(narrowed, project(surface_reviewers={}, sensitive_reviewers={"ux": "sonnet"}),
            "sensitive_reviewers.ux: unknown model ref sonnet")


def test_ref_needs_project_opt_in():
    refused(VALID, project(routing={"low": {"code": "codex:gpt-x"}}), "does not list the project project-beta",
            name="project-beta")


def test_claude_refs_are_bare():
    refused(VALID, project(routing={"low": {"code": "claude:haiku"}}), "write bare model names for claude")


def test_ref_to_lab_without_adapter():
    refused(VALID, project(routing={"low": {"code": "codex:gpt-x"}}), "no adapter for lab codex in this HSF version")
    assert proc.LAB_ADAPTERS == {"claude"}


# Criterion 10: a project only tightens.

def test_project_lab_the_central_lacks():
    refused(VALID, project(labs={"gemini": {"roles": ["reviewer-code"]}}), "labs.gemini: the central config has no lab")


def test_project_drops_a_lab_or_roles():
    assert proc.labs_problem(VALID, project(labs={"codex": False}), PROJECT) is None
    assert proc.labs_problem(VALID, project(labs={"codex": {"roles": ["holdout"]}}), PROJECT) is None
    assert proc.labs_problem(VALID, project(labs={"claude": {"max_stages_5h": 5}}), PROJECT) is None
    assert proc.effective_labs(VALID, project(labs={"codex": False})).keys() == {"claude"}
    assert proc.effective_labs(VALID, project(labs={"codex": {"roles": ["holdout"]}}))["codex"]["roles"] == ["holdout"]
    assert proc.effective_labs(VALID, {})["codex"] == CODEX  # a lab the project does not name is inherited


def test_project_cannot_drop_claude():
    refused(VALID, project(labs={"claude": False}), "labs.claude: claude cannot be dropped")


def test_project_lab_entry_shape():
    refused(VALID, project(labs={"codex": True}), "labs.codex: give it as an object, or false")
    refused(VALID, project(labs=["codex"]), "labs: give it as an object")


def test_project_role_the_central_lab_lacks():
    refused(VALID, project(labs={"codex": {"roles": ["holdout", "builder"]}}), "labs.codex.roles: builder is not")
    refused(VALID, project(labs={"codex": {"roles": "*"}}), "labs.codex.roles: \"*\" is more than the central roles")
    refused(VALID, project(labs={"claude": {"roles": ["no-such-agent"]}}), "labs.claude.roles: unknown agent")


def test_project_higher_limit():
    refused(VALID, project(labs={"codex": {"max_stages_5h": 21}}), "labs.codex.max_stages_5h: 21 is above")
    refused(VALID, project(labs={"codex": {"quota_7d_pct": 95}}), "labs.codex.quota_7d_pct: 95 is above the central 90")
    refused(VALID, project(labs={"codex": {"max_wait_hours": 0}}), "labs.codex.max_wait_hours: give it")
    no_wait = central(codex=lab(CODEX, max_wait_hours=...))  # unset centrally: compared with the default, 24
    refused(no_wait, project(labs={"codex": {"max_wait_hours": 25}}), "25 is above the central 24")
    refused(central(claude=lab(CLAUDE)), project(labs={"claude": {"quota_5h_pct": 96}}), "above the central 95")
    assert proc.labs_problem(no_wait, project(labs={"codex": {"max_wait_hours": 12}}), PROJECT) is None


def test_claude_limits_follow_the_central_top_level_and_its_models_stay_anthropic():
    top = {**central(claude=lab(CLAUDE)), "quota_5h_pct": 80}
    refused(top, project(labs={"claude": {"quota_5h_pct": 90}}), "labs.claude.quota_5h_pct: 90 is above the central 80")
    assert proc.labs_problem(top, project(labs={"claude": {"quota_5h_pct": 70}}), PROJECT) is None
    refused({**central(claude=lab(CLAUDE, quota_5h_pct=90)), "quota_5h_pct": 80}, PROJECT_CONFIG,
            "central labs.claude.quota_5h_pct: 90 is above the central top-level quota_5h_pct of 80")
    mixed = lab(CLAUDE, models={**CLAUDE["models"], "gpt-x": "openai"})
    refused(central(claude=mixed), project(model_ladder=["opus", "gpt-x"]), "gpt-x is not anthropic")


def test_project_projects_or_unknown_key():
    refused(VALID, project(labs={"codex": {"projects": [PROJECT, "project-beta"]}}),
            "labs.codex.projects: a project may not set it")
    for key, value in (("models", {"gpt-z": "openai"}), ("ladder", ["gpt-x"]), ("family", "openai"),
                       ("credential", "static"), ("max_stage_5h", 1)):
        refused(VALID, project(labs={"codex": {key: value}}), f"labs.codex.{key}: a project may not set it")


def test_refs_resolve_against_the_effective_labs():
    dropped = project(labs={"claude": {"roles": ["builder", "reviewer-security", "reviewer-ux", "reviewer-ui"]}})
    refused(VALID, dropped, "routing.low.code: unknown model ref haiku; lab claude does not list the role reviewer-code")


# Issue #425: separation, council.mode and overflow.mode, tighten-only, checked even with no labs block.

SHADOW = {"mode": "shadow", "seats": {"architect": "fable", "risk": "opus", "product": "sonnet"},
          "max_jobs_per_day": 10, "daily_budget_usd": 5, "seat_budget_usd": 0.5, "decision_days": 14}
MODES = {"separation": "shadow", "council": SHADOW, "overflow": {"mode": "off"}}


def test_modes_absent_or_valid_pass():
    assert proc.labs_problem(VALID, project(council={}), PROJECT) is None  # a council without mode is today's slot
    assert proc.labs_problem({}, project(council={}), PROJECT) is None
    assert proc.labs_problem({}, project(council="yes"), PROJECT) is None  # a non-object project council: as today
    raised = project(separation="required", council={"mode": "off"}, overflow={"mode": "off"})
    assert proc.labs_problem({**VALID, **MODES}, raised, PROJECT) is None
    assert proc.labs_problem(MODES, project(council={}), PROJECT) is None


def test_modes_checked_without_labs_block():
    refused({"council": {"mode": "decide"}}, PROJECT_CONFIG, "central council.mode")


def test_central_separation():
    for bad in ("on", "Required", True, None, ["shadow"]):
        refused({"separation": bad}, PROJECT_CONFIG, "central separation: give it as off, shadow or required")


def test_project_separation_only_rises():
    refused({"separation": "shadow"}, project(separation="off"), "separation: give it as off, shadow or required, "
            "at or above the central shadow")
    refused({"separation": "required"}, project(separation="shadow"), "at or above the central required")
    refused({}, project(separation="strict"), "separation: give it as off, shadow or required, at or above the "
            "central off")
    assert proc.labs_problem({"separation": "shadow"}, project(separation="shadow"), PROJECT) is None


def test_separation_required_needs_code_in_every_tier():
    tiers = {"low": {"code": "haiku"}, "high": {"security": "opus"}}
    refused({"separation": "required"}, project(routing=tiers),
            "routing.high: separation required needs a code reviewer in every routing tier")
    refused({"separation": "required"}, project(routing={"low": {"code": "haiku"}, "high": "opus"}), "routing.high:")
    refused({}, project(separation="required", routing=tiers), "routing.high: separation required")  # project raised
    refused({"separation": "required"}, project(routing={}), "routing: separation required")
    for empty in (None, "", 3):  # a tier must name its code reviewer, not just carry the key
        refused({"separation": "required"}, project(routing={"low": {"code": empty}}), "routing.low: separation required")
    no_routing = project()
    no_routing.pop("routing")
    refused({"separation": "required"}, no_routing, "routing: separation required")


def test_central_council_mode():
    for bad in ({}, {"mode": "decide"}, {"mode": "on"}, {"mode": None}, "shadow", ["shadow"], None):
        refused({"council": bad}, PROJECT_CONFIG, "central council.mode: give it as off or shadow")
    assert proc.labs_problem({"council": {"mode": "off", "seats": 3}}, PROJECT_CONFIG, PROJECT) is None


def test_project_council_mode_only_off():
    refused({"council": SHADOW}, project(council={"mode": "shadow"}),
            "council.mode: a project may only set off")
    for bad in ("decide", None, "on"):
        refused({}, project(council={"mode": bad}), "council.mode: a project may only set off")


# Issue #465 (RM-066): a central shadow council must carry Claude-only seats and its four numbers.

def shadow(**changes):
    """SHADOW with keys changed, or removed when the value is ...."""
    return lab(SHADOW, **changes)


def test_valid_shadow_council_passes():
    assert proc.labs_problem({"council": SHADOW}, PROJECT_CONFIG, PROJECT) is None
    assert proc.labs_problem({**VALID, "council": SHADOW}, PROJECT_CONFIG, PROJECT) is None
    # seats or numbers in a project council are not checked; only its mode is
    assert proc.labs_problem({"council": SHADOW}, project(council={"mode": "off", "seats": 3}), PROJECT) is None


def test_shadow_council_seats_shape():
    for bad in (..., {}, ["fable"], "fable", 3, None):
        refused({"council": shadow(seats=bad)}, PROJECT_CONFIG, "central council.seats:")
    for name in ("Architect", "a" * 32, "1st", ""):
        why = proc.labs_problem({"council": shadow(seats={name: "fable"})}, PROJECT_CONFIG, PROJECT)
        refused({"council": shadow(seats={name: "fable"})}, PROJECT_CONFIG, "central council.seats:")
        assert name in why and not why.startswith("central council.seats."), why
    assert proc.labs_problem({"council": shadow(seats={"a" * 31: "fable"})}, PROJECT_CONFIG, PROJECT) is None


def test_shadow_council_seat_refs():
    for bad in ("", 3, None, ":x", "Bad:x", "codex:"):
        refused({"council": shadow(seats={"risk": bad})}, PROJECT_CONFIG, "central council.seats.risk:")
    for c in ({"council": shadow(seats={"risk": "codex:gpt-x"})},
              {**VALID, "council": shadow(seats={"risk": "codex:gpt-x"})}):
        refused(c, PROJECT_CONFIG, "central council.seats.risk:")
        why = proc.labs_problem(c, PROJECT_CONFIG, PROJECT)
        assert "codex:gpt-x" in why and "claude-only" in why, why
    refused({"council": shadow(seats={"risk": "claude:fable"})}, PROJECT_CONFIG,
            "central council.seats.risk: write bare model names for claude")


def test_shadow_council_seat_refs_are_quoted():
    """#492: a seat ref goes into the refusal escaped, so a newline in it cannot forge a log line."""
    for ref in ("codex:gpt\nINJECTED", "claude:x\nINJECTED"):
        why = proc.labs_problem({"council": shadow(seats={"risk": ref})}, PROJECT_CONFIG, PROJECT)
        assert json.dumps(ref) in why and "\n" not in why, why


def test_shadow_council_seat_models_checked_against_labs():
    unlisted = shadow(seats={"architect": "fable", "risk": "mythos"})
    refused({**VALID, "council": unlisted}, PROJECT_CONFIG, "central council.seats.risk:")
    refused({**VALID, "council": unlisted}, PROJECT_CONFIG, "is not a model claude lists")
    assert proc.labs_problem({"council": unlisted}, PROJECT_CONFIG, PROJECT) is None  # no labs block: any bare name


def test_shadow_council_numbers():
    for key in ("max_jobs_per_day", "daily_budget_usd", "seat_budget_usd", "decision_days"):
        for bad in (..., True, None, "3", 0, -1, float("inf"), float("nan")):
            refused({"council": shadow(**{key: bad})}, PROJECT_CONFIG, f"central council.{key}:")
    for bad in (1.5, 2.0):
        refused({"council": shadow(max_jobs_per_day=bad)}, PROJECT_CONFIG,
                "central council.max_jobs_per_day: give it as a positive whole number")
    refused({"council": shadow(seat_budget_usd=-0.5)}, PROJECT_CONFIG,
            "central council.seat_budget_usd: give it as a positive number")
    assert proc.labs_problem({"council": shadow(decision_days=0.5)}, PROJECT_CONFIG, PROJECT) is None


def test_shadow_council_checks_in_order():
    everything_wrong = {"mode": "shadow", "max_jobs_per_day": 0, "daily_budget_usd": 0}
    assert proc.labs_problem({"council": everything_wrong}, PROJECT_CONFIG, PROJECT).startswith("central council.seats:")
    no_numbers = shadow(max_jobs_per_day=..., daily_budget_usd=..., seat_budget_usd=..., decision_days=...)
    assert proc.labs_problem({"council": no_numbers}, PROJECT_CONFIG, PROJECT).startswith(
        "central council.max_jobs_per_day:")
    assert proc.labs_problem({"council": shadow(seat_budget_usd=0, decision_days=0)}, PROJECT_CONFIG,
                             PROJECT).startswith("central council.seat_budget_usd:")


def test_shadow_council_never_raises_on_bad_labs():
    for labs in ([], {"claude": "x"}, {"claude": {"models": 3}}, {"claude": {}}, None, "x"):
        why = proc.labs_problem({"labs": labs, "council": SHADOW}, PROJECT_CONFIG, PROJECT)
        assert isinstance(why, str) and why.startswith("central labs"), why


def test_shadow_council_checked_whatever_the_project_says():
    refused({"council": shadow(seats={})}, project(council={"mode": "off"}), "central council.seats:")
    refused({"council": shadow(seats={})}, project(council={}), "central council.seats:")
    # mode off skips every shadow check
    assert proc.labs_problem({"council": {"mode": "off", "seats": {"risk": "codex:gpt-x"}, "max_jobs_per_day": 0}},
                             PROJECT_CONFIG, PROJECT) is None


def test_overflow_mode():
    for bad in ({}, {"mode": "on"}, {"mode": "shadow"}, "off", None):
        refused({"overflow": bad}, PROJECT_CONFIG, "central overflow.mode: give it as off; overflow waits for RM-092")
        refused({}, project(overflow=bad), "overflow.mode: give it as off; overflow waits for RM-092")
        assert not proc.labs_problem({}, project(overflow=bad), PROJECT).startswith("central ")


def test_central_mode_reasons_name_the_file():
    for c in ({"separation": "x"}, {"council": {"mode": "x"}}, {"overflow": {"mode": "x"}}):
        assert proc.labs_problem(c, PROJECT_CONFIG, PROJECT).startswith("central ")


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
