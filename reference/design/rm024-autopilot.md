# Roadmap autopilot: slice and queue, trusted-signal intake, ranking and self-grading, outcome telemetry — design

**Status:** proposed design, not approved. Nothing here is built. Revision 2 answers the first critic pass (gate ordering, `Halt`, isolation, collect loops, calibration, locking, slice sizes).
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
- **No policy edits.** The autopilot never writes `config.json`, `policy.md`, `checks.sh`, `setup.sh`, the build plan, a phase gate or a safety rule. It writes `roadmap.json` items only, under the rules in section 4.5.
- **No external intake.** Market, social, monitoring and error-tracker signals (`RM-022`, `RM-069`, `RM-073`) are out of scope. Section 5.3 says how they would enter later; until `RM-022` is built and the operator turns it on, the intake reads none of them.
- **No model ranking.** Rank stays the script formula in `factory/bin/roadmap` (`score`, `rank_key`). Models propose items and cut slices; they never order the queue. Because a model proposes the score inputs of the items it adds, those inputs are capped and can only be lowered later (section 4.7, Calibration), so a model cannot lift its own items up the queue.
- **No causal claims from telemetry.** `RM-097` reports what moved around a merge. It does not claim a change caused it, and a metric never queues work by itself.
- **No paid API.** Every model stage is a headless Claude Code run on the operator's subscription, like every other stage. No other provider and no API key (CONTEXT.md, "Not building").
- **No webhook server, no scheduler.** The autopilot runs inside `factory run`, which `factory loop` already repeats.

## 3. What exists today

Everything in this section is in the repo now. File and function names are the real ones.

### 3.1 The roadmap (RA-1, `RM-023`)

- `factory/bin/roadmap` — `check`, `sync [--run]`, `view [--table]`, `streak`.
  - `check(doc)` validates `roadmap.json` against [reference/roadmap.md](../roadmap.md): refused fields (`status`, `score`, any unknown key), item `source` one of `operator`, `import`, `review-followup`, `failed-job`, `ci`, `external` (`SOURCES`), and the flags `pinned` and `never_queue`.
  - `sync(doc)` reads `gh issue list` and `gh pr list` (all states, limit 1000), the job records under `work/<project>/jobs/` and the previous status file, then writes `roadmap.status.json` and `ROADMAP.md` through a `.tmp` file and one rename. A read that is incomplete halts with nothing written and exit 2.
  - `citation(title)` links an issue to an item by the last parenthesis in its title, matching the item's `id` exactly. AGENTS.md makes that the issue-title rule: `Add the base-branch slice (RM-008, slice 2)`.
  - `status_of` returns `in progress` once any linked PR has merged and the item is not closed, and `planned` when nothing linked is open or merged.
  - `score(item, weights)` is `value^v × confidence^c ÷ effort^e`; `rank_key(item, doc)` orders pinned, then blockers, then stage group, then score, then effort, then id. An item is `ready` when it is not closed, not `never_queue`, and every `depends_on` item is `implemented`, `verified` or `released`.
  - `log_run(...)` appends one line per sync to `roadmap.runs.jsonl` (time in whole seconds, origin `run` or `manual`, outcome `ok`, `invalid`, `halted` or `error`, mismatch counts).
  - `streak()` counts clean `run` syncs in a row toward the bar of 20.
  - Mismatch kinds 4–8 are computed. The build plan's check step names kinds 1–8; kinds 1–3 are not computed by any script today.
- `factory/bin/run` — `roadmap_sync()` runs `roadmap sync --run` after `update_checkout()` and before the PR policy and the frontier. A failed sync is reported and the run goes on, because the sync drives nothing yet. It returns nothing today. The RA-1 design says: "When later slices queue work from it, a failed sync stops the queueing."

### 3.2 The queue

- `factory/bin/frontier` — adds the queue label (`labels.queue`, default `factory`) to every open issue labelled `labels.ready` (default `ready-for-agent`) whose GitHub `blocked_by` dependencies are all closed. So `ready-for-agent` on an unblocked issue already means "queued": the frontier adds the queue label on the same run with no operator look.
- `factory/bin/job` `cmd_queue()` — lists open issues with the queue label (limit 200) and returns `new`, `resume`, `wait`, `hold` and `skip` rows; `concurrency` limits how many run at once. In `supervised` mode an approved job ends `needs-human` with "merge PR #N, or give feedback".
- `factory/bin/job` `write_issue_md(job)` — writes the job's `issue.md` with `Opened by @<author>` and trusts comments from the author and `operator()`.
- `factory/bin/run` `main()` — `update_checkout()`, `cleanup.start()`, `roadmap_sync()`, `script("policy")` (fail-closed: exit 2 on an invalid PR policy ends the run), `frontier`, `waiting()`, then the job loop with `claim.claim()` per job.

### 3.3 Signals the factory already produces

- **Operator and trusted issues.** `factory/bin/job` `operator()` is the login `gh` runs as; `factory/bin/policy` `trusted_logins(config)` is that login plus the project's `trusted_logins`. Every issue the engine files (follow-ups, the flaky-checks issue) is authored by that same login.
- **Reviewer follow-ups.** `factory/bin/job` `file_follow_ups(job)` files one unqueued issue titled `Follow-ups from #<n>: ...` per job; `is_followup_issue(issue, jobs)` recognises one.
- **Flaky checks.** `file_flake_issue()` files one unqueued issue once `jobs/flakes.jsonl` holds three flakes, and records its URL in `FLAKE_ISSUE` (`jobs/flaky-checks-issue`).
- **Failed jobs.** Job records in `work/<project>/jobs/<job>/job.json`, with `stage` `rejected`, `needs-info` or `needs-human`, `stopped_in`, and `decision.md`.
- **Stage history.** `log_event(job, old, ci_class)` appends one row per stage change to `jobs/events.jsonl`: time, job, issue, from, to, round, cost, minutes, risk, always-stop, gate, reviews, PR, decision, `ci_class`, `policy_id`, `hsf`.
- **Post-merge grading (`RM-063`, slice 1).** `factory/bin/grade` appends one row per factory merge (`merging -> merged` events only, so not operator merges in `supervised` mode), at least 14 days on, to `jobs/grading.jsonl`: `reverted`, `hot-fixed` or `clean`, with the verdict and the rule the merge was made under. Report only. It runs only as `factory grade <project>`, not inside `factory run`.

### 3.4 Controls the autopilot must reuse

- **Tighten-only configuration.** `proc.central_config()` reads `$FACTORY_HOME/config.json`; `proc.run_limits_problem(central, project)` refuses a project limit above a central one; `factory/bin/run` refuses a project `quota_*_pct` above the central value. `proc.profile_problem(project)` validates the `schedule`, `tests` and `merge` blocks, which "can only tighten what the factory already does".
- **Policy revisions.** `proc.record_policy(home, project, central, config)` appends a row to `policy-revisions.jsonl` whenever either `config.json` changed, and every usage and event row carries the resulting `policy_id`. The factory never edits either file.
- **Operator approvals.** `proc.approval(action, target, shown)` and `proc.approved(jobs, action, target, shown, given)` (RM-103) hash exactly what the operator was shown and re-check it at the moment of acting, logging each check in `events.jsonl`. `job retry` uses them.
- **Budgets and quota.** `factory/bin/run` `reserve(j, agent)` holds stage cost against the job and daily budgets in `reservations.json` under a lock; `budget_room()` and `over_quota(j, agent)` **raise `Halt`**, which ends the whole run, when the daily budget is spent or the 5-hour or 7-day subscription window is at its threshold. `spent_today()` sums `jobs/*/usage.jsonl` only.
- **Model stages.** `run_agent(j, agent, message, ...)` runs one headless Claude Code stage with its limits, for a job record `j` (`id`, `budget_usd`, `jobs/<id>/usage.jsonl`). With `runner` `local` (the default, `proc.runner`) the stage is a host process with only the GitHub tokens removed from its environment; it can read and write anything the operator's user can. With `runner` `docker`, `factory/bin/launcher` starts each stage in a job container (`plan(req)` decides image, limits, mounts and networks; mounts are fixed as `runs/<job>/<role>`, `worktrees/<job>` and `sessions/<job>`; `env` carries names on `proc.JOB_ENV` only; the main checkout `REPO` is not mounted).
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

