# Multi-lab harness, quota router, cross-lab verification, shadow council and overflow pool — design

**Status:** proposed, not approved. Docs only: nothing in this file is built.
**Roadmap rows:** `RM-088` (CLI Harness Adapter & Contract), `RM-074` (quota-aware and grade-based router), `RM-089` (cross-lab verification and red-team gate), `RM-066` (3-lab Shadow Dev Council), `RM-093` (Cursor CLI overflow pool). See the [Feature register](../build-plan.md#feature-register) and the Phase 2 and Phase 3 sections of the [build plan](../build-plan.md).
**Depends on:** `RM-005` (job containers, merged slices 1–9), `RM-087` (zero-credential model proxy), `RM-101` (quota gate and failure class), `RM-070` (holdouts, slice 1), `RM-041` (council slot), `RM-091` (evidence bundle, slice 1), and for `RM-093` also `RM-014` (durable scheduler) and `RM-092` (parallel DAG workstreams).

## 1. Problem

Every agent stage today is one headless `claude -p` run. The builder, the holdout author, every reviewer and the approver are the same lab. So:

- A reviewer shares its builder's blind spots. Hard rule 1 asks for an independent verifier; a second session of the same model family is independent in context but not in training.
- The holdout checks (`RM-070`) are written by the same lab that will try to pass them.
- One subscription's 5-hour and 7-day windows cap the whole factory. When the window fills, `run` halts (`RM-101`) even though the operator pays for other flat-rate subscriptions that sit idle.
- The `council` stage slot exists but does nothing, so there is no data on whether a council would agree with the operator, which L3 needs (build plan, Autonomy levels).

## 2. Goals

1. One versioned contract (`RM-088`) that runs a stage on `claude`, `codex` or `gemini` (and later `cursor-agent`) and returns one typed result, so `factory/bin/run` stops knowing any CLI's flags.
2. A router (`RM-074`) that picks a lab and a model for each stage from the job's grade, the routing tables and each lab's quota headroom, deterministically, and logs why.
3. Script-enforced lab separation (`RM-089`): the lab that built a branch never writes its holdouts and never casts the verdict that counts as its independent review. A read-only red-team reviewer looks for loopholes.
4. A shadow council (`RM-066`) of three labs that records a recommendation on every job that reaches a person, and changes nothing.
5. An overflow builder pool (`RM-093`, Phase 3) that takes easy work when the primary builder lab has no headroom.
6. All of it at zero incremental API spend: only flat-rate subscription CLIs. The Claude subscription stays mandatory; every other lab is optional.

## 3. Non-goals

- A paid API or multi-provider gateway (`RM-020`, Phase 5). No API keys billed per token.
- Letting any model choose the next stage. `factory run` and `factory/bin/job` keep the control flow.
- Giving the council merge, rewrite or escalate power. Promotion out of shadow mode is a separate, reviewed policy decision after L3 evidence exists.
- Running a non-Claude lab without a verified zero-credential route. No lab logs in inside a job container.
- Running a non-Claude lab with the `local` runner (see 6.4).
- Steering a stage mid-run, or mixing labs inside one stage.
- Choosing the operator's subscriptions or deciding whether their terms allow unattended runs (open question 1).

## 4. What exists today

All references are to `origin/sprint/weekend` at the time of writing.

| Area | What it does now | Where |
|---|---|---|
| Stage invocation | `attempts()` builds a `claude -p` argv: `--append-system-prompt-file`, `--model`, `--output-format stream-json`, `--setting-sources`, `--strict-mcp-config`, `--settings` (pinned env), `--mcp-config`, `--disallowedTools`, `--max-turns`, `--max-budget-usd`, `--permission-mode dontAsk`, `--tools`, `--allowedTools`, `--add-dir`, optional `--resume`. The CLI is `FACTORY_CLAUDE` (default `claude`), which tests replace with a stand-in. | `factory/bin/run`: `CLAUDE`, `attempts()`, `run_agent()` |
| Output parsing | `watch()` reads the stream-json events, enforces the timeout and stall limit, and returns `(how, result, tail, spoke)`. | `factory/bin/run`: `watch()` |
| Failure class | `failure_class()` labels each usage row `ok`, `timeout`, `stall`, `limit`, `quota`, `transient`, `config` or `failed` from the CLI's result text, using the `QUOTA`, `TRANSIENT`, `LOGIN` and `UNAVAILABLE` regexes. Only `quota` decides anything (it halts the run). | `factory/bin/run`: `failure_class()` |
| Model fallback | `model_ladder` (best first); `models_to_try()` steps down only on the CLI's own "model unavailable" report; `DOWN` remembers unavailable models for the run. | `factory/bin/run`: `LADDER`, `models_to_try()` |
| Budgets | Per-attempt reservation against job and daily budgets under `budget_lock()`, written to `reservations.json`; the attempt's cap is the CLI's `--max-budget-usd`. | `factory/bin/run`: `budget_room()`, `reserve()`, `release()` |
| Quota gate | `egress-model` reads Anthropic's `anthropic-ratelimit-unified-(5h|7d)-*` response headers into `/run/quota/quota.json`; `over_quota()` halts before a stage at `quota_5h_pct` / `quota_7d_pct` (central 95, tighten-only); `quota_clear()` and `quota_seen()` handle mid-stage 429s and blind readings. | `deploy/proxy.py`: `record_quota()`; `factory/bin/run`: `over_quota()`, `quota_clear()`, `quota_seen()` |
| Routing | `route` maps intake's `risk` and `surfaces` through `config.json` `routing` and `surface_reviewers` to `{"reviewers": {name: model}}` and records it with `job agents`. `job` raises the risk from changed paths (`risk_floor()`, `RM-040`) and adds `sensitive_reviewers`, never lowers. | `factory/bin/route`: `main()`; `factory/bin/job`: `risk_floor()`, the `gate` branch of `advance` |
| Reviews | `review()` writes `changes.diff`, runs reviewers in parallel with read-only tools, stamps `COMMIT:` into each review, checks that the branch did not change, and advances on the verdict set. | `factory/bin/run`: `review()` |
| Holdouts | The `holdout` agent writes `holdouts.sh` from `spec.md` before the first build; its Claude session folder is separate (`holdout-sessions/<job>`); `holdouts.sh` is an engine record never copied into a stage's inputs; the gate runs it. | `factory/bin/run`: `build()`; `factory/bin/launcher`: `plan()`; `factory/bin/proc.py`: `ENGINE_RECORDS`; `factory/bin/gate`: `run_holdouts()` |
| Council slot | `TRANSITIONS["council"] = {"needs-human"}`. When `config.json` has a `council` key, a move to `needs-human` goes to `council` first; `run`'s `step()` passes it straight to `needs-human`. | `factory/bin/job`: `TRANSITIONS`, `advance`; `factory/bin/run`: `step()` |
| Always-stop | `always_stop()` (human-merge label, sensitive paths, `risk_tiers` tier 2) outranks reviews, approver and any council. | `factory/bin/job`: `always_stop()` |
| Launcher protocol | One JSON line with exactly `project`, `job`, `role`, `command`, `env`. Roles are the agent files in `.claude/agents/` plus the script roles. Agent roles join `software-factory-model` and get `ANTHROPIC_BASE_URL` and a placeholder `CLAUDE_CODE_OAUTH_TOKEN` (`MODEL_ENV`); script roles never do. | `factory/bin/launcher`: `FIELDS`, `ROLES`, `MODEL_ENV`, `plan()` |
| Credentials | `egress-model` holds `CLAUDE_CODE_OAUTH_TOKEN`, accepts only `POST /v1/messages` and `/v1/messages/count_tokens`, strips client auth, injects the real bearer token, forwards over checked TLS. `control` also has the token (local mode) and `GH_TOKEN`. Job containers get neither. `api.anthropic.com` is on the control list only. | `deploy/compose.yaml`; `deploy/proxy.py`; `deploy/allow/control.txt` |
| Isolation proof | `verify.py job` runs checks 1–7 in a job container before its first stage; check 7 proves zero real model credentials and the proxy's behaviour for Claude Code. | `deploy/verify.py` |
| Image | One image with Claude Code and `gh` from signed apt repositories, `CLAUDE_VERSION` pin. No other lab CLI. | `deploy/Dockerfile` |
| Evidence | `write_evidence()` chains commit, spec ACs, gate, each review verdict and its `COMMIT`, every usage row and the policy revisions, HMAC-signed with `$FACTORY_HOME/evidence.key`. | `factory/bin/job`: `write_evidence()`; `factory/bin/evidence.py` |
| Grading | `factory grade` labels factory merges `reverted`, `hot-fixed` or `clean` 14 days on (`RM-063`). It is unrelated to the router's job grade below; the router never writes `grading.jsonl`. | `factory/bin/grade` |

## 5. Design

### 5.1 Terms

- **Lab**: a configured CLI entry in the central `labs` block, such as `claude`, `codex`, `gemini`, `cursor`.
- **Family**: who trained the model a stage ran on (`anthropic`, `openai`, `google`, ...). Separation (`RM-089`) compares families, not labs, because one CLI can serve another vendor's models (`cursor-agent` can run Anthropic models). Each model a lab lists names its family.
- **Model reference**: the string the routing tables already hold. A bare name (`sonnet`) means the `claude` lab, so every existing `config.json` keeps working. `codex:<model>` names another lab.
- **Grade**: `easy`, `medium` or `hard`, a size-and-difficulty estimate for the build. It is separate from `risk` (`low`/`medium`/`high`), which decides reviewers and always-stop and which a grade never lowers.

### 5.2 Components

| Component | Kind | Owns |
|---|---|---|
| `factory/bin/harness.py` | new stdlib module | The contract: request and result shapes, `CONTRACT_VERSION`, model-reference parsing, the outcome taxonomy and its mapping to usage `class`, and one adapter per lab (`command()`, `parse_event()`, `result()`, `capabilities()`, `test_environment()`). No I/O except what `test_environment()` runs. |
| `factory/bin/run` | changed | Calls the harness instead of building a `claude` argv; keeps `watch()`, budgets, quota gate, retries and the ladder. Gains the council step. |
| `factory/bin/route` | changed | Records a lab-qualified model for the builder, holdout author and each reviewer; applies grade, headroom and separation; refuses an assignment it cannot satisfy. |
| `factory/bin/job` | changed | Refuses `review -> approve` without a counted verdict from a family other than the builder's when separation is `required`. Records each verdict's lab and family from usage rows. Stays the only writer of job state. |
| `factory/bin/launcher` | changed | Protocol v2 adds a `lab` field; attaches only that lab's model network and placeholder environment. |
| `deploy/proxy.py` | changed | `PROXY_MODE=model` gains a per-lab profile (upstream host, allowed paths, auth header name and scheme, quota header pattern). One container per lab. |
| `deploy/compose.yaml` | changed | One `egress-model-<lab>` service and one internal network `software-factory-model-<lab>` per enabled non-Claude lab. The existing `egress-model` stays the `claude` one. |
| `deploy/verify.py` | changed | Check 7 runs per enabled lab: zero real credentials for that lab, base URL pinned, proxy refuses other paths. |
| `deploy/Dockerfile` | changed | Optional pinned installs of the other CLIs, off by default. |
| `.claude/agents/reviewer-redteam.md` | new | Read-only adversarial reviewer. |
| `.claude/agents/council-seat.md` | new | Tool-less seat instructions (one file; the seat's angle comes from the prompt). |
| `factory council-report <project>` | new subcommand | Agreement of council records with operator decisions. Report only. |

### 5.3 Configuration (central `$FACTORY_HOME/config.json`)

New keys. Only the operator edits this file; `proc.record_policy()` already records every change as a policy revision, and every usage row carries the policy id.

```json
"labs": {
  "claude": {"family": "anthropic", "models": {"fable": "anthropic", "opus": "anthropic", "sonnet": "anthropic", "haiku": "anthropic"},
             "roles": "*"},
  "codex":  {"family": "openai", "models": {"<model>": "openai"},
             "roles": ["holdout", "reviewer-code", "reviewer-redteam", "council-seat"],
             "max_stages_5h": 20, "max_stages_7d": 200, "quota_5h_pct": 90, "quota_7d_pct": 90},
  "gemini": {"family": "google", "models": {"<model>": "google"},
             "roles": ["reviewer-code", "reviewer-redteam", "council-seat"],
             "max_stages_5h": 20, "max_stages_7d": 200}
},
"separation": "off",
"grades": {"easy": {"builder": "sonnet"}, "medium": {"builder": "opus"}, "hard": {"builder": "fable"}},
"council": {"mode": "off", "seats": {"architect": "fable", "risk": "codex:<model>", "product": "gemini:<model>"},
            "max_jobs_per_day": 10},
"overflow": {"mode": "off", "lab": "cursor", "grades": ["easy"]}
```

Rules, each checked by a new `proc.labs_problem(central, project)` at the start of every run, the same way `containers_problem()` and the `quota_*_pct` checks refuse a run today:

- `claude` must be present. A config without it refuses the run (the Claude subscription is mandatory). With no `labs` block at all, the engine behaves exactly as today: one lab, `claude`, every role.
- Each lab's `roles` lists agent names from `.claude/agents/` or `"*"`. A role a lab does not list cannot be routed to it.
- Every model reference used in `routing`, `surface_reviewers`, `sensitive_reviewers`, `grades`, `council.seats` and `model_ladder` must resolve to an enabled lab and a listed model.
- `separation` is `off`, `shadow` or `required`. `council.mode` is `off` or `shadow`; any other value refuses the run, so `council` cannot be switched to a deciding mode by config.
- A project's `config.json` may only tighten: drop a lab, drop roles from a lab, lower `max_stages_*` or `quota_*_pct`, raise `separation` (`off` < `shadow` < `required`), or set `council.mode` / `overflow.mode` to `off`. A looser project value refuses the run and names the setting.
- A non-Claude lab with `runner` not `docker` refuses the run (6.4).

### 5.4 The harness contract (`RM-088`)

`harness.py` exposes `CONTRACT_VERSION = 1` and these shapes. They are plain dicts validated by the module, not classes, to stay within the stdlib-only, no-framework conventions.

**Request** (built by `run`):

| Field | Type | Meaning |
|---|---|---|
| `lab`, `model` | str | From `parse_model("codex:<model>")`; a bare name is `("claude", name)`. |
| `role` | str | Agent name; must be in the lab's `roles`. |
| `prompt` | str | The header plus the stage message `run` builds today. |
| `instructions` | path | The agent file body `run` already writes to `agent-<role>.md`. |
| `workspace` | `"ro"` or `"rw"` | Only `builder` is `rw`. The launcher's mounts (`WRITES_WORK`) are the enforcement; this field lets the adapter refuse a mismatch. |
| `tools`, `allow`, `deny` | list | The tool profile `run` passes today. |
| `mcp_config` | path or null | The per-stage MCP file. |
| `max_turns`, `cap_usd` | int, float | Limits; `cap_usd` may be ignored by a lab that has no cost cap (see `cost_status`). |
| `resume` | str or null | Session id from a previous result of the same lab. A session id from another lab is never passed. |
| `pinned_env` | dict | The pinned route values (`proc.login_route()` for Claude; the lab's own for others). |

**Adapter functions**, one set per lab:

- `capabilities()` returns which of `ro`/`rw`, tool narrowing, MCP, resume, turn cap and cost cap the CLI enforces. `route` refuses to put a role on a lab that cannot enforce that role's needs; a reviewer needs `ro` and no shell, the council needs no tools at all.
- `command(request)` returns the argv. For `claude` it must be byte-for-byte the argv `attempts()` builds today; slice 1 proves that with a fixture test before anything else moves. For other labs the flags are pinned per CLI version in the adapter and proved by a fixture test against a recorded stand-in; this design does not assume any flag of `codex exec` or `gemini -p` beyond the non-interactive mode the build plan names.
- `parse_event(line)` turns one line of the CLI's output into `{"kind": "turn"|"tool"|"result"|"other", ...}` for `watch()`'s stall clock and result capture. A line it cannot parse is `other`, never an error, and is capped like `tail` today.
- `result(how, events, exit_code)` returns the Result below.
- `test_environment()` returns `[{"check", "status": "pass"|"warn"|"fail", "detail"}]`: CLI present and at the pinned version, base URL pointed at the lab's proxy, no real credential in the environment or the lab's config folder. `run` calls it with `verify.py job` before a job's first stage on that lab; any `fail` stops the run, as a failing isolation check does today.

**Result**:

| Field | Values |
|---|---|
| `outcome` | `ok`, `quota_exhausted`, `rate_limited`, `auth_error`, `timeout`, `stalled`, `limit`, `model_unavailable`, `crash` |
| `class` | The existing usage `class`: `ok`, `quota`, `transient`, `config`, `timeout`, `stall`, `limit`, `failed` (mapping below) |
| `retry_not_before` | UTC time or null (from a reset time the CLI or proxy reported) |
| `usage` | `{"input_tokens", "output_tokens", "cost_usd"}`, each a number or null |
| `cost_status` | `reported` (CLI gave a cost), `estimated` (engine charged the reservation, as today when `total_cost_usd` is missing), `none` (a flat-rate CLI that reports no cost: charged at the reservation, marked `estimated` on the usage row, exactly as `run` does today for a missing cost) |
| `session` | str or null |
| `lab`, `family`, `model`, `cli_version`, `contract` | recorded on the usage row |

Mapping to the existing class, so `failure_class()` consumers keep working: `ok -> ok`, `quota_exhausted -> quota`, `rate_limited -> transient`, `auth_error -> config`, `timeout -> timeout`, `stalled -> stall`, `limit -> limit`, `model_unavailable -> failed` (and it moves the stage down that lab's ladder, as `UNAVAILABLE` does today), `crash -> failed`. An outcome the adapter cannot decide is `crash`, never `ok`.

Only the CLI's own result is matched for quota and unavailability, never the output tail, which can carry text from the code under build. That keeps the rule `failure_class()` follows today.

### 5.5 State and records

| File | Change |
|---|---|
| `jobs/<job>/job.json` `agents` | Was `{"reviewers": {name: model}}`. Becomes `{"version": 2, "builder": "<ref>", "holdout": "<ref>"|null, "reviewers": {name: "<ref>"}, "grade": "easy"|"medium"|"hard"|null}`. `job` reads a job without `version` as version 1 with every reference on `claude`, so jobs in flight are untouched. Written only through `job agents`. |
| `jobs/<job>/usage.jsonl` | Each row gains `lab`, `family`, `contract`, `cli_version`, `cost_status`. A row without `lab` is `claude`. |
| `jobs/events.jsonl` | New typed rows: `route` (grade, each stage's chosen ref, each lab's headroom at the time, the rule that chose it), `separation` (builder family, each counted verdict's family, pass or refuse), `council` (seat, round, position, confidence, lab, family). |
| `/run/quota/<lab>.json` | One reading file per lab proxy, same shape as `quota.json` (`5h`/`7d` with `utilization`, `status`, `reset_at`; `observed_at`, `limited_at`). Claude's stays `quota.json` for compatibility. Read-only in `control`, never in a job container, as now. |
| `jobs/quota-status.json` | Becomes `{lab: reading}`; the dashboard shows one row per lab. |
| `jobs/<job>/council/` | `packet.md` (engine-built), `seat-<seat>-r1.md`, `seat-<seat>-r2.md`, `record.json` (the tally). Engine records: never copied into a stage's inputs except `packet.md` and, for round 2, the other seats' round-1 positions. |
| Evidence bundle | `review` entries gain `lab` and `family`; a new `separation` entry; a `council` entry is never added (it decides nothing, so it is not evidence for the merge). |

### 5.6 Control flow

**Intake and routing (`RM-074`).**
1. Intake runs on `claude` as now. Its `intake.md` gains one line, `GRADE: easy|medium|hard`. No extra model call: the build plan's "bounded one-shot classifier" is intake's existing call with one more bounded field (open question 3 asks the operator to confirm this choice).
2. `route` reads `risk`, `surfaces` and `grade`. An invalid or missing grade is `hard`, which picks the strongest builder: the conservative default spends more quota but never gives a hard job a weak model.
3. Builder ref: `grades[grade].builder`. If that lab has no headroom (below), the router walks that lab's `model_ladder` downward only (as `models_to_try()` does), then, in Phase 3 with `overflow.mode` on and the grade in `overflow.grades`, the overflow lab. It never moves a job to a stronger model to dodge quota, and it never moves a `hard` job to overflow.
4. Holdout and reviewers: from `routing`, `surface_reviewers` and `sensitive_reviewers` as today, then separation (below).
5. `route` writes `agents` v2 with `job agents` and appends a `route` row. If no assignment satisfies the rules, `route` exits 1 with the reason; `run` stops the job (`job stop`) with that text. It does not fall back.

**Headroom.** A lab has headroom for a stage when (a) its latest reading is below its `quota_*_pct` thresholds or reset has passed, and (b) the count of its usage rows in the last 5 hours and 7 days, plus its open reservations in `reservations.json`, is below `max_stages_5h` / `max_stages_7d`. (b) is the backstop for a CLI whose responses carry no quota headers. A lab with no reading and no `max_stages_*` caps has no headroom: an optional lab must have a measurable limit before it gets work. `claude` keeps today's rule exactly: no reading yet means stages run (`over_quota()`), because blocking a fresh proxy would never start.

`over_quota()` becomes per lab: before an attempt it checks the attempt's own lab. A full `claude` window still halts the run (unchanged behaviour). A full optional lab does not halt the run; the stage that needed it waits (the job stays in its stage, `Wait`), and other jobs carry on.

**Build.** Unchanged except the builder may be any lab whose `capabilities()` include `rw`. In Phase 2 only `claude` is configured as a builder by default; another lab can build only if the operator lists `builder` in its `roles`.

**Holdouts (`RM-070` remaining work, `RM-089`).** The holdout author's family must differ from the builder's when `separation` is `required`. Its session folder stays separate (`holdout-sessions/<job>`, generalised to `holdout-<lab>-sessions/<job>`). The holdout is written before the first build, so the builder ref must be fixed at route time and not change later in the job; `route` refuses to change the builder of a job that already has `holdouts.sh`.

**Review (`RM-089`).** `review()` runs reviewers as now, each on its own ref. The red-team reviewer is added by `route` when `separation` is not `off` and the risk is `medium` or `high` (operator may tighten to all risks). It gets the same read-only tool profile as the code reviewer and the same `changes.diff`, `spec.md` and `policy.md`; its instructions tell it to hunt spec loopholes, auth and tenant bypasses, boundary inputs and policy regressions, and to cite evidence or write nothing that counts. Its verdict is `APPROVE`, `CHANGES` or `BLOCKED`, counted like any reviewer's, inside the 3-round cap.

**Separation check (`RM-089`)**, in `job advance` from `review` to `approve`:
- `off`: today's rule.
- `shadow`: today's rule; append a `separation` row saying whether `required` would have passed.
- `required`: refuse the move unless (a) the code reviewer's and the red-team reviewer's families differ from the builder's, (b) both have a verdict for the gate's `COMMIT`, and (c) the holdout author's family differs from the builder's (when holdouts are on). Families come from the usage rows `run` wrote for those stages, which agents cannot write (`usage.jsonl` is in `ENGINE_RECORDS`), not from anything in the review text. On refusal the job goes to `needs-human` with the reason; it does not retry with a same-family reviewer.

Specialist reviewers (`ux`, `ui`, `security`) may stay on the builder's family; they are extra checks, not the independent one.

**Council (`RM-066`).** When `council.mode` is `shadow`, the project's `config.json` gets the `council` key, so `job` already routes a move to `needs-human` through the `council` stage (`TRANSITIONS` unchanged). In `run`'s `step()`:
1. Skip, recording a `council` row with the reason, when: today's council count reached `max_jobs_per_day`; any seat's lab has no headroom; or the job budget has less room than three seats need. A skip never halts the run and never delays the hand-off.
2. Build `packet.md` in the engine: issue title, spec acceptance criteria, gate result and `COMMIT`, each review's verdict line and evidence section, `decision.md`'s first line, `always_stop()` reasons, the diff stat (not the full diff), round count. Every quoted part is fenced and labelled as data.
3. Round 1: each seat runs with zero tools (`capabilities()` must report tool-less mode; a lab that cannot is refused at config time), the packet in its prompt, and must end with four lines: `POSITION: MERGE|REWRITE|ESCALATE`, `CONFIDENCE: <0-100>`, `WEAKEST PREMISE: ...`, `CHEAPEST TEST: ...`. The engine parses the final result text; an unparsable answer is recorded as `INVALID` for that seat.
4. Round 2: each seat gets the other seats' round-1 four lines (fenced, as data) and answers once in the same form.
5. The engine tallies round 2: majority position, or `ESCALATE` when there is no majority or any seat is `INVALID`. There is no chair model in this design; the tally is a script (open question 5).
6. Write `record.json` and the `council` rows, then `advance(j, "needs-human")` exactly as today. Nothing in the council's output is read by `job`.

**Agreement.** `factory council-report <project>` joins `record.json` with what the operator did next, from `events.jsonl`: a merge by a person counts as `MERGE`, `job feedback` as `REWRITE`, a reject or a close as `ESCALATE`. It prints per-seat and tally agreement over the last N jobs. Report only, like `factory grade`.

**Overflow (`RM-093`, Phase 3).** With `overflow.mode` on, the router may assign the builder to the overflow lab for grades in `overflow.grades` when the primary builder lab lacks headroom (step 3 above). The overflow lab is a lab like any other: its models carry families, separation applies to them, and its stages go through the same launcher, network and proxy rules. It depends on `RM-014` leases so two runs cannot both count the same headroom, and on `RM-092` for the burst of parallel workstreams it exists to absorb. Until both land, `overflow.mode` other than `off` refuses the run.

### 5.7 Failure modes

| Failure | What happens | Why that fails closed |
|---|---|---|
| A lab CLI is missing or the wrong version | `test_environment()` fails; the run stops before the job's first stage on that lab | Same as a failing `verify.py` check today |
| A lab's proxy route is unverified | Config refuses the lab in docker mode | No lab runs without check 7 for that lab |
| Adapter cannot classify an outcome | `crash` -> `failed`; the stage fails as any failed stage does | Unknown is never `ok` |
| Optional lab quota full | That stage waits; other jobs continue; never reassigned to the builder's family | Separation is not traded for throughput |
| Claude quota full | Run halts (unchanged `RM-101` behaviour) | Unchanged |
| Optional lab has no reading and no stage caps | No headroom; route refuses to assign it | No unmeasured spend on a lab |
| No assignment satisfies separation | `route` exits 1; job stopped with the reason | No silent fallback to same-family review |
| A review's lab cannot be determined (missing usage row) | Separation check counts it as the builder's family | Missing evidence is not independence |
| Grade missing or invalid | `hard` | Spends more quota; never under-powers a job |
| CLI output is malformed or huge | Unparsed lines are `other`; tail capped; result missing -> `crash` | No parsing of untrusted output as control |
| A lab returns a session id for another lab | Never passed as `resume`; resume keys are `(lab, role)` | No cross-lab session confusion |
| Council seat fails, times out or is unparsable | Seat `INVALID`; tally `ESCALATE`; job goes to `needs-human` as it would anyway | Shadow output cannot move a job |
| Council config set to a deciding mode | Run refused at start | Promotion needs a code change and review |
| Overflow on before `RM-014`/`RM-092` | Run refused at start | No double-counted headroom |
| A project config loosens any of these | Run refused, setting named | Tighten-only, as `containers` and `quota_*_pct` today |
| Launcher gets an unknown `lab` or a lab not enabled for the role | Request refused (exit 2), as an unknown role is today | The launcher, not the caller, decides networks and env |

## 6. Security and trust boundaries

### 6.1 Who holds which credential

| Container | Holds | Never holds |
|---|---|---|
| `control` | `GH_TOKEN`; `CLAUDE_CODE_OAUTH_TOKEN` (local-mode runs only, as today); `$FACTORY_HOME` including `evidence.key` | Any non-Claude lab credential (they are only used in docker mode, through their proxies) |
| `launcher` | Docker socket; read-only `factory-home` | Any model or GitHub credential (unchanged) |
| `egress-model` (claude) | `CLAUDE_CODE_OAUTH_TOKEN` | Other labs' credentials, `GH_TOKEN` |
| `egress-model-<lab>` (new, one per lab) | That lab's subscription credential only, from `deploy/.env`, passed only to that service | Every other credential |
| `egress-jobs` | Nothing | Everything |
| Job container (any lab) | A placeholder value for its own lab only | Any real credential, any other lab's placeholder or route |

Each `egress-model-<lab>` sits on its own internal network `software-factory-model-<lab>` with no address on the host side, as `software-factory-model` is configured today. The launcher attaches a job container to exactly one of them, chosen from the request's `lab`, which must be enabled for the role in the central config it reads itself. A `codex` reviewer cannot reach the Claude proxy, so a stage recorded as `openai` family could not have used an Anthropic model through the factory's routes. Each lab's upstream host goes on no allowlist a job container uses; like `api.anthropic.com`, it is reachable only from its proxy.

How each non-Claude CLI accepts a pinned base URL and a placeholder credential is not yet known (build plan open question 1). This design does not assume it. Slices 4 and 5 each start with an operator-run offline spike, as `RM-087` did for Claude, and the lab stays disabled unless the spike and a check-7 variant pass. If a CLI cannot be proxied, it is not used. In-container login is excluded by hard rule 5.

### 6.2 Untrusted input paths

| Input | From | Handling |
|---|---|---|
| Issue text, spec, diff | GitHub, builder | As today: quoted data in prompts; reviewers read-only |
| Review files | Any lab | Parsed only for the first verdict line and `COMMIT:` (engine-stamped); evidence text fenced as data when shown to the council |
| CLI event streams | Any lab, possibly echoing code under build | Parsed by the adapter into a closed set of kinds; size-capped; never executed; quota and unavailability matched on the CLI's own result only |
| Quota headers | Each lab's upstream | Read by its proxy from response headers only, never the body, never a request header (as `record_quota()` does today); written atomically |
| Council round-2 inputs | Other seats' outputs | Only the four parsed lines, fenced, length-capped; a seat cannot inject instructions beyond them |
| CLI binaries | Vendor package sources | Pinned exact versions in the Dockerfile; installed from a signed repository where one exists, otherwise by exact version with integrity hash; off by default (`ARG` empty installs nothing). Open question 6 |
| `cursor-agent` model choice | Cursor | The model is passed by the engine and recorded with its declared family; a family the config does not list is refused |

### 6.3 Separation is enforced where agents cannot write

The builder ref, holdout ref and each reviewer ref are in `job.json`, written only by `job`. Each stage's lab and family are in `usage.jsonl`, written only by `run`. Both are `ENGINE_RECORDS`, never copied into a stage's inputs. The check runs in `job advance`, which already refuses illegal moves. No agent instruction is relied on (hard rule 8).

### 6.4 Local runner

With `runner` `local`, agent stages are host processes that can read the operator's CLI logins (as `evidence.py` notes for the signing key). Non-Claude labs are refused in local mode so no new credential becomes reachable from a stage. Local mode stays Claude-only, as today.

## 7. How the operator stays in control

- Every new behaviour is off until the operator turns it on in the central config: `labs` beyond `claude`, `separation`, `council.mode`, `overflow.mode`. Each change is a recorded policy revision; every usage row names the policy it ran under.
- Projects can only tighten. Agents cannot edit either config (config stays out of worktrees).
- The council is shadow-only by construction: its key accepts only `off` or `shadow`, `TRANSITIONS["council"]` stays `{"needs-human"}`, and no code reads its record except the report.
- Always-stop rules, the risk floor, the 3-round cap and `supervised` merge mode are unchanged and outrank everything here.
- Removing a lab from `labs` takes effect at the next stage start; jobs routed to it wait or stop with the reason.
- The dashboard shows per-lab quota and the last `route` row per job; `factory council-report` shows agreement.
- Merges stay with the operator (or the assistant session the operator told to merge green PRs into the sprint branch).

## 8. Slice plan

Each slice is one PR stacked on the previous, within about 5 files and 150 changed lines, with its test in `scripts/test.sh` (no model calls, no network). Each updates `CHANGELOG.md` and its build-plan row.

| # | RM | Slice | Files (about) | Acceptance criteria | Test that proves it |
|---|---|---|---|---|---|
| 1 | `RM-088` | Contract module and Claude adapter, unused by `run` | `factory/bin/harness.py`, `factory/test_harness.py`, `CHANGELOG.md`, build plan | `parse_model` handles bare and `lab:model`; taxonomy maps to every existing `class`; Claude `command()` equals `attempts()`'s argv for builder, reviewer (narrowed), holdout, with and without MCP and resume | `test_harness.py`: argv equality against fixtures captured from `attempts()`; one test per taxonomy row; unknown outcome is `crash` |
| 2 | `RM-088` | `run` calls the harness for Claude; usage rows gain `lab`, `family`, `contract`, `cost_status` | `factory/bin/run`, `factory/test_run.py`, `CHANGELOG.md` | No behaviour change; existing `test_run.py` passes unchanged; new fields present | `test_run.py` end to end with the `claude` stand-in; a new assertion on the usage row fields; a test that fails if a row lacks `lab` |
| 3 | `RM-088` | `labs` config validation, tighten-only | `factory/bin/proc.py`, `factory/bin/run`, `factory/test_labs.py`, `CHANGELOG.md` | No `labs` block = today; missing `claude` refused; unknown ref refused; project loosening refused with the setting named; non-Claude lab in local mode refused; `council.mode` other than `off`/`shadow` refused | `test_labs.py`: one case per rule, each first shown failing against a stub that accepts everything |
| 4 | `RM-088` | Launcher protocol v2 (`lab` field) and per-lab model networks | `factory/bin/launcher`, `factory/bin/proc.py`, `factory/test_launcher.py`, `deploy/compose.yaml` | Request without `lab` is `claude` (v1 callers keep working); unknown or disabled lab refused; a `codex` agent role joins only `software-factory-model-codex` and gets only its placeholder; script roles join no model network | `test_launcher.py` on `plan()` with `FACTORY_DOCKER` stand-in: argv inspected for networks and env per lab |
| 5 | `RM-088` | Codex adapter and proxy profile, behind an operator spike | `factory/bin/harness.py`, `deploy/proxy.py`, `deploy/verify.py`, tests | Spike result recorded in the PR; proxy profile allows only that lab's paths and injects its auth; check 7 variant passes against a local stand-in upstream; adapter fixtures pass | `test_harness.py` codex fixtures (recorded stand-in output); proxy test with stand-in upstream proving placeholder stripped and real token injected; lab stays refused in config until the check exists |
| 6 | `RM-088` | Gemini adapter, same shape as 5 | as 5 | as 5 | as 5 |
| 7 | `RM-074` | Grade, per-lab headroom, routing v2 | `factory/bin/route`, `factory/bin/run`, `.claude/agents/intake.md`, `factory/test_route.py` | Missing grade = `hard`; ladder only downward; optional lab without measurable limit gets nothing; full optional lab makes its stage wait, full Claude still halts; `route` row logged with headroom | `test_route.py` with fixture quota files and usage rows; `test_run.py` case for the wait vs halt split |
| 8 | `RM-089` | Separation in route and `job advance`; red-team reviewer | `factory/bin/route`, `factory/bin/job`, `.claude/agents/reviewer-redteam.md`, `factory/test_run.py` | `required`: same-family code reviewer refused at route; missing usage row counts as builder family; move to `approve` refused without two cross-family verdicts on the gate `COMMIT`; `shadow` logs only; evidence `review` entries carry family | `test_run.py` with two stand-in labs (the stand-in CLI reports a lab), proving refuse then pass |
| 9 | `RM-066` | Shadow council in the `council` slot, and `factory council-report` | `factory/bin/run`, `factory/bin/factory`, `.claude/agents/council-seat.md`, `factory/test_council.py` | Job always reaches `needs-human`; packet built by engine with data fenced; skip rules logged; tally `ESCALATE` on no majority or invalid seat; report joins records with operator actions | `test_council.py` with stand-in seats (valid, invalid, timed out); asserts job stage and `record.json`; report on a fixture `events.jsonl` |
| 10 | `RM-093` | Overflow lab in the router (Phase 3) | `factory/bin/route`, `factory/bin/proc.py`, `factory/test_route.py`, `CHANGELOG.md` | Refused until `RM-014` leases and `RM-092` are in; only listed grades; never `hard`; family recorded and separation applied | `test_route.py` overflow cases; config test that `overflow.mode` refuses while the prerequisites are absent |

Slices 1–4 are pure refactors and plumbing with no new lab: they can merge before any spike. Slices 5 and 6 each wait on an operator spike. Slices 7–9 work with only Claude plus one other lab. Slice 10 waits for Phase 3.

## 9. Open questions for the operator

1. **Subscription terms.** Do the Codex, Gemini and Cursor subscription terms allow unattended headless use from a scheduled factory? (Build plan open question 2.) Until answered, slices 5, 6 and 10 stay unmerged.
2. **Proxy parity.** Will you run the offline spikes for `codex exec` and `gemini -p` (pinned base URL, placeholder credential, no other network calls), as was done for Claude in `RM-087`? A CLI that fails is left out.
3. **Grade source.** Is a `GRADE:` line from intake acceptable as the "bounded one-shot classifier", or do you want a separate classifier stage (one more call per job)?
4. **Separation scope.** Is "code reviewer and red-team reviewer from another family, plus holdouts" the right minimum for `required`, or should every reviewer be cross-family?
5. **Council chair.** Script tally (this design) or a rotating chair seat that writes a summary? A chair adds a call and an opinion the script then has to parse.
6. **CLI supply chain.** Which install source and pinning do you accept for the non-Claude CLIs if no signed repository exists?
7. **Optional-lab outage.** When `separation` is `required` and the only other lab is out of quota for days, should jobs wait (this design) or should you be paged to switch `separation` down yourself?
8. **Council budget.** Should council stages count against the job budget (this design) or a separate daily council budget?
