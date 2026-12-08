# Kaizen metrics, engine-written learnings and the replay eval harness — design

**Status:** proposed, 2026-12-06, revised the same day after critic review. Docs only: nothing here is built. It needs the operator's review before any slice starts.
**Roadmap rows:** [RM-019](../build-plan.md#feature-register) (R5.2, Kaizen and controlled evaluations), [RM-068](../build-plan.md#feature-register) (F3, weekly Kaizen, inside view), [RM-065](../build-plan.md#feature-register) (A8, engine-written project learnings), [RM-099](../build-plan.md#feature-register) (self-optimizing Kaizen replay eval harness). All four are Phase 5 in the [build plan](../build-plan.md#phase-5--outcome-driven-portfolio-os--open-packaging).
**Scope:** a weekly report computed from the records the engine writes (plus two small record additions); a project learnings file that a model drafts and the operator accepts; and a harness that replays past jobs against a candidate builder definition in job containers, judged by the trusted agents and scripts, and that produces an improvement patch only when the candidate wins on a fixed scoring rule. The operator pushes and merges that patch.

## Problem

The factory writes a lot of evidence about itself and reads none of it back.

- Every stage change is a row in `jobs/events.jsonl` (`log_event` in `factory/bin/job`, whose docstring already says it is "what the weekly report reads"). No weekly report exists.
- Every stage run is a row in the job's `usage.jsonl` with its cost, failure class and the sha256 of the agent definition it ran with (`factory/bin/run`, the row built after each attempt). Nothing aggregates it beyond today's spend.
- `factory grade` (`factory/bin/grade`, RM-063 slice 1) writes `jobs/grading.jsonl`: each factory merge, 14 days on, graded `reverted`, `hot-fixed` or `clean`. Nothing reads it. It grades only `merging -> merged` rows, so a supervised install (the default) gets no grades at all.
- Reviewers' `CHANGES` findings, escalation reasons in `decision.md`, operator feedback in `feedback-<k>.md` and rejection reasons in `rejection.md` stay in each job folder. The next job of the same project starts without them.
- A change to an agent definition in `.claude/agents/` is judged today by reading it. There is no way to show that a new prompt does better than the old one on this operator's real work before it merges.

The build plan's learning loop ("Self-development and the learning loop") names the order: capture and report first (Crawl), bounded improvement in shadow or isolated replays next (Walk), low-risk improvements within earned authority last (Run). This design covers Crawl and Walk. It adds no Run-level automation.

## Goals

1. **RM-068.** `factory kaizen <project>` writes one report per ISO week from the engine's records: throughput, DORA-style delivery metrics that the records can support, escalation and operator-feedback rates, rework, cost per merged and per clean-graded job, per-agent cost and success. Deterministic: no model call, same inputs give the same bytes. Two metrics (`stops`, `operator_feedback_rate`) need a field the rows do not carry today; a records slice adds it first.
2. **RM-065.** A `learner` stage drafts a short, cited learnings file for a project from that week's `CHANGES` findings, escalations, rejections and graded escapes. The operator accepts a draft by its hash. Accepted learnings reach later stages as a read-only input file, filtered per stage and recorded by hash in every usage row.
3. **RM-099.** `factory replay <project> run --candidate <ref>` replays a fixed corpus of past jobs twice, once with the trusted builder definition and once with the candidate's, in job containers with no GitHub token and no write path to GitHub. Every judging agent and script is the trusted one in both arms. A trusted scorer compares the paired outcomes. Only a candidate that passes the win rule gets an improvement patch, which the operator pushes as a draft PR and merges.
4. **RM-019** is the umbrella: the three parts share the record formats and the trust rules below.

## Non-goals

- No automatic change to any control. Kaizen, learnings and replay never edit `config.json`, `checks.sh`, `setup.sh`, `policy.md`, `holdouts.sh`, labels, protected or sensitive paths, budgets, quota thresholds or merge modes. Hard rule 8 stays: enforcement is in scripts.
- No candidate engine code ever runs. A candidate may change the prompt body of an evaluated agent only (see [Candidate scope](#candidate-scope)). Changes to `factory/bin/`, `deploy/`, the scorer or any judging agent are ordinary PRs that the operator reviews; replay does not evaluate them.
- No auto-queue. Kaizen findings do not create `factory` issues or label anything. The operator turns a finding into an issue. Feeding the queue is the L4 bar in the [Evidence track](../build-plan.md#evidence-track--earning-autonomy) and needs its own reviewed policy decision.
- No automatic generation of candidate prompts in this design. A candidate is a branch the operator or an operator agent session wrote. Factory jobs cannot author candidates: `.claude/*` is in `protected_paths`, so the gate fails any job that touches it, and this design adds no way around the gate (hard rule 6). A proposer agent is an open question, not a slice.
- No GitHub write from the engine for HSF itself. The engine pushes only to project repos today, and this design keeps it that way: `replay propose` writes a patch and a PR body; the operator pushes.
- No paid API. Replays run on the Claude subscription through `egress-model`, like every other stage, under the same quota gate.
- No new datastore. Everything is JSON and JSON Lines files in the factory home, as today. The `factory_events` table in [software-factory-reference-architecture.md](../software-factory-reference-architecture.md) section 3.1 stays a later option.
- No Shadow Council agreement metric until RM-066 exists. The report says "not measured" rather than inventing a proxy.
- No deploy, incident or restore metrics until RM-016, RM-071 and RM-095 exist. Same rule.

## What exists today

All paths are relative to the repo root; `<home>` is `$FACTORY_HOME`, `<work>` is `<home>/work/<project>`.

| Record or mechanism | Where | What it gives this design |
|---|---|---|
| Stage-change rows | `<work>/jobs/events.jsonl`, written by `log_event` in `factory/bin/job` and by the other engine writers below, all under `events.lock` | `at`, `job`, `issue`, `from`, `to`, `round`, `cost_usd`, `minutes` since the job started, `risk`, `always_stop`, `gate`, `reviews`, `pr`, `decision` (first line of `decision.md`), `stopped_in`, `ci_class`, `policy_id`, `hsf`. `round` is the round after the transition: on a gate failure `advance()` calls `next_round(job)` before `save()` logs the row, so a round-1 gate failure is logged as `gate -> build` with `round == 2` |
| Other engine rows in the same file | `claim.py` (`claim-reclaimed`), `cleanup.py` (`cleanup`), `proc.approval`, `factory/bin/policy` (rerun, round, stop-line, refusals), dashboard actions | Rows without `from`/`to`; Kaizen must skip rows it does not recognise rather than fail |
| Merges | `job queue`/sync logs `<any non-terminal stage> -> merged` when a person merges the PR outside the factory; `job merge` logs `merging -> merged` | In supervised mode (`unattended_merge` false, the default under CONTEXT hard rule 7) every merge is `needs-human -> merged` |
| Escalation record | `escalate()` in `factory/bin/job` writes `decision.md` with first line `ESCALATE` and the reason under `## Why`; `cmd_stop` goes through `escalate()` too; `hand_to_human` moves an approved supervised job to `needs-human` with `decision.md` starting `APPROVE` | The row's `decision` field is always `ESCALATE` for a stop, so the reason (budget, round limit, always-stop, operator stop) is not in `events.jsonl` today |
| Stage-run rows | `<work>/jobs/<job>/usage.jsonl`, appended by `factory/bin/run` | `agent`, `model`, `round`, `ok`, `how`, `class` (ok, quota, transient, timeout, stall, limit, config, failed; missing on old rows), `cost_usd`, `estimated`, `seconds`, `day` (a UTC date), `policy_id`, `hsf`, `run`, `agent_sha256`, `policy_md_sha256` |
| Post-merge grades | `<work>/jobs/grading.jsonl`, written by `factory/bin/grade` for `merging -> merged` rows only | `job`, `pr`, `merged_at`, `grade` (reverted, hot-fixed, clean), `by` (the citing PRs), `decision`, `reviews`, `policy_id`, `risk`, `always_stop` |
| Job state | `<work>/jobs/<job>/job.json`, written only by `factory/bin/job` | `issue`, `stage`, `round`, `round_limit`, `cost_usd`, `started`, `ended`, `pr`, `is_followup`, `created_by`, `stopped_in`. No base commit is recorded today. The working copy is made by `make_worktree` at `intake -> spec`, from the base as it is then (its comment notes the base can move after create) |
| Job inputs and verdicts | `issue.md` (`write_issue_md`), `spec.md`, `holdouts.sh`, `round-<n>/` review files, `decision.md`, `feedback-<k>.md` (`job feedback` by a person; `pr-feedback` with `keep_budget`, which is not a person), `rejection.md` (`job reject`) | The text the learner reads, and the frozen inputs a replay case reuses. The agents use APPROVE, CHANGES, ESCALATE, REJECT, PASS and FAIL. There is no `DECLINE` verdict in the code today, though RM-065's row names one |
| Gate record | `round-<n>/checks.md`: `GATE`, `FLAKY`, `COMMIT`, `CHECKS_SHA256` (`factory/bin/gate`) | Replay reads the same gate output for its runs |
| Unseen holdouts | `holdouts.sh` (RM-070 slice 1), written by the `holdout` stage before the first build, kept out of every stage's inputs by `proc.ENGINE_RECORDS` | A replay case reuses the historical job's `holdouts.sh` as a fixed input |
| Project rules file | `<home>/projects/<project>/policy.md`, read by `proc.project_policy`, copied once per review round by `proc.round_policy` (called only from `review()`, so only reviewers get it), hashed into usage rows as `policy_md_sha256`, re-hashed after the stage | The pattern learnings follow, extended to other stages as new behaviour |
| Policy history | `<home>/policy-revisions.jsonl` under `policy-revisions.lock`, `proc._revise`, `proc.record_policy` (hashes the central `config.json` plus the project's), `proc.rollback_policy` (JSON files only: `_append_revision(json_object(path))`, then writes `json.dumps(row['after'])`), `factory config history|rollback` | Learnings revisions are recorded in the same file, with their own restore path |
| Agent definitions | `.claude/agents/*.md`, loaded by `agent_definition()` in `factory/bin/run` from the fixed `AGENTS` path beside the engine. Front matter carries `tools`, `model` and `hooks`; `run` passes `--tools`/`--allowedTools` and the model from it for every stage whose caller does not override them | The candidate's only surface, limited to the prompt body. The launcher's agent roles are the stems of the trusted engine's agent files (`ROLES` in `factory/bin/launcher`), so a candidate cannot add a role |
| Engine in docker | `deploy/Dockerfile` copies `factory/` and `.claude/agents/` into `/opt/factory` without `.git`; `HSF_REVISION` is a build argument and image label, the commit `factory --version` reports (it can be empty) | There is no HSF clone and no candidate ref inside `control` today |
| Project registry | `projects()` in `factory/bin/factory` lists every folder under `<home>/projects/` with a `config.json`; `factory status`, the dashboard and per-project loops read the same listing | Replay must not create folders there |
| Throwaway home with stand-ins | `test_drive()` in `factory/bin/factory`: a temporary `FACTORY_HOME`, a local bare repo as origin, `FACTORY_GH` and `FACTORY_CLAUDE` pointed at stand-ins, GitHub and model tokens dropped from the environment. `FAKE_GH` in `factory/test_run.py` serves issues, PRs and comments from a state file | The replay sandbox borrows the throwaway home, the GitHub stand-in and the token stripping. It differs in using the real model through `egress-model` |
| Job container isolation | `factory/bin/launcher`, `deploy/compose.yaml`, `deploy/verify.py` | Replay jobs run in the same containers: no GitHub token, model login injected outside by `egress-model`, job network limited to `egress-jobs` |
| Quota and budgets | `over_quota()` / `over_budget()` in `factory/bin/run`, `quota_5h_pct` / `quota_7d_pct`, `job_budget_usd`, `daily_budget_usd` and `reservations.json` (both per project: `run` counts usage in that project's `jobs/` folder) | Replay needs its own total cap, because each replay home is a fresh budget |
| Loop stop file | `<work>/stop`, honoured by `factory loop` and by `factory run` between stages | Replay honours the parent's and writes its own replay home's |
| Merge stop | `always_stop()` in `factory/bin/job` reads the `human-merge` issue label for factory jobs on projects; `.claude/hooks/no-hand-merge.py` blocks hand merges by stage agents | Neither applies to a PR to HSF itself. AGENTS.md "Merging" lets an assistant session the operator told to merge green PRs merge any green PR |

## Design

Three components, built in order. Each reads only files the engine already trusts and writes only new files under the factory home. The one GitHub write (the improvement PR) is the operator's.

### 1. Weekly Kaizen report (RM-068)

**Command.** `factory kaizen <project> [--week YYYY-Www] [--json]`, a new script `factory/bin/kaizen` (standard library only, no extension, usage docstring, per AGENTS.md). Without `--week` it reports the last complete ISO week in UTC. `factory kaizen --all` writes the cross-project rollup over `projects()`.

**Inputs, all read-only:** `<work>/jobs/events.jsonl`, every `<work>/jobs/*/usage.jsonl`, `<work>/jobs/*/job.json`, `<work>/jobs/grading.jsonl`, `feedback-*.md` files per job folder (their `From` line), the presence of `rejection.md` per job folder, `<work>/learner/*/usage.jsonl` (reported as learner cost, apart from jobs), and `<home>/policy-revisions.jsonl` for the policy ids in force. It never calls `gh`, `git` or a model.

**Outputs:** `<work>/kaizen/<YYYY-Www>.json` and `<YYYY-Www>.md` beside it, each written to a temporary file in the same folder and renamed. `--all` writes `<home>/kaizen/<YYYY-Www>.json` with one entry per project plus totals. Re-running for the same week replaces the files; the `inputs` digests show whether anything changed.

**Report schema, version 1:**

```json
{
  "version": 1,
  "project": "project-alpha",
  "week": "2026-W49",
  "from": "2026-11-30T00:00:00Z",
  "to": "2026-12-07T00:00:00Z",
  "hsf": "0.1.0+abc1234",
  "inputs": {"events_sha256": "…", "grading_sha256": "…", "usage_files": 14, "skipped_rows": 2},
  "policy_ids": ["a1b2c3d4e5f6.0f9e8d7c6b5a"],
  "throughput": {"jobs_touched": 9, "merged": 5, "rejected": 1, "waiting": 2},
  "delivery": {
    "merges": {"total": 5, "factory": 0, "operator": 4, "other": 1},
    "lead_time_minutes": {"p50": 210, "p90": 640, "n": 5},
    "change_failure": {"graded": 4, "reverted": 0, "hot_fixed": 1, "rate": 0.25, "pending": 3},
    "deploy_frequency": {"not_measured": "no deploy records before RM-016"},
    "time_to_restore": {"not_measured": "no incident records before RM-095"}
  },
  "flow": {
    "escalation_rate": 0.11,
    "approved_waiting_for_merge": 4,
    "operator_feedback_rate": 0.22,
    "rounds": {"mean": 1.6, "max": 3},
    "first_round_gate_fail_rate": 0.2,
    "stops": {"budget": 1, "round-limit": 0, "always-stop": 0, "reviewer-failed": 0, "operator-stop": 0, "other": 0, "unrecorded": 0}
  },
  "cost": {
    "total_usd": 41.20, "estimated_usd": 3.10, "learner_usd": 0.40,
    "per_merged_usd": 8.24, "per_clean_graded_usd": 10.30,
    "by_agent": {"builder": 22.4}, "by_class": {"ok": 38.1, "quota": 0.0, "timeout": 3.1}
  },
  "agents": {"builder": {"runs": 7, "ok_rate": 0.86, "agent_sha256": ["…"]}},
  "council_agreement": {"not_measured": "no Shadow Council records before RM-066"}
}
```

**Definitions.** Each one is a pure function of the rows, with a test fixture per definition. Fixtures for anything that depends on how `factory/bin/job` writes a row (the round on a gate failure, the merge rows, the stop reason) are produced by calling the real `job` commands in a temporary home, not written by hand.

- A row is in the week when its `at` (events) or `merged_at` (grading) timestamp falls in `[from, to)`, or its `day` (usage, a UTC date) is one of the seven dates of the ISO week, compared as a date.
- `jobs_touched`: distinct jobs with any stage-change row in the week.
- `merges`: every events row with `to == "merged"` in the week, split by `from` and `decision`: `factory` when `from == "merging"`; `operator` when `from == "needs-human"` and `decision` starts with `APPROVE` (a factory-approved PR the operator merged); `other` for every other `from` (a person merged the PR before the factory approved it). The Markdown names the split.
- `lead_time_minutes`: the `minutes` field of all merge rows (minutes since the job's `started`). Percentiles use the nearest-rank method.
- `change_failure`: grading rows whose `merged_at` is in the week. `pending` counts merges in the week with no grading row yet; grading runs 14 days after a merge, so a week's rate settles two weeks later and the report says which weeks are still pending. Until the grade slice (slice 4) lands, only `factory` merges are graded and the Markdown says so.
- `escalation_rate`: distinct jobs with a row `to == "needs-human"` whose `decision` starts with `ESCALATE`, divided by `jobs_touched`. `approved_waiting_for_merge` counts distinct jobs with a row `to == "needs-human"` whose `decision` starts with `APPROVE`; it is not an escalation.
- `operator_feedback_rate`: distinct jobs with a `needs-human -> build` row whose `by` field (added by slice 3) is `operator`, divided by `jobs_touched`. Rows with `by` of `pr-feedback` or `retry` are not counted. On rows without `by` (written before slice 3) the field is absent and the Markdown says "not recorded before <date>".
- `first_round_gate_fail_rate`: `gate -> build` rows with `round == 2` (the round after `next_round`), divided by distinct jobs with a `-> gate` row with `round == 1`. Slice 3 also adds `from_round` to every row; when present, the rule is `from_round == 1` instead.
- `stops`: rows with `to == "needs-human"` and `decision` starting with `ESCALATE`, counted by their `stop_reason` field (added by slice 3: a fixed code set by `escalate()`'s callers and by `cmd_stop`). A code outside the fixed list is counted as `other`; a row with no `stop_reason` (written before slice 3) is counted as `unrecorded`. Kaizen does not read `decision.md`, because it is overwritten on each escalation and cannot be tied to a week.
- `cost.total_usd`: the sum of `cost_usd` over usage rows in the week. `estimated_usd` is the part with `estimated` true. `learner_usd` is the same over the learner's usage rows.
- `cost.per_merged_usd`: for the set of jobs with a merge row in the week, the sum over each job of all its usage rows' `cost_usd` (lifetime cost, every day), divided by the size of the set; absent when the set is empty.
- `cost.per_clean_graded_usd`: the same lifetime cost, over the set of jobs with a grading row graded `clean` whose `merged_at` is in the week; absent when the set is empty.

A row that does not parse, or a stage-change row missing `at`, `job`, `from` or `to`, is counted in `skipped_rows` and named in the Markdown. A missing input file is an empty input, reported as such. An unreadable file (permissions, not JSON Lines) stops the command with exit 1 and writes nothing, so a half-read week never looks like a quiet one.

### 2. Engine-written learnings (RM-065)

Three steps: a script extracts sources, a model drafts, the operator accepts. A fourth step delivers accepted learnings to stages.

**2a. Extract (script).** `factory learnings <project> extract [--week YYYY-Www]` writes `<work>/learnings/sources-<YYYY-Www>.md`. It copies, verbatim and with a citation line each:

- the `CHANGES` and `FAIL` sections of review files in `round-<n>/` for rounds that ended in the week;
- the `## Why` of every `decision.md` that starts with `ESCALATE`;
- every `feedback-<k>.md` and `rejection.md` written in the week;
- for every grading row in the week that is `reverted` or `hot-fixed`, the job id, PR number, the citing PR numbers in `by`, and that job's `spec.md` acceptance criteria.

Each excerpt is capped (4 KB) and the file is capped (64 KB); what is cut is marked `[cut]`. Citation format: `source: <job-id>/<relative path>`. No excerpt is paraphrased by the script. A week with no sources writes no file and no draft is made.

**2b. Draft (model).** A new agent definition, `.claude/agents/learner.md`, tools `Read` and `Write` only, no MCP servers.

*Execution context.* The learner has no job, and `run_agent`, the budget reservations, `usage.jsonl`, `stage_folders` and the launcher's mounts all assume one. This design gives it a separate area, not a job folder:

- The learner's folder is `<work>/learner/<YYYY-Www>/`, with `inputs/` (the current `learnings.md`, if any, and the sources file, copied by the script), `out/`, `sessions/` and `usage.jsonl`. It is outside `<work>/jobs/`, so `job summary`, the queue, `claim.py`, the dashboard's job list and Kaizen's `jobs_touched` never see it.
- `factory/bin/run` gains one entry point, `run_jobless(project, role, folder)`, used only by `factory learnings <project> draft`. It refuses any role but `learner` and any folder outside `<work>/learner/`. It calls the same `run_agent` path with that folder in place of the job folder, and the launcher mounts `inputs/` read-only at `/job`, `out/` at `/out`, `sessions/` as the session folder, and an empty read-only folder at `/work`. No worktree is made.
- Budget: `learnings.budget_usd` in the project's `config.json` (default 1, tighten-only: at most `job_budget_usd`, checked like `RUN_LIMITS`). The reservation in `reservations.json` uses the key `learner-<YYYY-Www>`. `over_budget()` counts `<work>/learner/*/usage.jsonl` toward the project's daily budget, so learner spend is real spend. The quota gate applies as for any stage.

It writes `/out/learnings.proposed.md`.

The draft format is fixed and checked by a script (`validate_learnings` in `factory/bin/learnings`):

```markdown
# Learnings for this project

<!-- learnings v1 -->

## L-1: <one-line lesson>
Applies to: builder, reviewer-code
Evidence: source: 012-dark-mode/round-2/review-code.md; source: 015-login/decision.md

<at most 600 characters of plain text>
```

Rules the validator enforces, each failing closed (the draft is discarded and the reason logged as a `learnings` row in `events.jsonl`, appended under `events.lock` like every other engine writer):

- at most 20 entries and 12 KB in all;
- every entry has `Applies to` naming only existing agent stems, and at least one `Evidence` citation that appears in the sources file or in the current `learnings.md`;
- no fenced code blocks, no URLs, no HTML other than the version comment;
- an entry that existed in the current file and is dropped must be listed under a final `## Removed` section with its id, so nothing disappears silently.

The engine then writes `<work>/learnings/proposed.json`: `{"week", "sha256", "sources_sha256", "draft_path", "current_sha256", "made_at", "hsf", "agent_sha256"}`, temporary file and rename.

**2c. Accept (operator).** `factory learnings <project> show` prints the draft as a diff against the current file, with its sha256.

`factory learnings <project> accept <sha256>` takes `<home>/policy-revisions.lock` (the lock `rollback_policy` uses) and, inside it: re-reads `proposed.json`, re-hashes the draft on disk and the current `learnings.md`, refuses unless the draft has the given hash and the current file still has `current_sha256`; writes `<home>/projects/<project>/learnings.md` (temporary file, rename); and appends a revision to `policy-revisions.jsonl` with `file: "projects/<project>/learnings.md"`, `before: {"sha256", "text"}` and `after: {"sha256", "text"}`. The check, the write and the append happen under one lock, so a concurrent `draft` (which replaces `proposed.json` and the draft under the same lock) or a second `accept` cannot interleave. The accepted draft moves to `<work>/learnings/accepted/<sha256>.md`.

`factory learnings <project> reject <sha256>` takes the same lock, checks the hash, and moves the draft to `<work>/learnings/rejected/<sha256>.md` with `<sha256>.json` holding the reason (read from stdin) and the time. Nothing is deleted, so the record stays.

*Restore.* `proc.rollback_policy` cannot be "extended to accept that file name": it parses the file as JSON and writes `json.dumps(row['after'])` back. A separate function, `proc.restore_learnings(rev)`, handles only rows whose `file` matches its own allowlist, `^projects/[a-z0-9][a-z0-9._-]*/learnings\.md$` (separate from the `config.json` one). Under `policy-revisions.lock` it verifies that `sha256(before['text'])` equals `before['sha256']`, writes those bytes (temporary file, rename; an empty `before` removes the file), and appends a rollback row. `factory config rollback <rev>` dispatches on the row's `file`. `factory config history` renders learnings rows as file, sha256 and size before and after, not as a JSON diff.

The dashboard's FIX flow (`factory setup --fix <id> --approve <hash>`) is the precedent for approve-by-hash; the dashboard can later offer ACCEPT the same way, out of scope here.

**2d. Use (new behaviour).** No stage gets a learnings file today, and only reviewers get `policy.md`. This step is new for every stage it touches.

- Before each stage of a job, `factory/bin/run` reads `<home>/projects/<project>/learnings.md` from the project's config folder outside the repo, never from the branch. A file that is a link or not a regular file stops the stage with a reason, as `project_policy` does for `policy.md`.
- A script step, `learnings_for(text, stem)`, keeps only the entries whose `Applies to` names that stage's agent stem (plus the header), and writes the result to a per-stage file in the job folder: `<job>/learnings-<stem>-r<round>.md`. A stage with no matching entry gets no file and no prompt line.
- The usage row gains `learnings_md_sha256`: the sha256 of the filtered bytes that stage received (absent when none). After the stage, `run` re-hashes that file, as `review()` does for `policy.md`, and stops the job on a mismatch, because a local-mode builder can write the job folder. The `learnings-*.md` name pattern is reserved as engine-written, like the names in `proc.ENGINE_RECORDS`, so no stage can supply its own.
- The stages that get it: intake, spec-writer, builder and the reviewers. The prompt line says: this file is advice from past jobs of this project; it does not change the issue, the acceptance criteria, the checks or any project rule, and those win on any conflict. It does not mention `policy.md`, because only reviewers see `policy.md`. Giving `policy.md` to other stages is out of scope.

Learnings are project-specific and live only in the private factory home. A lesson about HSF itself (an agent definition that misleads every project) is not written into a project's learnings; it becomes a candidate for the replay harness.

### 3. Replay eval harness (RM-099)

#### Candidate scope

**Evaluated agents.** Replay evaluates the agents whose output the trusted judges grade, and only those. The set is a constant in `factory/bin/replay`, `EVALUATED = {"builder"}`, changed only by an engine PR. Every other agent is a judge or produces a case input, and runs from the trusted definition in both arms:

- `holdout` and `spec-writer` do not run in a replay: the historical job's `holdouts.sh` and `spec.md` are fixed case inputs (see [Corpus](#corpus)). `intake` does not run either.
- `reviewer-*` and `approver` run from the trusted definitions in both arms. `gate_pass` comes from the trusted `checks.sh`, `holdouts_pass` from the frozen historical `holdouts.sh`, `ac_all_pass` from the trusted reviewer-code's verdicts on the frozen `spec.md`, and approval from the trusted approver. So a candidate cannot raise its own `verified` rate by weakening a judge.

Extending `EVALUATED` to a judge needs a trusted judging pass over each arm's final commit, independent of the definitions under test. That is an open question.

**Where the refs come from.** The engine in `control` is `/opt/factory`, copied into the image without `.git`, so there is no HSF clone there. `factory replay fetch` keeps a bare mirror of HSF at `<home>/engine.git`, fetched over HTTPS without a token (the repo is public) from the URL in the central `replay.engine_url`. It is read-only to every other command.

- **Trusted ref:** the running image's `HSF_REVISION`. `replay run` refuses when `HSF_REVISION` is empty, when `engine.git` lacks that commit, or when the trusted agent files at that commit differ in bytes from `/opt/factory/.claude/agents/`.
- **Candidate ref:** resolved to a commit sha once, at the start of `replay run`, in `engine.git`. That sha is used for the diff, every `git show`, the report and `propose`. A ref that moves later changes nothing in the run.

**Checks, before any replay and again in `propose`:**

1. `git merge-base <trusted> <candidate>` equals `<trusted>`: the candidate is rebased on the trusted commit. Otherwise the three-dot diff and the copied files would score bytes that a three-way merge would not produce, so the run refuses and asks for a rebase.
2. `git diff --name-only <trusted> <candidate>` lists only paths `.claude/agents/<stem>.md` with `<stem>` in `EVALUATED`. A new agent file, a deleted one, a judge's file, or any other path refuses it with the paths named.
3. Each changed file's front matter (the block between the opening and closing `---` lines, including the `tools`, `model` and `hooks` lines) is byte-identical to the trusted file's. Only the prompt body may differ. This keeps a candidate from adding tools (Bash, WebFetch, MCP-capable tools) or switching to a stronger model, which would also make the replay INVALID under the different-model rule.

The candidate's agent files are copied by the harness (as bytes, from `git show <candidate-sha>:<path>`) into `<work>/replay/<replay-id>/agents/`, alongside the unchanged trusted files. The trusted engine runs every stage. Only `agent_definition()` reads from that folder, and only in a replay home (below).

Skills (`.claude/skills/`) are excluded because the factory skill also carries operator instructions; adding them is an open question.

Routing candidates (which agents run for which risk) live in each project's private `config.json`, not in this repo. A routing win is reported to the operator as a recommendation in the replay report; it never becomes a PR, and the harness never writes a project's `config.json`.

#### Corpus

`factory replay <project> corpus` writes `<work>/replay/corpus.jsonl`, one case per line:

```json
{"case": "c-012", "job": "012-dark-mode", "kind": "clean", "issue_md_sha256": "…",
 "spec_md_sha256": "…", "holdouts_sh_sha256": "…",
 "base_commit": "<sha>", "merged_commit": "<sha>", "checks_sha256": "…",
 "escape": null}
```

```json
{"case": "c-019", "job": "019-export-csv", "kind": "escape", "issue_md_sha256": "…",
 "spec_md_sha256": "…", "holdouts_sh_sha256": null,
 "base_commit": "<sha>", "merged_commit": "<sha>", "checks_sha256": "…",
 "escape": {"grade": "hot-fixed", "fix_prs": [41], "fix_commit": "<sha>", "regression_paths": ["tests/export.test.ts"]}}
```

- Cases come only from merged jobs with a grading row: `clean` cases and `escape` cases (`reverted` or `hot-fixed`). Rejected and abandoned jobs are not cases: there is no known-good outcome to score against.
- **Supervised installs.** `factory/bin/grade` grades only `merging -> merged` rows, which exist only for unattended merges. A default install (supervised, CONTEXT hard rule 7) would never reach `min_cases`, so replay could never run. Slice 4 extends `grade` to also grade operator merges of factory-approved PRs (`needs-human -> merged` where the row's `decision` starts with `APPROVE`), with a new `merged_by: "factory" | "operator"` field. Merges a person made before the factory approved are not graded and are not cases.
- **`base_commit`** is the commit the job's working copy was made from. Slice 5 records it in `job.json` when `make_worktree` runs (at `intake -> spec`), not at `job create`, because the base can move in between. For older jobs the corpus builder uses the first parent of the merge commit only when the project's `merge_method` is `merge` and the job has no `merge-main` round; every other older job is dropped with a reason, because with `squash` or `rebase` the first parent is the base at merge time, not the base the job built on.
- **Frozen inputs.** `issue.md`, `spec.md` and `holdouts.sh` (when the job has one) are copied from the job folder into `<work>/replay/cases/<case>/` and frozen by hash. A job without `spec.md` is dropped. The live issue on GitHub is never re-read.
- **Escape data.** For escape cases, `corpus` runs in `control` with the real `GH_TOKEN`, before any replay and before any token stripping. It reads `gh pr view <fix-pr> --json mergeCommit,files` for each citing PR in the grading row's `by`; `fix_commit` is the merge commit, and `regression_paths` are the files that PR added or changed that match the project's test-file patterns in `<home>/projects/<project>/replay.json` (`"test_globs"`; no globs means no regression paths). These are the only `gh` calls in the replay feature, all read-only. Cases whose fix added no test file are kept as escape cases without a regression check, and the report counts them separately.
- The operator can pin or exclude cases in `<home>/projects/<project>/replay.json` (`{"exclude": ["c-007"], "pin": ["c-019"], "test_globs": ["tests/**"]}`), which only the operator edits.

#### Sandbox

One replay run is `factory replay <project> run --candidate <ref> [--cases N]`.

**Refusals at start:**

- the central `config.json` has a `replay` block (absent means off), and the project's `config.json` has `"replay": {"enabled": true}`;
- the central `replay` block has `total_budget_usd` (required; a project may set a lower value, never a higher one);
- `runner` is `docker`; the local runner is refused because there agent stages are host processes;
- the replay lock (below) is free;
- the project's queue has no job in a running stage, the 5-hour and 7-day quota readings are below `replay.quota_5h_pct` and `replay.quota_7d_pct` (central, defaults 50 and 60, a project may set lower), and `<work>/stop` does not exist;
- the candidate passes the [Candidate scope](#candidate-scope) checks;
- the project's `config.json` has no top-level key outside the harness's fixed list of known keys (see step 1). An unknown feature block refuses the run, naming the key, because the harness cannot know whether it makes GitHub calls or creates work;
- the corpus has at least `replay.min_cases` usable cases (default 20).

**The replay lock.** `replay run` holds an exclusive `flock` on `<work>/replay/lock` for its whole run, so two runs for one project cannot spend at once. A second `replay run` refuses with the holder's replay id.

**Order.** Cases run one at a time, and the two arms of a case run back to back, never concurrently, so they do not compete for quota. Which arm goes first in each case is drawn from `random.Random(seed)`, where the seed is drawn once at the start and recorded in the report. Running all trusted cases and then all candidate cases is not allowed, because quota pressure, time of day and model-side drift would line up with the arm.

**Before each case** the harness re-checks: the parent's `<work>/stop`, both quota readings, the replay's running total spend, and the project's queue. If a real job is in a running stage, the harness waits (polling once a minute) up to `replay.max_wait_minutes` (default 60), then stops the replay as incomplete. During a case it polls the same conditions once a minute; if any trips (stop file, quota, a real job enters a running stage), it writes the replay home's own stop file (below), and the case's pair is dropped as `preempted`.

**Total spend.** Each replay home is a new project with a fresh `daily_budget_usd` and concurrency limit, so the project's daily budget does not bound replay spend. Before each case the harness sums `cost_usd` (estimates included) over every usage row the replay has produced so far, adds two times `replay.job_budget_usd` (the most the next case's two arms can reserve), and stops the replay as incomplete when that would exceed `total_budget_usd`.

For each case and each arm, in the drawn order, the harness:

1. **Builds a throwaway replay home** at `<work>/replay/<replay-id>/home/<case>-<arm>/`, laid out like `test_drive()`'s: its own `config.json` (central) and `projects/replay/` and `work/replay/`. It is not under `<home>/projects/`, so `projects()`, `factory status`, the dashboard, `kaizen --all` and any per-project loop or cron never see it, and any `policy-revisions.jsonl` row the replay's `run` appends lands in the throwaway home. The launcher accepts job folders under `<work>/replay/*/home/` (inside the factory home volume) and nowhere else new.
   - The central config is the real central one with every limit replaced by the lower of the two values, `quota_5h_pct` and `quota_7d_pct` set to the replay values (so `run` itself holds mid-job), `concurrency` 1, and `daily_budget_usd` set to `replay.job_budget_usd`.
   - The project config is the project's with these changes only, all tighten-only: `replay: {"of": "<project>", "case": …, "arm": …}`; `unattended_merge` false; `holdouts` on; `concurrency` 1; `job_budget_usd` and `daily_budget_usd` set to `min(project value, replay.job_budget_usd)`; `quota_5h_pct` and `quota_7d_pct` set to the replay values; `mcp` set to `{}`; `pr.rules` set to `[]`; `trusted_logins` set to `[]`. Every other key must be in the known list and is copied unchanged; the known list holds only keys that configure a stage of `run` (`base_branch`, `merge_method`, `max_rounds`, the stage limits, `model_ladder`, `containers`, `labels`, `routing`, `surface_reviewers`, `protected_paths`, `sensitive_paths`, `sensitive_reviewers`, `risk_paths`, `risk_tiers`, `ports`, `dev_server`, `prices_usd_per_mtok`, `flaky_policy`, `retry_waits_seconds`, `schema_version`, `holdouts`, `learnings`). Features that create work or call GitHub outside a job's stages (the roadmap autopilot, frontier, a council, PR feedback watching) run from their own commands, not from `run`, and the throwaway home has no loop or cron for them; any block for them in the project config is unknown to this list and refuses the run until the list is extended by an engine PR. The harness checks every limit is at or below the project's and the central one's and refuses otherwise; `proc.run_limits_problem` refuses any looser limit too.
   - `checks.sh` and `setup.sh` are copied from the project's config folder. If `checks.sh`'s sha256 differs from the case's `checks_sha256`, the case runs with today's checks and the report flags it (see open questions).
   - `policy.md` and `learnings.md` are copied from the project's config folder into the replay home's project folder, with the same bytes for both arms of every case; their sha256 values (or null) are recorded in each outcome row.
2. **Makes a local bare repo** at `<work>/replay/<replay-id>/home/<case>-<arm>/origin.git` from the project's clone in `control` at `base_commit`, and points the replay project's clone at it. Nothing in the replay can reach the project's real remote.
3. **Seeds the job.** A new command, `job seed <case-folder>` in `factory/bin/job` (the only writer of job state), refuses outside a replay home (`replay` block present, `FACTORY_HOME` under a parent's `<work>/replay/`). It creates job `001-replay` for the stand-in's one issue, copies the frozen `issue.md`, `spec.md` and `holdouts.sh` into the job folder, runs `make_worktree` at `base_commit`, and sets the stage to `build`, round 1. Intake, spec-writer and holdout do not run.
4. **Runs the job.** The harness calls the trusted `factory run replay` with `FACTORY_HOME` set to the throwaway home and an environment built like `test_drive()` builds its own: `GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN` and the git override variables dropped; `FACTORY_GH` pointed at the replay GitHub stand-in (the `FAKE_GH` design from `factory/test_run.py`: it serves the frozen `issue.md` as one open `factory` issue, keeps PRs and comments in a local state file, and exits non-zero on every other call); `FACTORY_AGENTS` set to the candidate copy for the candidate arm only. The model is real: stages reach `egress-model` like any job. Each `factory run` call drives the job until it stops for any reason; the harness calls it again while the job is in a running stage, up to `replay.max_run_calls` (default 10), and ends the case when the job is in `needs-human`, `rejected` or any other non-running stage. With `unattended_merge` false a replay never merges.
   - **Stop.** When the parent's `<work>/stop` appears, quota crosses a replay threshold, or a real job starts, the harness writes the replay home's own `work/replay/stop`, which `run` honours between stages; the parent's stop file is not the replay project's.
   - **`stage_reached`** is the pair (job stage, first line of `decision.md`). An approved replay is `("needs-human", "APPROVE")`; `("needs-human", "ESCALATE")` carries the `stop_reason` from slice 3.
5. **Runs the regression check** for escape cases with regression paths. The check is a project-supplied script, `<home>/projects/<project>/regression.sh`, written by the operator; it is never one a candidate or a job writes. The harness makes a clean checkout of the arm's final commit, copies the regression files into it from `fix_commit` (`git show <fix_commit>:<path>`, bytes), writes the paths to `/job/regression-paths.txt`, and runs the launcher's `checks` role on `bash /job/regression.sh`, which reads the paths from that file. Exit 0 is `regression_pass: true`. A project without `regression.sh` gets `regression_pass: null` on every case, and the report says so.
6. **Cleans up.** After copying the job folder's records to `<work>/replay/<replay-id>/<arm>/<case>/`, it deletes the case's whole throwaway home (`<work>/replay/<replay-id>/home/<case>-<arm>/`: its `projects/`, `work/`, origin and revision rows) under the rules `factory/bin/cleanup.py` uses (only inside the replay area, never through a link). Nothing is left under `<home>/projects/` or `<home>/work/` outside `<work>/replay/`.

`factory/bin/run` honours `FACTORY_AGENTS` only when the replay project's `config.json` has a `replay` block, `FACTORY_HOME` and the folder are inside a parent `<work>/replay/<replay-id>/`, the folder is not a link, every file in it is a regular file with the stem of an existing trusted agent, every file whose stem is not in `EVALUATED` is byte-identical to the trusted file, and every file's front matter is byte-identical to the trusted file's. Set in any other case, `run` exits 2 before any stage. This is the one new trust switch, and it fails closed.

#### Outcome rows and scoring

Each case and arm appends one row to `<work>/replay/<replay-id>/outcomes.jsonl`:

```json
{"case": "c-019", "arm": "candidate", "order": 2, "stage_reached": ["needs-human", "APPROVE"], "rounds": 2,
 "gate_pass": true, "holdouts_pass": null, "holdouts_trusted": false, "ac_all_pass": true, "regression_pass": false,
 "cost_usd": 6.10, "estimated": false, "minutes": 48, "stop_reason": null, "infra": null,
 "agents_sha256": {"builder": "…"}, "model": {"builder": "…"}, "hsf": "…",
 "replay_policy_id": "…", "checks_sha256": "…", "policy_md_sha256": "…", "learnings_md_sha256": null}
```

- `gate_pass` comes from the last round's `checks.md` (trusted `checks.sh`); `holdouts_pass` from the gate's run of the frozen historical `holdouts.sh`, with `holdouts_trusted` true only when the case has one (otherwise `holdouts_pass` is null); `ac_all_pass` from the trusted reviewer-code's verdicts checked by `acceptance.verdict_problems` against the frozen `spec.md`; approval from `stage_reached`; `regression_pass` from step 5. None comes from the candidate builder's own claim, and every judge that feeds them runs from the trusted definition.
- `replay_policy_id` is computed by the harness per arm: the `proc.record_policy` hash over the replay home's central config and the replay project's config with the `replay` block removed. The ordinary `policy_id` would always differ between arms, because the `replay` block names the arm.
- `infra` names an infrastructure outcome, or is null. It is set when any usage row of the arm has `class` in `quota`, `transient`, `timeout`, `stall` or `config`; when the GitHub stand-in refused a call; when the job's `stop_reason` is `operator-stop` (the harness's stop file) or the pair was preempted; or when the total-budget stop cut the case. A `budget` or `round-limit` stop is not infrastructure: the change caused it, and it counts against the arm.

`verified` for one row is `stage_reached == ["needs-human", "APPROVE"] and gate_pass and ac_all_pass and holdouts_pass is not false and regression_pass is not false`.

The scorer, `factory replay <project> score <replay-id>` (`factory/bin/replay`, trusted, standard library), pairs rows by case and writes `<work>/replay/<replay-id>/report.json` with `decision: "WIN" | "NO-WIN" | "INVALID"`, the arm-order seed, and the counts below:

- **Dropped pairs.** A case where either arm has a non-null `infra` is dropped from the pairs and counted by reason. Infrastructure failures never count for or against an arm.
- **INVALID** when the replay is marked incomplete, any case has a row for only one arm, the arms of any pair differ in `hsf`, `replay_policy_id`, `checks_sha256`, `policy_md_sha256`, `learnings_md_sha256` or model, or fewer than `min_cases` pairs remain after drops. Nothing further is computed.
- **WIN** only when all of these hold:
  1. discordant pairs on `verified` favour the candidate, and a one-sided exact sign test over those pairs gives p at or below `replay.alpha` (default 0.05);
  2. no escape case where the trusted arm's `regression_pass` is true and the candidate's is false;
  3. no case with `holdouts_trusted` true where the trusted arm's `holdouts_pass` is true and the candidate's is false;
  4. the candidate's total cost over the kept pairs is at most `1 + replay.cost_slack` (default 0.2) times the trusted arm's.
- **NO-WIN** otherwise, with the failing condition named.

Both arms of a case run back to back in randomized order, so model drift between historical runs and today, and drift during the replay, does not line up with either arm. The historical outcome is shown beside each case for context and is not scored.

#### Improvement PR

`factory replay <project> propose <replay-id>` refuses unless the report says WIN, `git fetch` of `engine.git` shows the candidate ref still at the replayed sha, `merge-base(trusted, candidate)` still equals the trusted sha (the trusted sha is the one the replay recorded, and it must still be an ancestor of the integration branch), and the candidate still passes every [Candidate scope](#candidate-scope) check. It then:

- writes `<work>/replay/<replay-id>/kaizen-<replay-id>.patch` (`git format-patch <trusted>..<candidate-sha>` from `engine.git`) and `pr-body.md`, built only from aggregates: number of cases kept and dropped, discordant counts, p-value, cost ratio, escape and holdout regressions (zero), the arm-order seed and the replay id. It names no project, issue title, file path or job id from a private project;
- **privacy scan:** before writing either file, scans the patch text and the body for every project name under `<home>/projects/`, every repo slug in those configs, every job id and case id in the corpus, every issue title in the frozen `issue.md` files, and every path in the corpus's `regression_paths` and in the frozen `spec.md` files. Any hit refuses, naming the kind of string (never the string) and the patch line number;
- prints the commands for the operator to push the patch to a branch `kaizen/<replay-id>` and open a **draft** PR to the integration branch with the label `human-merge`.

The engine does not push to HSF. `control`'s `GH_TOKEN` is scoped to project repos, and giving it write access to the public engine repo is a credential-scope expansion only the operator can make (open question 10).

**The merge stop.** `human-merge` on a PR to HSF is read by nothing today, and AGENTS.md lets an assistant session the operator told to merge green PRs merge any green PR. Slice 19 adds the mechanism behind "operator merges":

- a required CI check, `kaizen-hold`, that fails on every PR whose head branch starts with `kaizen/` or that carries the `human-merge` label. The operator merges such a PR with an admin override of the failing check; an assistant session never sees it green;
- a rule in AGENTS.md "Merging": an assistant session never merges a `kaizen/*` or `human-merge` PR and never uses an admin override;
- a check in `.claude/hooks/no-hand-merge.py`, loaded in this repo's own Claude Code settings, that refuses `gh pr merge` (and the API merge call) when the PR's head is `kaizen/*`, it carries `human-merge`, or the command has `--admin`.

The limit is stated plainly: anything holding the operator's token can technically merge with an admin override. The check, the rule and the hook make an assistant merge of these PRs impossible by accident and refused by default.

### Control flow summary

```
factory run (existing)      ──► events.jsonl, usage.jsonl, job folders
factory grade (changed)     ──► grading.jsonl, now with operator merges
factory kaizen   (new, script only)    reads the above ──► kaizen/<week>.json|.md
factory learnings extract  (script)    reads job folders ──► learnings/sources-<week>.md
          draft            (learner stage, jobless area, job container) ──► learnings.proposed.md ──► validator (script)
          accept <sha>     (operator, under policy-revisions.lock) ──► projects/<p>/learnings.md + revision
factory run (changed)       per-stage filtered learnings file; usage rows carry its hash
factory replay fetch       (script)    ──► engine.git mirror
factory replay corpus      (script, read-only gh)  ──► replay/corpus.jsonl + frozen case inputs
factory replay run         (script + real stages in job containers, throwaway homes, GitHub stand-in) ──► outcomes.jsonl
factory replay score       (script)    ──► report.json  WIN | NO-WIN | INVALID
factory replay propose     (script, WIN only) ──► patch + PR body; operator pushes a draft PR and merges
```

None of the new commands runs from `factory run` or `factory loop` in this design. The operator runs them, or schedules them in the private home. Wiring Kaizen into the loop's weekly cadence is a later, separate decision.

### Failure modes

| Failure | What happens |
|---|---|
| An input JSONL file cannot be read | `kaizen` exits 1 and writes nothing; `replay corpus` exits 1 and keeps the previous corpus |
| A row is malformed | Skipped, counted in `skipped_rows`, named in the Markdown |
| A metric has no denominator | Field absent, never 0 |
| A row predates the field a metric needs (`by`, `stop_reason`) | Counted as `unrecorded` or reported "not recorded before <date>", never guessed |
| The learner writes no draft, or a draft fails validation | No `proposed.json`; a `learnings` row in `events.jsonl` with the reason; the current `learnings.md` is unchanged |
| The learner hits quota or a limit | Same classes and handling as any stage (`usage.jsonl` `class`); no draft |
| The draft or current file changed between `show` and `accept` | `accept` refuses inside the lock, naming both hashes |
| A per-stage learnings file changed during the stage | `run` stops the job, as for `policy.md` |
| `learnings.md` is a link, unreadable or not a file | The stage that would read it stops with the reason, as for `policy.md` |
| A candidate is not rebased on the trusted commit, touches anything outside an evaluated agent's file, or changes front matter | `replay run` refuses before any stage; `propose` refuses |
| `HSF_REVISION` is empty or missing from `engine.git` | `replay run` refuses |
| `FACTORY_AGENTS` set outside a replay home, or its files fail a check | `run` exits 2 before any stage |
| The project config has an unknown top-level key | `replay run` refuses, naming it |
| A second `replay run` for the same project | Refuses: the lock is held |
| The replay GitHub stand-in receives a call it does not know | It exits non-zero; the arm's `infra` is `stand-in-refused`; the pair is dropped and counted |
| An arm ends with a quota, transient, timeout, stall or config class | The pair is dropped and counted; too many drops make the result INVALID |
| A replay config limit is looser than the project's or the central one | `replay run` refuses (harness check) or `run` refuses (`run_limits_problem`) |
| A real job starts, quota crosses a replay threshold, or `<work>/stop` appears, mid-replay | The harness writes the replay home's stop file; the current pair is dropped as preempted; it waits (real job) or stops; a stopped replay is incomplete and `score` returns INVALID |
| The next case could push total spend past `total_budget_usd` | The harness stops before the case; incomplete; INVALID |
| One arm of a case is missing | `score` returns INVALID |
| The candidate ref moved, or the trusted commit is no longer its merge base, after scoring | `propose` refuses |
| The patch or body contains a private string | `propose` refuses, naming the kind of string and the line |

## Security and trust boundaries

**Which container holds which credential** (unchanged by this design):

| Container | Holds | New work it does here |
|---|---|---|
| `control` | `GH_TOKEN` (project repos); reads the quota volume; the factory home | Runs `kaizen`, `learnings extract/draft/accept`, `replay fetch/corpus/run/score/propose`. `corpus` makes read-only `gh` calls; `fetch` reads the public HSF repo without a token. Nothing here writes to HSF |
| `egress-model` | `CLAUDE_CODE_OAUTH_TOKEN` | Injects the login for the learner stage and replay stages, as for every stage |
| `launcher` | The Docker socket | Starts the learner and replay job containers with the same isolation as any job |
| Job containers | No GitHub token, no model login (a placeholder), no factory home | Run the learner and replay stages |

The replay process in `control` strips GitHub tokens from the environment it gives `factory run` for a replay home, as `test_drive()` does, and points `FACTORY_GH` at the stand-in. So even an engine bug in a replay cannot reach GitHub with the operator's token. The design has no engine-side GitHub write to HSF at all.

**Untrusted input paths:**

- **Issue text and branch content reach learnings.** Review findings quote code and issue text that an outside author may control. A prompt injection could ride from an issue into a review, into the sources file, into a learnings draft, and from there into later stages of that project. Defences: the extractor copies only fixed sections, with caps; the learner has no tools beyond Read and Write and no network but the model; the validator bans code blocks and URLs and requires citations; the operator accepts every change by hash after seeing the diff; each stage gets only the entries addressed to it, as a hashed data file subordinate to the issue, the criteria, the checks and project rules; and no control depends on what a prompt says (hard rule 8), so a hostile lesson can make a stage worse, but cannot change a check, a path rule or a merge decision.
- **Candidate prompts are untrusted.** A candidate is written by the operator or an operator agent session; factory jobs cannot write one (the gate fails any job touching `.claude/*`). It is treated as data: copied as bytes, limited to the prompt body of an evaluated agent, rebased on the trusted commit, never executed as code, and run only inside job containers. It cannot change the scorer, the gate, any judging agent, `checks.sh`, the frozen `spec.md` and `holdouts.sh`, `regression.sh` or the regression files, which all come from the trusted engine, the corpus or the private home. It cannot change its tools or model. A candidate cannot certify or promote itself: the scorer and the judges are trusted, and only the operator pushes and merges.
- **A candidate builder can still try to talk the judges round** (comments in code aimed at the reviewers). That is the same exposure every production build has; `gate_pass`, `holdouts_pass` and `regression_pass` are scripts, so a WIN always needs the scripted checks too.
- **Replay corpus content is private.** Corpus, outcomes and reports stay in the private factory home. The PR body is built from numbers only, and `propose` scans both the body and the patch for private strings before writing them (CONTEXT hard rule 10).
- **Kaizen reads only engine-written files.** It parses JSON and counts files; it never renders their text into HTML. The Markdown report quotes no free text except reason codes the engine itself wrote.

## How the operator stays in control

- **Off by default.** Learnings need `learnings.enabled` in the project's `config.json`; replay needs a central `replay` block with `total_budget_usd` and `replay.enabled` in the project. Kaizen is read-only and has no switch. Only the operator edits `config.json`; no job container mounts the factory home.
- **Controls only tighten.** Every replay limit is the lower of the project's, the central one and the replay block's. A project may set `replay.quota_5h_pct`, `replay.quota_7d_pct`, `replay.total_budget_usd` and `learnings.budget_usd` lower, never higher, checked the way `RUN_LIMITS` is. The replay config switches features off, never on, and refuses blocks it does not know.
- **Bounded spend.** A replay never spends more than `total_budget_usd` in all, holds one lock per project, and runs on spare quota only.
- **Approve by hash.** Learnings change only through `accept <sha256>`. Every accepted version is a revision and can be restored with `factory config rollback`.
- **Operator pushes and merges.** `propose` writes a patch; the operator pushes it as a draft PR. The `kaizen-hold` check, the AGENTS.md rule and the merge hook stop an assistant session from merging it.
- **Stop.** `<work>/stop` stops a replay within a minute: the harness passes it to the replay home's stop file. Removing the `replay` block stops all replays at the next case.
- **Real work first.** Replays refuse to start, wait between cases, and stop the current case while the project has a running job, and stop when either quota window is above the replay threshold.
- **Everything is a file.** Each report, draft, corpus, outcome, patch and decision is a file the operator can read, diff and delete.

## Slice plan

Each slice is one PR to the integration branch, at most about 5 files and 150 changed lines, stacked in this order. Each updates `CHANGELOG.md` `[Unreleased]` and the build plan's status column for its RM number, which are counted in the file budget (so each slice has about 3 code and test files). Every test is a plain `test_*` function run by `scripts/test.sh`, with no network and stand-ins for `gh` and `claude`.

**Kaizen (RM-068)**

1. **Kaizen metrics core.** `factory/bin/kaizen` computes the version-1 report as JSON on stdout for one project and week; `factory kaizen <project> --json` wires it. Acceptance: every definition above matches a hand-computed fixture; `merges` splits factory, operator and other merges; `escalation_rate` excludes `APPROVE` hand-offs; per-merged cost uses lifetime job cost; usage `day` is compared as a date; malformed rows are counted, not fatal; an unreadable file exits 1 with no output. Test: `factory/test_kaizen.py` with fixture `events.jsonl` (merge, gate-failure and hand-off rows produced by real `job` commands in a temporary home), two `usage.jsonl` files and a `grading.jsonl`, asserting each field and a byte-identical second run.
2. **Kaizen files, Markdown and rollup.** Writes `<work>/kaizen/<week>.json|.md` atomically and `factory kaizen --all`. Acceptance: re-run replaces both files; `not_measured` and `unrecorded` fields render as such; the rollup sums projects without double counting. Test: `test_kaizen.py` additions, including a crash simulated between temp write and rename leaving the old file intact.
2b. **Kaizen daily view (RM-068 / RM-110, #310).** `factory kaizen <project> --day [YYYY-MM-DD] [--json]` reports one UTC day (default yesterday) to stdout only, using the same `events.jsonl` and `usage.jsonl` inputs and window code plus `flakes.jsonl`: that day's Kaizen metrics plus **Worked** (merged jobs with id, issue, rounds, minutes and lifetime cost), **Didn't work** (jobs moved to `needs-human` excluding `APPROVE` hand-offs or `rejected`, failed stages, and flaky check re-runs by check name), and **Lesson candidates** (patterns seen at least twice across that day and the 7 days before it: same failure class, same flaky check, or same stage hitting a time or budget limit). Deterministic, read-only, no model or network call; empty day prints one line; bad dates and `--day` combined with `--days`/`--week` exit non-zero with usage. Test: `factory/test_kaizen.py` multi-day fixture covering all three sections, the 7-day pattern window, single-occurrence suppression, empty day, yesterday default and invalid flags.
3. **Stop reason and feedback author in the records.** `factory/bin/job`: `escalate()`'s callers and `cmd_stop` pass a fixed `stop_reason` code (budget, round-limit, always-stop, reviewer-failed, operator-stop, retry-limit, other), stored in `job.json` and in the `log_event` row; `needs-human -> build` rows carry `by` (`operator` from `job feedback`, `pr-feedback`, `retry`); every row carries `from_round`. Kaizen reads them. Acceptance: each escalation path writes its code; a retry and a `pr-feedback` round are not counted as operator feedback; a first-round gate failure produced by a real `advance()` call counts in `first_round_gate_fail_rate`. Test: `test_run.py` assertions on the rows; `test_kaizen.py` fixture from real commands.
4. **Grade operator merges (RM-063 follow-up, RM-099 prerequisite).** `factory/bin/grade` also grades `needs-human -> merged` rows whose `decision` starts with `APPROVE`, with `merged_by`. Acceptance: a supervised merge gets a grading row with `merged_by: "operator"`; a merge before approval gets none. Test: `factory/test_grade.py` additions.

**Learnings (RM-065)**

5. **Base commit at make_worktree (RM-099 prerequisite).** `make_worktree` records `base_commit` in `job.json`. Acceptance: the recorded sha equals the commit the worktree was made from, even when the base moved after `job create`. Test: `test_run.py` assertion with the base advanced between create and spec.
6. **Learnings extraction.** `factory/bin/learnings extract` writes the cited sources file with caps. Acceptance: the sources file holds only the listed sections, each cited, with `[cut]` past the caps; a week with no sources writes nothing. Test: `factory/test_learnings.py` on a fixture job folder.
7. **Jobless stage plumbing.** `run_jobless` in `factory/bin/run`, the learner area, the launcher mounts, `learnings.budget_usd`, the `learner-<week>` reservation and `over_budget()` counting learner usage. Acceptance: a stand-in learner run writes `usage.jsonl` under `<work>/learner/<week>/`; any other role or folder is refused; the learner's spend counts toward the daily budget; the learner area never appears in `job summary`, the queue or Kaizen's `jobs_touched`; the learner role mounts `/work` read-only and has no MCP servers. Test: `test_run.py` and a launcher test.
8. **Learner agent and validator.** `.claude/agents/learner.md`, `validate_learnings`, `factory learnings <project> draft`. Acceptance: a valid stand-in draft yields `proposed.json`; each validator rule rejects a crafted bad draft with its reason logged; the `learnings` row is appended under `events.lock` (a test holds the lock and shows the append waits). Test: `test_learnings.py` with the stand-in `claude` writing good and bad drafts.
9. **Accept, reject and restore.** `show`, `accept <sha>`, `reject` under `policy-revisions.lock`; `proc.restore_learnings` with its own allowlist; `factory config rollback` dispatch and `history` rendering. Acceptance: a stale hash is refused; a draft replaced between `show` and `accept` is refused inside the lock; a rejected draft is kept with its reason; an accepted file is a revision and restores to the exact earlier bytes; a `config.json` rollback is unchanged. Test: `test_learnings.py` and `factory/test_policy_revisions.py` additions.
10. **Learnings in stages.** `run` writes the per-stage filtered file, records `learnings_md_sha256`, re-hashes after the stage. Acceptance: a builder gets only entries addressed to `builder`; usage rows carry the hash of the filtered bytes; a link stops the stage; a file changed during the stage stops the job. Test: `test_run.py` additions.

**Replay (RM-099)**

11. **Engine mirror and candidate scope.** `factory replay fetch`, `HSF_REVISION` pinning, ref resolution to a sha, and the three candidate checks. Acceptance: an empty `HSF_REVISION` refuses; a candidate not rebased on trusted refuses; a candidate touching a judge's file, a new file or any other path refuses; a candidate whose front matter differs in `tools`, `model` or `hooks` refuses; a body-only builder change passes. Test: `factory/test_replay.py` with a fixture repo.
12. **Replay corpus.** `factory replay corpus`, frozen case inputs, `replay.json` pins, excludes and test globs, escape data from the stand-in `gh`. Acceptance: only merged and graded jobs become cases, operator merges included; an older job with `squash` or a `merge-main` round is dropped with a reason; escape cases list the fix PR's test files; a job without `spec.md` is dropped. Test: `test_replay.py` with a fixture repo and grading file.
13. **The `FACTORY_AGENTS` switch and `job seed`.** In `run` and `job`. Acceptance: `FACTORY_AGENTS` outside a replay home exits 2; a link, an unknown stem, a changed judge file or changed front matter in the folder exits 2; `job seed` refuses outside a replay home and starts the job at `build` with the frozen inputs. Test: `test_run.py` refusal cases.
14. **Replay home, local origin and stand-in.** The throwaway home, the forced config keys and known-key list, `policy.md` and `learnings.md` copies, the local origin, the stand-in `gh` (reusing `FAKE_GH`), token stripping. Acceptance: a single-case arm with the stand-in `claude` reaches `("needs-human", "APPROVE")` without any call to the real `gh`; tokens are absent from the stage environment; an unknown config block refuses; a looser limit refuses; the replay home does not appear in `projects()`, `factory status`, the dashboard's project list or `kaizen --all`, and is deleted after the case. Test: `test_replay.py`.
15. **Replay run: refusals, lock, order and spend.** The start refusals, the `flock`, per-case re-checks, the replay home's stop file, `total_budget_usd`, the seeded arm order. Acceptance: a second concurrent `replay run` refuses; a real job entering a running stage mid-replay drops the pair as preempted and the next case waits; the total-budget stop happens before the case that would exceed it; the seed is in the report and the order follows it; arms never run concurrently. Test: `test_replay.py` end to end with stand-ins.
16. **Outcome rows and regression runner.** Outcome extraction from engine files, `replay_policy_id`, the `infra` classes, `regression.sh` run as a `checks` role. Acceptance: a trusted-vs-trusted pair has equal `replay_policy_id`; an arm with a `quota` class row gets `infra`; `regression.sh` absent gives `regression_pass: null`; the regression files come from `fix_commit`, not from the arm's tree. Test: `test_replay.py`.
17. **Scorer.** `replay score` with drops and the INVALID, WIN and NO-WIN rules. Acceptance: the sign test matches known values (for example 8 of 8 discordant gives p = 0.0039); any holdout regression on a trusted-holdout case or escape regression gives NO-WIN whatever the p-value; infrastructure drops that leave fewer than `min_cases` pairs give INVALID; a missing arm gives INVALID; differing `policy_md_sha256` gives INVALID; a trusted-vs-trusted replay with the stand-in `claude` gives NO-WIN, not INVALID. Test: `test_replay.py` table of paired outcomes to decisions, plus one trusted-vs-trusted run.
18. **Propose.** `replay propose`: WIN-only, ref, merge base and scope re-checked, patch and body written, privacy scan over both. Acceptance: NO-WIN or INVALID refuses; a moved ref refuses; a trusted commit that is no longer the merge base refuses; a fixture patch containing a project name, repo slug, job id, issue title or corpus path refuses; the body contains none of the fixture's private strings; no `gh` or `git push` is called. Test: `test_replay.py`.
19. **Merge hold.** The `kaizen-hold` CI check, the AGENTS.md "Merging" rule, and the `no-hand-merge.py` check for `kaizen/*`, `human-merge` and `--admin`. Acceptance: the check fails on a `kaizen/` branch and on a `human-merge` label and passes otherwise; the hook refuses each of the three cases and allows an ordinary merge. Test: a hook test in `scripts/` and the workflow's own run on a fixture event.

Slices 1 and 2 are useful alone and carry no model cost. Slices 3 and 4 complete the records. Slices 5 to 10 deliver RM-065. Slices 11 to 19 deliver RM-099 and close RM-019.

## Open questions for the operator

1. **Learnings through PRs or through accept-by-hash?** RM-065's row and the build plan's Phase 5 text say lessons are condensed "via ordinary PRs". Project learnings name private projects, so a PR to this public repo is not possible, and the factory home is not a git repo today. This design uses accept-by-hash with policy revisions instead. Is that acceptable, or should the factory home's project folders become a private git repo with PRs?
2. **What is `DECLINE`?** No verdict of that name exists. This design reads it as `REJECT` (intake) and `rejection.md` (operator). Is there another meaning?
3. **Which `checks.sh` should a replay use?** Only its hash is recorded per round (`CHECKS_SHA256`), not its content. Replays use today's file and flag cases whose hash differs. Should the gate keep a copy of each distinct `checks.sh` by hash so replays can use the historical one?
4. **Thresholds.** `min_cases` 20, `alpha` 0.05, `cost_slack` 0.2, `quota_5h_pct` 50, `quota_7d_pct` 60, `max_wait_minutes` 60, `max_run_calls` 10, one run per arm per case. Models are not deterministic; is one run per arm enough, or should each case run three times per arm and count the majority, at three times the quota? What `total_budget_usd` should the central block carry?
5. **Which branch does the improvement PR target?** This design says the integration branch. During a sprint that is `sprint/weekend`; otherwise `main`.
6. **Skills as candidates.** Should `.claude/skills/` be in candidate scope, and if so which skills?
7. **Weekly cadence.** Should `factory loop` run `kaizen` and `learnings extract` once a week, or does the operator schedule them in the private home?
8. **Kaizen on the dashboard.** A read-only Kaizen panel in `scripts/factory-dashboard.py` is not in the slice plan. Wanted now, or after slice 2 has run for a few weeks?
9. **A proposer agent.** Should a later slice let a model draft candidate agent edits from the Kaizen report, still scored by the harness and merged by the operator? It would need its own design and an RM decision.
10. **Engine push rights.** `propose` writes a patch and the operator pushes it, because `control`'s token has no write access to HSF and granting it would widen a credential's scope. Should a later slice give `control` a separate, branch-limited token for `kaizen/*` pushes, or stay with the operator pushing?
11. **Evaluating judges and spec-writing agents.** `EVALUATED` is `{"builder"}` because every other agent is a judge or produces a frozen case input. Evaluating spec-writer, holdout, the reviewers or the approver needs a trusted judging pass over each arm's final commit, independent of the definitions under test (for example the historical merged commit's tests run against the arm). Is that wanted, and for which agents first?
12. **Replays and supervised installs.** Slice 4 makes operator merges count, so a supervised install builds a corpus at the pace the operator merges factory-approved PRs. Twenty graded cases may take weeks. Is a lower `min_cases` with a stricter `alpha` acceptable for small installs, or should replay wait for the corpus?