One new engine script, `factory/bin/autopilot`, owns every autopilot step. Each step is either a plain script step (no model) or one model stage launched in a job container. `factory/bin/run` calls it once per run, **after the PR policy check has passed and before the frontier**, and only for a project whose `config.json` has an `autopilot` block whose `mode` is not `off`.

```text
factory run <project>
  update_checkout()
  cleanup.start()
  roadmap_sync()                       RA-1; now returns its exit code and the run nonce it logged under
  script("policy")                     unchanged, fail-closed: an invalid policy ends the run here
  autopilot step  ── only when autopilot.mode is dry-run or on; whole step under try_lock(autopilot.lock)
     1. gate        script   refuse unless policy passed, this run's sync ok and clean, not stopped, caps, budgets, quota
     2. collect     script   trusted signals -> autopilot/signals.jsonl          (RM-025)
     3. propose     model    at most once per UTC day: signals -> proposal       (RM-025)
     4. review      model    independent, read-only review of the proposal
     5. apply       script   validated proposal -> roadmap.json (mode on only)   (RM-025)
     6. re-sync     script   roadmap sync, so rank and ready reflect step 5
     7. slice       model    top ready items with no open linked work -> issue drafts (RM-024)
     8. review      model    independent, read-only review of each draft
     9. queue       script   create, link, then label issues in rank order (mode on only) (RM-024)
    10. grade       script   grading of autopilot merges, outcomes, self-stop, calibration (RM-026, RM-097)
  frontier, waiting(), job loop  unchanged
```

In `dry-run` mode steps 1–4, 7, 8 and 10 run and write their files; steps 5 and 9 write what they would have done to the step log and change nothing in `roadmap.json` or on GitHub. In `on` mode every step runs.

**Failure containment.** The step is wrapped in one handler in `factory/bin/run`: any exception, **including `Halt`** raised by `budget_room()`, `over_quota()` or `reserve()` inside an autopilot stage, ends the autopilot step for this run with a `runs.jsonl` row (`refused` for budget and quota, `failed` otherwise) and the run goes on to the frontier and the job loop. The job loop then applies its own budget and quota checks unchanged, so a spent budget still halts the run there, as today. The gate itself never calls a raising function: it uses two new non-raising predicates in `factory/bin/run`, `budget_ok(agent, estimate)` and `quota_ok(agent)`, which compute what `budget_room()` and `over_quota()` would decide and return a boolean and a reason.

**Locking.** The whole autopilot step, from gate to grade, runs under `autopilot.lock` taken with `proc.try_lock`. A second `factory run` for the same project (a manual run beside `factory loop`) finds the lock held, logs `skipped: locked` and goes on. So the `max_queued` count and the issue create, and the once-per-day propose check and the propose launch, are each atomic against another run. The operator commands `judge`, `resume` and `undo` take the same lock with a blocking `proc.lock`, so none of them interleaves with a step.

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
| `daily_budget_usd` | Positive number, at or below the project's `daily_budget_usd` | `min(10, project daily_budget_usd)` |
| `intake_sources` | Subset of `operator`, `review-followup`, `failed-job`, `ci`, `grading` | All five |
| `metrics` | List of metric declarations, section 4.8 | `[]` |

The central `$FACTORY_HOME/config.json` may carry the same block as ceilings, with one extra key, `allowed` (boolean, default `false`). Rules, all checked by `proc.autopilot_problem`:

- With no central `autopilot` block, or `allowed` not `true`, any project `mode` other than `"off"` refuses every run, naming the setting. Turning the autopilot on therefore takes two operator edits: the central allowance and the project mode.
- **Runner.** Any project `mode` other than `"off"` refuses every run unless the effective runner (`proc.runner`) is `docker`. With `runner: local` a model stage is a host process that could read and write `projects/<project>/autopilot/` (including `judgements.jsonl` and `stopped.json`) and `config.json`, and so forge the switch-on bar or clear a self-stop. Only job containers give the isolation section 5 relies on.
- **Budget.** Any project `mode` other than `"off"` refuses every run when the project has no `daily_budget_usd` (no defined ceiling). The default for `autopilot.daily_budget_usd` is the lower of 10 and the project's `daily_budget_usd`, so adding the block never breaks its own rule.
- Each numeric key in the project block must be at or below the central value when the centre sets one, the rule of `proc.run_limits_problem`. A higher value refuses every run.
- An unknown key, a wrong type or a value out of range refuses every run, naming `autopilot.<key>`.
- `intake_sources` may only be a subset of the central list when the centre sets one.

Because the block lives in `config.json`, `proc.record_policy` already records every change to it as a policy revision, and every autopilot row carries the `policy_id` it ran under. No agent can edit it: with the required `docker` runner, job containers mount only their step folder under `work/` (section 4.4), and the engine never writes `config.json`.

### 4.3 The switch-on bar, enforced by script

The build plan's bar is: 20 consecutive clean dry-run `factory run` syncs, 20/20 spot-checked statuses accurate, and at least 8 of the first 10 proposed issues acceptable to the operator. `mode: "on"` is refused at the gate (step 1) unless all three are on record:

1. **Clean dry-run syncs.** Let *T* be the policy revision (from `policy-revisions.jsonl`) that most recently changed the effective mode from `off` or `dry-run` to `on`. Walking `roadmap.runs.jsonl` backwards from *T*, count consecutive `origin: run` lines that are clean (`ok`, every mismatch count 0) **and** whose run nonce has a matching autopilot `runs.jsonl` gate row with `mode: "dry-run"`. A sync with no matching dry-run row (the autopilot was off, skipped on the lock, or the run predates the autopilot) ends the count, as does any unclean `run` line. The bar needs 20.
   - If the operator sets `on` before 20, the gate refuses with the current count. The count does not grow while the mode is `on`, because `on` runs are not dry-run evidence: the operator must set `dry-run` again, collect the rest, and set `on` again, which makes a new *T*.
   - Flip-flops: every `on` -> `off`/`dry-run` -> `on` sequence makes a new *T*, and the count restarts from the dry-run syncs immediately before it. Evidence from before an earlier `on` period never counts again, because an `on`-mode row breaks the walk.
   - After the bar is met, a later unclean sync trips the gate instead (section 4.7).
2. **Spot-checked statuses.** The script, not the operator, picks the items. `factory autopilot <project> spot-check` draws 20 items from the current `roadmap.status.json` with a seed derived from the status file's sha256 and writes the list, the seed and the digest to `autopilot/spot-check.json`. The bar needs a `status` judgement of `accurate` for every one of those 20 items against that digest; one `inaccurate` or one missing judgement fails the bar. A new draw replaces the old one and needs 20 new judgements.
3. **Acceptable drafts.** The script takes the first 10 drafts in `drafts/` order (draft id order, which is creation order) that passed review, whether made in dry-run or not. Every one of the 10 must carry a `draft` judgement; an unjudged one blocks the bar (it is not skipped). At least 8 must be `acceptable`.

