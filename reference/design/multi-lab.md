# Multi-lab harness, quota router, cross-lab verification, shadow council and overflow pool — design

**Status:** proposed, not approved. Docs only: nothing in this file is built. Revision 2 answers the first design review (section 10 lists what changed).
**Roadmap rows:** `RM-088` (CLI Harness Adapter & Contract), `RM-074` (quota-aware and grade-based router), `RM-089` (cross-lab verification and red-team gate), `RM-066` (3-lab Shadow Dev Council), `RM-093` (Cursor CLI overflow pool). See the [Feature register](../build-plan.md#feature-register) and the Phase 2 and Phase 3 sections of the [build plan](../build-plan.md).
**Depends on:** `RM-005` (job containers, merged slices 1–9), `RM-087` (zero-credential model proxy), `RM-101` (quota gate and failure class), `RM-070` (holdouts, slice 1), `RM-041` (council slot), `RM-091` (evidence bundle, slice 1), and for `RM-093` also `RM-092` (parallel DAG workstreams).

## 1. Problem

Every agent stage today is one headless `claude -p` run. The builder, the holdout author, every reviewer and the approver are the same lab. So:

- A reviewer shares its builder's blind spots. Hard rule 1 asks for an independent verifier; a second session of the same model family is independent in context but not in training.
- The holdout checks (`RM-070`) are written by the same lab that will try to pass them.
- One subscription's 5-hour and 7-day windows cap the whole factory. When the window fills, `run` halts (`RM-101`) even though the operator pays for other flat-rate subscriptions that sit idle.
- The `council` stage slot exists but does nothing, so there is no data on whether a council would agree with the operator, which L3 needs (build plan, Autonomy levels).

## 2. Goals

1. One versioned contract (`RM-088`) that runs a stage on `claude`, `codex` or `gemini` (and later `cursor-agent`) and returns one typed result, so `factory/bin/run` stops knowing any CLI's flags.
2. A router (`RM-074`) that picks a lab and a model for each stage from the job's grade, risk and the routing tables, once, at intake, deterministically, and logs why. Quota headroom is judged when each stage starts, not at intake.
3. Script-enforced lab separation (`RM-089`): the family that built a branch never writes its holdouts and never casts the verdict that counts as its independent review. A read-only red-team reviewer looks for loopholes.
4. A shadow council (`RM-066`) of three labs that records a recommendation on every job that `job advance` hands to a person, and changes nothing. Jobs that a limit or safety check stops (`job stop`) go straight to a person without the council (5.6, Council).
5. An overflow builder pool (`RM-093`, Phase 3) that takes easy, low-risk work when the primary builder lab has no headroom.
6. All of it at zero incremental API spend: only flat-rate subscription CLIs. The Claude subscription stays mandatory; every other lab is optional and opt-in per project.

## 3. Non-goals

- A paid API or multi-provider gateway (`RM-020`, Phase 5). No API keys billed per token.
- Letting any model choose the next stage. `factory run` and `factory/bin/job` keep the control flow.
- Giving the council merge, rewrite or escalate power. Promotion out of shadow mode is a separate, reviewed policy decision after L3 evidence exists.
- Running a non-Claude lab without a verified zero-credential route. No lab logs in inside a job container.
- Running a non-Claude lab with the `local` runner (see 6.4).
- Steering a stage mid-run, or mixing labs inside one stage.
- Re-routing a job after intake. The assignment is fixed when `route` runs (5.6).
- Refreshing short-lived OAuth credentials in Phase 2 (6.1). Only static long-lived tokens are accepted.
- Choosing the operator's subscriptions or deciding whether their terms allow unattended runs (open question 1).

## 4. What exists today

All references are to `origin/sprint/weekend` at the time of writing.

| Area | What it does now | Where |
|---|---|---|
| Stage invocation | `attempts()` builds a `claude -p` argv: `--append-system-prompt-file`, `--model`, `--output-format stream-json`, `--verbose`, `--setting-sources` (chosen by whether `allow` is passed), `--strict-mcp-config`, `--settings` (pinned env JSON), `--mcp-config`, `--disallowedTools`, `--max-turns`, `--max-budget-usd`, `--permission-mode dontAsk`, `--tools`, `--allowedTools` (plus MCP-derived grants), `--add-dir` (`/job`, `/out` in docker; the job folder and `REPO` locally), optional `--resume`. The executable is `FACTORY_CLAUDE` (default `claude`, resolved with `shutil.which` in local mode), which tests replace with a stand-in. The MCP quarantine restart splices `--disallowedTools` in before `--max-turns`, using the tools Claude's init event lists. | `factory/bin/run`: `CLAUDE`, `attempts()`, `run_agent()` |
| Output parsing | `watch()` reads the stream-json events, enforces the timeout and stall limit, and returns `(how, result, tail, spoke)`. | `factory/bin/run`: `watch()` |
| Failure class | `failure_class()` labels each usage row `ok`, `timeout`, `stall`, `limit`, `quota`, `transient`, `config` or `failed` from the CLI's result text, using the `QUOTA`, `TRANSIENT`, `LOGIN` and `UNAVAILABLE` regexes. Two classes drive control flow: `quota` halts the run (and the hold cap turns a long-held `quota` into `failed`), and `transient` keeps `attempts()`'s retry loop going (`if row['class'] != 'transient': break`), with 30, 120 and 480 s waits, each attempt taking a fresh budget reservation. Every other class ends the attempts. | `factory/bin/run`: `failure_class()`, `attempts()` |
| Model fallback | `model_ladder` (best first, one global list of bare Claude names); `models_to_try()` steps down only on the CLI's own "model unavailable" report; `DOWN` remembers unavailable models for the run. | `factory/bin/run`: `LADDER`, `models_to_try()` |
| Budgets | Per-attempt dollar reservation against job and daily budgets under `budget_lock()`, written to `reservations.json` (`job`, `agent`, `usd`, `at`); the attempt's cap is the CLI's `--max-budget-usd`. A row without a reported cost is charged its reservation. All of it is per project (`work/<project>/jobs`). | `factory/bin/run`: `budget_room()`, `reserve()`, `release()` |
| Quota gate | `egress-model` reads Anthropic's `anthropic-ratelimit-unified-(5h|7d)-*` response headers into `/run/quota/quota.json`; `over_quota()` raises `Halt` before a stage at `quota_5h_pct` / `quota_7d_pct` (central 95, tighten-only); `quota_clear()` and `quota_seen()` handle mid-stage 429s and blind readings. | `deploy/proxy.py`: `record_quota()`; `factory/bin/run`: `over_quota()`, `quota_clear()`, `quota_seen()` |
| Usage rows | One row per attempt with `day` and `run` (the run's start time) but no time of its own. | `factory/bin/run`: `attempts()` |
| Routing | `route` maps intake's `risk` and `surfaces` through `config.json` `routing` and `surface_reviewers` to `{"reviewers": {name: model}}` and records it with `job agents`. `job agents` refuses unless the job is in `intake` with an `ACCEPT`, and stores the JSON with no schema check. At `gate -> review`, `job advance` raises the risk from changed paths (`risk_floor()`, `RM-040`) and merges `routing[risk]` and `sensitive_reviewers` into `agents.reviewers` with `dict.update`, which replaces an existing reviewer's model. | `factory/bin/route`: `main()`; `factory/bin/job`: `cmd_agents()`, `risk_floor()`, the `gate` branch of `advance` |
| Reviews | `review()` writes `changes.diff`, runs reviewers in parallel with read-only tools, stamps `COMMIT:` into each review, checks that the branch did not change, and advances on the verdict set. A refused advance is read as "a reviewer wrote no file" and that reviewer is re-run once through `one(r, ...)`. | `factory/bin/run`: `review()` |
| Holdouts | The `holdout` agent writes `holdouts.sh` from `spec.md` before the first build; its Claude session folder is separate (`holdout-sessions/<job>`); `holdouts.sh` is an engine record never copied into a stage's inputs; the gate runs it. | `factory/bin/run`: `build()`; `factory/bin/launcher`: `plan()`; `factory/bin/proc.py`: `ENGINE_RECORDS`; `factory/bin/gate`: `run_holdouts()` |
| Council slot | `TRANSITIONS["council"] = {"needs-human"}`. When the project `config.json` has a `council` key (any value), a move to `needs-human` through `job advance` goes to `council` first; `run`'s `step()` passes it straight to `needs-human`. `job stop` (`cmd_stop`, which `run`'s `stop()` uses for budget, timeout, stall and turn caps) sets `needs-human` directly, records `stopped_in`, and never passes through `council`. | `factory/bin/job`: `TRANSITIONS`, `advance`, `cmd_stop()`; `factory/bin/run`: `step()`, `stop()` |
| Always-stop | `always_stop()` (human-merge label, sensitive paths, `risk_tiers` tier 2) outranks reviews, approver and any council. | `factory/bin/job`: `always_stop()` |
| Launcher protocol | One JSON line with exactly `project`, `job`, `role`, `command`, `env`. Roles are the agent files in `.claude/agents/` plus the script roles. Agent roles join `software-factory-model` and get `ANTHROPIC_BASE_URL` and a placeholder `CLAUDE_CODE_OAUTH_TOKEN` (`MODEL_ENV`); script roles never do. Every non-holdout agent stage mounts `sessions/<job>` at `/home/factory/.claude`. | `factory/bin/launcher`: `FIELDS`, `ROLES`, `MODEL_ENV`, `plan()` |
| Credentials | `egress-model` holds `CLAUDE_CODE_OAUTH_TOKEN` (long-lived), accepts only `POST /v1/messages` and `/v1/messages/count_tokens`, strips client auth, injects the real bearer token, forwards over checked TLS. It checks method and path only, never the request body. `control` also has the token (local mode) and `GH_TOKEN`. Job containers get neither. `api.anthropic.com` is on the control list only. | `deploy/compose.yaml`; `deploy/proxy.py`; `deploy/allow/control.txt` |
| Isolation proof | `isolated()` runs `verify.py job` once per job, before the process loop, through the launcher as role `builder` (so on the Claude model network with builder mounts); check 7 proves zero real model credentials and the proxy's behaviour for Claude Code. | `factory/bin/run`: `isolated()`; `deploy/verify.py` |
| Image | One image with Claude Code and `gh` from signed apt repositories, `CLAUDE_VERSION` pin. No other lab CLI. | `deploy/Dockerfile` |
| Evidence | `write_evidence()` chains commit, spec ACs, gate, each review verdict and its `COMMIT`, every usage row and the policy revisions, HMAC-signed with `$FACTORY_HOME/evidence.key`. | `factory/bin/job`: `write_evidence()`; `factory/bin/evidence.py` |
| Grading | `factory grade` labels factory merges `reverted`, `hot-fixed` or `clean` 14 days on (`RM-063`). It is unrelated to the router's job grade below; the router never writes `grading.jsonl`. | `factory/bin/grade` |

## 5. Design

### 5.1 Terms

- **Lab**: a configured CLI entry in the central `labs` block, such as `claude`, `codex`, `gemini`, `cursor`.
- **Family**: who trained the model a stage ran on (`anthropic`, `openai`, `google`, ...). Separation (`RM-089`) compares families, not labs, because one CLI can serve another vendor's models (`cursor-agent` can run Anthropic models). Each model a lab lists names its family. A family counts for separation only when the lab's proxy pins the model (6.1); otherwise it is recorded as `unverified`, which counts as the builder's family.
- **Model reference**: the string the routing tables already hold. A bare name (`sonnet`) means the `claude` lab, so every existing `config.json` keeps working. `codex:<model>` names another lab.
- **Grade**: `easy`, `medium` or `hard`, a size-and-difficulty estimate for the build. It is separate from `risk` (`low`/`medium`/`high`), which decides reviewers and always-stop and which a grade never lowers. A grade can only weaken the builder within the bounds in 5.6.
- **Flat-rate lab**: every non-Claude lab. It is billed by subscription, not per token, so the engine counts its stages, not dollars (5.4, Accounting).

### 5.2 Components

| Component | Kind | Owns |
|---|---|---|
| `factory/bin/harness.py` | new stdlib module | The contract: request and result shapes, `CONTRACT_VERSION`, model-reference parsing, the outcome taxonomy and its mapping to usage `class`, and one adapter per lab (`command()`, `parse_event()`, `result()`, `capabilities()`, `environment_checks()`). No I/O. |
| `factory/bin/labs.py` | new stdlib module | The central lab ledger and lock (5.5): `lab_reserve()`, `lab_release()`, `lab_headroom()`, the lab-down marker. Shared by `run`, `route` and `factory status`. |
| `factory/bin/run` | changed | Calls the harness instead of building a `claude` argv; keeps `watch()`, dollar budgets for Claude, the quota gate, retries and the ladder; adds per-lab headroom, bounded `Wait`, and the council step. |
| `factory/bin/route` | changed | Records a lab-qualified model for the builder, holdout author and each reviewer at intake; applies grade bounds and separation; refuses an assignment it cannot satisfy. |
| `factory/bin/job` | changed | Parses `GRADE:` in `job sync`'s intake header parse; validates `agents` v2 in `job agents`; applies route's rules to risk-floor and sensitive reviewer merges; refuses `review -> approve` without counted cross-family verdicts when separation is `required`; decides the council from the effective mode. Stays the only writer of job state. |
| `factory/bin/launcher` | changed | Protocol v2 adds a `lab` field; attaches only that lab's model network, placeholder environment and session folder; applies central and project lab rules itself; runs `verify` per lab. |
| `deploy/proxy.py` | changed | `PROXY_MODE=model` gains a per-lab profile (upstream host, allowed paths, auth header name and scheme, allowed `model` values, quota header pattern). One container per lab. |
| `deploy/compose.yaml` | changed | One `egress-model-<lab>` service and one internal network `software-factory-model-<lab>` per enabled non-Claude lab. The existing `egress-model` stays the `claude` one. |
| `deploy/verify.py` | changed | Check 7 runs per enabled lab: zero real credentials for that lab, base URL pinned, proxy refuses other paths and unlisted models. |
| `deploy/Dockerfile` | changed | Optional pinned installs of the other CLIs, off by default. |
| `factory/dashboard.html`, `factory status` | changed | One quota and headroom row per lab; lab-down markers shown. |
| `.claude/agents/reviewer-redteam.md` | new | Read-only adversarial reviewer. |
| `.claude/agents/council-seat.md` | new | Tool-less seat instructions (one file; the seat's angle comes from the prompt). |
| `factory council-report <project>` | new subcommand | Agreement of council records with operator decisions. Report only. |

### 5.3 Configuration (central `$FACTORY_HOME/config.json`)

New keys. Only the operator edits this file; `proc.record_policy()` already records every change as a policy revision, and every usage row carries the policy id.

```json
"labs": {
  "claude": {"family": "anthropic", "models": {"fable": "anthropic", "opus": "anthropic", "sonnet": "anthropic", "haiku": "anthropic"},
             "roles": "*"},
  "codex":  {"family": "openai", "models": {"<model>": "openai"}, "ladder": ["<model>"],
             "roles": ["holdout", "reviewer-code", "reviewer-redteam", "council-seat"],
             "projects": ["project-alpha"],
             "max_stages_5h": 20, "max_stages_7d": 200, "max_stages_per_job": 20,
             "quota_5h_pct": 90, "quota_7d_pct": 90, "max_wait_hours": 24},
  "gemini": {"family": "google", "models": {"<model>": "google"}, "ladder": ["<model>"],
             "roles": ["reviewer-code", "reviewer-redteam", "council-seat"],
             "projects": [],
             "max_stages_5h": 20, "max_stages_7d": 200, "max_stages_per_job": 20, "max_wait_hours": 24}
},
"separation": "off",
"grades": {"easy": {"builder": "sonnet"}, "medium": {"builder": "opus"}, "hard": {"builder": "fable"}},
"council": {"mode": "off", "seats": {"architect": "fable", "risk": "codex:<model>", "product": "gemini:<model>"},
            "max_jobs_per_day": 10, "daily_budget_usd": 5, "seat_budget_usd": 0.5, "decision_days": 14},
"overflow": {"mode": "off", "lab": "cursor", "grades": ["easy"]}
```

Rules, each checked by a new `proc.labs_problem(central, project, project_name)` at the start of every run, the same way `containers_problem()` and the `quota_*_pct` checks refuse a run today:

- `claude` must be present. A config without it refuses the run (the Claude subscription is mandatory). With no `labs` block at all, the engine behaves exactly as today: one lab, `claude`, every role.
- Each lab's `roles` lists agent names from `.claude/agents/` or `"*"`. A role a lab does not list cannot be routed to it.
- **Per-project opt-in (data egress).** A non-Claude lab serves a project only when the project's name is in that lab's `projects` list in the central config. Enabling a lab sends that project's issue, spec, diff, policy and council packet to the vendor; the default is no project. Because the list is central and operator-only, opt-in does not touch tighten-only: a project config still cannot add itself.
- **Per-lab ladders.** `labs.<lab>.ladder` is that lab's fallback list, best first, every entry a model the lab lists. `claude`'s ladder is the existing `model_ladder`. A ladder step never crosses labs or families.
- Every model reference used in `routing`, `surface_reviewers`, `sensitive_reviewers`, `grades`, `council.seats` and every ladder must resolve to an enabled lab and a listed model.
- `separation` is `off`, `shadow` or `required`. With `required`, every `routing` tier must name a `code` reviewer, and some enabled lab of a different family from every `grades` builder must list `reviewer-code` and `reviewer-redteam` (and `holdout` when holdouts are on); otherwise the run is refused with the missing piece named.
- `council.mode` is `off` or `shadow`; any other value refuses the run, so `council` cannot be switched to a deciding mode by config.
- A non-Claude lab must give `max_stages_5h`, `max_stages_7d` and `max_stages_per_job` (its measurable limit, 5.6 Headroom); a lab without them refuses the run.
- A project's `config.json` may only tighten: drop a lab, drop roles from a lab, lower `max_stages_*`, `max_wait_hours` or `quota_*_pct`, raise `separation` (`off` < `shadow` < `required`), or set `council.mode` / `overflow.mode` to `off`. A looser project value refuses the run and names the setting. A project `council.mode` other than `off` refuses the run; any other content in a project's `council` is ignored, never switches the council on (5.6, Council).
- A non-Claude lab with `runner` not `docker` refuses the run (6.4).
- A non-Claude lab must declare `"credential": "static"` (6.1); any other value refuses the run in Phase 2.

### 5.4 The harness contract (`RM-088`)

`harness.py` exposes `CONTRACT_VERSION = 1` and these shapes. They are plain dicts validated by the module, not classes, to stay within the stdlib-only, no-framework conventions.

**Request** (built by `run`):

| Field | Type | Meaning |
|---|---|---|
| `lab`, `model` | str | From `parse_model("codex:<model>")`; a bare name is `("claude", name)`. |
| `role` | str | Agent name; must be in the lab's `roles`. |
| `exe` | str | The resolved executable. `run` resolves it (`shutil.which` in local mode, the in-image path in docker) and passes it in, so `command()` does no lookup. |
| `prompt` | str | The header plus the stage message `run` builds today. |
| `instructions` | path | The agent file body `run` already writes to `agent-<role>.md`. |
| `workspace` | `"ro"` or `"rw"` | Only `builder` is `rw`. The launcher's mounts (`WRITES_WORK`) are the enforcement; this field lets the adapter refuse a mismatch. |
| `add_dirs` | list of paths | The directories `run` grants today (`/job`, `/out` in docker; the job folder and `REPO` locally). |
| `setting_sources` | str | The value `run` chooses today from whether `allow` is passed. |
| `tools`, `allow`, `deny` | list | The tool profile `run` passes today. |
| `grants` | list | MCP-derived tool grants `run` appends to the allow list today. |
| `restart_deny` | list or null | Tools the MCP quarantine restart adds as denied; `command()` places them exactly where `attempts()` does. |
| `mcp_config` | path or null | The per-stage MCP file. |
| `max_turns`, `cap_usd` | int, float or null | Limits. `cap_usd` is null for a flat-rate lab. |
| `resume` | str or null | Session id from a previous result of the same lab and role. A session id from another lab is never passed. |
| `pinned_env` | dict | The pinned route values (`proc.login_route()` for Claude; the lab's own for others), serialised as today. |

**Adapter functions**, one set per lab:

- `capabilities()` returns which of `ro`/`rw`, tool narrowing, MCP, resume, turn cap, cost cap and tool-less mode the CLI enforces. `route` and `labs_problem()` refuse to put a role on a lab that cannot enforce that role's needs: a reviewer needs `ro` and no shell, the council needs tool-less mode. **MCP is Claude-only**: the quarantine and restart path depends on Claude's init event listing the tools it offers, so a non-Claude stage is refused any MCP server unless its `capabilities()` proves both tool narrowing and an offered-tools report, with a fixture test.
- `command(request)` returns the argv. For `claude`, given the same inputs `attempts()` has today (executable, add-dirs, setting sources, grants, restart path, pinned env), it must equal the argv `attempts()` builds, element for element. Slice 1 proves that with fixtures captured from `attempts()` for builder, reviewer (narrowed), holdout, docker and local add-dirs, with and without MCP, with and without resume, and the restart splice. For other labs the flags are pinned per CLI version in the adapter and proved by a fixture test against a recorded stand-in; this design does not assume any flag of `codex exec` or `gemini -p` beyond the non-interactive mode the build plan names.
- `parse_event(line)` turns one line of the CLI's output into `{"kind": "init"|"turn"|"tool"|"result"|"other", ...}` for `watch()`'s stall clock, init tool list (Claude) and result capture. A line it cannot parse is `other`, never an error, and is capped like `tail` today.
- `result(how, events, exit_code)` returns the Result below.
- `environment_checks()` returns the list of checks (`[{"check", "expect"}]`) that `verify.py` runs for that lab: CLI present and at the pinned version, base URL pointed at the lab's proxy, no real credential in the environment or the lab's config folder, proxy refuses an unlisted model. The adapter runs nothing itself (see "Where the lab check runs" below).

**Where the lab check runs.** `harness.py` is imported by `run`, which lives in `control`, where local mode holds the real Claude token, so a check there would test the wrong process. Instead `run` asks the launcher for a `verify` request with the stage's `lab`: a job container on that lab's network, with that lab's placeholder environment and session mount, running `verify.py job --lab <lab>`. It runs before the job's first stage on that lab in this run (which may be a reviewer many steps after `process()` starts), not only once at `process()` start; `run` keeps a per-run set of `(job, lab)` pairs already verified. A `fail` stops the run, as a failing isolation check does today. Claude's existing `isolated()` call becomes the `lab: claude` case of the same request.

**Result**:

| Field | Values |
|---|---|
| `outcome` | `ok`, `quota_exhausted`, `rate_limited`, `auth_error`, `timeout`, `stalled`, `limit`, `model_unavailable`, `crash` |
| `class` | The existing usage `class`: `ok`, `quota`, `transient`, `config`, `timeout`, `stall`, `limit`, `failed` (mapping below) |
| `retry_not_before` | UTC time or null (from a reset time the CLI or proxy reported) |
| `usage` | `{"input_tokens", "output_tokens", "cost_usd"}`, each a number or null |
| `cost_status` | `reported` (CLI gave a cost), `estimated` (a Claude stage with no reported cost, charged its reservation, as today), `none` (a flat-rate lab: no dollars charged; counted as one stage in the lab ledger) |
| `session` | str or null |
| `lab`, `family`, `model`, `cli_version`, `contract` | recorded on the usage row |

**Mapping to the existing class**, so `failure_class()` consumers keep working: `ok -> ok`, `quota_exhausted -> quota`, `auth_error -> config`, `timeout -> timeout`, `stalled -> stall`, `limit -> limit`, `model_unavailable -> failed` (and it moves the stage down that lab's own ladder, never another lab's, as `UNAVAILABLE` does today), `crash -> failed`. An outcome the adapter cannot decide is `crash`, never `ok`.

`rate_limited` depends on how long the limit lasts, because `transient` restarts `attempts()`'s loop:

- No `retry_not_before`, or one at most 480 s away (the longest existing retry wait): `transient`. The existing 30/120/480 s retries apply.
- `retry_not_before` more than 480 s away: `quota` for `claude` (the run halts, unchanged `RM-101` behaviour), and for a flat-rate lab a lab-full outcome that raises `Wait` for that stage with the reset time (5.6, Waiting), not three retries. Each retry under `transient` takes a fresh lab-ledger slot or dollar reservation, so a long limit must not be retried.

Only the CLI's own result is matched for quota and unavailability, never the output tail, which can carry text from the code under build. That keeps the rule `failure_class()` follows today.

**Accounting.** Claude stages keep today's dollar reservations against `stage_budget_usd`, the job budget and `daily_budget_usd`. Flat-rate stages never reserve or charge dollars: their usage rows have `cost_usd: null` and `cost_status: none`, and `spent_today()` and the job budget skip them. Charging them their reservation as an estimate would put phantom dollars on `daily_budget_usd` and trip its `Halt`, stopping Claude work for spend that costs nothing extra. Instead each flat-rate attempt takes one slot in the central lab ledger (5.5), counted against that lab's `max_stages_5h`, `max_stages_7d` and, per job, `max_stages_per_job`. A job that reaches `max_stages_per_job` on a lab is stopped with that reason, as a job over budget is today.

### 5.5 State and records

| File | Change |
|---|---|
| `jobs/<job>/job.json` `agents` | Was `{"reviewers": {name: model}}`. Becomes `{"version": 2, "builder": "<ref>", "holdout": "<ref>"|null, "reviewers": {name: "<ref>"}, "grade": "easy"|"medium"|"hard", "grade_source": "intake"|"default"|"bounded"}`. `job` reads a job without `version` as version 1 with every reference on `claude`, so jobs in flight are untouched. Written only through `job agents`, which validates it (below). |
| `jobs/<job>/usage.jsonl` | Each row gains `at` (the attempt's end time, UTC), `lab`, `family`, `model`, `contract`, `cli_version`, `cost_status`, `session`. A row without `lab` is `claude`; a row without `at` is older than this change and never counts toward a flat-rate lab. |
| `jobs/reservations.json` | Each Claude dollar reservation gains `lab` (always `claude`). Flat-rate stages never appear here. |
| `$FACTORY_HOME/labs/ledger.jsonl` | New, central, shared by every project. One row per flat-rate attempt: `{"lab", "project", "job", "agent", "at", "state": "reserved"|"used"|"released"}`. Headroom counts (5.6) read it, never the per-project usage files, because a subscription's window is shared across every project the factory serves. |
| `$FACTORY_HOME/labs/labs.lock` | New, central. `labs.lab_reserve(lab, project, job, agent, n=1)` checks the lab's reading and counts and appends the reservation in one step under this lock, so two reviewer threads or two runs (any project) cannot both pass the count before either reserves. Release and use update the row under the same lock. |
| `$FACTORY_HOME/labs/<lab>.down` | New. Written on the first `auth_error` from a lab: time and reason. While present the lab has no headroom (6.1). Removed by the operator (`factory lab-reset <lab>`), never by a stage. |
| `jobs/events.jsonl` | New typed rows: `route` (grade, grade source, each stage's chosen ref, each lab's headroom at the time, the rule that chose it), `wait` (job, stage, lab, reason, reset time), `separation` (builder family, each counted verdict's family and session, pass or refuse), `council` (seat, round, position, confidence, lab, family, or skip with reason). |
| `/run/quota/<lab>.json` | One reading file per lab proxy, same shape as `quota.json` (`5h`/`7d` with `utilization`, `status`, `reset_at`; `observed_at`, `limited_at`), written by that lab's proxy from its profile's quota header pattern. Claude's stays `quota.json` for compatibility. Read-only in `control`, never in a job container, as now. |
| `jobs/quota-status.json` | Becomes `{lab: reading}` plus each flat-rate lab's ledger counts; the dashboard shows one row per lab. |
| `jobs/<job>/council/` | `packet.md` (engine-built), `seat-<seat>-r1.md`, `seat-<seat>-r2.md`, `record.json` (the tally). Engine records: never copied into a stage's inputs except `packet.md` and, for round 2, the other seats' round-1 positions. |
| `sessions/<lab>/<job>`, `holdout-<lab>-sessions/<job>` | Each lab's CLI config folder per job, mounted by the launcher at that CLI's home config path. Claude's keep their current paths (`sessions/<job>`, `holdout-sessions/<job>`). |
| Evidence bundle | `review` entries gain `lab`, `family` and `session`; a new `separation` entry; a `council` entry is never added (it decides nothing, so it is not evidence for the merge). |

**`job agents` validation.** `job agents` refuses (exit 1, nothing saved) unless the JSON is version 1 (only `reviewers`, every value a bare Claude name) or version 2 with every field present and typed as above, every ref resolving to an enabled lab that lists the role it is used for and serves this project, and `grade` one of the three values. Version 1 input is stored as is and read as before.

### 5.6 Control flow

**Intake and routing (`RM-074`).**
1. Intake runs on `claude` as now. Its `intake.md` gains one header line, `GRADE: easy|medium|hard`. `job sync`'s intake header parse (in `factory/bin/job`, beside `RISK:` and `SURFACES:`) reads it into `job.intake.grade`; a missing or invalid value is stored as null. No extra model call: the build plan's "bounded one-shot classifier" is intake's existing call with one more bounded field (open question 3).
2. **The grade is untrusted.** Intake reads issue text, so an injected `GRADE: easy` is possible. `route` bounds it by risk: risk `high` ignores the grade (`hard`); risk `medium` turns `easy` into `medium`; only risk `low` accepts `easy`. Null is `hard`. The `route` row and `agents.grade_source` record whether the grade came from intake as written, was bounded, or was the default.
3. `route` runs exactly once, at intake: `job agents` refuses in any other stage. So the assignment (lab and model for builder, holdout and each reviewer) is fixed at intake and never re-routed. Headroom at intake is days older than the stages that use it, so `route` does not pick labs by headroom (except overflow, below); it records each lab's headroom in the `route` row for information only.
4. Builder ref: `grades[grade].builder`. Holdout and reviewers: from `routing`, `surface_reviewers` and `sensitive_reviewers` as today, then separation (below).
5. `route` writes `agents` v2 with `job agents` and appends a `route` row. If no assignment satisfies the rules, `route` exits 1 with the reason; `run` stops the job (`job stop`) with that text. It does not fall back.

**At stage time.** Before each attempt `run` checks the assigned lab's headroom (below). If the assigned model is unavailable, `run` steps down that lab's own ladder (same lab, same family). If the lab has no headroom, the stage waits (below). `run` never moves a stage to another lab after intake.

**Headroom.** A flat-rate lab has headroom for an attempt when no `<lab>.down` marker exists, (a) its latest reading in `/run/quota/<lab>.json` is below its `quota_*_pct` thresholds or the reset has passed, and (b) the ledger rows for that lab with `at` in the last 5 hours and 7 days, across every project, plus its open reservations, are below `max_stages_5h` / `max_stages_7d`, and the job's own rows on that lab are below `max_stages_per_job`. (b) is the backstop for a CLI whose responses carry no quota headers. The check and the reservation are one call, `labs.lab_reserve()`, under the central lock. `claude` keeps today's rule exactly: its reading is already global, no reading yet means stages run (`over_quota()`), because blocking a fresh proxy would never start, and its dollar reservations stay per project.

`over_quota()` becomes per lab: before an attempt it checks the attempt's own lab. A full `claude` window still raises `Halt` (unchanged behaviour). A flat-rate lab without headroom raises `Wait` for that job only.

**Waiting.** `Wait` leaves the job in its stage and moves on to other jobs; `run` appends a `wait` row. Waiting is bounded: when the first `wait` row for this job and stage is older than the lab's `max_wait_hours`, or older than the reported `reset_at` plus one hour when that is later, the next attempt stops the job (`job stop`) with the reason ("waited N hours for `<lab>`"). `job retry` starts a fresh wait. A removed lab (dropped from `labs`, its `projects`, or the project's config) does not wait: a stage assigned to it stops the job at stage start with the reason, since removal is not temporary.

Inside `review()`'s parallel pool a `Wait` from one reviewer thread does not discard the others: their spend, usage rows and review files are kept. `review()` raises `Wait` after the pool finishes; on the next run it runs only reviewers that have no review file for the current round and `COMMIT`.

**Build.** Unchanged except the builder may be any lab whose `capabilities()` include `rw`. In Phase 2 only `claude` is configured as a builder by default; another lab can build only if the operator lists `builder` in its `roles`.

**Holdouts (`RM-070` remaining work, `RM-089`).** The holdout author's family must differ from the builder's when `separation` is `required`. Its session folder stays separate (`holdout-sessions/<job>` for Claude, `holdout-<lab>-sessions/<job>` for others). Because the builder ref is fixed at intake (step 3), it cannot change after `holdouts.sh` is written.

**Review (`RM-089`).** `review()` runs reviewers as now, each on its own ref. `route` adds the red-team reviewer when `separation` is `required` (every risk), or when it is `shadow` and the risk is `medium` or `high`. So under `required` a low-risk job always has a red-team reviewer, and check (a) below never meets a job without one. The red-team reviewer gets the same read-only tool profile as the code reviewer and the same `changes.diff`, `spec.md` and `policy.md`; its instructions tell it to hunt spec loopholes, auth and tenant bypasses, boundary inputs and policy regressions, and to cite evidence or write nothing that counts. Its verdict is `APPROVE`, `CHANGES` or `BLOCKED`, counted like any reviewer's, inside the 3-round cap.

**Risk floor and sensitive reviewers keep route's rules.** At `gate -> review`, `job advance` no longer does `agents.reviewers.update(...)`. It adds only reviewer names not already present, replaces an existing reviewer's ref only with a model of the same lab at or above it on that lab's ladder (operator decision 2026-12-12; never another lab, and never onto the builder's family when it was not), and picks each new reviewer's ref with the same function `route` uses (`proc.pick_ref(role, builder_family, central, project)`), which applies lab enablement, project opt-in, capabilities and separation. If no ref satisfies them, the job stops with the reason, as `route` would have refused.

**Separation check (`RM-089`)**, in `job advance` from `review` to `approve`:
- `off`: today's rule.
- `shadow`: today's rule; append a `separation` row saying whether `required` would have passed.
- `required`: refuse the move unless (a) the `code` reviewer's and the `reviewer-redteam` reviewer's families differ from the builder's, (b) both have a verdict for the gate's `COMMIT`, and (c) the holdout author's family differs from the builder's (when holdouts are on).

**Which evidence counts.** A reviewer can have several usage rows in a round (transient retries, ladder steps, the re-run after a missing file). The family check passes only when **every** usage row for that reviewer agent in that round has a family that is not the builder's and not `unverified`; any builder-family, `unverified` or missing row refuses. The verdict is bound to the run that wrote it: `run` stamps `SESSION: <id>` into the review file beside `COMMIT:` (both engine-stamped, after the stage), and the check requires a usage row in that round with that session id. Families come from usage rows, which agents cannot write (`usage.jsonl` is in `ENGINE_RECORDS`), not from anything in the review text.

**On refusal.** `job` itself moves the job to `needs-human`, through the same code as `cmd_stop` (`stopped_in` = `review`, the reason in the hand-off), and exits 3. This bypasses the council, like every stop. `run`'s `review()` treats exit 3 as final: it does not re-run any reviewer and does not retry with a same-family reviewer. Any other refused advance keeps today's handling.

Specialist reviewers (`ux`, `ui`, `security`) may stay on the builder's family; they are extra checks, not the independent one.

**Council (`RM-066`).**

*Which jobs.* `job advance` routes a move to `needs-human` through the `council` stage only when the effective council mode is `shadow`: the central `council.mode` is `shadow` and the project config does not set `council.mode` to `off`. It decides from that mode, never from whether a `council` key exists, so a project adding the key switches nothing on and `{"mode": "off"}` in either config keeps jobs out of the stage. Nobody writes a `council` key into a project config. Stops (`job stop`: budget, timeout, stall, turn caps, route failure, separation refusal, wait bound) go straight to `needs-human` and never reach the council; stopping fast matters more than a shadow opinion on a job a limit ended. So the council sees every job `job advance` hands to a person, and `council-report` uses that set as its denominator.

*Running it.* In `run`'s `step()` for a job in `council`:
1. **Skip** when today's council count reached `max_jobs_per_day`, or the seats cannot all be reserved. A council is six runs: three seats times two rounds. Claude seats are charged to the separate `council.daily_budget_usd` (not the job budget, which is often already spent when a job reaches a person), each run capped at `seat_budget_usd`, so the Claude seats need `2 × seat_budget_usd` each (default $1 for the one Claude seat). Each flat-rate seat needs two lab-ledger slots. All of it is reserved up front, in one `lab_reserve()` call per lab plus one council-budget reservation, before round 1. If any part cannot be reserved, nothing is reserved and the council is skipped.
2. **Seats run on a safe path**, `council_seat()`, not through `attempts()`'s halt and stop handling. It catches `Halt`, `Wait` and any budget refusal from inside the seat's run, never calls `stop()`, records that seat `INVALID` with the reason, and returns. A full Claude window mid-council therefore cannot halt the run or leave the job in `council` until the reset, and a seat failure never creates `stopped_in = council`.
3. Build `packet.md` in the engine: issue title, spec acceptance criteria, gate result and `COMMIT`, each review's verdict line and evidence section, `decision.md`'s first line, `always_stop()` reasons, the diff stat (not the full diff), round count. Every quoted part is fenced and labelled as data.
4. Round 1: each seat runs with zero tools (`capabilities()` must report tool-less mode; a lab that cannot is refused at config time), the packet in its prompt, and must end with four lines: `POSITION: MERGE|REWRITE|ESCALATE`, `CONFIDENCE: <0-100>`, `WEAKEST PREMISE: ...`, `CHEAPEST TEST: ...`. The engine parses the final result text; an unparsable answer is `INVALID`.
5. Round 2: each seat gets the other seats' round-1 four lines (fenced, as data) and answers once in the same form.
6. The engine tallies round 2: majority position, or `ESCALATE` when there is no majority or any seat is `INVALID`. There is no chair model in this design; the tally is a script (open question 5).
7. Whatever happened above (skip, invalid seats, exceptions), `step()` writes `record.json` and the `council` rows and then always calls `advance(j, "needs-human")`, in a `finally`. Nothing in the council's output is read by `job`.

**Agreement.** `factory council-report <project>` joins each `record.json` with the operator's outcome for that job, from `events.jsonl` and job state:

| Operator outcome | Position it counts as |
|---|---|
| Merged by a person (`job merge` from `needs-human`) with no `job feedback` after the council | `MERGE` |
| Merged on GitHub directly (the `merged` transition from any stage) with no `job feedback` after the council | `MERGE` |
| One or more `job feedback` after the council, whatever happens next (including a later merge) | `REWRITE` |
| Closed or rejected by the operator (`closed` transition) without feedback | `ESCALATE` (the operator turned the job down; the closest of the three positions) |
| No operator decision within `council.decision_days` of the council | not counted; listed as `undecided` |

It prints per-seat and tally agreement over the last N decided jobs, and the undecided count. Report only, like `factory grade`. Whether `ESCALATE` should instead be scored separately from "turned down" is open question 9.

**Overflow (`RM-093`, Phase 3).** With `overflow.mode` on, `route` may assign the builder to the overflow lab at intake when all hold: the grade is `easy` as written by intake (not defaulted), the intake risk is `low`, the grade is in `overflow.grades`, and the primary builder lab has no headroom at that moment (the one place `route` reads headroom, because the builder must be fixed before holdouts). The `route` row records the grade's source. If the gate's risk floor later raises an overflow-built job above `low`, `job` stops it with that reason rather than passing a weaker-lab build to review at a higher risk. The overflow lab is a lab like any other: its models carry families, separation applies, its stages go through the same launcher, network, proxy, ledger and model pinning. A multi-vendor overflow CLI (`cursor-agent`) counts as a separate family only for models its proxy pins (6.1). Because headroom is counted under the central lock (5.5), overflow no longer needs `RM-014` leases for that; it still needs `RM-092` for the burst of parallel workstreams it exists to absorb. Until `RM-092` lands, `overflow.mode` other than `off` refuses the run.

### 5.7 Failure modes

| Failure | What happens | Why that fails closed |
|---|---|---|
| A lab CLI is missing or the wrong version | The per-lab `verify` request fails; the run stops before the job's first stage on that lab | Same as a failing `verify.py` check today |
| A lab's proxy route is unverified | Config refuses the lab in docker mode | No lab runs without check 7 for that lab |
| A lab's credential expires or is revoked | First `auth_error` -> class `config`, writes `<lab>.down`; that lab has no headroom, so its stages wait and then stop at the wait bound; the dashboard shows the marker; the operator renews the token and runs `factory lab-reset <lab>` | One bad credential is not retried by every stage; nothing switches to the builder's family |
| A non-Claude lab needs short-lived OAuth with refresh | Config refuses it (`credential` must be `static`) | No refresh token or auth host reaches any container (6.1) |
| Adapter cannot classify an outcome | `crash` -> `failed`; the stage fails as any failed stage does | Unknown is never `ok` |
| Lab rate limit with a reset more than 480 s away | Claude: `quota`, run halts. Flat-rate: stage `Wait`s until the reset (bounded) | A long limit is not retried three times on fresh reservations |
| Optional lab quota or stage cap full | That stage waits up to the bound, then the job stops with the reason; other jobs continue; never reassigned to another lab | Separation is not traded for throughput; jobs do not pile up silently |
| Claude quota full | Run halts (unchanged `RM-101` behaviour) | Unchanged |
| Two runs or reviewer threads race for the last slot | `lab_reserve()` checks and reserves under one central lock | No double-counted headroom across projects |
| No assignment satisfies separation | `route` exits 1; job stopped with the reason | No silent fallback to same-family review |
| Risk floor adds a reviewer at the gate | Picked with route's rules; an existing ref is only raised within its own lab's ladder (operator decision 2026-12-12), never moved to another lab; no valid ref stops the job | Separation is not undone after route |
| A review's lab cannot be determined, or any of its rows is builder-family or `unverified` | Separation check refuses | Missing evidence is not independence |
| Grade missing, invalid or injected | Missing or invalid is `hard`; any grade is bounded by risk | Untrusted text cannot weaken a medium or high-risk build |
| CLI output is malformed or huge | Unparsed lines are `other`; tail capped; result missing -> `crash` | No parsing of untrusted output as control |
| A lab returns a session id for another lab | Never passed as `resume`; resume keys are `(lab, role)` | No cross-lab session confusion |
| Council seat fails, times out, is unparsable or hits a full quota | Seat `INVALID`; tally `ESCALATE`; job goes to `needs-human` as it would anyway | Shadow output cannot move or hold a job |
| Council config set to a deciding mode | Run refused at start | Promotion needs a code change and review |
| A project config adds a `council` key | A `council.mode` other than `off` refuses the run; other council content is ignored | A project cannot switch a behaviour on |
| Overflow on before `RM-092` | Run refused at start | No unabsorbed burst |
| A project config loosens any of these | Run refused, setting named | Tighten-only, as `containers` and `quota_*_pct` today |
| Launcher gets an unknown `lab`, a lab not enabled for the role, or a lab the project has not opted into or has dropped | Request refused (exit 2), as an unknown role is today | The launcher, not the caller, decides networks and env |
| A stage asks a lab's proxy for a model that lab does not list | Proxy refuses (403) | The recorded family is the family that answered |

## 6. Security and trust boundaries

### 6.1 Who holds which credential

| Container | Holds | Never holds |
|---|---|---|
| `control` | `GH_TOKEN`; `CLAUDE_CODE_OAUTH_TOKEN` (local-mode runs only, as today); `$FACTORY_HOME` including `evidence.key` | Any non-Claude lab credential (they are only used in docker mode, through their proxies) |
| `launcher` | Docker socket; read-only `factory-home` | Any model or GitHub credential (unchanged) |
| `egress-model` (claude) | `CLAUDE_CODE_OAUTH_TOKEN` | Other labs' credentials, `GH_TOKEN` |
| `egress-model-<lab>` (new, one per lab) | That lab's static subscription credential only, from `deploy/.env`, passed only to that service | Every other credential; any refresh token |
| `egress-jobs` | Nothing | Everything |
| Job container (any lab) | A placeholder value for its own lab only | Any real credential, any other lab's placeholder or route |

Each `egress-model-<lab>` sits on its own internal network `software-factory-model-<lab>` with no address on the host side, as `software-factory-model` is configured today. The launcher attaches a job container to exactly one of them, chosen from the request's `lab`. The launcher decides with the same rules as `run`: the lab must be enabled for the role in the central config, list the project in `projects`, and not be dropped (or have the role dropped) by the project's config; it reads both configs itself. Each lab's upstream host goes on no allowlist a job container uses; like `api.anthropic.com`, it is reachable only from its proxy.

**Family is enforced at the proxy, not only declared.** The network split alone does not prove which model answered: one upstream can serve several families (`cursor-agent` serves Anthropic models), and today's proxy checks only method and path. Each lab's proxy profile therefore parses the request body's `model` field and allows only the models that lab lists in the central config with their declared family; an unlisted, missing or unparsable `model` is refused (403) and nothing is forwarded. The proxy reads the field and nothing else from the body. A lab whose wire protocol does not carry the model in a field the proxy can read, or whose upstream can silently substitute a model, records its stages as family `unverified`, which never counts as independent for separation. With pinning in place, a `codex` reviewer recorded as `openai` could not have used an Anthropic model through the factory's routes.

**Credential lifecycle.** Claude uses a long-lived `CLAUDE_CODE_OAUTH_TOKEN`. Codex and Gemini subscription logins may be short-lived OAuth access tokens with refresh tokens. Refreshing would put the refresh token in the proxy and the vendor's auth host on its allowlist, while the CLI must never reach that host. Phase 2 does not do that: a non-Claude lab is accepted only with a static long-lived token (`"credential": "static"`), proved by the spike. A lab that offers only refreshable tokens stays disabled until a proxy-side refresh design is reviewed (open question 10). An expired token is handled as in 5.7: one `auth_error`, a down marker, bounded waits, then stops with the reason.

How each non-Claude CLI accepts a pinned base URL and a placeholder credential is not yet known (build plan open question 1). This design does not assume it. The adapter slices each start with an operator-run offline spike, as `RM-087` did for Claude, and the lab stays disabled unless the spike and a check-7 variant pass. If a CLI cannot be proxied, it is not used. In-container login is excluded by hard rule 5.

### 6.2 Untrusted input paths

| Input | From | Handling |
|---|---|---|
| Issue text, spec, diff | GitHub, builder | As today: quoted data in prompts; reviewers read-only. Sent to a non-Claude vendor only for projects in that lab's `projects` list |
| Intake's `GRADE:` line | Intake, which read the issue | Bounded by risk (5.6); its source logged; overflow needs risk `low` and an intake-written `easy` |
| Review files | Any lab | Parsed only for the first verdict line and the engine-stamped `COMMIT:` and `SESSION:`; evidence text fenced as data when shown to the council |
| CLI event streams | Any lab, possibly echoing code under build | Parsed by the adapter into a closed set of kinds; size-capped; never executed; quota and unavailability matched on the CLI's own result only |
| Request bodies at a lab proxy | Job container | Only the `model` field is read, checked against the lab's list; everything else forwarded unread as today |
| Quota headers | Each lab's upstream | Read by its proxy from response headers only, never the body, never a request header (as `record_quota()` does today); written atomically |
| Council round-2 inputs | Other seats' outputs | Only the four parsed lines, fenced, length-capped; a seat cannot inject instructions beyond them |
| CLI binaries | Vendor package sources | Pinned exact versions in the Dockerfile; installed from a signed repository where one exists, otherwise by exact version with integrity hash; off by default (`ARG` empty installs nothing). Open question 6 |
| `cursor-agent` model choice | Cursor | The model is passed by the engine, pinned at the proxy, and recorded with its declared family; a model the config does not list is refused |

**Data egress.** Enabling a lab for a project sends that project's issue, spec, diff, policy and council packet to the lab's vendor under the operator's subscription terms. That is why a lab serves no project until the operator lists the project in `labs.<lab>.projects` (5.3). The operator accepts the egress per project by listing it.

### 6.3 Separation is enforced where agents cannot write

The builder ref, holdout ref and each reviewer ref are in `job.json`, written only by `job`. Each stage's lab, family and session are in `usage.jsonl`, written only by `run`; the session stamp in a review file is written by `run` after the stage. These are `ENGINE_RECORDS`, never copied into a stage's inputs. The check runs in `job advance`, which already refuses illegal moves, and the risk-floor merge in the same code applies route's rules. The proxy pins each lab to its listed models. No agent instruction is relied on (hard rule 8).

### 6.4 Local runner

With `runner` `local`, agent stages are host processes that can read the operator's CLI logins (as `evidence.py` notes for the signing key). Non-Claude labs are refused in local mode so no new credential becomes reachable from a stage. Local mode stays Claude-only, as today.

## 7. How the operator stays in control

- Every new behaviour is off until the operator turns it on in the central config: `labs` beyond `claude` (and each project's opt-in), `separation`, `council.mode`, `overflow.mode`. Each change is a recorded policy revision; every usage row names the policy it ran under.
- Projects can only tighten. Agents cannot edit either config (config stays out of worktrees).
- The council is shadow-only by construction: its key accepts only `off` or `shadow`, `TRANSITIONS["council"]` stays `{"needs-human"}`, the stage always ends in `needs-human`, and no code reads its record except the report.
- Always-stop rules, the risk floor, the 3-round cap and `supervised` merge mode are unchanged and outrank everything here.
- Removing a lab (from `labs`, from its `projects`, or in the project config) takes effect at the next stage start: a stage assigned to it stops the job with the reason. A full or down lab makes its stages wait, up to `max_wait_hours` (or the reported reset plus one hour), then stop with the reason.
- Flat-rate labs never touch `daily_budget_usd` or job budgets; they are sized by `max_stages_*`. Claude council seats spend from `council.daily_budget_usd` only.
- The dashboard shows per-lab quota, ledger counts and down markers, and the last `route` row per job; `factory council-report` shows agreement.
- Merges stay with the operator (or the assistant session the operator told to merge green PRs into the sprint branch).

## 8. Slice plan

Each slice is one PR stacked on the previous, within about 5 files and 150 changed lines, with its test in `scripts/test.sh` (no model calls, no network). Each updates `CHANGELOG.md` and its build-plan row (counted in the file list).

| # | RM | Slice | Files (about) | Acceptance criteria | Test that proves it |
|---|---|---|---|---|---|
| 1 | `RM-088` | Contract module and Claude adapter, unused by `run` | `factory/bin/harness.py`, `factory/test_harness.py`, `CHANGELOG.md`, build plan | `parse_model` handles bare and `lab:model`; taxonomy maps to every existing `class`, including the 480 s split for `rate_limited`; Claude `command()` equals `attempts()`'s argv element for element given the Request fields `exe`, `add_dirs`, `setting_sources`, `grants`, `restart_deny` | `test_harness.py`: argv equality against fixtures captured from `attempts()` (builder, narrowed reviewer, holdout, docker and local add-dirs, MCP on/off, resume on/off, restart splice); one test per taxonomy row; unknown outcome is `crash` |
| 2a | `RM-088` | `run` builds its argv with the harness | `factory/bin/run`, `factory/test_run.py`, `CHANGELOG.md` | No behaviour change; existing `test_run.py` passes unchanged | `test_run.py` end to end with the `claude` stand-in, which records its argv; a case comparing it with the slice 1 fixture |
| 2b | `RM-088` | `watch()` and result through the harness; usage row fields; resume keyed by `(lab, role)` | `factory/bin/run`, `factory/test_run.py`, `CHANGELOG.md` | Rows gain `at`, `lab`, `family`, `model`, `contract`, `cli_version`, `cost_status`, `session`; reservations gain `lab`; resume never crosses labs | New assertions on row and reservation fields; a test that fails if a row lacks `lab` or `at`; a stand-in session from another lab is not resumed |
| 3 | `RM-088` | `labs` config validation, tighten-only | `factory/bin/proc.py`, `factory/bin/run`, `factory/test_labs.py`, `CHANGELOG.md` | No `labs` block = today; missing `claude` refused; unknown ref refused; ladder crossing labs refused; lab without `max_stages_*` refused; `credential` not `static` refused; `required` without a `code` reviewer in every tier refused; project loosening refused with the setting named (including a project adding itself to `projects`); non-Claude lab in local mode refused; `council.mode` other than `off`/`shadow` refused; `overflow.mode` on refused | `test_labs.py`: one case per rule, each first shown failing against a stub that accepts everything |
| 4a | `RM-088` | Launcher protocol v2 (`lab` field) and per-lab model networks | `factory/bin/launcher`, `factory/bin/proc.py`, `factory/test_launcher.py`, `deploy/compose.yaml` (networks only) | Request without `lab` is `claude` (v1 callers keep working); unknown or disabled lab refused; lab not opted in for the project refused; lab or role dropped by the project config refused; a `codex` agent role joins only `software-factory-model-codex` and gets only its placeholder; script roles join no model network | `test_launcher.py` on `plan()` with `FACTORY_DOCKER` stand-in: argv inspected for networks and env per lab; a project-tightening case and a not-opted-in case refused |
| 4b | `RM-088` | Per-lab session folders | `factory/bin/launcher`, `factory/test_launcher.py`, `CHANGELOG.md` | A non-Claude agent stage mounts `sessions/<lab>/<job>` at that CLI's config path and never Claude's; a non-Claude holdout mounts `holdout-<lab>-sessions/<job>`; Claude paths unchanged | `test_launcher.py`: mounts per lab and role, including holdout |
| 5a | `RM-088` | Proxy per-lab profile | `deploy/proxy.py`, `deploy/test_proxy.py`, `CHANGELOG.md` | Profile allows only that lab's paths; strips client auth and injects the lab's; allows only listed `model` values (403 otherwise, nothing forwarded); writes `/run/quota/<lab>.json` from the profile's header pattern; Claude profile behaviour unchanged | `test_proxy.py` with a stand-in upstream: placeholder stripped, real token injected, unlisted and missing model refused, quota file written from headers only |
| 5b | `RM-088` | Compose services and optional CLI installs | `deploy/compose.yaml`, `deploy/Dockerfile`, `deploy/.env.example`, `CHANGELOG.md` | One `egress-model-<lab>` per lab on its own internal network with only its credential; Dockerfile `ARG`s empty install nothing, set install the pinned version with integrity check | A compose config check in `test_launcher.py` (service, network, env names per lab); a Dockerfile lint test that the default build installs no other CLI |
| 5c | `RM-088` | Codex adapter and per-lab `verify`, behind an operator spike | `factory/bin/harness.py`, `deploy/verify.py`, `factory/bin/run`, `factory/bin/launcher`, tests | Spike result recorded in the PR (static token, base URL, no other network calls); check 7 variant passes against a stand-in upstream; `run` sends a `verify` request with `lab` before the job's first stage on that lab in the run; adapter fixtures pass; MCP refused for the lab | `test_harness.py` codex fixtures; `test_run.py`: a reviewer on the stand-in lab triggers one `verify` request with that lab, after the builder stage; lab stays refused in config until the check exists |
| 6 | `RM-088` | Gemini adapter, same shape as 5c | as 5c | as 5c | as 5c |
| 7a | `RM-074` | Central lab ledger and lock; flat-rate accounting; per-lab headroom; bounded `Wait` | `factory/bin/labs.py`, `factory/bin/run`, `factory/test_labs_ledger.py`, `CHANGELOG.md` | `lab_reserve()` checks and reserves in one step under `labs.lock`, counting every project; flat-rate rows charge no dollars and skip `spent_today()`; `max_stages_per_job` stops the job; full optional lab `Wait`s, full Claude still halts; long rate limit `Wait`s, not retried; wait bound stops the job; `auth_error` writes `<lab>.down`; a reviewer's `Wait` keeps the other reviewers' files and spend | `test_labs_ledger.py`: two threads and two project folders race for the last slot, exactly one wins; `test_run.py` cases for wait vs halt, the wait bound, and a partial review pool resumed with only the missing reviewer |
| 7b | `RM-074` | Per-lab quota status and dashboard | `factory/bin/run` (status writer), `factory/bin/factory` (`status`, `lab-reset`), `factory/dashboard.html`, test, `CHANGELOG.md` | `quota-status.json` is `{lab: reading}` with ledger counts; dashboard shows one row per lab and down markers; `lab-reset` removes the marker | Test on the status writer with fixture quota files and ledger; dashboard render test on a fixture status file |
| 7c | `RM-074` | Grade parse, `agents` v2 validation, per-lab ladders | `factory/bin/job`, `factory/bin/run`, `factory/test_run.py`, `CHANGELOG.md` | `job sync` reads `GRADE:` (null when missing or invalid); `job agents` refuses bad version, unresolvable ref, role not listed, project not opted in; v1 input stored and read unchanged; `models_to_try()` walks only the stage's own lab ladder | `test_run.py`: v1 job in flight still runs; malformed v2 refused; a codex reviewer with its model unavailable never falls onto a Claude model |
| 7d | `RM-074` | Route v2 | `factory/bin/route`, `.claude/agents/intake.md`, `factory/test_route.py`, `CHANGELOG.md` | Null grade = `hard`; grade bounded by risk (high ignores it, medium raises `easy` to `medium`); `grade_source` recorded; assignment written once at intake; headroom logged in the `route` row, not used to choose (overflow aside) | `test_route.py` with fixture intake headers, including an injected `GRADE: easy` on a high-risk job |
| 8a | `RM-089` | Separation in route; red-team reviewer | `factory/bin/route`, `factory/bin/proc.py` (`pick_ref`), `.claude/agents/reviewer-redteam.md`, `factory/test_route.py`, `CHANGELOG.md` | `required`: same-family code or red-team reviewer refused at route; red-team added at every risk under `required`, medium/high under `shadow`; `unverified` family never counts | `test_route.py` with two stand-in labs, refuse then pass |
| 8b | `RM-089` | Separation in `job advance`; risk-floor merge fix; no re-run on refusal | `factory/bin/job`, `factory/bin/run`, `factory/test_run.py`, `CHANGELOG.md` | Every usage row of the reviewer in the round must be non-builder and not `unverified`; `SESSION:` stamp must match a row; refusal stops the job (`stopped_in` = `review`) and exits 3; `review()` does not re-run reviewers on exit 3; gate risk floor and sensitive merges never replace an existing ref and use `pick_ref` | `test_run.py` with two stand-in labs: a builder-family retry row refuses; a risk-raised job keeps its cross-family code reviewer; exit 3 leaves reviewer call counts unchanged |
| 8c | `RM-089` | Evidence entries | `factory/bin/job` (`write_evidence`), `factory/test_evidence.py`, `CHANGELOG.md` | `review` entries carry `lab`, `family`, `session`; a `separation` entry is chained and signed | Evidence test verifying the chain with the new entries |
| 9a | `RM-066` | Effective council mode; council run and record | `factory/bin/job`, `factory/bin/run`, `.claude/agents/council-seat.md`, `factory/test_council.py`, `CHANGELOG.md` | `job advance` uses the effective mode (central `shadow` and project not `off`), never key presence; stops bypass the council; six-run reservation up front from `council.daily_budget_usd` and the ledger, or skip; `council_seat()` catches `Halt`, `Wait` and budget refusal; job always reaches `needs-human` with no `stopped_in`; packet data fenced; tally `ESCALATE` on no majority or invalid seat | `test_council.py` with stand-in seats (valid, invalid, timed out); a case with the Claude quota full during round 1; a project config with `{"council": {}}` and central `off` does not enter `council`; asserts job stage and `record.json` |
| 9b | `RM-066` | `factory council-report` | `factory/bin/factory`, `factory/test_council.py`, `CHANGELOG.md` | Outcome mapping exactly as the 5.6 table, including GitHub-direct merges, feedback-then-merge as `REWRITE`, and `undecided` after `decision_days`; denominator is jobs that entered `council` | Report on a fixture `events.jsonl` covering each row of the table |
| 10 | `RM-093` | Overflow lab in the router (Phase 3) | `factory/bin/route`, `factory/bin/proc.py`, `factory/bin/job`, `factory/test_route.py`, `CHANGELOG.md` | Refused until `RM-092` is in; only intake-written `easy` at intake risk `low`; never `hard`; family recorded and separation applied; risk floor above `low` stops an overflow-built job | `test_route.py` overflow cases, including a defaulted grade refused; `test_run.py` risk-floor stop; config test that `overflow.mode` refuses while the prerequisite is absent |

Slices 1–4b and 5a–5b are refactors and plumbing with no new lab: they can merge before any spike. Slices 5c and 6 each wait on an operator spike. Slices 7a–9b work with only Claude plus one other lab. Open question 8 is answered by this design (separate council budget) and slice 9a builds that answer; question 9 must be answered before 9b merges. Slice 10 waits for Phase 3.

## 9. Open questions for the operator

1. **Subscription terms.** Do the Codex, Gemini and Cursor subscription terms allow unattended headless use from a scheduled factory? (Build plan open question 2.) Until answered, slices 5c, 6 and 10 stay unmerged.
2. **Proxy parity.** Will you run the offline spikes for `codex exec` and `gemini -p` (pinned base URL, static placeholder credential, model in a readable field, no other network calls), as was done for Claude in `RM-087`? A CLI that fails is left out.
3. **Grade source.** Is a `GRADE:` line from intake, bounded by risk, acceptable as the "bounded one-shot classifier", or do you want a separate classifier stage (one more call per job)?
4. **Separation scope.** Is "code reviewer and red-team reviewer from another family, plus holdouts" the right minimum for `required`, or should every reviewer be cross-family?
5. **Council chair.** Script tally (this design) or a rotating chair seat that writes a summary? A chair adds a call and an opinion the script then has to parse.
6. **CLI supply chain.** Which install source and pinning do you accept for the non-Claude CLIs if no signed repository exists?
7. **Optional-lab outage.** This design waits up to `max_wait_hours` (default 24) or the reported reset plus one hour, then stops each job with the reason. Is 24 hours right, and do you also want a page when the first job of a day starts waiting?
8. **Council budget.** Answered in this revision: Claude seats spend from a separate `council.daily_budget_usd` (default $5, $0.50 per seat run), flat-rate seats use ledger slots, and neither touches the job budget. Object before slice 9a if you want otherwise.
9. **Agreement scoring.** Should "the operator closed the job" count as agreement with `ESCALATE` (this design), or be scored as its own outcome that no position matches?
10. **Refreshable credentials.** If a lab you want only offers short-lived OAuth tokens, do you want a proxy-side refresh design (refresh token in that lab's proxy only, auth host on that proxy's allowlist only), or leave that lab out?
11. **Egress.** Your repos are private. Confirm that opting a project into a lab (listing it in `labs.<lab>.projects`) is how you accept sending its code and specs to that vendor.

## 10. Revision 2: what changed from the first review

- §4 corrected: `transient` drives the retry loop; `job stop` bypasses the council; `job agents` runs only at intake; the gate's reviewer merge replaces refs; the proxy never reads bodies; `isolated()` runs as role `builder`; usage rows have no per-row time.
- `rate_limited` split at 480 s; long limits wait (flat-rate) or halt (Claude) instead of retrying.
- Council: stops bypass it and the report's denominator says so; routing decided from the effective mode; seats on a safe path that always hands off; six runs counted and reserved up front from a separate council budget.
- Flat-rate labs counted in stages in a central ledger under one lock, never in dollars.
- Usage rows gain `at` and `lab`; reservations gain `lab`.
- Assignment fixed at intake; stage-time headroom gives a bounded wait, then a stop; a removed lab stops.
- Risk-floor and sensitive merges keep route's rules; per-lab ladders; every reviewer row must be cross-family, bound by `SESSION:`; red-team always present under `required`; refusal path defined (exit 3, no re-run).
- Proxy pins `model`; `unverified` family; static credentials only; per-lab `verify` in a job container before the first stage on that lab.
- Request gains `exe`, `add_dirs`, `setting_sources`, `grants`, `restart_deny`; MCP Claude-only.
- Grade bounded by risk, source logged; overflow needs intake-written `easy` and risk `low`; `GRADE:` parsed in `job sync`.
- `job agents` validates v2; per-project opt-in for data egress; launcher applies project tightening.
- Slices split to fit the cap; owning slices added for quota files, status and dashboard, compose services, Dockerfile installs and session folders.
- Overflow no longer depends on `RM-014` (the central lock covers headroom); it still depends on `RM-092`.
