# Roadmap autopilot: slice and queue, trusted-signal intake, ranking and self-grading, outcome telemetry — design

**Status:** proposed design, not approved. Nothing here is built.
**Roadmap rows:** `RM-024` (RA-2, slice and queue), `RM-025` (RA-3, trusted-signal intake), `RM-026` (RA-4, ranking inputs and self-grading) and `RM-097` (outcome-linked portfolio telemetry), in the [Feature register](../build-plan.md#feature-register) and [Phase 5](../build-plan.md#phase-5--outcome-driven-portfolio-os--open-packaging).
**Builds on:** `RM-023` (RA-1), the read-only roadmap sync: [docs/specs/2026-11-29-roadmap-sync-design.md](../../docs/specs/2026-11-29-roadmap-sync-design.md) and [reference/roadmap.md](../roadmap.md).
**Governing text:** [Roadmap management — the roadmap autopilot](../build-plan.md#roadmap-management--the-roadmap-autopilot) in the build plan, and the hard rules in [CONTEXT.md](../../CONTEXT.md). Where this document and the build plan disagree, the build plan wins and this document is corrected.

## 1. Problem and goals

Today a project's roadmap is kept by the operator. `factory roadmap <project> sync` computes each item's status, evidence, rank and readiness, but nothing acts on the rank: the operator still turns ready items into issues, writes their acceptance criteria, labels them and decides what is worth adding. `reference/roadmap.md` says so directly: "Nothing uses the rank to queue work yet."

The build plan's loop has six steps: sync, intake, rank, slice, queue, check. RA-1 built sync and rank. This design covers the rest:

- **G1 — Slice and queue (`RM-024`).** Turn the top ready items into issues with acceptance criteria and put them in the factory's queue, in rank order, up to fixed limits, and stop on its own when the work it queues goes badly.
- **G2 — Trusted-signal intake (`RM-025`).** Propose new roadmap items from signals the factory already trusts (operator issues, reviewer follow-ups, failed jobs, CI and grading), each proposal citing its sources, at most once a day per project.
- **G3 — Ranking inputs and self-grading (`RM-026`).** Measure how the autopilot's own proposals and queued jobs turned out, and feed that back into ranking in a way that can only make the autopilot more cautious.
- **G4 — Outcome-linked telemetry (`RM-097`).** Link each merged item to what happened after it: factory outcomes (cost, cycle time, 14-day revert or hot-fix) and, when the operator supplies them, product metrics (usage, error rate, conversion, cost).

Every goal is bounded by the same three things the build plan names: per-project opt-in by the operator, central caps, and automatic self-stop.

## 2. Non-goals

- **No merge power.** The autopilot creates and labels issues. Whether a job's PR merges stays with `factory/bin/job merge`, `proc.unattended_merge`, the always-stop rules and the operator. Nothing here changes `RM-007`, `RM-058`–`RM-064` or any autonomy level.
- **No policy edits.** The autopilot never writes `config.json`, `policy.md`, `checks.sh`, `setup.sh`, the build plan, a phase gate or a safety rule. It writes `roadmap.json` items only, under the rules in section 4.6.
- **No external intake.** Market, social, monitoring and error-tracker signals (`RM-022`, `RM-069`, `RM-073`) are out of scope. Section 5.3 says how they would enter later; until `RM-022` is built and the operator turns it on, the intake reads none of them.
- **No model ranking.** Rank stays the script formula in `factory/bin/roadmap` (`score`, `rank_key`). Models propose items and cut slices; they never order the queue.
- **No causal claims from telemetry.** `RM-097` reports what moved around a merge. It does not claim a change caused it, and a metric never queues work by itself.
- **No paid API.** Every model stage is a headless Claude Code run on the operator's subscription, like every other stage. No other provider and no API key (CONTEXT.md, "Not building").
- **No webhook server, no scheduler.** The autopilot runs inside `factory run`, which `factory loop` already repeats.

## 3. What exists today

Everything in this section is in the repo now. File and function names are the real ones.

### 3.1 The roadmap (RA-1, `RM-023`)

- `factory/bin/roadmap` — `check`, `sync [--run]`, `view [--table]`, `streak`.
  - `check(doc)` validates `roadmap.json` against [reference/roadmap.md](../roadmap.md): refused fields (`status`, `score`, any unknown key), item `source` one of `operator`, `import`, `review-followup`, `failed-job`, `ci`, `external`, and the flags `pinned` and `never_queue`.
  - `sync(doc)` reads `gh issue list` and `gh pr list` (all states, limit 1000), the job records under `work/<project>/jobs/` and the previous status file, then writes `roadmap.status.json` and `ROADMAP.md` through a `.tmp` file and one rename. A read that is incomplete halts with nothing written and exit 2.
  - `citation(title)` links an issue to an item by the last parenthesis in its title, matching the item's `id` exactly. AGENTS.md makes that the issue-title rule: `Add the base-branch slice (RM-008, slice 2)`.
  - `score(item, weights)` is `value^v × confidence^c ÷ effort^e`; `rank_key(item, doc)` orders pinned, then blockers, then stage group, then score, then effort, then id. An item is `ready` when it is not closed, not `never_queue`, and every `depends_on` item is `implemented`, `verified` or `released`.
  - `log_run(...)` appends one line per sync to `roadmap.runs.jsonl` (origin `run` or `manual`, outcome `ok`, `invalid`, `halted` or `error`, mismatch counts).
  - `streak()` counts clean `run` syncs in a row toward the bar of 20.
  - Mismatch kinds 4–8 are computed. The build plan's check step names kinds 1–8; kinds 1–3 are not computed by any script today.
- `factory/bin/run` — `roadmap_sync()` runs `roadmap sync --run` after `update_checkout()` and before the PR policy and the frontier. A failed sync is reported and the run goes on, because the sync drives nothing yet. The RA-1 design says: "When later slices queue work from it, a failed sync stops the queueing."

### 3.2 The queue

- `factory/bin/frontier` — adds the queue label (`labels.queue`, default `factory`) to every open issue labelled `labels.ready` (default `ready-for-agent`) whose GitHub `blocked_by` dependencies are all closed.
- `factory/bin/job` `cmd_queue()` — lists open issues with the queue label (limit 200) and returns `new`, `resume`, `wait`, `hold` and `skip` rows; `concurrency` limits how many run at once.
- `factory/bin/run` `main()` — `update_checkout()`, `cleanup.start()`, `roadmap_sync()`, `policy`, `frontier`, `waiting()`, then the job loop with `claim.claim()` per job.

### 3.3 Signals the factory already produces

- **Operator and trusted issues.** `factory/bin/job` `operator()` is the login `gh` runs as; `factory/bin/policy` `trusted_logins(config)` is that login plus the project's `trusted_logins`.
- **Reviewer follow-ups.** `factory/bin/job` `file_follow_ups(job)` files one unqueued issue titled `Follow-ups from #<n>: ...` per job; `is_followup_issue(issue, jobs)` recognises one.
- **Flaky checks.** `file_flake_issue()` files one unqueued issue once `jobs/flakes.jsonl` holds three flakes.
- **Failed jobs.** Job records in `work/<project>/jobs/<job>/job.json`, with `stage` `rejected`, `needs-info` or `needs-human`, and `stopped_in`.
- **Stage history.** `log_event(job, old, ci_class)` appends one row per stage change to `jobs/events.jsonl`: time, job, issue, from, to, round, cost, minutes, risk, always-stop, gate, reviews, PR, decision, `ci_class`, `policy_id`, `hsf`.
- **Post-merge grading (`RM-063`, slice 1).** `factory/bin/grade` appends one row per factory merge, at least 14 days on, to `jobs/grading.jsonl`: `reverted`, `hot-fixed` or `clean`, with the verdict and the rule the merge was made under. Report only.

### 3.4 Controls the autopilot must reuse

- **Tighten-only configuration.** `proc.central_config()` reads `$FACTORY_HOME/config.json`; `proc.run_limits_problem(central, project)` refuses a project limit above a central one; `factory/bin/run` refuses a project `quota_*_pct` above the central value. `proc.profile_problem(project)` validates the `schedule`, `tests` and `merge` blocks, which "can only tighten what the factory already does".
- **Policy revisions.** `proc.record_policy(home, project, central, config)` appends a row to `policy-revisions.jsonl` whenever either `config.json` changed, and every usage and event row carries the resulting `policy_id`. The factory never edits either file.
- **Operator approvals.** `proc.approval(action, target, shown)` and `proc.approved(jobs, action, target, shown, given)` (RM-103) hash exactly what the operator was shown and re-check it at the moment of acting, logging each check in `events.jsonl`. `job retry` uses them.
- **Budgets and quota.** `factory/bin/run` `reserve(j, agent)` holds stage cost against the job and daily budgets in `reservations.json` under a lock; `over_quota(j, agent)` holds stages while the 5-hour or 7-day subscription window is at its threshold.
- **Model stages.** `run_agent(j, agent, message, ...)` runs one headless Claude Code stage with its limits; with `runner` `docker`, `factory/bin/launcher` starts each stage in a job container (`plan(req)` decides image, limits, mounts and networks; `env` carries names on `proc.JOB_ENV` only).
- **Acceptance criteria.** `factory/bin/acceptance.py` `issue_criteria(issue_md)` parses an issue's `Acceptance` list, and `problems(issue_md, spec_md)` checks a spec carries every criterion as `AC-N`.
- **Publishing text.** `factory/bin/job` `publishable(job, text, limit)` strips tokens, local paths and @mentions before anything is posted to GitHub.
- **Evidence.** `factory/bin/evidence.py` `write(home, folder, entries)` writes a signed hash chain; the key lives outside `work/`.

### 3.5 Where credentials live

From `deploy/compose.yaml`:

| Container | Holds | Does not hold |
|---|---|---|
| `control` | The engine, `GH_TOKEN`, the factory home | The Docker socket |
| `launcher` | The Docker socket | Network, tokens |
| `egress-model` | `CLAUDE_CODE_OAUTH_TOKEN`, injected into model requests | The factory home, `GH_TOKEN` |
| `egress`, `egress-jobs` | Allowlists | Tokens |
| Job containers (one per stage) | The job's working copy and inputs from the `work` volume | Any token, `projects/`, `evidence.key` |

## 4. Design

### 4.1 Overview

One new engine script, `factory/bin/autopilot`, owns every autopilot step. Each step is either a plain script step (no model) or one model stage launched the same way job stages are. `factory/bin/run` calls it once per run, right after `roadmap_sync()`, and only for a project whose `config.json` has an `autopilot` block whose `mode` is not `off`.

```text
factory run <project>
  update_checkout()
  roadmap_sync()                       RA-1, unchanged
  autopilot step  ── only when autopilot.mode is dry-run or on
     1. gate        script   refuse unless sync ok, zero mismatches, not stopped, inside caps and budgets
     2. collect     script   trusted signals -> autopilot/signals.jsonl          (RM-025)
     3. propose     model    at most once per UTC day: signals -> proposal       (RM-025)
     4. review      model    independent, read-only review of the proposal
     5. apply       script   validated proposal -> roadmap.json (mode on only)   (RM-025)
     6. re-sync     script   roadmap sync, so rank and ready reflect step 5
     7. slice       model    top ready unsliced items -> issue drafts            (RM-024)
     8. review      model    independent, read-only review of each draft
     9. queue       script   create and label issues in rank order (mode on only) (RM-024)
    10. grade       script   outcomes of queued jobs, self-stop, calibration     (RM-026, RM-097)
  policy, frontier, waiting(), job loop  unchanged
```

In `dry-run` mode steps 1–4, 7, 8 and 10 run and write their files; steps 5 and 9 write what they would have done to the step log and change nothing in `roadmap.json` or on GitHub. In `on` mode every step runs. Any step that fails ends the autopilot step for this run with a logged reason; the rest of `factory run` goes on, as `roadmap_sync()` does today, because the job loop does not depend on the autopilot.

### 4.2 Configuration (operator-owned)

A new optional block in the project's `config.json`, validated by a new `proc.autopilot_problem(project, central)` that onboarding, every run and `factory check` call, as they call `proc.profile_problem` today:

```json
"autopilot": {
  "mode": "dry-run",
  "max_queued": 3,
  "max_new_items_per_day": 10,
  "max_slices_per_run": 2,
  "daily_budget_usd": 10,
  "intake_sources": ["operator", "review-followup", "failed-job", "ci", "grading"],
  "metrics": []
}
```

| Key | Allowed | Default when the block is present |
|---|---|---|
| `mode` | `"off"`, `"dry-run"`, `"on"` | `"off"` |
| `max_queued` | Whole number 0–10: open issues the autopilot queued that are not yet closed | `3` |
| `max_new_items_per_day` | Whole number 0–50: items `apply` may add per UTC day | `10` |
| `max_slices_per_run` | Whole number 0–5 | `2` |
| `daily_budget_usd` | Positive number, at or below the project's `daily_budget_usd` | `10` |
| `intake_sources` | Subset of `operator`, `review-followup`, `failed-job`, `ci`, `grading` | All five |
| `metrics` | List of metric declarations, section 4.8 | `[]` |

The central `$FACTORY_HOME/config.json` may carry the same block as ceilings, with one extra key, `allowed` (boolean, default `false`). Rules, all checked by `proc.autopilot_problem`:

- With no central `autopilot` block, or `allowed` not `true`, any project `mode` other than `"off"` refuses every run, naming the setting. Turning the autopilot on therefore takes two operator edits: the central allowance and the project mode.
- Each numeric key in the project block must be at or below the central value when the centre sets one, the rule of `proc.run_limits_problem`. A higher value refuses every run.
- An unknown key, a wrong type or a value out of range refuses every run, naming `autopilot.<key>`.
- `intake_sources` may only be a subset of the central list when the centre sets one.

Because the block lives in `config.json`, `proc.record_policy` already records every change to it as a policy revision, and every autopilot row carries the `policy_id` it ran under. No agent can edit it: job containers mount only `work/` (`factory/bin/evidence.py` and `factory/bin/launcher` docstrings), and the engine never writes `config.json`.

### 4.3 The switch-on bar, enforced by script

The build plan's bar is: 20 consecutive clean dry-run `factory run` syncs, 20/20 spot-checked statuses accurate, and at least 8 of the first 10 proposed issues acceptable to the operator. `mode: "on"` is refused at the gate (step 1) unless all three are on record:

1. **Clean syncs.** `factory/bin/roadmap` `streak()` logic, run over `roadmap.runs.jsonl` up to the policy revision that first set `mode` to `"on"` (from `policy-revisions.jsonl`), found 20 or more. A later break does not undo the bar; it trips the gate instead (section 4.7).
2. **Spot-checked statuses.** `autopilot/judgements.jsonl` holds at least 20 `status` judgements, all `accurate`, each naming an item id and the status-file digest the operator checked.
3. **Acceptable drafts.** The first 10 `draft` judgements in `autopilot/judgements.jsonl` hold at least 8 `acceptable`.

The operator records judgements with a new command, `factory autopilot <project> judge <draft-id | item-id> <verdict> [<approval>]`. Without `<approval>` it prints what is being judged and the `proc.approval` hash of exactly that; with it, `proc.approved` re-checks the hash before appending. The engine never calls `judge`: no code path in `factory run` or `factory loop` does. `factory autopilot <project> bar` prints each of the three counts and whether the bar is met; it only reads.

Limit: judgements are as trustworthy as whoever can run commands in `control`. That is the operator today, as for `job retry`.

### 4.4 State files

All under `$FACTORY_HOME/projects/<project>/autopilot/` unless noted, beside `roadmap.json`, outside `work/`, so no job container sees them. JSON Lines files are appended under a lock file in the same folder (`autopilot.lock`, held with `proc.lock`), never rewritten. JSON files are written through `<name>.tmp` and one rename.

| File | Written by | Holds |
|---|---|---|
| `runs.jsonl` | every autopilot step | One line per step: `time`, `step`, `mode`, `outcome` (`ok`, `skipped`, `refused`, `failed`), `reason`, `policy_id`, `hsf`, step-specific counts, `would` (dry-run: what steps 5 and 9 would have done) |
| `signals.jsonl` | `collect` | One line per new signal (schema 4.5) |
| `proposals/<date>.json` | `propose`, then `review` | The proposal and its review verdict |
| `drafts/<draft-id>.json` | `slice`, then `review` | One issue draft and its review verdict |
| `queued.jsonl` | `queue` | One line per issue the autopilot created and labelled |
| `judgements.jsonl` | `judge` (operator only) | `time`, `kind` (`status` or `draft`), `target`, `verdict`, `shown` digest, `approval` |
| `grades.jsonl` | `grade` | One line per queued job once its outcome is final (schema 4.7) |
| `outcomes.jsonl` | `grade` | One line per merged item and metric (schema 4.8) |
| `calibration.json` | `grade` | Per-source factors (section 4.7) |
| `stopped.json` | `grade` or `gate` | Present while queueing is halted: `time`, `reason`, the failing rows |
| `../roadmap.revisions.jsonl` | `apply` | Each change `apply` made to `roadmap.json`: `rev`, `time`, `before`, `after`, `proposal`, `policy_id` |
| `<home>/projects/<project>/metrics/*.jsonl` | the operator's own collector, outside the factory | Product metric points (schema 4.8) |

Model-stage working folders live in `work/<project>/autopilot/<step-id>/` (step id: `<UTC date>-<step>-<n>`), so the launcher can mount them like job folders. Only the one output file each stage may write is copied back, as `OUTPUTS` does for job stages in `factory/bin/run`.

### 4.5 Trusted-signal intake (`RM-025`)

#### Collect (script)

`collect` reads, with `gh` from `control`:

| Source (`intake_sources`) | Read | Trusted because |
|---|---|---|
| `operator` | Open issues without the queue label, authored by a login in `trusted_logins(config)` | The operator or a login the operator listed wrote it |
| `review-followup` | Open issues where `is_followup_issue` is true | The engine filed it from reviewer notes |
| `failed-job` | Job records in `rejected`, `needs-info` or `needs-human`, with `stopped_in` and the first line of the stop reason | The engine wrote the record |
| `ci` | The flaky-checks issue (`jobs/flaky-checks-issue`), `jobs/stopped-checks.json` | The engine wrote it |
| `grading` | `jobs/grading.jsonl` rows `reverted` or `hot-fixed` | The engine wrote it from GitHub's merged PRs |

Signal schema, one JSON line each:

```json
{"id": "S-2026-12-06-003", "kind": "review-followup", "ref": "#214", "seen": "2026-12-06T02:10:00Z",
 "title": "Follow-ups from #201: ...", "text_sha256": "…", "text_chars": 1830, "item": "RM-031"}
```

- `id` is stable: the same `kind` and `ref` is one signal, so re-reading an issue appends nothing.
- `item` is the citation the existing `citation(title)` finds, or `null`.
- The text itself is not stored in the log. The `propose` stage gets the text at launch, in its input folder, fenced as data, cut to a fixed length per signal (proposed: 4,000 characters) and a fixed total (proposed: 40,000).
- A `gh` call that fails or returns a full page halts `collect` with nothing appended, as `factory/bin/roadmap` `gh_list` does.

"Trusted" means the author is trusted, not the text. An operator's issue can quote a stranger's text, and a follow-up issue holds reviewer notes about code that an agent wrote. Section 5 treats all signal text as data.

#### Propose (model)

At most once per UTC day per project (checked by the script from `runs.jsonl`, not by the model). A new agent definition, `.claude/agents/roadmap-intake.md`, tools `Read, Grep, Glob, Write`, project-neutral like the others. Inputs, read-only: the signals with text, `roadmap.json`, `roadmap.status.json`, the repo at `origin/<base>`. Output: exactly one file, `proposal.json`:

```json
{"version": 1,
 "add": [{"title": "...", "value": 3, "confidence": 0.6, "effort": 3, "depends_on": ["RM-031"],
          "source": "review-followup", "signals": ["S-2026-12-06-003"], "why": "..."}],
 "rewrite": [{"id": "RM-040", "fields": {"effort": 5}, "signals": ["S-..."], "why": "..."}],
 "supersede": [{"id": "RM-033", "reason": "...", "signals": ["S-..."]}]}
```

Script validation, before review, each a refusal with a named reason:

- The file parses as JSON with exactly these keys, no duplicates, no `NaN` (the same parser rules as `factory/bin/roadmap` `load()`).
- Every `add` entry would pass `check()` as an item once the script assigns its `id` and fills `blocker: false`, `pinned: false`, `never_queue: false`, `closed: null`, `evidence: []`, `notes`.
- Every entry cites at least one signal id from this run's input, and `source` matches the cited signals' kind.
- `rewrite` names only fields `value`, `confidence`, `effort`, `depends_on`, `title`, `stage`, and only items that are unpinned, not `never_queue`, not closed, and were added by the autopilot (recorded in `roadmap.revisions.jsonl`). Operator-authored items are never rewritten.
- `supersede` names only unpinned, not `never_queue`, not closed items, with a non-empty reason.
- `add` count at or below `max_new_items_per_day` minus what `apply` already added today.

#### Review (model)

A second, independent stage with a separate agent definition, `.claude/agents/roadmap-reviewer.md`, tools `Read, Grep, Glob, Write`, which writes `review.md`: `PASS` or `FAIL` per entry with evidence (the signal text it checked, the item it compared). A bare `PASS` with no evidence counts as inconclusive (hard rule 2) and the entry is dropped. An entry the reviewer fails is dropped. Each verdict is kept in the proposal file.

#### Apply (script, `on` mode only)

`apply` is the only autopilot writer of `roadmap.json`. Under `autopilot.lock`:

1. Read and `check()` the current file; refuse if invalid.
2. Assign each new item the next free id in the project's own scheme (proposed: the highest numeric suffix of the existing ids' common prefix, plus one; refuse when the file has no single scheme and ask the operator).
3. Apply the reviewed entries; `supersede` sets `closed: {"as": "superseded", "reason": ...}`. Nothing is ever deleted.
4. `check()` the result; refuse on any problem, writing nothing.
5. Append the change to `roadmap.revisions.jsonl`, then write `roadmap.json.tmp` and rename.

If the operator edited `roadmap.json` after step 1 (its sha256 changed), `apply` refuses and tries again next run. A `factory autopilot <project> undo <rev> [<approval>]` command restores a revision's `before` as a new revision, the pattern of `factory config rollback`.

### 4.6 Slice and queue (`RM-024`)

#### Slice (model)

Candidates are items that `roadmap.status.json` marks `ready`, with status `planned`, with no open linked issue, not `never_queue`, in rank order, at most `max_slices_per_run`. A new agent definition, `.claude/agents/slicer.md`, tools `Read, Grep, Glob, Write`, reads one item, its linked closed issues and PRs, and the repo at `origin/<base>`, and writes `draft.json`:

```json
{"item": "RM-040", "slice": 1, "title": "Add the retry budget check (RM-040, slice 1)",
 "body": "## Why\n...\n## Acceptance\n- ...\n- ...\n## Out of scope\n...", "files": ["factory/bin/run"],
 "blocked_by": [], "size": {"files": 3, "lines": 120}}
```

Script validation:

- `citation(title)` returns exactly `item`, and the title ends with `(<item>, slice <n>)` (AGENTS.md title rule).
- `acceptance.issue_criteria(body)` finds between 1 and 8 criteria.
- `size.files` at most 5 and `size.lines` at most 150 (the AGENTS.md size cap). The estimate is checked again by the job's own gate later; here it only rejects drafts that announce they are too big.
- No duplicate: the normalised title (`acceptance.norm`) matches no open issue and no draft in the last 30 days.
- `body` passes through `publishable()` and is at most 20,000 characters, the limit `file_follow_ups` uses.
- `blocked_by` names only open issues that already exist.

#### Review (model)

The independent `roadmap-reviewer` stage checks each draft against its item, the repo and the size claim, with evidence per criterion. Same rules as 4.5: `FAIL` or a bare `PASS` drops the draft.

#### Queue (script, `on` mode only)

For each reviewed draft, in item rank order, while the count of open issues in `queued.jsonl` is below `max_queued`:

1. Re-run the gate checks (section 4.7). Any failure stops queueing for this run.
2. `gh issue create` with the draft's title, its body under `proc.footer(...)` with the current policy id, and the labels `labels.ready` and a fixed marker label `autopilot`. Add each `blocked_by` as a GitHub issue dependency.
3. Append the issue to `queued.jsonl`: `time`, `issue`, `item`, `draft`, `rank`, `policy_id`, `hsf`.

The autopilot never adds the queue label itself. The existing `frontier` releases the issue on the same run when its blockers are closed, and the job then goes through intake, spec, build, gate, reviews and approver like any other. The job's own intake can still `REJECT` it, which counts as a failure in section 4.7.

A crash between step 2 and step 3 leaves an issue not in `queued.jsonl`. `queue` therefore first lists open issues with the `autopilot` label and appends any missing one (matched by title to a draft) before counting. This is the one repair it does; anything it cannot match halts queueing with a reason.

### 4.7 Gate, self-stop and self-grading (`RM-026`)

#### Gate (step 1, and again before each issue in `queue`)

The autopilot does nothing beyond logging unless all hold. Each failed check is a `refused` row in `runs.jsonl` with the check's name.

| Check | Source |
|---|---|
| `mode` is `dry-run` or `on`, and `proc.autopilot_problem` is `None` | `config.json`, central `config.json` |
| For `on`: the switch-on bar is met | Section 4.3 |
| This run's `roadmap sync --run` exited 0 with every mismatch count 0 | Last line of `roadmap.runs.jsonl`, which must have this run's time or later |
| `autopilot/stopped.json` does not exist | — |
| Today's autopilot spend is below `autopilot.daily_budget_usd` and the project's daily room is not spent | Usage rows, `reservations.json` |
| The quota gate would let a stage start | `over_quota` |
| `work/<project>/stop` does not exist | The existing `factory loop` stop file |

#### Self-stop

`grade` derives one outcome per row of `queued.jsonl`, from job records, `events.jsonl` and `grading.jsonl`:

| Outcome | When |
|---|---|
| `pending` | The job is not in a final state, or merged less than 14 days ago with no grading row |
| `failure: intake-rejected` | The job's intake decision was `REJECT`, or the job ended `rejected` |
| `failure: closed-unmerged` | The PR was closed without merging, or the issue was closed with no merged PR |
| `failure: reverted` | `grading.jsonl` says `reverted` |
| `ok: hot-fixed` | `grading.jsonl` says `hot-fixed`. Counted, not a failure, as the build plan names only the three failures above |
| `ok: clean` | `grading.jsonl` says `clean` |

When the last ten non-pending outcomes hold three or more failures, `grade` writes `stopped.json` and the gate refuses every later step. The run prints `autopilot: stopped: <reason>`. Clearing it is an operator act: `factory autopilot <project> resume [<approval>]` shows the failing rows and the approval hash, and removes `stopped.json` only through `proc.approved`. Deleting the file by hand works too; the next `runs.jsonl` row records that it was gone.

The gate also writes `stopped.json` when the roadmap streak breaks after the bar was met (a sync that was not clean), so a drifting roadmap stops queueing until the operator looks.

#### Accuracy numbers

`factory autopilot <project> report` (read-only) prints the build plan's accuracy numbers from these files: status mismatches (from `roadmap.runs.jsonl`), share of queued jobs merged, 14-day revert rate, duplicate issues (two `queued.jsonl` issues with the same normalised title).

#### Calibration (ranking input)

For each `source` kind, `grade` computes the share of the autopilot's added items whose queued jobs ended `ok`, with a prior of 1 success in 2 so a new source starts at 0.5:

```text
factor(source) = clamp((ok + 1) / (ok + failures + 2), 0.5, 1.0)
```

`apply` multiplies the `confidence` of each new item from that source by `factor(source)` before writing it. The factor can only lower a proposal's confidence, never raise it, so the autopilot's own track record can make it more cautious but never more aggressive: the same tighten-only rule as the rest of the configuration. Operator-authored items and existing items are never touched. The formula and its inputs are in `calibration.json`, and the rank stays `score(item, weights)` unchanged.

### 4.8 Outcome-linked telemetry (`RM-097`)

#### Factory outcomes (always on when the autopilot is not `off`)

For each item whose last linked PR merged, `grade` appends to `outcomes.jsonl`:

```json
{"item": "RM-040", "pr": 231, "merged": "2026-12-01T10:00:00Z", "jobs": ["031-retry-budget"],
 "cost_usd": 6.4, "minutes": 212, "rounds": 2, "grading": "clean", "metric": null}
```

Every value comes from existing files: cost and minutes from the job records and `events.jsonl`, grading from `grading.jsonl`.

#### Product metrics (optional, operator-supplied)

The factory holds no analytics credentials. The operator's own collector, outside the factory, appends points to `$FACTORY_HOME/projects/<project>/metrics/<metric>.jsonl`:

```json
{"metric": "checkout_conversion", "at": "2026-12-01T00:00:00Z", "value": 0.031}
```

and declares each metric in `autopilot.metrics`:

```json
{"name": "checkout_conversion", "better": "up", "window_days": 7, "items": ["RM-040", "RM-041"]}
```

Rules:

- A point is a JSON object with exactly `metric`, `at` (UTC, `Z`) and `value` (a finite number). Any other line is skipped and counted in the `grade` row. No text field from a metrics file is ever passed to a model.
- For each declared item that merged, `grade` compares the mean over `window_days` before the merge with the mean over `window_days` after it, once the after-window has passed, and appends an `outcomes.jsonl` row with `metric`, `before`, `after`, `points_before`, `points_after` and `direction` (`better`, `worse`, `flat` within 1%, or `unknown` with fewer than 3 points on either side).
- The result is reported by `report`. It is not used to rank or queue in this design. Whether it should become a ranking input is open question 6.

## 5. Security and trust boundaries

### 5.1 Who holds what

| Component | Runs in | Credentials | Writes |
|---|---|---|---|
| `factory/bin/autopilot` script steps (gate, collect, apply, queue, grade) | `control` | `GH_TOKEN` (through `gh`) | `projects/<project>/autopilot/`, `roadmap.json` (apply only), GitHub issues and labels (queue only) |
| `roadmap-intake`, `slicer`, `roadmap-reviewer` stages | Job containers started by `launcher` | None. Model login injected by `egress-model`; placeholder token only | Their one output file in `/out` |
| `factory autopilot judge`, `resume`, `undo` | `control`, run by the operator | `GH_TOKEN` not needed | `judgements.jsonl`, `stopped.json` removal, `roadmap.json` (undo) |
| Operator's metrics collector | Outside the factory | Its own, never given to the factory | `projects/<project>/metrics/` |

No model stage gets `GH_TOKEN`, a project secret, `projects/`, `evidence.key` or the metrics files. Every GitHub write is a fixed `gh` call in a script, with arguments the script built.

### 5.2 Untrusted input paths

| Input | Reaches | Mitigation |
|---|---|---|
| Issue title and body, even from a trusted author (may quote a stranger) | `propose` input | Fenced as data, length-capped; the agent definition says it is data; tool-less except Read/Grep/Glob/Write; output is strict JSON checked by script; independent review; `max_new_items_per_day` |
| Reviewer follow-up text (model text about agent-written code) | `propose` input | As above |
| Job stop reasons, check names | `propose` input | First line only, `publishable()`-scrubbed, capped |
| Repo contents at `origin/<base>` | `propose`, `slicer`, reviewer | Read-only mount; the repo is the project's own merged code |
| `draft.json` (model output) | GitHub issue body | Script validation, `publishable()`, size cap, independent review, `max_queued`; then the job's own intake judges the issue again |
| Metrics files | `grade` only | Numbers only, strict schema, never reach a model |
| `roadmap.json` edited by the operator during a run | `apply` | Hash check, refuse and retry next run |

The worst case is a prompt injection in a trusted author's issue that steers `propose` and `slicer` into a harmful issue. To reach code it must pass the script validators, two independent reviewer stages, the job's intake, spec, build, the deterministic gate, the job's reviewers and the approver, and then the merge rules, which in `supervised` mode stop for the operator. The autopilot adds no path around any of them.

### 5.3 External signals later

When `RM-022` is built, external signals enter only as the tool-less summariser's fixed-schema output, with `kind: "external"` and `trust: "untrusted"`. They would be a new `intake_sources` value, `external`, that the central block must list before a project may, and items from them would carry `source: "external"`. This design does not add that value.

## 6. How the operator stays in control

- **Off by default, two switches.** No project runs the autopilot without the central `allowed: true` and a project `mode`. Both are `config.json` edits only the operator makes; each is a policy revision.
- **`on` needs the bar.** The script refuses `on` until the bar's three counts are on record, and only the operator can record judgements.
- **Caps tighten only.** A project can set every cap lower than the centre, never higher.
- **Pinned and `never_queue` win.** `apply` never touches a pinned or `never_queue` item, and `slice` never picks one. Operator-authored items are never rewritten or superseded by the autopilot.
- **No silent deletion.** Superseded items keep their reason. Every `roadmap.json` change is in `roadmap.revisions.jsonl`, and `undo` reverts one.
- **Self-stop, operator resume.** Three failures in the last ten stop queueing until the operator resumes with an approval.
- **Instant off.** `mode: "off"` (or removing the block, or central `allowed: false`) stops the autopilot at the next run. Issues already queued stay in the queue; the operator removes `ready-for-agent` or the `factory` label as today.
- **Every decision logged.** Each step is a `runs.jsonl` row with its `policy_id`; each queued issue carries the policy footer; each approval is an `events.jsonl` row.
- **Merging is unchanged.** Every queued job's PR is merged under the same rules as any other.

## 7. Failure modes

Every failure leaves `roadmap.json` and GitHub as they were, writes a `runs.jsonl` row and lets the rest of `factory run` go on.

| Failure | Behaviour |
|---|---|
| Invalid `autopilot` block, or `on` without central allowance | Run refused, naming the setting (as `profile_problem` today) |
| Sync not `ok`, or any mismatch | Gate refuses; no model stage runs |
| `gh` fails or returns a full page in `collect` or `queue` | Step halts, nothing appended or created |
| Model stage hits a limit, quota or budget | Stage ends as job stages do (`failure_class`), step logged `failed`; the next run tries again (`propose` only on a new day) |
| Proposal or draft fails script validation | Dropped with the reason; nothing applied |
| Reviewer `FAIL`, bare `PASS` or unreadable review | Entry dropped |
| `roadmap.json` changed during `apply`, or result fails `check()` | Nothing written |
| Crash between issue create and `queued.jsonl` | Repaired from the `autopilot` label before the next count; unmatched issues halt queueing |
| Three failures in last ten | `stopped.json`; gate refuses until resume |
| `autopilot.lock` held by another run | Step skipped this run (`proc.try_lock`) |
| Unreadable `queued.jsonl`, `grades.jsonl` or `stopped.json` | Treated as stopped (fail closed) until the operator fixes it |
| Unreadable metrics line | Skipped and counted; never fails `grade` |

## 8. Slice plan

Stacked PRs, each within about 5 files and 150 changed lines (AGENTS.md size cap), each with its own `test_*.py` under `factory/` run by `scripts/test.sh` with the existing `gh` and `claude` stand-ins. Each updates `CHANGELOG.md` and the build plan's status row. Slices 1–4 call no model.

| # | PR | Files (approx.) | Acceptance criteria | Proving test |
|---|---|---|---|---|
| 1 | Autopilot config block and central ceilings (`RM-024`, slice 1) | `factory/bin/proc.py`, `factory/bin/run`, `factory/bin/setup.py`, `reference/config.md`, `factory/test_autopilot_config.py` | AC-1 `proc.autopilot_problem` refuses unknown keys, wrong types, out-of-range values and any value above a central one. AC-2 A mode other than `off` without central `allowed: true` refuses the run. AC-3 `factory check` shows an `autopilot` row. AC-4 No block: behaviour unchanged | Table of configs, each asserting the exact refusal line; `test_run.py`-style run asserting no change without a block |
| 2 | `factory/bin/autopilot` gate, `runs.jsonl` and the switch-on bar (`RM-024`, slice 2) | `factory/bin/autopilot`, `factory/bin/factory`, `factory/bin/run`, `factory/test_autopilot_gate.py` | AC-1 `run` calls the gate only when the mode is not `off`. AC-2 Each gate check refuses with its name in `runs.jsonl` (sync not ok, mismatch, stopped, budget, quota, stop file). AC-3 A refused gate leaves the job loop running. AC-4 `judge` appends only through `proc.approved`; `bar` reports the three counts. AC-5 Gate refuses `on` with 19 clean syncs, 19 status judgements or 7/10 acceptable drafts, and allows it at the bar | Fail-then-pass per gate check, using a fake `roadmap.runs.jsonl`; boundary tests for each bar count |
| 3 | Queued ledger, outcomes and self-stop (`RM-026`, slice 1) | `factory/bin/autopilot`, `factory/test_autopilot_selfstop.py` | AC-1 Outcomes derived from job records, `events.jsonl` and `grading.jsonl` per the table in 4.7. AC-2 Three failures in the last ten writes `stopped.json`; two does not. AC-3 `resume` refuses without the current approval hash. AC-4 Unreadable ledger reads as stopped | Fixture job folders for each outcome; the 2-vs-3 boundary |
| 4 | Calibration, outcome telemetry and `report` (`RM-026`, slice 2; `RM-097`, slice 1) | `factory/bin/autopilot`, `reference/roadmap.md`, `factory/test_autopilot_outcomes.py` | AC-1 Calibration factor follows the formula and stays in [0.5, 1.0]; it only lowers confidence. AC-2 `outcomes.jsonl` rows from existing files. AC-3 Metric before/after and `unknown` under 3 points; invalid lines skipped and counted. AC-4 `report` prints the accuracy numbers in 4.7 and only reads | Fixture metrics files, including malformed lines and a too-short window |
| 5 | Autopilot model stages in the launcher and run (`RM-024`, slice 4) | `factory/bin/launcher`, `factory/bin/run`, `factory/bin/proc.py`, `factory/test_autopilot_stage.py` | AC-1 A stage folder under `work/<project>/autopilot/<step-id>/` is mounted like a job folder, read-only inputs, empty `/out`. AC-2 Only the declared output file is copied back. AC-3 Stage cost is reserved against the project's daily budget and `autopilot.daily_budget_usd`. AC-4 No token in the stage environment | Launcher `plan()` assertions; stand-in `claude` that tries to write a second file |
| 6 | Trusted-signal collect (`RM-025`, slice 1) | `factory/bin/autopilot`, `factory/test_autopilot_collect.py` | AC-1 Each source in 4.5 yields signals; an untrusted author's issue yields none. AC-2 Same `kind`+`ref` appends once. AC-3 A failed or full-page `gh` read appends nothing | `gh` stand-in returning fixtures, including a stranger's issue |
| 7 | Propose and review, dry-run (`RM-025`, slice 2) | `.claude/agents/roadmap-intake.md`, `.claude/agents/roadmap-reviewer.md`, `factory/bin/autopilot`, `factory/test_autopilot_propose.py` | AC-1 At most one proposal per UTC day. AC-2 Each validation rule in 4.5 drops its entry with a reason. AC-3 Reviewer `FAIL` or bare `PASS` drops the entry. AC-4 Dry-run writes `would` and changes nothing | Stand-in `claude` emitting crafted proposals, one per rule |
| 8 | Apply to `roadmap.json`, revisions and `undo` (`RM-025`, slice 3) | `factory/bin/autopilot`, `factory/bin/factory`, `factory/test_autopilot_apply.py` | AC-1 Only reviewed entries apply; pinned, `never_queue`, closed and operator items are never changed. AC-2 Result passes `check()` or nothing is written. AC-3 A changed file hash refuses. AC-4 `undo` restores `before` as a new revision. AC-5 Daily add cap holds | Fixture roadmap; concurrent edit simulated by changing the file between read and write |
| 9 | Slice and review, dry-run (`RM-024`, slice 5) | `.claude/agents/slicer.md`, `factory/bin/autopilot`, `factory/test_autopilot_slice.py` | AC-1 Candidates are ready, planned, unlinked items in rank order, up to `max_slices_per_run`. AC-2 Each draft rule in 4.6 drops a bad draft. AC-3 Reviewer rules as slice 7 | Stand-in drafts: wrong citation, no criteria, too big, duplicate title |
| 10 | Queue (`RM-024`, slice 6) | `factory/bin/autopilot`, `factory/test_autopilot_queue.py` | AC-1 `on` mode creates issues with `ready-for-agent` and `autopilot` and never the queue label. AC-2 Stops at `max_queued`. AC-3 Gate re-checked before each issue. AC-4 Crash repair from the label; an unmatched issue halts | `gh` stand-in recording calls; a crash injected after create |

Order: 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10. Slices 1–4 call no model and queue nothing, so they can collect dry-run evidence before the model stages exist. Slice 4 depends only on slice 3.

## 9. Open questions for the operator

1. **Config location.** This design puts the switch in `config.json` so policy revisions record it for free. The build plan says "writing project policy in `$FACTORY_HOME`". Is `config.json` the right file, or should it be `policy.md` or a separate `autopilot.json`?
2. **Two switches.** Is the central `allowed: true` plus the project `mode` the right shape, or is one project switch enough?
3. **Status spot-checks.** The bar asks for 20/20 spot-checked statuses. Should `judge` pick the 20 items at random from the status file (so the operator cannot choose easy ones), or is the operator's choice fine?
4. **Id scheme for new items.** Should the autopilot number new items itself (proposed rule in 4.5), or propose them as `RM-TBD`-style placeholders that the operator numbers, keeping the AGENTS.md rule that a new feature takes its number in a reviewed PR?
5. **Hot-fixes.** The build plan's self-stop counts reverts but not hot-fixes. Should a hot-fix within 14 days count as a failure?
6. **Metrics as a ranking input.** Should a `worse` metric after an item ever raise the rank of follow-up items from the same signal, or should telemetry stay report-only until the replay harness (`RM-099`) can test that?
7. **Mismatch kinds 1–3.** The build plan's check step counts kinds 1–8, but only 4–8 exist. Should the gate wait for 1–3 to be defined, or treat "every computed kind is zero" as the bar?
8. **Phase gate.** The build plan places this in Phase 5, after the Phase 1–4 gates. Should slices 1–4 (no model, no queueing) be allowed earlier to collect dry-run evidence, or wait with the rest?