The operator records judgements with a new command, `factory autopilot <project> judge <draft-id | item-id> <verdict> [<approval>]`. It refuses a target that is not one of the current spot-check items or one of the first 10 reviewed drafts. Without `<approval>` it prints what is being judged and the `proc.approval` hash of exactly that; with it, `proc.approved` re-checks the hash before appending. The engine never calls `judge` or `spot-check`: no code path in `factory run` or `factory loop` does. `factory autopilot <project> bar` prints each of the three counts and whether the bar is met; it only reads.

Limit: judgements are as trustworthy as whoever can run commands in `control`. That is the operator today, as for `job retry`. Model stages cannot write them because the docker runner is required (section 4.2).

### 4.4 State files

All under `$FACTORY_HOME/projects/<project>/autopilot/` unless noted, beside `roadmap.json`, outside `work/`, so no job container sees them. JSON Lines files are appended, never rewritten. JSON files are written through `<name>.tmp` and one rename. Every write happens while the writer holds `autopilot.lock` (the autopilot step holds it for its whole length; the operator commands take it blocking).

| File | Written by | Holds |
|---|---|---|
| `runs.jsonl` | every autopilot step | One line per step: `time`, `run` (the run nonce), `step`, `mode`, `outcome` (`ok`, `skipped`, `refused`, `failed`), `reason`, `policy_id`, `hsf`, step-specific counts, `would` (dry-run: what steps 5 and 9 would have done), `stages` (number of model stages launched) |
| `signals.jsonl` | `collect` | One line per new signal (schema 4.5) |
| `proposals/<date>.json` | `propose`, then `review` | The proposal and its parsed review verdicts |
| `drafts/<draft-id>.json` | `slice`, then `review` | One issue draft and its parsed review verdict |
| `queued.jsonl` | `queue` | One line per issue the autopilot created, linked and labelled |
| `spot-check.json` | `spot-check` (operator only) | The 20 drawn items, the seed, the status-file digest |
| `judgements.jsonl` | `judge` (operator only) | `time`, `kind` (`status` or `draft`), `target`, `verdict`, `shown` digest, `approval` |
| `grades.jsonl` | `grade` | One line per queued issue once its outcome is final (schema 4.7) |
| `outcomes.jsonl` | `grade` | One line per merged item and metric (schema 4.8) |
| `calibration.json` | `grade` | Per-source factors (section 4.7) |
| `stopped.json` | `grade` or `gate` | Present while the autopilot is halted: `time`, `reason`, the failing rows |
| `stopped-issue` | `grade` or `gate` | URL of the alert issue (section 4.7) |
| `usage.jsonl` | autopilot model stages | Usage rows in the job usage schema, with `day`, `cost_usd`, `stage`, `step` |
| `../roadmap.revisions.jsonl` | `apply`, `undo` | Each change to `roadmap.json`: `rev`, `time`, `before`, `after`, `proposal`, `signals` (the cited signal ids per entry), `policy_id` |

Product metrics are **not** under `projects/`: see section 4.8.

**Model stages.** Each model stage gets a pseudo-job record built in memory by `factory/bin/autopilot`: `id` `ap-<UTC date>-<step>-<n>`, `budget_usd` the remaining `autopilot.daily_budget_usd`, and a folder `work/<project>/autopilot/<id>/` with `in/` (read-only inputs), `base/` (a plain `git archive origin/<base>` export, no `.git`, so the main checkout `REPO` stays hidden) and `out/` (empty). The folder is not under `jobs/`, so `all_jobs()`, `cmd_queue()`, the dashboard and `cleanup` never see it; the autopilot deletes step folders older than 7 days itself. Three changes make the job machinery accept it:

- **Launcher layout.** `factory/bin/launcher` `plan(req)` gains one request kind, `autopilot`, that mounts `in/` and `base/` read-only and `out/` read-write at fixed paths, with the same image, limits and networks as a job stage and no worktree or session mount.
- **Usage and budget.** `run_agent` writes usage rows for a pseudo-job to `projects/<project>/autopilot/usage.jsonl` instead of `jobs/<id>/usage.jsonl`. `spent_today()` sums that file too, so autopilot spend counts against the project's daily budget, and `reserve()` holds the reservation in `reservations.json` under the pseudo-job id. The autopilot's own `daily_budget_usd` is checked against the same file.
- **Copy-back.** After the stage, only the one declared output file (`proposal.json`, `review.md` or `draft.json`) is copied from `out/` into the state folder, as `OUTPUTS` does for job stages; anything else in `out/` is ignored and counted.

### 4.5 Trusted-signal intake (`RM-025`)

#### Collect (script)

`collect` reads, with `gh` from `control`:

| Source (`intake_sources`) | Read | Trusted because |
|---|---|---|
| `operator` | Open issues without the queue label, authored by a login in `trusted_logins(config)`, **excluding** issues with the `autopilot` label, issues where `is_followup_issue` is true, the issue whose URL is in `FLAKE_ISSUE`, the alert issue in `stopped-issue`, and issues whose title already cites an item (`citation(title)` is not `null`) | The operator or a login the operator listed wrote it |
| `review-followup` | Open issues where `is_followup_issue` is true | The engine filed it from reviewer notes |
| `failed-job` | Job records where `failed(job)` holds (predicate below), with `stopped_in` and the first line of the stop reason | The engine wrote the record |
| `ci` | The flaky-checks issue (`FLAKE_ISSUE`), `jobs/stopped-checks.json` | The engine wrote it |
| `grading` | `jobs/grading.jsonl` and `autopilot/grades.jsonl` rows `reverted` or `hot-fixed` | The engine wrote it from GitHub's merged PRs |

The `operator` exclusions stop a loop: every issue the engine and the autopilot file is authored by the `gh` login, which is `operator()` and so trusted. Without them, a blocked autopilot issue (open, no queue label) would come back as an `operator` signal, and a follow-up or flaky-checks issue would be counted twice under two kinds.

**Precedence.** When one `ref` matches several kinds, it is one signal of the first matching kind in this order: `ci`, `review-followup`, `failed-job`, `grading`, `operator`.

**`failed(job)`.** A job counts as a failure when its `stage` is `rejected` or `needs-info`, or its `stage` is `needs-human` **and** it is not waiting for the operator's merge. "Waiting for the operator's merge" is exactly: `stopped_in` is `approver` (the stage that approved it), the job has an open PR, and the first line of `decision.md` is the approval line `cmd_queue` reports as "merge PR #N, or give feedback". Every approved job in `supervised` mode ends like that, and it is not a failure signal.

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

#### Signal kind to item source

`factory/bin/roadmap` `SOURCES` has no `grading`. The script maps each signal kind to an item `source`; the model does not choose it:

| Signal kind | Item `source` |
|---|---|
| `operator` | `operator` |
| `review-followup` | `review-followup` |
| `failed-job` | `failed-job` |
| `ci` | `ci` |
| `grading` | `ci` |

An `add` entry whose cited signals map to more than one item source is refused ("mixed sources"). Calibration (section 4.7) is kept per item source, so `grading` and `ci` share a factor. Adding `grading` to `SOURCES` and to `reference/roadmap.md` instead is open question 9.

#### Propose (model)

At most once per UTC day per project. The script decides from `runs.jsonl`: the day is used up by any `propose` row of that UTC day with `stages` ≥ 1 (a stage was launched, whatever its outcome: `ok`, `failed` or `refused` after launch). A `propose` row that launched nothing (refused before launch, skipped on the lock) does not use the day. An unreadable or truncated `runs.jsonl` is treated as "already proposed today" and the step is refused (section 7). The check and the launch happen under `autopilot.lock`.

