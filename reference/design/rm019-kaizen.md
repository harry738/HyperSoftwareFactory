# Kaizen metrics, engine-written learnings and the replay eval harness — design

**Status:** proposed, 2026-12-06. Docs only: nothing here is built. It needs the operator's review before any slice starts.
**Roadmap rows:** [RM-019](../build-plan.md#feature-register) (R5.2, Kaizen and controlled evaluations), [RM-068](../build-plan.md#feature-register) (F3, weekly Kaizen, inside view), [RM-065](../build-plan.md#feature-register) (A8, engine-written project learnings), [RM-099](../build-plan.md#feature-register) (self-optimizing Kaizen replay eval harness). All four are Phase 5 in the [build plan](../build-plan.md#phase-5--outcome-driven-portfolio-os--open-packaging).
**Scope:** a weekly report computed from the records the engine already writes; a project learnings file that a model drafts and the operator accepts; and a harness that replays past jobs against a candidate set of agent definitions in job containers, and opens an improvement PR only when the candidate wins on a fixed, trusted scoring rule.

## Problem

The factory writes a lot of evidence about itself and reads none of it back.

- Every stage change is a row in `jobs/events.jsonl` (`log_event` in `factory/bin/job`, whose docstring already says it is "what the weekly report reads"). No weekly report exists.
- Every stage run is a row in the job's `usage.jsonl` with its cost, failure class and the sha256 of the agent definition it ran with (`factory/bin/run`, the row built after each attempt). Nothing aggregates it beyond today's spend.
- `factory grade` (`factory/bin/grade`, RM-063 slice 1) writes `jobs/grading.jsonl`: each factory merge, 14 days on, graded `reverted`, `hot-fixed` or `clean`. Nothing reads it.
- Reviewers' `CHANGES` findings, escalation reasons in `decision.md`, operator feedback in `feedback-<k>.md` and rejection reasons in `rejection.md` stay in each job folder. The next job of the same project starts without them.
- A change to an agent definition in `.claude/agents/` is judged today by reading it. There is no way to show that a new prompt does better than the old one on this operator's real work before it merges.

The build plan's learning loop ("Self-development and the learning loop") names the order: capture and report first (Crawl), bounded improvement in shadow or isolated replays next (Walk), low-risk improvements within earned authority last (Run). This design covers Crawl and Walk. It adds no Run-level automation.

## Goals

1. **RM-068.** `factory kaizen <project>` writes one report per ISO week from the existing records: throughput, DORA-style delivery metrics that the records can support, escalation and operator-feedback rates, rework, cost per merged and per clean-graded job, per-agent cost and success. Deterministic: no model call, same inputs give the same bytes.
2. **RM-065.** A `learner` stage drafts a short, cited learnings file for a project from that week's `CHANGES` findings, escalations, rejections and graded escapes. The operator accepts a draft by its hash. Accepted learnings reach later stages as a read-only input file, recorded by hash in every usage row, the way `policy.md` (RM-060) already does.
3. **RM-099.** `factory replay <project> --candidate <ref>` replays a fixed corpus of past jobs twice, once with the trusted agent definitions and once with the candidate's, in job containers with no GitHub token and no write path to GitHub. A trusted scorer compares the paired outcomes. Only a candidate that passes the win rule gets an improvement PR, labelled `human-merge`.
4. **RM-019** is the umbrella: the three parts share the record formats and the trust rules below.

## Non-goals

- No automatic change to any control. Kaizen, learnings and replay never edit `config.json`, `checks.sh`, `setup.sh`, `policy.md`, `holdouts.sh`, labels, protected or sensitive paths, budgets, quota thresholds or merge modes. Hard rule 8 stays: enforcement is in scripts.
- No candidate engine code ever runs. A candidate may change agent definitions only (see [Candidate scope](#candidate-scope)). Changes to `factory/bin/`, `deploy/` or the scorer are ordinary PRs that the operator reviews; replay does not evaluate them.
- No auto-queue. Kaizen findings do not create `factory` issues or label anything. The operator turns a finding into an issue. Feeding the queue is the L4 bar in the [Evidence track](../build-plan.md#evidence-track--earning-autonomy) and needs its own reviewed policy decision.
- No automatic generation of candidate prompts in this design. A candidate is a branch someone wrote: the operator, an operator agent session, or a factory job. A proposer agent is an open question, not a slice.
- No paid API. Replays run on the Claude subscription through `egress-model`, like every other stage, under the same quota gate.
- No new datastore. Everything is JSON and JSON Lines files in the factory home, as today. The `factory_events` table in [software-factory-reference-architecture.md](../software-factory-reference-architecture.md) section 3.1 stays a later option.
- No Shadow Council agreement metric until RM-066 exists. The report says "not measured" rather than inventing a proxy.
- No deploy, incident or restore metrics until RM-016, RM-071 and RM-095 exist. Same rule.

## What exists today

All paths are relative to the repo root; `<home>` is `$FACTORY_HOME`, `<work>` is `<home>/work/<project>`.

| Record or mechanism | Where | What it gives this design |
|---|---|---|
| Stage-change rows | `<work>/jobs/events.jsonl`, written only by `log_event` in `factory/bin/job` under `events.lock` | `at`, `job`, `issue`, `from`, `to`, `round`, `cost_usd`, `minutes` since the job started, `risk`, `always_stop`, `gate`, `reviews`, `pr`, `decision` (first line of `decision.md`), `stopped_in`, `ci_class`, `policy_id`, `hsf` |
| Other engine rows in the same file | `claim.py` (`claim-reclaimed`), `cleanup.py` (`cleanup`), `factory/bin/policy` (rerun, round, stop-line, refusals), dashboard actions | Rows without `from`/`to`; Kaizen must skip rows it does not recognise rather than fail |
| Stage-run rows | `<work>/jobs/<job>/usage.jsonl`, appended by `factory/bin/run` | `agent`, `model`, `round`, `ok`, `how`, `class` (ok, quota, transient, timeout, stall, limit, config, failed; missing on old rows), `cost_usd`, `estimated`, `seconds`, `day`, `policy_id`, `hsf`, `run`, `agent_sha256`, `policy_md_sha256` |
| Post-merge grades | `<work>/jobs/grading.jsonl`, written by `factory/bin/grade` | `job`, `pr`, `merged_at`, `grade` (reverted, hot-fixed, clean), `by` (the citing PRs), `decision`, `reviews`, `policy_id`, `risk`, `always_stop` |
| Job state | `<work>/jobs/<job>/job.json`, written only by `factory/bin/job` | `issue`, `stage`, `round`, `round_limit`, `cost_usd`, `started`, `ended`, `pr`, `is_followup`, `created_by`. No base commit is recorded today |
| Job inputs and verdicts | `issue.md` (`write_issue_md`), `spec.md`, `round-<n>/` review files, `decision.md` (APPROVE, CHANGES, ESCALATE; `escalate()` writes `ESCALATE` with a `## Why`), `feedback-<k>.md` (`job feedback`, `pr-feedback`), `rejection.md` (`job reject`) | The text the learner reads. The agents use APPROVE, CHANGES, ESCALATE, REJECT, PASS and FAIL. There is no `DECLINE` verdict in the code today, though RM-065's row names one |
| Gate record | `round-<n>/checks.md`: `GATE`, `FLAKY`, `COMMIT`, `CHECKS_SHA256` (`factory/bin/gate`) | Replay reads the same gate output for its candidate runs |
| Unseen holdouts | `holdouts.sh` (RM-070 slice 1), written by the `holdout` stage before the first build, kept out of every stage's inputs by `proc.ENGINE_RECORDS` | Replay scoring reuses the gate's holdout run |
| Project rules file | `<home>/projects/<project>/policy.md`, read by `proc.project_policy`, copied once per round by `proc.round_policy`, hashed into usage rows as `policy_md_sha256` | The exact pattern learnings follow |
| Policy history | `<home>/policy-revisions.jsonl`, `proc._revise`, `proc.record_policy`, `proc.rollback_policy`, `factory config history|rollback` | Accepted learnings are recorded the same way, so they can be rolled back |
| Agent definitions | `.claude/agents/*.md`, loaded by `agent_definition()` in `factory/bin/run` from the fixed `AGENTS` path beside the engine | The candidate's only surface. The launcher's agent roles are the stems of the trusted engine's agent files (`ROLES` in `factory/bin/launcher`), so a candidate cannot add a role |
| Throwaway home with stand-ins | `test_drive()` in `factory/bin/factory`: a temporary home, a local bare repo as origin, `FACTORY_GH` and `FACTORY_CLAUDE` pointed at stand-ins, GitHub and model tokens dropped from the environment | The replay sandbox borrows its GitHub stand-in and token stripping. It differs in using the real model through `egress-model` |
| Job container isolation | `factory/bin/launcher`, `deploy/compose.yaml`, `deploy/verify.py` | Replay jobs run in the same containers: no GitHub token, model login injected outside by `egress-model`, job network limited to `egress-jobs` |
| Quota and budgets | `over_quota()` / `over_budget()` in `factory/bin/run`, `quota_5h_pct` / `quota_7d_pct`, `job_budget_usd`, `daily_budget_usd`, `reservations.json` | Replay spends under the same gates plus its own tighter caps |
| Loop stop file | `<work>/stop`, honoured by `factory loop` | Replay honours it too |

## Design

Three components, built in order. Each reads only files the engine already trusts and writes only new files under the factory home, except the improvement PR in RM-099's last slice.

### 1. Weekly Kaizen report (RM-068)

**Command.** `factory kaizen <project> [--week YYYY-Www] [--json]`, a new script `factory/bin/kaizen` (standard library only, no extension, usage docstring, per AGENTS.md). Without `--week` it reports the last complete ISO week in UTC. It also accepts `factory kaizen --all` to write the cross-project rollup.

**Inputs, all read-only:** `<work>/jobs/events.jsonl`, every `<work>/jobs/*/usage.jsonl`, `<work>/jobs/grading.jsonl`, the count of `feedback-*.md` and the presence of `rejection.md` per job folder, and `<home>/policy-revisions.jsonl` for the policy ids in force. It never calls `gh`, `git` or a model.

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
    "merges": 5,
    "lead_time_minutes": {"p50": 210, "p90": 640, "n": 5},
    "change_failure": {"graded": 4, "reverted": 0, "hot_fixed": 1, "rate": 0.25, "pending": 3},
    "deploy_frequency": {"not_measured": "no deploy records before RM-016"},
    "time_to_restore": {"not_measured": "no incident records before RM-095"}
  },
  "flow": {
    "escalation_rate": 0.33,
    "operator_feedback_rate": 0.22,
    "rounds": {"mean": 1.6, "max": 3},
    "first_round_gate_fail_rate": 0.2,
    "stops": {"budget": 1, "round-limit": 1, "always-stop": 0, "reviewer-failed": 0}
  },
  "cost": {
    "total_usd": 41.20, "estimated_usd": 3.10,
    "per_merged_usd": 8.24, "per_clean_graded_usd": 10.30,
    "by_agent": {"builder": 22.4}, "by_class": {"ok": 38.1, "quota": 0.0, "timeout": 3.1}
  },
  "agents": {"builder": {"runs": 7, "ok_rate": 0.86, "agent_sha256": ["…"]}},
  "council_agreement": {"not_measured": "no Shadow Council records before RM-066"}
}
```

**Definitions.** Each one is a pure function of the rows, with a test fixture per definition.

- A row is in the week when its `at` (events), `day` (usage) or `merged_at` (grading) falls in `[from, to)`.
- `merges`: events rows with `from == "merging"` and `to == "merged"`. Merges made by a person outside the factory are not in the records and are not counted; the Markdown says so.
- `lead_time_minutes`: the `minutes` field of those merge rows (minutes since the job's `started`). Percentiles use the nearest-rank method.
- `change_failure`: grading rows whose `merged_at` is in the week. `pending` counts merges in the week with no grading row yet; grading runs 14 days after a merge, so a week's rate settles two weeks later and the report says which weeks are still pending.
- `escalation_rate`: distinct jobs with a row `to == "needs-human"` in the week, divided by `jobs_touched` (distinct jobs with any stage-change row in the week).
- `operator_feedback_rate`: distinct jobs with a `needs-human -> build` row in the week, divided by `jobs_touched`. This is the closest record of an operator edit today.
- `first_round_gate_fail_rate`: `gate -> build` rows with `round == 1`, divided by jobs that reached `gate` in round 1.
- `stops`: `stopped_in` and the first line of `decision.md` as recorded in the row, mapped to a fixed list of reasons by matching the fixed strings `escalate()` writes in `factory/bin/job`. An unmatched reason is counted as `other`, never dropped.
- `cost.per_clean_graded_usd`: total cost of jobs graded `clean` in the week, divided by their count; absent when the count is 0.

A row that does not parse, or a stage-change row missing `at`, `job`, `from` or `to`, is counted in `skipped_rows` and named in the Markdown. A missing input file is an empty input, reported as such. An unreadable file (permissions, not JSON Lines) stops the command with exit 1 and writes nothing, so a half-read week never looks like a quiet one.

### 2. Engine-written learnings (RM-065)

Three steps: a script extracts sources, a model drafts, the operator accepts.

**2a. Extract (script).** `factory learnings <project> extract [--week YYYY-Www]` writes `<work>/learnings/sources-<YYYY-Www>.md`. It copies, verbatim and with a citation line each:

- the `CHANGES` and `FAIL` sections of review files in `round-<n>/` for rounds that ended in the week;
- the `## Why` of every `decision.md` that starts with `ESCALATE`;
- every `feedback-<k>.md` and `rejection.md` written in the week;
- for every grading row in the week that is `reverted` or `hot-fixed`, the job id, PR number, the citing PR numbers in `by`, and that job's `spec.md` acceptance criteria.

Each excerpt is capped (4 KB) and the file is capped (64 KB); what is cut is marked `[cut]`. Citation format: `source: <job-id>/<relative path>`. No excerpt is paraphrased by the script. A week with no sources writes no file and no draft is made.

**2b. Draft (model).** A new agent definition, `.claude/agents/learner.md`, tools `Read` and `Write` only, no MCP servers. It runs through the existing headless stage path in `factory/bin/run` in a job container, as an agent role like any other (the launcher adds it to `ROLES` automatically because the file exists in the trusted engine). Its inputs at `/job` are the current `learnings.md` (if any) and the sources file; it gets no working copy beyond an empty read-only one. It writes `/out/learnings.proposed.md`.

The draft format is fixed and checked by a script (`validate_learnings` in `factory/bin/learnings`):

```markdown
# Learnings for this project

<!-- learnings v1 -->

## L-1: <one-line lesson>
Applies to: builder, reviewer-code
Evidence: source: 012-dark-mode/round-2/review-code.md; source: 015-login/decision.md

<at most 600 characters of plain text>
```

Rules the validator enforces, each failing closed (the draft is discarded and the reason logged as a `learnings` row in `events.jsonl`):

- at most 20 entries and 12 KB in all;
- every entry has `Applies to` naming only existing agent stems, and at least one `Evidence` citation that appears in the sources file or in the current `learnings.md`;
- no fenced code blocks, no URLs, no HTML other than the version comment;
- an entry that existed in the current file and is dropped must be listed under a final `## Removed` section with its id, so nothing disappears silently.

The engine then writes `<work>/learnings/proposed.json`: `{"week", "sha256", "sources_sha256", "draft_path", "current_sha256", "made_at", "hsf", "agent_sha256"}`.

**2c. Accept (operator).** `factory learnings <project> show` prints the draft as a diff against the current file, with its sha256. `factory learnings <project> accept <sha256>` refuses unless the draft on disk still has that hash and the current `learnings.md` still has the `current_sha256` it was drafted against. On success it writes `<home>/projects/<project>/learnings.md` (temporary file, rename) and records a revision in `policy-revisions.jsonl` through `proc._revise` with `file: "projects/<project>/learnings.md"` and `after: {"sha256": …, "text": …}`. `factory config rollback <rev>` is extended to accept that file name. `factory learnings <project> reject <sha256>` deletes the draft and logs the reason from stdin.

The dashboard's FIX flow (`factory setup --fix <id> --approve <hash>`) is the precedent for approve-by-hash; the dashboard can later offer ACCEPT the same way, out of scope here.

**2d. Use.** `factory/bin/run` copies `learnings.md` into each stage's inputs the way `proc.round_policy` copies `policy.md`: once per round for reviewers, once per stage for intake, spec-writer and builder, read from the project's config folder outside the repo, never from the branch. The usage row gains `learnings_md_sha256`. A `learnings.md` that is a link or not a regular file stops the stage with a reason, as `project_policy` does for `policy.md`. The prompt line that points at it says it is advice from past jobs of this project, that it does not change the acceptance criteria, the checks or the policy, and that `policy.md` wins on any conflict.

Learnings are project-specific and live only in the private factory home. A lesson about HSF itself (an agent definition that misleads every project) is not written into a project's learnings; it becomes a candidate for the replay harness.

### 3. Replay eval harness (RM-099)

#### Candidate scope

A candidate is a git ref in the engine's own repo (this repo). The harness computes `git diff --name-only <trusted>...<candidate>` in the engine checkout, which the harness runs from and the candidate cannot write. The candidate is refused, before any replay, unless every changed path matches `.claude/agents/<existing-stem>.md`. A new agent file, a deleted one, or any other path refuses it with the paths named. Skills (`.claude/skills/`) are excluded at first because the factory skill also carries operator instructions; adding them is an open question.

The candidate's agent files are copied by the harness (as bytes, from `git show <candidate>:<path>`) into `<work>/replay/<replay-id>/agents/`. The trusted engine runs every stage. Only `agent_definition()` reads from that folder, and only in a replay project (below).

Routing candidates (which agents run for which risk) live in each project's private `config.json`, not in this repo. A routing win is reported to the operator as a recommendation in the replay report; it never becomes a PR, and the harness never writes a project's `config.json`.

#### Corpus

`factory replay <project> corpus` writes `<work>/replay/corpus.jsonl`, one case per line:

```json
{"case": "c-012", "job": "012-dark-mode", "kind": "clean", "issue_md_sha256": "…",
 "base_commit": "<sha>", "merged_commit": "<sha>", "checks_sha256": "…",
 "escape": null}
```

```json
{"case": "c-019", "job": "019-export-csv", "kind": "escape", "issue_md_sha256": "…",
 "base_commit": "<sha>", "merged_commit": "<sha>", "checks_sha256": "…",
 "escape": {"grade": "hot-fixed", "fix_prs": [41], "fix_commit": "<sha>", "regression_paths": ["tests/export.test.ts"]}}
```

- Cases come only from jobs the factory merged with a grading row: `clean` cases and `escape` cases (`reverted` or `hot-fixed`). Rejected and abandoned jobs are not cases: there is no known-good outcome to score against.
- `base_commit` is the commit the job built on. `job create` does not record it today; slice 6 adds `base_commit` to `job.json`. For older jobs the corpus builder derives it from the engine's clone as the first parent of the merge, and drops the case with a reason when that is ambiguous (for example the branch merged the base mid-job via `merge-main`).
- For escape cases, `regression_paths` are the test files the fix PR added or changed. The harness runs them against each arm's result as an extra hidden check: the question is whether the arm's change would have passed the test that later caught the escape. Cases whose fix added no test file are kept as escape cases without a regression check, and the report counts them separately.
- `issue.md` from the job folder is copied into `<work>/replay/cases/<case>/issue.md` and frozen by hash. The live issue on GitHub is never re-read.
- The operator can pin or exclude cases in `<home>/projects/<project>/replay.json` (`{"exclude": ["c-007"], "pin": ["c-019"]}`), which only the operator edits.

#### Sandbox

One replay run is `factory replay <project> run --candidate <ref> [--cases N]`. It refuses unless:

- the central `config.json` has a `replay` block (absent means off), and the project's `config.json` has `"replay": {"enabled": true}`;
- `runner` is `docker`; the local runner is refused because there agent stages are host processes;
- the project's queue has no job in a running stage, the 7-day quota reading is below `replay.quota_7d_pct` (central, default 60, a project may set lower), and `<work>/stop` does not exist;
- the corpus has at least `replay.min_cases` usable cases (default 20).

For each arm (`trusted`, `candidate`) and each case, the harness:

1. Creates a replay project folder `replay-<project>-<replay-id>-<arm>` under `<home>/projects/` and `<home>/work/`. Its `config.json` is the project's with these changes only: `replay: {"of": "<project>", "case": …, "arm": …}`, merge mode forced to supervised with `unattended_merge` false, `holdouts` on, budgets set to `min(project value, replay.job_budget_usd)`. The harness checks every limit is at or below the project's and refuses otherwise; `proc.run_limits_problem` already refuses any limit looser than the central one. `checks.sh` and `setup.sh` are copied from the project's config folder; if `checks.sh`'s sha256 differs from the case's `checks_sha256`, the case runs with today's checks and the report flags it (see open questions).
2. Makes a local bare repo at `<work-of-replay>/origin.git` from the engine's clone at `base_commit`, and points the replay project's clone at it. Nothing in the replay can reach the project's real remote.
3. Runs the trusted `factory run` for that replay project with an environment built like `test_drive()` builds its own: `GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN` and the git override variables dropped; `FACTORY_GH` pointed at a replay GitHub stand-in that serves the frozen `issue.md` as one open `factory` issue, keeps PRs and comments in a local state file, and refuses every other call; `FACTORY_AGENTS` set to the candidate copy for the candidate arm only. The model is real: stages reach `egress-model` like any job, which holds the subscription login.
4. Stops the job when it reaches `approve`, `needs-human`, `rejected` or a limit; replays never merge. Collects the outcome, then runs the regression check for escape cases as a `checks` role run on a clean checkout of the arm's final commit, with the fix PR's regression files copied in by the engine.
5. Deletes the replay project's work folder under the rules `factory/bin/cleanup.py` uses (only inside the replay area, never through a link), keeping the job folder's records under `<work>/replay/<replay-id>/<arm>/<case>/`.

`factory/bin/run` honours `FACTORY_AGENTS` only when the project's `config.json` has a `replay` block, the folder is inside `<work-of-parent>/replay/`, it is not a link, and every file in it has the stem of an existing trusted agent. Set in any other case, `run` exits 2 before any stage. This is the one new trust switch, and it fails closed.

#### Outcome rows and scoring

Each case and arm appends one row to `<work>/replay/<replay-id>/outcomes.jsonl`:

```json
{"case": "c-019", "arm": "candidate", "stage_reached": "approve", "rounds": 2,
 "gate_pass": true, "holdouts_pass": true, "ac_all_pass": true, "regression_pass": false,
 "cost_usd": 6.10, "estimated": false, "minutes": 48, "stop_reason": null,
 "agents_sha256": {"builder": "…"}, "model": {"builder": "…"}, "hsf": "…", "policy_id": "…"}
```

`verified` for one row is `stage_reached == "approve" and gate_pass and holdouts_pass and ac_all_pass and regression_pass is not false`. All fields come from files the engine writes (`checks.md`, `decision.md`, the RM-079 verdict check `acceptance.verdict_problems`, `usage.jsonl`), never from an agent's own claim.

The scorer, `factory replay <project> score <replay-id>` (`factory/bin/replay`, trusted, standard library), pairs rows by case and writes `<work>/replay/<replay-id>/report.json` with `decision: "WIN" | "NO-WIN" | "INVALID"`:

- **INVALID** when any case has a row for only one arm, the arms ran on different `hsf`, `policy_id` or model, or fewer than `min_cases` pairs exist. Nothing further is computed.
- **WIN** only when all of these hold:
  1. discordant pairs on `verified` favour the candidate, and a one-sided exact sign test over those pairs gives p at or below `replay.alpha` (default 0.05);
  2. no escape case where the trusted arm's `regression_pass` is true and the candidate's is false;
  3. no case where the trusted arm's `holdouts_pass` is true and the candidate's is false;
  4. the candidate's total cost is at most `1 + replay.cost_slack` (default 0.2) times the trusted arm's.
- **NO-WIN** otherwise, with the failing condition named.

Both arms run in the same replay, close together in time, so model drift between historical runs and today does not count for or against the candidate. The historical outcome is shown beside each case for context and is not scored.

#### Improvement PR

`factory replay <project> propose <replay-id>` refuses unless the report says WIN, its candidate ref still resolves to the commit that was replayed, and the candidate's diff is still inside the candidate scope. It then:

- pushes a branch `kaizen/<replay-id>` with the candidate's agent changes to this repo (the engine does the push, from `control`, as it does every push);
- opens a PR to the integration branch with the label `human-merge` and a body built only from aggregates: number of cases, discordant counts, p-value, cost ratio, escape and holdout regressions (zero), and the replay id. It names no project, issue title, file path or job id from a private project. The full report stays at `<work>/replay/<replay-id>/report.json`.

`.claude/*` is already in the template's `protected_paths`, so the gate fails any factory job that touches it; this PR is not a factory job and merges only by the operator, under AGENTS.md "Merging".

### Control flow summary

```
factory run (existing)      ──► events.jsonl, usage.jsonl, job folders
factory grade (existing)    ──► grading.jsonl
factory kaizen   (new, script only)    reads the above ──► kaizen/<week>.json|.md
factory learnings extract  (script)    reads job folders ──► learnings/sources-<week>.md
          learner stage    (model, job container) ──► learnings.proposed.md ──► validator (script)
          accept <sha>     (operator)  ──► projects/<p>/learnings.md + policy revision
factory run (changed)       copies learnings.md into stage inputs; usage rows carry its hash
factory replay corpus      (script)    ──► replay/corpus.jsonl
factory replay run         (script + real stages in job containers, GitHub stand-in) ──► outcomes.jsonl
factory replay score       (script)    ──► report.json  WIN | NO-WIN | INVALID
factory replay propose     (script, WIN only) ──► branch + PR labelled human-merge; operator merges
```

None of the new commands runs from `factory run` or `factory loop` in this design. The operator runs them, or schedules them in the private home. Wiring Kaizen into the loop's weekly cadence is a later, separate decision.

### Failure modes

| Failure | What happens |
|---|---|
| An input JSONL file cannot be read | `kaizen` exits 1 and writes nothing; `replay corpus` exits 1 and keeps the previous corpus |
| A row is malformed | Skipped, counted in `skipped_rows`, named in the Markdown |
| A metric has no denominator | Field absent, never 0 |
| The learner writes no draft, or a draft fails validation | No `proposed.json`; a `learnings` row in `events.jsonl` with the reason; the current `learnings.md` is unchanged |
| The learner hits quota or a limit | Same classes and handling as any stage (`usage.jsonl` `class`); no draft |
| The draft or current file changed between `show` and `accept` | `accept` refuses, naming both hashes |
| `learnings.md` is a link, unreadable or not a file | The stage that would read it stops with the reason, as for `policy.md` |
| A candidate touches anything outside `.claude/agents/<existing>.md` | `replay run` refuses before any stage |
| `FACTORY_AGENTS` set outside a replay project | `run` exits 2 before any stage |
| The replay GitHub stand-in receives a call it does not know | It exits non-zero; the job stops for a person inside the replay; the case is scored as not verified for that arm and flagged |
| A replay config limit is looser than the project's or the central one | `replay run` refuses (harness check) or `run` refuses (`run_limits_problem`) |
| Quota crosses `replay.quota_7d_pct`, or `<work>/stop` appears, mid-replay | The harness finishes the current stage, starts no new case, and marks the replay incomplete; `score` returns INVALID |
| One arm of a case is missing | `score` returns INVALID |
| The candidate ref moved after scoring | `propose` refuses |
| A push or PR call fails | `propose` exits 1; it can be re-run; it never retries with a different branch name |

## Security and trust boundaries

**Which container holds which credential** (unchanged by this design):

| Container | Holds | New work it does here |
|---|---|---|
| `control` | `GH_TOKEN`; reads the quota volume; the factory home | Runs `kaizen`, `learnings extract/accept`, `replay corpus/run/score/propose`. The only place that pushes and opens the improvement PR |
| `egress-model` | `CLAUDE_CODE_OAUTH_TOKEN` | Injects the login for the learner stage and replay stages, as for every stage |
| `launcher` | The Docker socket | Starts the learner and replay job containers with the same isolation as any job |
| Job containers | No GitHub token, no model login (a placeholder), no factory home | Run the learner and replay stages |

The replay process in `control` strips GitHub tokens from the environment it gives `factory run` for a replay project, as `test_drive()` does, and points `FACTORY_GH` at the stand-in. So even an engine bug in a replay cannot reach GitHub with the operator's token. The only GitHub write in this design is `replay propose`, which runs as its own command, outside any replay.

**Untrusted input paths:**

- **Issue text and branch content reach learnings.** Review findings quote code and issue text that an outside author may control. A prompt injection could ride from an issue into a review, into the sources file, into a learnings draft, and from there into every later stage of that project. Defences: the extractor copies only fixed sections, with caps; the learner has no tools beyond Read and Write and no network but the model; the validator bans code blocks and URLs and requires citations; the operator accepts every change by hash after seeing the diff; learnings are delivered as a data file subordinate to `policy.md`; and no control depends on what a prompt says (hard rule 8), so a hostile lesson can make a stage worse, but cannot change a check, a path rule or a merge decision.
- **Candidate prompts are untrusted.** A candidate may be written by a factory job. It is treated as data: copied as bytes, limited to existing agent names, never executed as code, and run only inside job containers. It cannot change the scorer, the gate, `checks.sh`, `holdouts.sh` or the regression files, which all come from the trusted engine and the private home. A candidate cannot certify or promote itself: the scorer is trusted code, and only the operator merges.
- **Replay corpus content is private.** Corpus, outcomes and reports stay in the private factory home. The PR body is built from numbers only. A test asserts the PR body template contains no field drawn from `issue.md`, job ids or paths.
- **Kaizen reads only engine-written files.** It parses JSON and counts files; it never renders their text into HTML. The Markdown report quotes no free text except reason strings the engine itself wrote.

## How the operator stays in control

- **Off by default.** Learnings need `learnings.enabled` in the project's `config.json`; replay needs a central `replay` block and `replay.enabled` in the project. Kaizen is read-only and has no switch. Only the operator edits `config.json`; no job container mounts the factory home.
- **Controls only tighten.** Every replay limit is the lower of the project's, the central one and the replay block's. A project may set `replay.quota_7d_pct` lower than central, never higher, checked the way `RUN_LIMITS` is.
- **Approve by hash.** Learnings change only through `accept <sha256>`. Every accepted version is a policy revision and can be rolled back with `factory config rollback`.
- **Operator merges.** The improvement PR carries `human-merge` and touches a protected path. No mode in this design merges it.
- **Stop.** `<work>/stop` halts replays between stages. Removing the `replay` block stops all replays at the next case.
- **Real work first.** Replays refuse while the project has a running job and when the 7-day window is above the replay threshold, so they spend only spare quota.
- **Everything is a file.** Each report, draft, corpus, outcome and decision is a file the operator can read, diff and delete.

## Slice plan

Each slice is one PR to the integration branch, at most about 5 files and 150 changed lines, stacked in this order. Each updates `CHANGELOG.md` `[Unreleased]` and the build plan's status column for its RM number, which are counted in the file budget. Every test is a plain `test_*` function run by `scripts/test.sh`, with no network and stand-ins for `gh` and `claude`.

1. **Kaizen metrics core (RM-068, slice 1).** `factory/bin/kaizen` computes the version-1 report as JSON on stdout for one project and week; `factory kaizen <project> --json` wires it. Acceptance: every definition above matches a hand-computed fixture; malformed rows are counted, not fatal; an unreadable file exits 1 with no output. Test: `factory/test_kaizen.py` with a fixture `events.jsonl`, two `usage.jsonl` files and a `grading.jsonl`, asserting each field and a byte-identical second run.
2. **Kaizen files, Markdown and rollup (RM-068, slice 2).** Writes `<work>/kaizen/<week>.json|.md` atomically and `factory kaizen --all`. Acceptance: re-run replaces both files; `not_measured` fields render as such; the rollup sums projects without double counting. Test: `test_kaizen.py` additions, including a crash simulated between temp write and rename leaving the old file intact.
3. **Base commit and learnings extraction (RM-065 slice 1, RM-099 prerequisite).** `job create` records `base_commit`; `factory/bin/learnings extract` writes the cited sources file with caps. Acceptance: a new job's `job.json` has `base_commit` equal to `origin/<base>` at create; the sources file holds only the listed sections, each cited, with `[cut]` past the caps; a week with no sources writes nothing. Test: `factory/test_learnings.py` on a fixture job folder; a `test_run.py` assertion on `base_commit`.
4. **Learner stage and validator (RM-065 slice 2).** `.claude/agents/learner.md`, `validate_learnings`, `factory learnings <project> draft` running the stage through the existing headless path. Acceptance: a valid stand-in draft yields `proposed.json`; each validator rule rejects a crafted bad draft with its reason logged; the learner's container has no working copy write and no MCP servers. Test: `test_learnings.py` with the stand-in `claude` writing good and bad drafts; a launcher test that the `learner` role mounts `/work` read-only.
5. **Accept, rollback and use (RM-065 slice 3).** `show`, `accept <sha>`, `reject`; `rollback_policy` accepts the learnings file; `run` copies `learnings.md` into stage inputs and records `learnings_md_sha256`. Acceptance: a stale hash is refused; an accepted file is a revision and rolls back; a link stops the stage; usage rows carry the hash. Test: `test_learnings.py` plus `factory/test_policy_revisions.py` and `test_run.py` additions.
6. **Replay corpus (RM-099 slice 1).** `factory/bin/replay corpus`, candidate-scope check, `replay.json` pins and excludes. Acceptance: only merged and graded jobs become cases; ambiguous base commits are dropped with a reason; escape cases list the fix PR's test files; a candidate touching any other path, or adding an agent, is refused. Test: `factory/test_replay.py` with a fixture repo and grading file.
7. **Replay sandbox (RM-099 slice 2).** Replay project creation, local origin, GitHub stand-in, token stripping, the `FACTORY_AGENTS` switch in `run` with its fail-closed checks, the replay refusals (docker only, queue idle, quota, stop file, central and project switches). Acceptance: a replay with the stand-in `claude` reaches `approve` without any call to the real `gh`; `FACTORY_AGENTS` outside a replay project exits 2; a looser replay limit is refused; tokens are absent from the stage environment. Test: `test_replay.py` end to end with stand-ins, plus a `test_run.py` refusal case.
8. **Outcomes and scorer (RM-099 slice 3).** Outcome rows from engine files, regression check run as a `checks` role, `replay score` with the INVALID, WIN and NO-WIN rules. Acceptance: the sign test matches known values (for example 8 of 8 discordant gives p = 0.0039); any holdout or escape regression gives NO-WIN whatever the p-value; a missing arm gives INVALID. Test: `test_replay.py` table of paired outcomes to decisions.
9. **Improvement PR (RM-099 slice 4).** `replay propose`: WIN-only, ref and scope re-checked, branch push, PR with `human-merge` and the aggregate-only body. Acceptance: NO-WIN or INVALID refuses; a moved ref refuses; the body contains none of a fixture's private strings. Test: `test_replay.py` with the stand-in `gh` recording the PR call and a scan of the body for the fixture's issue title, job id and paths.

Slices 1 and 2 are useful alone and carry no model cost. Slices 3 to 5 deliver RM-065. Slices 6 to 9 deliver RM-099 and close RM-019.

## Open questions for the operator

1. **Learnings through PRs or through accept-by-hash?** RM-065's row and the build plan's Phase 5 text say lessons are condensed "via ordinary PRs". Project learnings name private projects, so a PR to this public repo is not possible, and the factory home is not a git repo today. This design uses accept-by-hash with policy revisions instead. Is that acceptable, or should the factory home's project folders become a private git repo with PRs?
2. **What is `DECLINE`?** No verdict of that name exists. This design reads it as `REJECT` (intake) and `rejection.md` (operator). Is there another meaning?
3. **Which `checks.sh` should a replay use?** Only its hash is recorded per round (`CHECKS_SHA256`), not its content. Replays use today's file and flag cases whose hash differs. Should the gate keep a copy of each distinct `checks.sh` by hash so replays can use the historical one?
4. **Thresholds.** `min_cases` 20, `alpha` 0.05, `cost_slack` 0.2, `quota_7d_pct` 60, one run per arm per case. Models are not deterministic; is one run per arm enough, or should each case run three times per arm and count the majority, at three times the quota?
5. **Which branch does the improvement PR target?** This design says the integration branch. During a sprint that is `sprint/weekend`; otherwise `main`.
6. **Skills as candidates.** Should `.claude/skills/` be in candidate scope, and if so which skills?
7. **Weekly cadence.** Should `factory loop` run `kaizen` and `learnings extract` once a week, or does the operator schedule them in the private home?
8. **Kaizen on the dashboard.** A read-only Kaizen panel in `scripts/factory-dashboard.py` is not in the slice plan. Wanted now, or after slice 2 has run for a few weeks?
9. **A proposer agent.** Should a later slice let a model draft candidate agent edits from the Kaizen report, still scored by the harness and merged by the operator? It would need its own design and an RM decision.