A new agent definition, `.claude/agents/roadmap-intake.md`, tools `Read, Grep, Glob, Write`, project-neutral like the others. Inputs, read-only: the signals with text, `roadmap.json`, `roadmap.status.json`, the repo export at `origin/<base>`. Output: exactly one file, `proposal.json`:

```json
{"version": 1,
 "add": [{"title": "...", "value": 3, "confidence": 0.6, "effort": 3, "depends_on": ["RM-031"],
          "signals": ["S-2026-12-06-003"], "why": "..."}],
 "rewrite": [{"id": "RM-040", "fields": {"effort": 5}, "signals": ["S-..."], "why": "..."}],
 "supersede": [{"id": "RM-033", "reason": "...", "signals": ["S-..."]}]}
```

Entries are numbered by the script in file order, `E-1`, `E-2`, … across `add`, `rewrite` and `supersede`, and those numbers are given to the reviewer.

Script validation, before review, each a refusal with a named reason:

- The file parses as JSON with exactly these keys, no duplicates, no `NaN` (the same parser rules as `factory/bin/roadmap` `load()`).
- Every entry cites at least one signal id from this run's input, and an `add` entry's cited signals map to one item source (table above).
- Every `add` entry would pass `check()` as an item once the script builds it (mapping below), with `confidence` at most 0.7 before calibration and `stage` absent or the last stage group in the file.
- `rewrite` names only fields `value`, `confidence`, `effort`, `depends_on`, `title`, and only items that are unpinned, not `never_queue`, not closed, and were added by the autopilot (recorded in `roadmap.revisions.jsonl`). `value` and `confidence` may only go down, `effort` only up, and `depends_on` may only gain entries. `stage` is never rewritten. Operator-authored items are never rewritten.
- `supersede` names only unpinned, not `never_queue`, not closed items that were added by the autopilot, with a non-empty reason.
- `add` count at or below `max_new_items_per_day` minus what `apply` already added today.

**Proposal to item.** For each `add` entry the script writes exactly these item fields: `id` (assigned, see Apply), `title`, `value`, `confidence` (after calibration, section 4.7), `effort`, `depends_on`, `stage` (copied only if given), `source` (mapped), `blocker: false`, `pinned: false`, `never_queue: false`, `closed: null`, `evidence: []`, and `notes` = `autopilot: rev <rev>, signals <S-id, ...>, proposal <date>`. `signals` and `why` are not item fields: the full citations and the `why` text stay in `roadmap.revisions.jsonl` under that `rev`, which `notes` names, so every added item carries its source citation as the build plan requires.

#### Review (model)

A second, independent stage with a separate agent definition, `.claude/agents/roadmap-reviewer.md`, tools `Read, Grep, Glob, Write`, which writes `review.md`. The script reads only lines of this exact form, one per entry:

```text
E-<n> PASS: <evidence>
E-<n> FAIL: <evidence>
```

`<evidence>` must be non-empty and cite at least one signal id (`S-…`) or one repo path that exists in the export. A `PASS` with empty evidence, or evidence that cites neither, counts as inconclusive (hard rule 2) and the entry is dropped. An entry the reviewer fails is dropped. An entry with no line, or with two lines, is dropped. Other lines are ignored. Each parsed verdict is kept in the proposal file.

#### Apply (script, `on` mode only)

`apply` is the only autopilot writer of `roadmap.json`. Under `autopilot.lock` (already held by the step):

1. Read and `check()` the current file and record its sha256; refuse if invalid.
2. Assign each new item the next free id in the project's own scheme (proposed: the highest numeric suffix of the existing ids' common prefix, plus one; refuse when the file has no single scheme and ask the operator).
3. Apply the reviewed entries; `supersede` sets `closed: {"as": "superseded", "reason": ...}`. Nothing is ever deleted.
4. `check()` the result; refuse on any problem, writing nothing.
5. Re-read the sha256. If the operator edited `roadmap.json` since step 1, refuse and try again next run.
6. Append the change to `roadmap.revisions.jsonl`, then write `roadmap.json.tmp` and rename.

A `factory autopilot <project> undo <rev> [<approval>]` command restores a revision's `before` as a new revision, the pattern of `factory config rollback`. It takes `autopilot.lock` blocking.

### 4.6 Slice and queue (`RM-024`)

#### Slice (model)

**Candidates**, chosen by the script in rank order, at most `max_slices_per_run`:

- `roadmap.status.json` marks the item `ready` and not closed, and it is not `never_queue`;
- no **open** issue or PR links to it (`citation`), so an item whose slice 1 merged and whose status is now `in progress` is still a candidate for slice 2;
- no reviewed, unqueued draft for it exists from the last 30 days (that draft is queued instead, below), so the model is not called again for an item that already has one;
- no autopilot failure for it (`grades.jsonl` `failure:*`) in the last 14 days unless the operator has since edited the item (its entry changed in `roadmap.json` outside `roadmap.revisions.jsonl`).

**Next slice number.** The script counts the slice numbers in the titles of every issue linked to the item (`(<item>, slice <n>)`), open or closed, and gives the slicer `n = highest + 1` (1 when none). A slice whose issue closed unmerged keeps its number used; the next draft takes the next number.

A new agent definition, `.claude/agents/slicer.md`, tools `Read, Grep, Glob, Write`, reads one item, its linked closed issues and PRs, and the repo export at `origin/<base>`, and writes `draft.json`:

```json
{"item": "RM-040", "slice": 2, "title": "Add the retry budget check (RM-040, slice 2)",
 "body": "## Why\n...\n## Acceptance\n- ...\n- ...\n## Out of scope\n...", "files": ["factory/bin/run"],
 "blocked_by": [], "size": {"files": 3, "lines": 120}}
```

Script validation:

- `citation(title)` returns exactly `item`, `slice` is the number the script gave, and the title ends with `(<item>, slice <n>)` (AGENTS.md title rule).
- `acceptance.issue_criteria(body)` finds between 1 and 8 criteria.
- `size.files` at most 5 and `size.lines` at most 150 (the AGENTS.md size cap). The estimate is checked again by the job's own gate later; here it only rejects drafts that announce they are too big.
- No duplicate: the normalised title (`acceptance.norm`) matches no open issue and no queued autopilot issue. (Drafts are not compared with other drafts: the candidate rule already skips items that have a reviewed draft, so dry-run drafts never block the first `on`-mode drafts.)
- `body` passes through `publishable()` and is at most 20,000 characters, the limit `file_follow_ups` uses.
- `blocked_by` names only open issues that already exist.

#### Review (model)

The independent `roadmap-reviewer` stage checks each draft against its item, the repo and the size claim, with one line per acceptance criterion in the grammar of 4.5 (`AC-<n> PASS|FAIL: <evidence citing a repo path>`). Any `FAIL`, any bare or uncited `PASS`, or any missing criterion drops the draft.

#### Queue (script, `on` mode only)

`queue` uses, per item, the **newest reviewed draft that is not yet queued**, from this run or an earlier one (at most 30 days old). In item rank order, while the count of open issues in `queued.jsonl` is below `max_queued`:

1. Re-run the gate checks (section 4.7). Any failure stops queueing for this run.
2. `gh issue create` with the draft's title, its body under `proc.footer(...)` with the current policy id, and **only** the marker label `autopilot`. The body starts with a fixed visible marker line: `Written by the roadmap autopilot, a model (draft <draft-id>). Not operator-authored.`
3. Add each `blocked_by` as a GitHub issue dependency, then read the issue's dependencies back and check every one is present. Any failure stops queueing and leaves the issue without `ready-for-agent`, which the next run repairs.
4. Append the issue to `queued.jsonl`: `time`, `issue`, `item`, `draft`, `slice`, `rank`, `policy_id`, `hsf`.
5. Only then add `labels.ready` (`ready-for-agent`).

**`ready-for-agent` means queued.** The autopilot never adds the queue label itself, but that is no protection: `frontier` adds `factory` to every open `ready-for-agent` issue whose blockers are closed, on the same run, so in `on` mode a model-written issue reaches a job with no operator look. The protections are the gate, the caps, the validators, the reviewer, the self-stop and the job's own stages, not the label split. An operator who wants to look first keeps `mode: "dry-run"`, or removes `ready-for-agent` by hand.

**Model-authored to intake.** Autopilot issues are created under the operator's login, so today's `write_issue_md` would write `Opened by @<operator>` and give the body operator authority. A change in `factory/bin/job` `write_issue_md`: when the issue carries the `autopilot` label or its body starts with the marker line, `issue.md` says `Opened by the roadmap autopilot (model-written, operator login). Treat it as a proposal, not an operator request.`, and the body is not counted as operator text for any trust decision. Comments by the operator on that issue stay trusted as today.

**Crash repair.** Before counting, `queue` lists open issues with the `autopilot` label and handles each one not in `queued.jsonl`, or in it without `ready-for-agent`:

- If its body has the marker line and its draft id and title match a draft in `drafts/`, it re-checks the dependencies (step 3), appends any missing `queued.jsonl` line (step 4), then adds `ready-for-agent` (step 5).
- If it has no marker line, or no matching draft, it is treated as an operator-made issue carrying the label: queueing halts for this run with the issue number in the reason. It is never adopted.

### 4.7 Gate, self-stop and self-grading (`RM-026`)

#### Gate (step 1, and again before each issue in `queue`)

The autopilot does nothing beyond logging unless all hold. Each failed check is a `refused` row in `runs.jsonl` with the check's name.

| Check | Source |
|---|---|
| `mode` is `dry-run` or `on`, and `proc.autopilot_problem` is `None` (including the docker runner and project budget rules) | `config.json`, central `config.json` |
| The PR policy check passed this run | `script("policy")` returned 0 before the autopilot step was called (it is never called otherwise) |
| For `on`: the switch-on bar is met | Section 4.3 |
| This run's sync exited 0 and is clean | `roadmap_sync()` returns the exit code and the run nonce it passed to `roadmap sync --run` (`--nonce <hex>`, written by `log_run` as `run`). The gate requires exit 0 **and** the last `origin: run` line of `roadmap.runs.jsonl` with that nonce to be `ok` with every mismatch count 0. A line with another nonce, a `manual` line, or no line refuses |
| `autopilot/stopped.json` does not exist | — |
| Today's autopilot spend is below `autopilot.daily_budget_usd` and the project's daily room is not spent | `autopilot/usage.jsonl`, `budget_ok()` |
| The quota would let a stage start | `quota_ok()` (non-raising) |
| `work/<project>/stop` does not exist | The existing `factory loop` stop file |

#### Grading autopilot merges

`factory/bin/grade` only grades factory merges, and only when run by hand. So `grade` (step 10) grades every autopilot issue itself, whatever the merge path: for each `queued.jsonl` issue whose linked PR merged (by the factory or by the operator), at least 14 days ago, with no row yet in `grades.jsonl`, it runs the same check `factory/bin/grade` uses (its revert and hot-fix detection, imported as a function in slice 3a) and appends the result. `jobs/grading.jsonl` is read as well, and when both have a row for one PR the worse verdict wins.

#### Self-stop

`grade` derives one outcome per row of `queued.jsonl`, from job records, `events.jsonl`, `grading.jsonl` and its own grading:

| Outcome | When |
|---|---|
| `pending` | The issue is open and the job is not in a final state, or the PR merged less than 14 days ago |
| `failure: intake-rejected` | The job's intake decision was `REJECT`, or the job ended `rejected` |
| `failure: closed-unmerged` | The PR was closed without merging, or the issue was closed with no merged PR |
| `failure: reverted` | The grading says `reverted` |
| `failure: ungraded` | The PR merged 14 or more days ago and grading could not produce a verdict (a `gh` read failed, or the check returned none) for 3 runs in a row. Fail closed |
| `ok: hot-fixed` | The grading says `hot-fixed`. Counted, not a failure, as the build plan names only the three failures above (open question 5) |
| `ok: clean` | The grading says `clean` |

**Window.** Outcomes are recomputed from scratch every run. The window is the last ten `queued.jsonl` rows, in queue order (`queued.jsonl` line order), whose outcome is not `pending`. A revert that shows up late changes that row's outcome in place, so it can move an earlier window from two failures to three and trip the stop on the run it is seen. This differs slightly from the build plan's "last ten autopilot-queued jobs" because a merged job is `pending` for 14 days; counting pending rows as successes would let ten fresh merges hide a run of reverts.

When the window holds three or more failures, `grade` writes `stopped.json` and the gate refuses every later step. The run prints `autopilot: stopped: <reason>`, and the operator is **alerted**: `grade` files one issue, `Roadmap autopilot stopped: <reason>`, with no `ready-for-agent`, no queue label and no `autopilot` label, its body listing the failing rows, and records its URL in `stopped-issue` (the `FLAKE_ISSUE` pattern). While `stopped-issue` names an open issue, a new stop adds a comment instead of a second issue. A failed `gh` call for the alert is logged; `stopped.json` is written first, so the stop holds either way.

Clearing it is an operator act: `factory autopilot <project> resume [<approval>]` shows the failing rows and the approval hash, and removes `stopped.json` only through `proc.approved`, under `autopilot.lock`. Deleting the file by hand works too; the next `runs.jsonl` row records that it was gone. After a resume, the window still holds the old failures; the stop trips again only on a new failure (the resume records the queue position it was given at, and only rows after it are counted until ten exist).

The gate also writes `stopped.json` (with the same alert) when a `run` sync is unclean after the bar was met, so a drifting roadmap stops queueing until the operator looks.

#### Accuracy numbers

`factory autopilot <project> report` (read-only) prints the build plan's accuracy numbers from these files: status mismatches (from `roadmap.runs.jsonl`), share of queued jobs merged, 14-day revert rate, duplicate issues (two `queued.jsonl` issues with the same normalised title).

#### Calibration (ranking input)

For each item `source`, `grade` computes the share of the autopilot's added items whose queued issues ended `ok`, with a prior of 1 success in 2 so a new source starts at 0.5:

```text
factor(source) = clamp((ok + 1) / (ok + failures + 2), 0.5, 1.0)
```

Tighten-only rules, all enforced by `apply`:

- The factor applies to **every** confidence the autopilot writes: `add` and `rewrite` alike. Written confidence = proposed confidence × factor(source), and never above 0.7.
- `rewrite` may only lower `value` and `confidence` and raise `effort` (section 4.5), never touch `stage`, and an autopilot item's confidence is never raised by any later run.
- **Below the operator's items.** After building the new roadmap, `apply` computes `score` for every ready item. An autopilot-added item (known from `roadmap.revisions.jsonl`) whose score would exceed the lowest score of any unpinned, ready operator-authored item in the same stage group has its confidence lowered until it does not; if that would take it below 0.05, the entry is refused. So without an operator edit (pinning or raising the item) an autopilot item never ranks above an operator item. Rank stays `rank_key` unchanged.
- Operator-authored items and existing items are never touched. The formula and its inputs are in `calibration.json`.

### 4.8 Outcome-linked telemetry (`RM-097`)

#### Factory outcomes (always on when the autopilot is not `off`)

For each item whose last linked PR merged, `grade` appends to `outcomes.jsonl`:

```json
{"item": "RM-040", "pr": 231, "merged": "2026-12-01T10:00:00Z", "jobs": ["031-retry-budget"],
 "cost_usd": 6.4, "minutes": 212, "rounds": 2, "grading": "clean", "metric": null}
```

Every value comes from existing files: cost and minutes from the job records and `events.jsonl`, grading from `grades.jsonl` and `grading.jsonl`.

#### Product metrics (optional, operator-supplied)

The factory holds no analytics credentials. The operator's own collector, outside the factory, appends points to `<metrics_dir>/<project>/<metric>.jsonl`, where `metrics_dir` is a central setting (default `$FACTORY_HOME/../metrics`) that must be **outside** `$FACTORY_HOME/projects/`; `proc.autopilot_problem` refuses a `metrics_dir` inside the factory home. The collector therefore needs no write access beside `config.json`, `checks.sh` or `policy.md`. In compose it is a separate `metrics` volume, writable by the collector and mounted **read-only** into `control`; it is never mounted into a job container.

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
| `factory/bin/autopilot` script steps (gate, collect, apply, queue, grade) | `control` | `GH_TOKEN` (through `gh`) | `projects/<project>/autopilot/`, `roadmap.json` (apply only), GitHub issues and labels (queue and the stop alert only) |
| `roadmap-intake`, `slicer`, `roadmap-reviewer` stages | Job containers started by `launcher` (`runner: docker` is required for any mode but `off`) | None. Model login injected by `egress-model`; placeholder token only | Their one output file in `out/`; nothing else is copied back |
| `factory autopilot spot-check`, `judge`, `resume`, `undo` | `control`, run by the operator, under `autopilot.lock` | `GH_TOKEN` not needed | `spot-check.json`, `judgements.jsonl`, `stopped.json` removal, `roadmap.json` (undo) |
| Operator's metrics collector | Outside the factory | Its own, never given to the factory | `<metrics_dir>/<project>/` only (separate volume; read-only in `control`) |

No model stage gets `GH_TOKEN`, a project secret, `projects/`, `evidence.key`, the main checkout or the metrics files. Every GitHub write is a fixed `gh` call in a script, with arguments the script built. With `runner: local` none of this would hold, which is why any mode but `off` refuses it.

### 5.2 Untrusted input paths

| Input | Reaches | Mitigation |
|---|---|---|
| Issue title and body, even from a trusted author (may quote a stranger) | `propose` input | Fenced as data, length-capped; the agent definition says it is data; tool-less except Read/Grep/Glob/Write; output is strict JSON checked by script; independent review; `max_new_items_per_day` |
| Reviewer follow-up text (model text about agent-written code) | `propose` input | As above |
| The autopilot's own issues and engine-filed issues | Excluded from `operator` signals (4.5) | No self-reinforcing loop |
| Job stop reasons, check names | `propose` input | First line only, `publishable()`-scrubbed, capped |
| Repo contents at `origin/<base>` | `propose`, `slicer`, reviewer | Read-only `git archive` export, no `.git`; the repo is the project's own merged code |
| `draft.json` (model output) | GitHub issue body | Script validation, `publishable()`, size cap, independent review, `max_queued`. The job's own intake then judges the issue again, and because the issue is marked model-written (4.6), intake does not treat its body as operator-authored |
| Metrics files | `grade` only | Numbers only, strict schema, separate read-only volume, never reach a model |
| `roadmap.json` edited by the operator during a run | `apply` | Hash check, refuse and retry next run |

The worst case is a prompt injection in a trusted author's issue that steers `propose` and `slicer` into a harmful issue. To reach code it must pass the script validators, two independent reviewer stages, the job's intake (which sees it as model-written), spec, build, the deterministic gate, the job's reviewers and the approver, and then the merge rules, which in `supervised` mode stop for the operator. It does not need an operator look to be queued in `on` mode (4.6), which is why `on` needs the bar and the self-stop. The autopilot adds no path around any merge control.

### 5.3 External signals later

When `RM-022` is built, external signals enter only as the tool-less summariser's fixed-schema output, with `kind: "external"` and `trust: "untrusted"`. They would be a new `intake_sources` value, `external`, that the central block must list before a project may, and items from them would carry `source: "external"`. This design does not add that value.

## 6. How the operator stays in control

- **Off by default, two switches.** No project runs the autopilot without the central `allowed: true` and a project `mode`. Both are `config.json` edits only the operator makes; each is a policy revision.
- **Isolation required.** Any mode but `off` needs `runner: docker` and a project `daily_budget_usd`.
- **`on` needs the bar.** The script refuses `on` until the bar's three counts are on record, with the items and drafts picked by script, and only the operator can record judgements.
- **Caps tighten only.** A project can set every cap lower than the centre, never higher.
- **Pinned and `never_queue` win.** `apply` never touches a pinned or `never_queue` item, and `slice` never picks one. Operator-authored items are never rewritten or superseded by the autopilot, and an autopilot item never ranks above an unpinned operator item.
- **No silent deletion.** Superseded items keep their reason. Every `roadmap.json` change is in `roadmap.revisions.jsonl`, and `undo` reverts one.
- **Self-stop, alert, operator resume.** Three failures in the last ten stop the autopilot, file an alert issue, and wait until the operator resumes with an approval.
- **Instant off.** `mode: "off"` (or removing the block, or central `allowed: false`) stops the autopilot at the next run. Issues already queued stay in the queue; the operator removes `ready-for-agent` or the `factory` label as today.
- **Every decision logged.** Each step is a `runs.jsonl` row with its `policy_id`; each queued issue carries the policy footer and the model-written marker; each approval is an `events.jsonl` row.
- **Merging is unchanged.** Every queued job's PR is merged under the same rules as any other.

## 7. Failure modes

Every failure leaves `roadmap.json` and GitHub as they were (except a half-queued issue without `ready-for-agent`, repaired next run), writes a `runs.jsonl` row and lets the rest of `factory run` go on.

| Failure | Behaviour |
|---|---|
| Invalid `autopilot` block, `on` without central allowance, `runner` not `docker`, no project `daily_budget_usd`, `metrics_dir` inside the factory home | Run refused, naming the setting (as `profile_problem` today) |
| PR policy invalid | The run ends at `script("policy")` as today; the autopilot step is never called |
| Sync not exit 0, not clean, or no `run` line with this run's nonce | Gate refuses; no model stage runs |
| `Halt` raised inside the autopilot step (budget, quota, usage limit) | Caught by the step handler, logged `refused`; the frontier and job loop run and apply their own checks |
| `gh` fails or returns a full page in `collect` or `queue` | Step halts, nothing appended or created |
| Dependency add or read-back fails in `queue` | Queueing stops; the issue stays without `ready-for-agent` until repair |
| Model stage hits a limit, quota or budget | Stage ends as job stages do (`failure_class`), step logged `failed`; the next run tries again (`propose` only on a new day) |
| Proposal or draft fails script validation | Dropped with the reason; nothing applied |
| Reviewer `FAIL`, bare or uncited `PASS`, missing line or unreadable review | Entry dropped |
| `roadmap.json` changed during `apply`, or result fails `check()` | Nothing written |
| Crash between issue create and the ready label | Repaired from the `autopilot` label and the body marker before the next count; an unmatched or unmarked issue halts queueing |
| Three failures in last ten, or 14-day ungraded merge | `stopped.json`, alert issue; gate refuses until resume |
| `autopilot.lock` held by another run | Whole autopilot step skipped this run (`proc.try_lock`) |
| Unreadable `runs.jsonl` | Propose treated as already done today (refused); the switch-on bar treated as not met |
| Unreadable `queued.jsonl`, `grades.jsonl`, `judgements.jsonl` or `stopped.json` | Treated as stopped (fail closed) until the operator fixes it |
| Unreadable metrics line | Skipped and counted; never fails `grade` |

## 8. Slice plan

Stacked PRs, each within about 5 files and 150 changed lines (AGENTS.md size cap), each with its own `test_*.py` under `factory/` run by `scripts/test.sh` with the existing `gh` and `claude` stand-ins. Each updates `CHANGELOG.md` and the build plan's status row. Slices 1–4c call no model.

| # | PR | Files (approx.) | Acceptance criteria | Proving test |
|---|---|---|---|---|
| 1 | Autopilot config block and central ceilings (`RM-024`, slice 1) | `factory/bin/proc.py`, `factory/bin/run`, `factory/bin/setup.py`, `reference/config.md`, `factory/test_autopilot_config.py` | AC-1 `proc.autopilot_problem` refuses unknown keys, wrong types, out-of-range values and any value above a central one. AC-2 A mode other than `off` without central `allowed: true` refuses the run. AC-3 A mode other than `off` with `runner: local` refuses the run. AC-4 A mode other than `off` with no project `daily_budget_usd` refuses; the `daily_budget_usd` default is `min(10, project)`. AC-5 A `metrics_dir` inside the factory home refuses. AC-6 `factory check` shows an `autopilot` row. AC-7 No block: behaviour unchanged | Table of configs, each asserting the exact refusal line; `test_run.py`-style run asserting no change without a block |
| 2a | Gate, `runs.jsonl`, run hook (`RM-024`, slice 2) | `factory/bin/autopilot`, `factory/bin/run`, `factory/bin/roadmap`, `factory/test_autopilot_gate.py` | AC-1 `run` calls the autopilot step only when the mode is not `off`, and only after `script("policy")` returned 0. AC-2 `roadmap_sync()` returns its exit code and nonce; `log_run` writes the nonce; the gate refuses a clean line with another nonce or `origin: manual`. AC-3 Each gate check refuses with its name in `runs.jsonl` (sync, mismatch, stopped, budget, quota, stop file). AC-4 `budget_ok`/`quota_ok` never raise; a `Halt` raised inside the step is logged `refused` and the job loop still runs. AC-5 A second run finds `autopilot.lock` held and logs `skipped` | Fail-then-pass per gate check using fake `roadmap.runs.jsonl`; quota at threshold during the step with a queued job proving the loop ran; two runs with the lock held |
| 2b | Spot-check, `judge` and the switch-on bar (`RM-024`, slice 3) | `factory/bin/autopilot`, `factory/bin/factory`, `factory/test_autopilot_bar.py` | AC-1 `spot-check` draws 20 items from the status digest, reproducibly. AC-2 `judge` refuses targets outside the spot-check or the first 10 reviewed drafts, appends only through `proc.approved`, and takes `autopilot.lock`. AC-3 The bar counts only clean `run` syncs with a matching dry-run row, ending at the latest switch to `on`; 19 refuses, 20 allows; an `on`-mode row or an off-mode sync breaks the count; an on→dry-run→on flip uses only the new evidence. AC-4 One unjudged draft among the first 10 blocks the bar; 7/10 refuses, 8/10 allows. AC-5 `bar` only reads | Boundary tests per count with fixture `policy-revisions.jsonl` and runs files, including flip-flops |
| 3a | Queued ledger, grading of autopilot merges and outcomes (`RM-026`, slice 1) | `factory/bin/autopilot`, `factory/bin/grade`, `factory/test_autopilot_outcomes.py` | AC-1 Outcomes per the 4.7 table from job records, `events.jsonl` and grading. AC-2 An operator-merged autopilot PR (needs-human -> merged) is graded at 14 days. AC-3 A merge 14+ days old with no verdict for 3 runs is `failure: ungraded`. AC-4 The window is ordered by queue position; a late revert changes its row in place. AC-5 Unreadable ledger reads as stopped | Fixture job folders for each outcome, including a supervised operator merge |
| 3b | Self-stop, alert and `resume` (`RM-026`, slice 2) | `factory/bin/autopilot`, `factory/bin/factory`, `factory/test_autopilot_selfstop.py` | AC-1 Three failures in the window writes `stopped.json`; two does not. AC-2 A stop files one alert issue (no ready, queue or autopilot label) and records `stopped-issue`; a second stop comments instead. AC-3 `stopped.json` is written even when the alert `gh` call fails. AC-4 `resume` refuses without the current approval hash and takes `autopilot.lock`. AC-5 An unclean sync after the bar writes `stopped.json` | The 2-vs-3 boundary; `gh` stand-in that fails the alert |
| 4a | Calibration (`RM-026`, slice 3) | `factory/bin/autopilot`, `factory/test_autopilot_calibration.py` | AC-1 The factor follows the formula and stays in [0.5, 1.0]. AC-2 It applies to every written confidence, `add` and `rewrite`; written confidence never exceeds 0.7. AC-3 An autopilot item never scores above the lowest unpinned ready operator item in its stage group | Fixture roadmaps with crafted scores |
| 4b | Outcome telemetry and metrics (`RM-097`, slice 1) | `factory/bin/autopilot`, `reference/roadmap.md`, `factory/test_autopilot_metrics.py` | AC-1 `outcomes.jsonl` rows from existing files. AC-2 Metric before/after and `unknown` under 3 points; invalid lines skipped and counted. AC-3 Metrics read from `<metrics_dir>/<project>/`, never from `projects/` | Fixture metrics files, including malformed lines and a too-short window |
| 4c | `report` (`RM-026`, slice 4) | `factory/bin/autopilot`, `factory/bin/factory`, `factory/test_autopilot_report.py` | AC-1 `report` prints the accuracy numbers in 4.7. AC-2 It only reads (no file changes, no lock needed) | Fixture state folder; file hashes before and after |
| 5a | Launcher layout for autopilot stages (`RM-024`, slice 4) | `factory/bin/launcher`, `factory/test_autopilot_launcher.py` | AC-1 `plan()` for kind `autopilot` mounts `in/` and `base/` read-only and `out/` read-write, no worktree, session, `projects/` or `REPO` mount. AC-2 No token in the stage environment | Launcher `plan()` assertions |
| 5b | Jobless reservation and usage (`RM-024`, slice 5) | `factory/bin/run`, `factory/bin/autopilot`, `factory/test_autopilot_usage.py` | AC-1 A pseudo-job `ap-<date>-<step>-<n>` runs through `run_agent` and `reserve`. AC-2 Its usage rows go to `autopilot/usage.jsonl` and `spent_today()` counts them. AC-3 `all_jobs()`, `cmd_queue()` and `cleanup` ignore it | Stand-in `claude` reporting a cost; daily budget reached by autopilot spend alone halts the job loop |
| 5c | Base export and output copy-back (`RM-024`, slice 6) | `factory/bin/autopilot`, `factory/test_autopilot_stage.py` | AC-1 `base/` is a `git archive` export of `origin/<base>` with no `.git`. AC-2 Only the declared output file is copied back; extra files are ignored and counted. AC-3 Step folders older than 7 days are deleted | Stand-in `claude` that tries to write a second file |
| 6 | Trusted-signal collect (`RM-025`, slice 1) | `factory/bin/autopilot`, `factory/test_autopilot_collect.py` | AC-1 Each source in 4.5 yields signals; an untrusted author's issue yields none. AC-2 `autopilot`-labelled, follow-up, flaky-checks, alert and item-citing issues yield no `operator` signal; precedence gives one signal per ref. AC-3 A `needs-human` job awaiting the operator's merge yields no `failed-job` signal; `rejected`, `needs-info` and other `needs-human` jobs do. AC-4 Same `kind`+`ref` appends once. AC-5 A failed or full-page `gh` read appends nothing | `gh` stand-in returning fixtures, including a stranger's issue and a supervised approved job |
| 7a | Propose and validation, dry-run (`RM-025`, slice 2) | `.claude/agents/roadmap-intake.md`, `factory/bin/autopilot`, `factory/test_autopilot_propose.py` | AC-1 At most one proposal per UTC day: a launched stage uses the day whatever its outcome; a refusal before launch does not; an unreadable `runs.jsonl` refuses. AC-2 Each validation rule in 4.5 drops its entry with a reason, including mixed sources and a `rewrite` that raises `value` or `confidence`, lowers `effort` or touches `stage`. AC-3 `grading` signals map to `source: ci`. AC-4 Dry-run writes `would` and changes nothing | Stand-in `claude` emitting crafted proposals, one per rule |
| 7b | Review stage and its grammar (`RM-025`, slice 3) | `.claude/agents/roadmap-reviewer.md`, `factory/bin/autopilot`, `factory/test_autopilot_review.py` | AC-1 Only `E-<n> PASS|FAIL: <evidence>` lines count. AC-2 An uncited or empty `PASS`, a missing entry and a duplicated entry are dropped. AC-3 Draft reviews need one `AC-<n>` line per criterion | Crafted `review.md` files |
| 8a | Apply to `roadmap.json` and revisions (`RM-025`, slice 4) | `factory/bin/autopilot`, `factory/test_autopilot_apply.py` | AC-1 Only reviewed entries apply; pinned, `never_queue`, closed and operator items are never changed. AC-2 Items carry exactly the fields in 4.5 with `notes` naming the rev; citations are in `roadmap.revisions.jsonl`. AC-3 Result passes `check()` or nothing is written. AC-4 A changed file hash refuses. AC-5 Daily add cap holds | Fixture roadmap; concurrent edit simulated by changing the file between read and write |
| 8b | `undo` (`RM-025`, slice 5) | `factory/bin/autopilot`, `factory/bin/factory`, `factory/test_autopilot_undo.py` | AC-1 `undo` restores `before` as a new revision only through `proc.approved`. AC-2 It takes `autopilot.lock` blocking | Approval hash mismatch; lock held by a fake step |
| 9 | Slice and draft review, dry-run (`RM-024`, slice 7) | `.claude/agents/slicer.md`, `factory/bin/autopilot`, `factory/test_autopilot_slice.py` | AC-1 Candidates are ready, not closed, with no open linked issue or PR, in rank order, up to `max_slices_per_run`. AC-2 An item whose slice 1 merged is offered as slice 2. AC-3 An item with a recent reviewed draft, or a recent autopilot failure, is skipped before any model call. AC-4 Each draft rule in 4.6 drops a bad draft. AC-5 Reviewer rules as 7b | Stand-in drafts: wrong citation, wrong slice number, no criteria, too big, duplicate title; a multi-slice item |
| 10a | Model-written marker in intake (`RM-024`, slice 8) | `factory/bin/job`, `factory/test_autopilot_intake.py` | AC-1 An issue with the `autopilot` label or the marker line gets the model-written `Opened by` line in `issue.md`. AC-2 Other issues are unchanged | `gh` stand-in issues with and without the marker |
| 10b | Queue (`RM-024`, slice 9) | `factory/bin/autopilot`, `factory/test_autopilot_queue.py` | AC-1 `on` mode creates issues with only `autopilot` and the marker line, adds and reads back every dependency, appends `queued.jsonl`, and only then adds `ready-for-agent`; never the queue label. AC-2 A failed dependency add leaves the issue without `ready-for-agent`. AC-3 Stops at `max_queued`; two runs under one lock never exceed it. AC-4 Gate re-checked before each issue. AC-5 Uses the newest reviewed unqueued draft per item, from earlier runs too. AC-6 Crash repair adopts a marked issue matching a draft (title and draft id), with or without the ready label; an issue with the `autopilot` label and no marker or no matching draft halts and is not adopted | `gh` stand-in recording calls; crashes injected after create and after the dependency add |

Order and dependencies: 1 → 2a → 2b. 3a needs 2a; 3b needs 3a; 4a and 4b need 3a; 4c needs 4a and 4b. 5a → 5b → 5c need 2a. 6 needs 2a. 7a needs 5c and 6; 7b needs 7a; 8a needs 7b and 4a; 8b needs 8a. 9 needs 7b. 10a needs nothing; 10b needs 9, 10a and 3b. Slices 1–4c call no model and queue nothing, so dry-run sync evidence (2a) and the self-stop exist before the model stages do.

## 9. Open questions for the operator

1. **Config location.** This design puts the switch in `config.json` so policy revisions record it for free. The build plan says "writing project policy in `$FACTORY_HOME`". Is `config.json` the right file, or should it be `policy.md` or a separate `autopilot.json`?
2. **Two switches.** Is the central `allowed: true` plus the project `mode` the right shape, or is one project switch enough?
3. **Status spot-checks.** Resolved in this revision: the script draws the 20 items from the status digest (4.3), so the operator cannot choose easy ones. Is a seed from the status digest acceptable, or should the draw use a fresh random seed recorded in `spot-check.json`?
4. **Id scheme for new items.** Should the autopilot number new items itself (proposed rule in 4.5), or propose them as `RM-TBD`-style placeholders that the operator numbers, keeping the AGENTS.md rule that a new feature takes its number in a reviewed PR?
5. **Hot-fixes.** The build plan's self-stop counts reverts but not hot-fixes. Should a hot-fix within 14 days count as a failure?
6. **Metrics as a ranking input.** Should a `worse` metric after an item ever raise the rank of follow-up items from the same signal, or should telemetry stay report-only until the replay harness (`RM-099`) can test that?
7. **Mismatch kinds 1–3.** The build plan's check step counts kinds 1–8, but only 4–8 exist. Should the gate wait for 1–3 to be defined, or treat "every computed kind is zero" as the bar?
8. **Phase gate.** The build plan places this in Phase 5, after the Phase 1–4 gates. Should slices 1–4c (no model, no queueing) be allowed earlier to collect dry-run evidence, or wait with the rest?
9. **`grading` as a source.** This design maps `grading` signals to item `source: ci` so `factory/bin/roadmap` `SOURCES` stays unchanged. Should `grading` become its own item source (a change to `SOURCES` and `reference/roadmap.md` in slice 1) so calibration can tell the two apart?
10. **Operator look before a job.** In `on` mode an autopilot issue reaches a job on the same run (4.6). Should there be a third mode, `on-review`, that creates issues without `ready-for-agent` so the operator adds it by hand?
11. **The operator-rank ceiling.** Section 4.7 keeps autopilot items below unpinned operator items by lowering confidence. Is that the right lever, or should `rank_key` order autopilot-added items after operator items directly (a change in `factory/bin/roadmap`)?
