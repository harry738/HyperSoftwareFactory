# Governed autonomy: evidence ladder and FullAuto gates — design

Roadmap rows: `RM-021` (governed autonomy and FullAuto), `RM-058` (FullAuto selection), `RM-059` (run-profile `merge` block), `RM-060` (project `policy.md`), `RM-061` (FullAuto judge), `RM-062` (post-merge watch and revert), `RM-063` (14-day grading), `RM-064` (self-adjusting merge allowance). See the [Feature register](../build-plan.md#feature-register), [Evidence track](../build-plan.md#evidence-track--earning-autonomy) and [FullAuto mode](../build-plan.md#fullauto-mode).

Status: design only. Nothing here is built by this document. It changes no behaviour and no hard rule.

## 1. Problem

Today one setting decides whether an approved job merges without a person: `proc.unattended_merge(config)` in `factory/bin/proc.py`, which is true only when `unattended_merge` is the JSON boolean `true` and a `merge` block, if present, says `"mode": "unattended"`. Nothing checks whether the project has earned that power. The build plan says autonomy is earned per project on measured jobs (CONTEXT.md rule 7) and lists the L1 to L4 thresholds, but no script measures them, no file records them, and no merge path asks for them.

The missing pieces are:

- a definition of the evidence that must exist, per job and per project, before any unattended merge;
- a script that measures each level from the factory's append-only logs, so a level is a computed fact and not a claim;
- an operator grant that caps what a project may do, separate from what it has earned;
- an allowance that drops on an escape and climbs back only on graded clean merges;
- a FullAuto mode that a person selects, which changes who handles contested cases, and never what may merge;
- a list of always-stop rules that every path checks, in one place, that no level, mode or model verdict can bypass.

## 2. Goals

1. No unattended merge happens unless every item of a fixed, script-checked evidence list holds for that job at its merge commit (section 5.3).
2. A project's effective autonomy is the lowest of: what it has earned (computed), what the operator granted (authored), and its current allowance (computed from grading and early escapes). Any input that is missing, unreadable or invalid counts as L0.
3. Only a person raises a grant or selects FullAuto. The factory can lower its own allowance, never raise it above the grant, and never writes `policy.md` or `config.json` on its own. The one exception is `factory config rollback` (`proc.rollback_policy`), an operator command that rewrites `config.json` from an older recorded revision; that older revision can hold a higher grant, so a rollback is a grant change like any hand edit and is recorded as a new policy revision.
4. Every always-stop rule is checked by a script on every path to `merging`, and again after the CI wait, as `merge_alone` does today.
5. Every unattended decision writes one row to `events.jsonl` naming the level inputs and the rule or verdict that decided it.
6. Each piece ships as a stacked slice that only tightens what exists until the operator opts in.

## 3. Non-goals

- Unattended deploys to production. L4 "signal to deploy" depends on `RM-016`/`RM-071` and is out of scope beyond naming the evidence it will need.
- Building `RM-066` (Shadow Dev Council), `RM-070` cross-lab holdouts, `RM-089` (cross-lab verification) or `RM-071` (rehearsed rollback). This design consumes their outputs and gives the row schema each must write (section 5.2).
- Letting a council or judge override a failed gate, failed required CI, a protected path, the approver's decision or the 3-round cap. The build plan's hard policy precedence stands.
- Changing CONTEXT.md hard rules. Any loosening needs its own reviewed policy PR.
- A merge queue (CONTEXT.md, "Not building").
- Autonomy levels that are shared across projects. Every level, grant and allowance is per project.

## 4. What exists today

All references are to `sprint/weekend` at the time of writing.

| Piece | Where | What it does |
|---|---|---|
| Unattended merge switch | `proc.unattended_merge` in `factory/bin/proc.py` | True only for `unattended_merge: true` and, when a `merge` block exists, `mode: "unattended"`, and a valid run profile. Asked by `factory/bin/job` (`advance`, approve to merging) and `factory/bin/run` (approve stage). |
| Run-profile validation | `proc.PROFILE`, `proc.profile_problem`, `_merge_mode` | Validates `merge.mode` (`supervised`, `unattended`; `full_auto` refused as not built), `merge.ceiling` (`LOW`/`MEDIUM`/`HIGH`, reserved) and `merge.daily_cap` (0 to 100, reserved). Documented in `reference/config.md`, "Run profiles". |
| Config loading | `CONFIG = json.loads(...)` at import in `factory/bin/job` and `factory/bin/run`; `current_policy()` caches `_policy` | Config and policy id are read once per process. A change made while a process runs is not seen by it. |
| Always-stop rules | `always_stop(job)` in `factory/bin/job` | Returns reasons: the `human-merge` label, a `sensitive_paths` change, an invalid `risk_tiers` block, a risk tier 2 change. Computed at review to approve and again in `merge_alone` after the CI wait. |
| Risk floor | `risk_floor(names)` in `factory/bin/job` | `high` for sensitive or `risk_paths.high` files, `low` only when every file is on `risk_paths.low`, else `medium`. Intake may raise, never lower (`RM-040`). |
| Protected paths | `protected_patterns` / `protected_changes` in `factory/bin/gate` | `protected_paths` and risk tier 1 files fail the gate. |
| Merge path | `cmd_merge` and `merge_alone` in `factory/bin/job` | Per-project merge lock (`jobs/merge.lock`), sync with base, merge gate (`gate --merge`) bound to the commit recorded in `merge-checks.md`, CI wait, always-stop re-check, red-base hold, `gh pr merge --match-head-commit` in `merge_when_allowed`. If the PR shows as merged during the CI wait (someone merged it by hand) the loop breaks and the job is logged as merged. |
| CI wait | `wait_for_ci` in `factory/bin/job` | Watches every check on the PR with `gh pr checks --watch`. Returns None (pass) when the checks pass **or when GitHub reports no checks at all**. |
| Red base | `base_red`, `held_by_red_base` | Any failing check or status on the base's newest commit counts as red, required or not. |
| Stopped line | `STOPPED` (`jobs/stopped-checks.json`) | Check names that stopped the line, each with the open PRs it failed on. |
| Held jobs | `job["held"]` set in `factory/bin/job` | A job that waited for a person before syncing the base never merges unattended. |
| Feedback | `cmd_feedback(job, text, who, keep_budget)` | Moves needs-human to build. Without `keep_budget` it gives a fresh round budget (`round_limit = round + max_rounds`); with it the old `round_limit` stands. |
| Council slot | `"council"` in `TRANSITIONS` in `factory/bin/job`; `factory/bin/run` approve/council stages | When `config.json` has `council`, every transition to needs-human goes through `council` first; `run` passes it straight to needs-human (`RM-041`). There is no council to build transition. |
| Event log | `log_event` in `factory/bin/job` | One append-only row per stage change in `jobs/events.jsonl` with risk, `always_stop`, gate, reviews, decision, `policy_id`, `hsf`. |
| Policy revisions | `proc.record_policy`, `proc.POLICY_REVISIONS`, `proc.rollback_policy` | Appends a row to `policy-revisions.jsonl` whenever the central or project `config.json` changes; the policy id is carried on every event row. `rollback_policy` (operator command) writes an older revision back to `config.json`. |
| Project `policy.md` | `proc.project_policy`, `proc.round_policy` | `RM-060` slice 1: reviewers read a per-round copy of `projects/<project>/policy.md`, hash recorded. |
| Evidence bundle | `factory/bin/evidence.py`; `write_evidence` in `factory/bin/job` | `RM-091` slice 1: HMAC-signed hash chain binding commit, acceptance criteria, gate, reviews, usage and policy ids. `evidence.verify` checks chain, digest and signature. The key is `$FACTORY_HOME/evidence.key`; with the local runner, agent stages could read it (module docstring). |
| Evidence comment | `post_evidence` in `factory/bin/job` | Posts the reviewer verdicts on the PR at the end of review, before approve. |
| Grading | `factory/bin/grade` | `RM-063` slice 1: for each merging to merged row at least 14 days old, writes one row to `jobs/grading.jsonl`: `reverted`, `hot-fixed` or `clean`, with the verdict and rule the merge was made under. Report only. A failed or full-page GitHub search writes no row for that PR and moves on to later merges, so `grading.jsonl` is not in merge order. |
| Trusted logins | `trusted_logins` in `factory/bin/policy`; `cmd_pr_feedback` and `operator()` in `factory/bin/job` | `operator()` is the `gh` login of the engine's own `GH_TOKEN`. That login plus `trusted_logins` are trusted; nobody else's PR comments or rules act. |
| Containers and credentials | `deploy/compose.yaml`, `factory/bin/launcher` | `control` holds `GH_TOKEN` and `CLAUDE_CODE_OAUTH_TOKEN` and mounts the whole `home` volume. `egress-model` holds the OAuth token for agent stages. Job containers get neither; the launcher mounts only per-job subpaths of the work volume (worktree, `in`, `out`, sessions, checks, cache). The launcher mounts the `factory-home` subpath read-only, so it can read `$FACTORY_HOME/evidence.key` today. |

What does not exist: any measurement of L1 to L4, an operator grant, an allowance, wiring of `merge.ceiling` or `merge.daily_cap`, FullAuto selection, a judge, or a post-merge watch.

## 5. Design

### 5.1 The ladder

Levels are per project. L0 is new: it names today's default.

| Level | What runs without the operator | Earned when (computed by `autonomy.earned`) | Data source |
|---|---|---|---|
| L0 | Nothing merges unattended; every job stops for a person | Default | — |
| L1 | Issue to approved PR; operator merges | Criteria L1-a to L1-d below | `events.jsonl`, `grading.jsonl`, operator record `seeded` rows |
| L2 | As L1, with measured independent verification | L1, plus L2-a to L2-c | operator record `review` and `match` rows |
| L3 | Unattended merge for the LOW risk tier | L2, plus L3-a and L3-b ("first half"); the second half is the allowance (below) | `council-shadow.jsonl` (`RM-066`), `rollback-rehearsals.jsonl` (`RM-071`) |
| L4 | Signal to deploy for the LOW tier | L3 earned, allowance at `L3` (not probation) for 28 consecutive days, and a Kaizen record (`RM-068`) | `allowance.jsonl`, Kaizen record |

L1 and L2 grant no merge power. They exist so the operator and the dashboard can see progress, and because L3 requires them. Only an effective level of `L3-probation` or above lets `merge_authority` (section 5.4) return "may merge unattended".

**Counted projects and jobs.** A project counts toward any level only when its `config.json` has the authored key `"autonomy": {"counts": true}`. A missing key, or any other value, means the project is not counted and its earned level is L0. Demonstrator and test projects therefore never inflate a level by default. A counted job is a job of a counted project that reached `merged` or `closed` (terminal), after the project's first `counts: true` policy revision.

**Criteria and counting rules.** Every criterion counts distinct job ids; a job counts once per criterion.

| Id | Criterion | Counting rule |
|---|---|---|
| L1-a | 10 counted jobs | Terminal counted jobs in `events.jsonl`. |
| L1-b | at least 1 seeded gate failure | A `seeded` operator row whose `job` is a counted job, and an `events.jsonl` row for that job whose gate result is `FAIL` with the failing check named in the seed row's `expect_check`. A seed whose expected check did not fail is reported as a miss and does not count. |
| L1-c | at least 1 `CHANGES` round | A counted job with a review row whose verdict is `CHANGES`, followed by a build row for the same job. |
| L1-d | at least 1 escalation | A counted job with an approver `ESCALATE` decision row, or a needs-human row whose reasons come from `always_stop`. |
| L1-e | logged per job | Cycle time (first intake row to terminal row), cost (usage rows), operator commits (commits on the PR head not made by the engine, counted by `grade` from the PR's commit list and written on its grading row), 14-day grade, escalation cause. Missing data does not fail L1; it is shown as missing. |
| L2-a | 20 blind reviews | Counted jobs with an operator `review` row whose `at` is earlier than the engine's `verdicts_posted` row for the same job and round (section 5.2). |
| L2-b | at least 10 issues in total | Sum of the lengths of the `issues` lists over the L2-a rows. |
| L2-c | reviewers missed fewer than 1 in 10 | Over the L2-a rows, issues the operator's `match` row marks `reviewers_found: false`, divided by all issues, is below 0.1. An issue with no `match` row counts as missed. |
| L3-a | 20 council matches | `council-shadow.jsonl` rows for counted jobs whose `council` decision equals the operator's decision on that job (the operator `review` row, or, when there is none, the job's terminal outcome: merged means `merge`, closed or feedback means `changes`). |
| L3-b | 1 rehearsed rollback | A `rollback-rehearsals.jsonl` row for this project with `result: "pass"`. |

"Zero escapes" in the build plan's L3 wording is windowed, not all-time: it is the allowance's streak (5.6), which restarts at each `start` or `drop`. An escape resets the streak and drops the allowance; it does not take away the earned L3, because earned L3 measures review quality, not merge outcomes.

**L3 is earned in two halves.** The build plan's L3 is "20 council matches, then 20 LOW-tier merges with zero escapes, plus 1 rehearsed rollback". The 20 merges are **unattended** merges: operator merges prove nothing about unattended merging. So:

- `autonomy.earned` returns `L3` when the first half holds (L2, L3-a, L3-b). Earned never looks at merges.
- The second half is the allowance. When the grant reaches L3, the allowance starts at `L3-probation`: LOW-tier unattended merges, `daily_cap` forced to 1. After `promote_after` (default 20) consecutive clean graded unattended merges, in merge order, it promotes to `L3`.
- `effective = min(grant, central max_level, earned, allowance)` with the order `L0 < L1 < L2 < L3-probation < L3 < L4`. With earned `L3`, grant `L3` and allowance `L3-probation`, effective is `L3-probation`, which may merge. That is how the second half can happen at all.

### 5.2 State files

Authored files are written by a person; the factory reads them and never writes them. Computed files are written only by the scripts named, and are rebuilt from append-only logs.

| File | Kind | Writer | Readers |
|---|---|---|---|
| `$FACTORY_HOME/config.json`, `merge.max_level`, `merge.max_daily_cap` | Authored, central | Operator | `proc` |
| `$FACTORY_HOME/projects/<p>/config.json`, `merge` and `autonomy` blocks | Authored, project | Operator | `proc`, `job`, `run` |
| `$FACTORY_HOME/projects/<p>/policy.md` | Authored | Operator | reviewers, judge |
| `$FACTORY_HOME/projects/<p>/operator-record.jsonl` | Authored, append-only | Operator, by hand or with `factory record` (below) | `autonomy`, `allowance` |
| `work/<p>/jobs/events.jsonl` | Append-only | `job` (`log_event`) | everything below |
| `work/<p>/jobs/grading.jsonl` | Append-only | `grade` | `autonomy`, `allowance` |
| `work/<p>/jobs/verdicts-posted.jsonl` | Append-only | `job` (`post_evidence`) | `autonomy` |
| `work/<p>/jobs/council-shadow.jsonl` | Append-only | `RM-066` council stage | `autonomy` |
| `work/<p>/jobs/rollback-rehearsals.jsonl` | Append-only | `RM-071` | `autonomy` |
| `work/<p>/jobs/allowance.jsonl` | Append-only | `factory/bin/allowance` (engine rows only) | `allowance` fold |
| `work/<p>/jobs/autonomy.status.json` | Computed view | `factory autonomy <p>` (new) | dashboard only |

`jobs/` is never mounted into a job container (the launcher mounts per-job subpaths only), so no agent stage can write these files when `runner` is `docker`.

There is no `autonomy-hold.json`. A hold is a `hold` row in `allowance.jsonl`, and the fold (5.6) is the only place that decides whether a hold is active. `factory autonomy` may print the hold, but no file can lift it by being deleted.

#### Operator evidence: the trust limit

Seed rows, blind-review rows, match rows, escape `ack` rows and hold `release` rows are the operator's own evidence. Anyone with a shell in `control`, including an operator's assistant session, can run any command there, and every GitHub action from `control` shows the same `gh` login. So no command that writes these rows can prove a person typed it. This design therefore:

1. keeps these rows in one authored file, `$FACTORY_HOME/projects/<p>/operator-record.jsonl`, next to `config.json`, never in `work/`. `proc.record_policy` hashes it like `config.json`, so every change becomes a `policy-revisions.jsonl` row and the hash is carried as part of `policy_id` on every later event;
2. has `factory record <p> ...` (the helper that appends rows) refuse unless stdin and stdout are a terminal and the operator types the row's job id back at a prompt. This stops a non-interactive script; it does not stop a session that drives a terminal, and the design says so;
3. writes `who` (the OS user and, when set, `$SSH_CONNECTION` or the terminal name) and `via` (`factory record` or `hand edit`, the latter detected as a row without the helper's `nonce`) on every row, and `factory autonomy` shows both for each row it counts.

This is the same trust as `config.json` itself: visible, not prevented (section 6). Hard rule 7 is held by agent stages having no path to `$FACTORY_HOME`.

#### `operator-record.jsonl` rows

Every row has `at` (UTC ISO time), `kind`, `who`, `via`, `nonce`. By kind:

```json
{"kind": "seeded", "job": "45-seed", "expect_check": "unit-tests", "note": "broke a test on purpose"}
{"kind": "review", "job": "42-add-x", "round": 2, "commit": "<sha>", "decision": "merge",
 "issues": [{"id": "i1", "file": "src/a.py", "summary": "off by one in pager"}]}
{"kind": "match", "job": "42-add-x", "round": 2, "issues": [{"id": "i1", "reviewers_found": true}]}
{"kind": "ack", "pr": 123, "root_cause": "fixture did not cover empty input"}
{"kind": "release", "hold_at": "2026-12-06T02:00:00Z", "pr": 130}
```

- `seeded` links a seed to a job id and to the gate check expected to fail (L1-b).
- `review` is the operator's blind decision and issue list for one job and round, written before the reviewer verdicts are visible (L2-a, L2-b).
- `match` is written after the verdicts are visible: for each of the operator's issues, whether any reviewer finding covered it (L2-c). Only issue ids from the matching `review` row count.
- `ack` names an escape PR and a root cause; it is required before the allowance can promote again (5.6).
- `release` names the `hold` row it lifts (5.8).

#### Blind review timing (L2)

`post_evidence` posts the reviewer verdicts on the PR at the end of review, before approve, and the review files sit in the job folder earlier still. So "the operator decided before the verdicts were visible" cannot be enforced by refusing late `review` rows. Instead, while `"autonomy": {"measure_l2": true}` is set in the project config:

- `post_evidence` posts no verdicts. It posts them only once a `review` row exists for that job and round (checked every `factory run`), and appends a `{"at", "job", "round", "pr"}` row to `jobs/verdicts-posted.jsonl` when it does. Posting times are separate appended rows; nothing is filled in afterwards.
- The approve stage still runs as usual; holding the comment does not hold the job.
- A `review` row counts for L2-a only when its `at` precedes that job and round's `verdicts-posted` row. The job folder stays readable in `control`; reading it first is the documented limit of self-attestation.

#### Project `merge` and `autonomy` blocks (RM-059)

```json
"merge": {
  "mode": "supervised",
  "level": "L0",
  "ceiling": "LOW",
  "daily_cap": 0,
  "promote_after": 20,
  "required_checks": ["test (ubuntu-latest)", "test (windows-latest)"]
},
"autonomy": {"counts": true, "measure_l2": false}
```

| Key | Values | Meaning |
|---|---|---|
| `mode` | `supervised`, `unattended`, `full_auto` | `supervised`: nothing merges unattended. `unattended`: an approved job may merge unattended if `merge_authority` allows. `full_auto`: as `unattended`, and approver `ESCALATE` cases go to the judge (5.7) instead of a person. |
| `level` | `L0` to `L4` | The operator's grant: the most this project may use. Must be at or below central `merge.max_level`. Missing means `L0`. |
| `ceiling` | `LOW`, `MEDIUM`, `HIGH` | Highest risk tier that may merge unattended. Validated as today; `merge_authority` treats any value above `LOW` as `LOW` until a separate policy PR (Q3). |
| `daily_cap` | 0 to 100 | Most unattended merges per UTC day. Must be at or below central `merge.max_daily_cap`. 0 means none. **A missing `daily_cap` means 0**, so every existing `unattended_merge: true` project without one stops merging unattended when slice 3 lands. |
| `promote_after` | 5 to 100 | Consecutive graded clean unattended merges, in merge order, before the allowance climbs one step. Default 20. |
| `required_checks` | list of check names | The checks E9 and the post-merge watch require. Missing or empty means "at least one completed check, and every completed check successful" (E9). |
| `autonomy.counts` | `true` | Only `true` counts the project (5.1). |
| `autonomy.measure_l2` | `true`, `false` | Holds `post_evidence` verdicts for blind review (above). Default `false`. |

Central `merge` block: `{"max_level": "L0", "max_daily_cap": 0}`. Missing means `L0` and 0. A project value above the central one is invalid and refuses the run, as `proc.run_limits_problem` does for budgets.

`unattended_merge` stays for compatibility and keeps its current meaning: it must still be `true`. `proc.unattended_merge` accepts `merge.mode` `unattended` **or** `full_auto` (slice 9); `supervised` stays false. It is one more input that can only say no. Removing it is a later migration (Q2).

#### `allowance.jsonl` row (engine rows)

```json
{"at": "2026-12-06T02:00:00Z", "kind": "drop", "from": "L3", "to": "L2",
 "because": {"source": "early-escape", "pr": 123, "grade": "reverted", "by": [130]},
 "who": "engine", "policy_id": "abc123def456.0123456789ab"}
```

`kind` is one of `start`, `drop`, `promote`, `hold`. Operator rows (`ack`, `release`) live in `operator-record.jsonl`. The fold (5.6) reads both files, sorted by `at`, ties broken engine row first. An unparseable row in either file makes the allowance `L0` and is reported (fail closed).

#### `autonomy.status.json`

```json
{"version": 1, "project": "<p>", "computed_at": "...", "policy_id": "...",
 "earned": "L1", "allowance": "L0", "hold": null,
 "levels": {"L1": {"met": true, "criteria": [
   {"id": "L1-a", "need": 10, "have": 12, "evidence": ["42-add-x", "..."]},
   {"id": "L1-b", "need": 1, "have": 1, "evidence": [{"job": "45-seed", "who": "op@host", "via": "factory record"}]}]},
   "L2": {"met": false, "criteria": [{"id": "L2-a", "need": 20, "have": 3, "evidence": ["..."]}]}},
 "inputs": {"events.jsonl": "<sha256>", "grading.jsonl": "<sha256>", "operator-record.jsonl": "<sha256>"}}
```

This file is a view. `merge_authority` never reads it; it recomputes the earned level and the allowance from the logs in-process (`autonomy.py`, `allowance.py`), so a stale or edited view cannot grant anything.

#### New `events.jsonl` fields and how `authority` reaches the merged row

Every row from approve onwards gains `"authority"`: `{"mode", "grant", "earned", "allowance", "effective", "unattended": bool, "reasons": [..], "policy_id"}`. `reasons` lists every check that said no, or is empty when the merge was unattended.

The merged row's `authority` is **never recomputed after the merge**: recomputing would see the merge itself in the daily cap and record `false`. Instead:

1. `merge_alone` calls `merge_authority` immediately before `merge_when_allowed` (5.4) and saves the result on `job.json` as `job["authority"]`, with `"unattended": true` only when it allowed the merge.
2. If `merge_when_allowed` makes the merge, the merging to merged row logs the saved `job["authority"]` as is.
3. Any merge not made by `merge_when_allowed` (the PR shows as merged during the CI wait because a person merged it by hand, or it was merged outside the factory and found later) logs `authority` with `"unattended": false` and `"reasons": ["merged by hand"]`, whatever was saved.

`grade` copies `authority.unattended` and `merged_at` into each `grading.jsonl` row, so the daily cap and the allowance count only merges the factory made unattended.

### 5.3 Evidence required before any unattended merge

`proc.unattended_evidence(facts)` returns the list of missing items; an empty list is the only pass. `facts` is assembled by `factory/bin/job` from files the engine owns at two points: at the approve to merging transition (an early answer, so a job that cannot merge unattended goes to needs-human without a CI wait), and again in `merge_alone` **after the CI wait and after the always-stop re-check, immediately before `merge_when_allowed`**. Only the second answer can allow a merge; E8 and E9 need the post-CI-wait state.

| # | Evidence | Source today |
|---|---|---|
| E1 | `decision.md` first line is exactly `APPROVE`, written by the approver after this round's reviews. Always the approver's file: no judge or council verdict stands in for it (5.7) | `first_line`, `decided_this_round` |
| E2 | Every reviewer verdict is `PASS` and each review's `COMMIT` header equals the reviewed head | `job["reviews"]`, `review-<r>.md` headers |
| E3 | The round's gate is `PASS` on the reviewed head | `checks.md` `GATE`, `COMMIT` |
| E4 | The merge gate passed on the exact commit GitHub will merge | `merge-checks.md` `COMMIT` equals tip (already in `merge_alone`) |
| E5 | `evidence-bundle.json` exists, `evidence.verify` returns None, its `commit` entry equals the reviewed head, and the key file is not inside `$FACTORY_HOME` (which the launcher can read) | `factory/bin/evidence.py`, `write_evidence` |
| E6 | `runner` is `docker` | `proc.runner()`; the evidence key is readable by local agent stages |
| E7 | `risk_floor` of the changed files is `low` and the intake risk is `low` | `risk_floor`, `job["intake"]["risk"]` |
| E8 | `always_stop(job)` is empty, re-checked after the CI wait | `always_stop` (already in `merge_alone`) |
| E9 | On the gated commit: every name in `merge.required_checks` has a completed, successful run; or, with no list, at least one check is completed and every completed check is successful. "No checks reported", a pending check, or an unreadable answer is a fail | `pr_checks(job)` read after `wait_for_ci`, filtered to the merge commit |
| E10 | The job is not `held`, the base is not red, and `jobs/stopped-checks.json` is empty and readable (any stopped line blocks every unattended merge; it is not narrowed to "the job's checks") | `job["held"]`, `held_by_red_base`, `STOPPED` |
| E11 | Unseen holdouts ran and passed on the gated commit. While `RM-070` is not built, or holdouts are off for the project, this item is "not available", which fails | `proc.holdouts_on`, gate output |
| E12 | Builder lab differs from every verifier lab and the holdout lab, per a lab record `RM-089` writes on the job. Until that record exists for the job, this item is "not available", which fails | `RM-089` record; usage rows |

E11 and E12 are part of the list from slice 1. Until `RM-070` and `RM-089` write their records, no job can pass E11 or E12, so no unattended merge is possible before Phase 2 assurance lands, whatever the other slices add. That matches the build plan's "Known limits" paragraph and is intended. Slice 1's tests show a job with E1 to E10 green still going to needs-human, naming E11 and E12.

### 5.4 Merge authority

One function decides, so every caller gets the same answer:

```python
def merge_authority(home, project, job_facts, now):
    """(True, [], snapshot) only when every input allows an unattended merge of this job now;
    otherwise (False, reasons, snapshot). Never raises on bad input: an unreadable or invalid input is a reason."""
```

It does not use the process-wide `CONFIG` or the cached `_policy`. Each call:

1. re-reads central and project `config.json` and `operator-record.jsonl` from disk, calls `proc.record_policy` on what it read (writing a policy revision if they changed) and uses the fresh `policy_id`;
2. re-reads `events.jsonl`, `grading.jsonl` and `allowance.jsonl`, and computes earned (`autonomy.earned`) and the allowance (`allowance.fold`) in-process;
3. returns the inputs it used as `snapshot`, which the caller saves as `job["authority"]`.

It returns false, with a reason for each, when any of these hold:

1. `proc.unattended_merge(config)` is false (existing switch; `unattended` or `full_auto` mode).
2. `merge.mode` is `supervised`, or the profile or central `merge` block is invalid.
3. `effective = min(grant, central max_level, earned, allowance)` is below `L3-probation`. Any input that cannot be computed is L0.
4. The allowance fold has an active hold (the last `hold` row has no later `release` naming it).
5. The count of today's (UTC) merged rows with `authority.unattended: true` is at or above `daily_cap` (missing means 0), or 1 while the allowance is `L3-probation`.
6. `unattended_evidence(job_facts)` is not empty.

Callers: `advance` in `factory/bin/job` (approve to merging, replacing the `unattended` require), `run`'s approve stage (replacing its `proc.unattended_merge` call), and `merge_alone` after the CI wait and the always-stop re-check, under `jobs/merge.lock`, immediately before `merge_when_allowed`. Grants, holds and the allowance can change during the CI wait, which lasts minutes; because this last call re-reads everything from disk, a grant lowered during the wait is seen. When it says no at that last point the job goes to needs-human with the reasons, as the existing always-stop re-check does.

Slice order: `merge_authority` (slice 6) imports `autonomy.py` (slice 4) and `allowance.py` (slice 5), both importable modules. No slice uses a partial fold.

### 5.5 Always-stop rules

These send a job to a person, or keep it from merging, in every mode and at every level. `merge_authority` cannot reach `True` while any holds, and no model verdict is consulted first. Rules 1 to 9 exist today; 10 to 13 are added by this design.

1. The `human-merge` label (`always_stop`).
2. A `sensitive_paths` change (`always_stop`).
3. A risk tier 2 change, or an invalid `risk_tiers` block (`always_stop`).
4. A protected path or risk tier 1 change: the gate fails (`gate`).
5. A failed gate or merge gate (`merge_alone`).
6. Failed or missing required CI on the head (E9).
7. The round cap: `round >= round_limit` sends the job to needs-human (`advance`, review stage).
8. Budget, turn, timeout and quota caps (`run`, `RM-033`, `RM-050`, `RM-101`).
9. A held job, a red base, a stopped line, or the `stop` file (`job`, `run`).
10. A missing or failing evidence bundle (E5).
11. The local runner (E6).
12. Any authority input missing, unreadable or invalid (5.4).
13. An active hold in the allowance fold.

The judge (5.7) never sees a job for which any of these holds. A judge `MERGE` cannot merge on its own account (5.7).

### 5.6 Allowance (RM-063, RM-064)

`allowance.py` is an importable module with a pure `fold(engine_rows, operator_rows, grades, merges, policy_revisions)` and a CLI, `factory/bin/allowance`, that runs in each `factory run` after `grade` and appends engine rows. All of the following run under `jobs/merge.lock`.

**Start state.** An empty or missing `allowance.jsonl` means the allowance is `L0`. A `start` row (allowance set to `L3-probation`) is written only when all hold:

- the trigger: a policy revision row newer than the last `start` whose project `merge.level` is higher than in the revision before it, and is at least `L3`;
- the folded allowance is below `L3-probation`;
- no `drop` is outstanding, that is, every `drop` row has a later operator `ack` naming its escape PR.

Lowering and raising the grant therefore cannot skip a pending `ack`, and cannot re-`start` an allowance that is already at or above `L3-probation`. The allowance is never above `min(grant, central max_level, earned)` when used; the fold clips it, and `merge_authority` takes the minimum anyway.

**Early escapes.** Every `factory run` scans for escapes without waiting 14 days: it asks GitHub for PRs merged since the oldest unattended merge that has no grading row yet, and for each unattended merge #N finds merged PRs that cite it (`#N` or `/pull/N`) and are titled `Revert...` or say fix, using the same rules as `grade`. A hit appends `drop` by one level at once (L3 or `L3-probation` to L2 removes unattended merge), with `because.source: "early-escape"`. A failed or full-page search appends a `hold` row (`because.source: "escape-scan-unreadable"`) and exits 1, so unreadable means no unattended merge, not "clean". The 14-day grade later confirms; a grade of `reverted` or `hot-fixed` for a PR already dropped for does not drop again.

So a revert merged on day 2 drops the allowance in the next `factory run` on day 2, and the next unattended merge that day is refused (slice 5 acceptance criterion). The window between the revert landing and the next run is one run interval, during which `jobs/merge.lock` serialises merges.

**Ack.** After a drop, no `promote` and no `start` happens until an operator `ack` row names the escape PR and a root cause.

**Promote.** The streak is computed over unattended merges in `merged_at` order (from `events.jsonl`), not in `grading.jsonl` order. "Consecutive" means merge order. Starting after the last `start`, `drop` or `promote`, walk the merges: a `clean` grade adds one; a `reverted` or `hot-fixed` grade ends the walk (and has already dropped); **the first merge with no grading row yet ends the walk**, so a streak never counts later clean merges past an ungraded, possibly reverted, earlier one. When the count reaches `promote_after`, append `promote` by one step, never above `min(grant, central max_level, earned)`. `L3-probation` to `L3` is the first promotion.

**Hold and release.** A `hold` row (post-merge watch, 5.8, or unreadable escape scan) makes the hold active. An operator `release` row names the hold it lifts and is valid only when every `drop` is acked; a `release` with an outstanding `drop` is ignored and reported. `release` lifts the hold only: it never restores an allowance that was dropped.

Known limit: grading and the early scan see only escapes that a later PR cites as a revert or a fix. An escape fixed without citing the PR is missed, and the streak can grow on it. The post-merge watch narrows this for CI-visible failures only.

### 5.7 FullAuto (RM-058, RM-061)

FullAuto changes one thing: where a job goes when the approver writes `ESCALATE`, no always-stop rule holds, and `round < round_limit`. In `supervised` and `unattended` modes it goes to a person. In FullAuto it goes to the judge. Nothing else reaches the judge: a reviewer `CHANGES` in the last round hits rule 7 (round cap) first and goes to a person, as do gate failures, `BLOCKED` reviews, budget stops and every other needs-human transition.

**Selection.** FullAuto is active for a job only when project `merge.mode` is `full_auto`, authored by the operator in `$FACTORY_HOME/projects/<p>/config.json`, and the project grant is at least L3. There is no command-line flag and no label path:

- A `--full-auto` flag on `factory run` could be typed by an assistant session in `control`, which hard rule 7 forbids ("no agent ... can turn either on").
- A `full-auto` label cannot be tied to a person: `operator()` is the `gh` login of the engine's own `GH_TOKEN`, so a label that the engine, `frontier`, `policy` or an assistant session adds with `gh` shows the operator as actor. A label path is possible later only with a separate `full_auto_selectors` list of logins that excludes the engine's login and every bot account, where the newest `labeled` event for `full-auto` must be by a selector and the label must still be on the issue when checked (Q5).

**Council slot.** FullAuto requires the `council` key in project `config.json` with the value `"judge"`. `advance` keeps routing every needs-human transition through `council` as today, and the council stage in `run` sends every entry straight on to needs-human except one: approver `ESCALATE`, no always-stop, `round < round_limit`, FullAuto selected. Only that entry runs the judge. Any other `council` value is invalid while `full_auto` is set.

**Judge contract.** The judge is an agent stage (`.claude/agents/judge.md`) with read-only inputs: spec, diff, reviews, gate output, `decision.md` and the round's `policy.md` copy. It writes `judge.md` whose first line is exactly one of `MERGE`, `REWRITE`, `DECLINE`. Any other first line, a missing file, a stage failure or a timeout is `DECLINE`. Each verdict is an event row with the policy rule the judge cited.

- `MERGE` — **does not merge.** E1 stays bound to the approver's `decision.md`, which says `ESCALATE`, so `merge_authority` always refuses. A judge `MERGE` on an `ESCALATE` goes to needs-human with the judge's reasoning attached, so the person sees it first. No implementation may let the judge's verdict stand in for E1: that would let a model override the approver. Turning `MERGE` into a merge needs its own reviewed policy PR.
- `REWRITE` — allowed only when `round < round_limit` and the **effective** level (5.4) is at least `L3-probation`, not just the grant. It moves the job council to build through a new `council -> build` transition in `TRANSITIONS`. `advance` allows that move only when `job["round_limit"]` is unchanged (the `keep_budget` behaviour of `cmd_feedback`, never a fresh round budget) and `job["rewrites"]` is 0; it then sets `job["rewrites"] = 1` and writes the judge's findings as `feedback-<k>.md`. A second `REWRITE` on the same job, or one at the cap, is `DECLINE`. So a judge can add at most one round, inside the existing 3-round cap.
- `DECLINE` — needs-human.

Until `RM-089` gives a judge from a different lab than the builder, the judge runs in shadow: it writes `judge.md` and its event row, and the job goes to needs-human regardless. In shadow, `REWRITE` is logged and not acted on.

### 5.8 Post-merge watch (RM-062)

**Watch.** Every `factory run` watches each unattended merge that has no recorded watch result, whatever its age, and records one `watch` row per merge in `events.jsonl` (`{"pr", "commit", "result": "green"|"red", "checks"}`). For each, it reads the check runs and statuses on the merge commit of the base branch:

- red: a check named in `merge.required_checks` failed, or, with no list, any check failed (the same rule as `base_red`). Branch protection is not read, because reading it may need admin scope the engine's token does not have;
- green: every required check (or, with no list, at least one check, and every check) completed and successful;
- otherwise pending. A pending or unreadable merge older than 24 hours (from its `merged_at`) is treated as red with `check: "unreadable after 24h"`.

Because merges with no result are watched at any age, a merge whose CI stays unreadable, or whose 24 hours passed outside a schedule window, still trips at the next run.

**Hold.** On red, under `jobs/merge.lock`, it appends a `hold` row to `allowance.jsonl` (`{"pr", "commit", "check", "link"}`) and the `watch` row, then notifies the operator. Holding the lock means a concurrent run cannot merge between reading red and writing the hold; `merge_authority` reads the fold under the same lock. The hold stays until an operator `release` row names it (5.6).

**Revert PR** (slice 8). On a red result the engine opens one revert PR, using GitHub's GraphQL `revertPullRequest` mutation (no local commit is made, so docker mode's rule that the engine never commits stays true). Its title is `Revert "<original title>" (#N)` and its body cites `#N` and the failing check, so `grade` and the early scan count it as `reverted`. It carries the `human-merge` label. If the mutation fails (for example a conflict), the engine opens an issue citing `#N` instead, and the hold stands either way. The engine does not merge the revert itself: an unattended merge of unreviewed output would break hard rule 1 (Q6).

### 5.9 Failure modes

| Failure | Result |
|---|---|
| A line in `events.jsonl`, `grading.jsonl`, `allowance.jsonl` or `operator-record.jsonl` does not parse | The input it feeds is L0; the run reports the file and line |
| `config.json` `merge` block invalid, or above the central cap | Run refused, as `profile_problem` does today |
| Evidence key missing, inside `$FACTORY_HOME`, or bundle tampered | E5 fails; needs-human |
| GitHub call fails while reading CI, escapes or the merge commit's checks | E9 fails / escape scan holds / watch pending then red after 24h |
| PR has no checks at all | E9 fails; needs-human |
| Grant lowered during a job's CI wait | The last `merge_authority` call re-reads both `config.json` files from disk and refuses |
| Two runs merge at once | Serialised by `jobs/merge.lock`; the daily cap count, the allowance fold and hold writes all happen under that lock |
| Someone merges the PR by hand during the CI wait | Logged `authority.unattended: false`; it neither fills the cap nor feeds the allowance |
| A merge's grade is missing (search failed) | The promote streak stops at that merge |
| Judge output malformed | `DECLINE` |
| Clock skew on the daily cap | UTC from the host clock; at worst one extra or one fewer merge on a day boundary (Q7) |
| A policy revision row is missing for the current `policy_id` | `record_policy` writes it before any event; if writing fails the job command fails and the job stays in its stage |

## 6. Security and trust boundaries

| Container | Holds | Can write autonomy state |
|---|---|---|
| `control` | `GH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`, the whole `home` volume, the evidence key | Yes: engine scripts and operator commands run here |
| `launcher` | Docker socket; `factory-home` read-only. Today that includes `$FACTORY_HOME/evidence.key`, so the launcher could forge evidence signatures until slice 2 moves the key | No |
| `egress`, `egress-jobs` | Allowlists | No |
| `egress-model` | `CLAUDE_CODE_OAUTH_TOKEN`, quota volume | No |
| Job containers | Placeholder model token; per-job worktree, `in`, `out`, sessions, checks, cache | No: `jobs/`, `config.json`, `operator-record.jsonl`, `policy.md` and the evidence key are not mounted |

Slice 2 moves the evidence key out of `factory-home` to the `home` volume's root (`$HOME/.factory/evidence.key` in `control`), which only `control` mounts, and E5 refuses a key under `$FACTORY_HOME`. After it the key is held by `control` alone.

Untrusted inputs and how each is contained:

- Issue title and body: read by intake and spec agents only. They cannot select FullAuto; only authored config can.
- Labels: `full-auto` selects nothing (5.7). `human-merge` added by anyone tightens, so no actor check is needed there.
- PR comments and reviews: acted on only from the operator and `trusted_logins` (`cmd_pr_feedback`, `factory/bin/policy`).
- Agent outputs (`decision.md`, `review-*.md`, `judge.md`): parsed by first line only, against a fixed set; anything else is the safe outcome. The judge's output never satisfies E1.
- Branch content: cannot change `checks.sh`, path rules or policy, which live in `$FACTORY_HOME` (CONTEXT.md, "How it runs").
- Grading and early-scan search results: another PR titled "Revert..." that cites a factory PR marks it `reverted`. A forged result can only tighten. Hiding an escape needs the escape to go uncited, which is the known limit in 5.6.

Remaining trust: whoever has a shell in `control`, including an assistant session, can edit `config.json` or `operator-record.jsonl`, run `factory config rollback`, and so raise a grant or fabricate operator evidence (seeds, blind reviews, acks, releases). Every such change is a row in `policy-revisions.jsonl` with its hash and is carried as `policy_id` on every later event, and `factory autonomy` shows who and how for each operator row, so it is visible, not prevented. Hard rule 7 is held by the agent stages having no path to these files, not by the files being immutable.

## 7. How the operator stays in control

- Default is L0 everywhere. Nothing in this design changes behaviour for a project whose `config.json` has no `merge.level`, except that slice 1 (E11, E12) and slice 3 (missing `daily_cap` is 0) stop today's `unattended_merge: true` merges (Q2).
- Raising autonomy is two edits by a person: central `merge.max_level` and the project's `merge.level`. Lowering is one edit, and takes effect at the next `merge_authority` call, including the last one before `merge_when_allowed`, because that call re-reads config from disk.
- `merge.mode: "supervised"` or `merge.level: "L0"` stops all unattended merges at once. The existing `stop` file stops the run.
- `factory autonomy <p>` prints each level's criteria, counts, the job ids behind them, and who wrote each operator row, so the operator can audit the evidence before opting in.
- Every unattended merge and every refusal is an event row with reasons; the dashboard can show them from `events.jsonl` without new state.
- The factory never raises its own allowance above the grant, never writes `config.json` or `policy.md` except through the operator's `factory config rollback`, and never merges a revert.

## 8. Slice plan

Each slice is one stacked PR on the previous, within about 5 files and 150 changed lines, and updates `reference/config.md`, `CHANGELOG.md` and the build plan status column where behaviour changes. Each test is a plain `test_*` function run by `bash scripts/test.sh`, with stand-ins for `gh` and `claude`.

| # | Slice | RM | Files (approx.) | Acceptance criteria | Proving test |
|---|---|---|---|---|---|
| 1 | Evidence checklist E1 to E12 as `proc.unattended_evidence`; facts gathered after the CI wait and always-stop re-check; E9 needs a completed successful check; E11 and E12 "not available" fail | RM-021 | `factory/bin/proc.py`, `factory/bin/job`, `factory/test_unattended_evidence.py`, `reference/config.md` | With `unattended_merge: true`, a job missing any item goes to needs-human naming it; a PR with no checks fails E9; a job with E1 to E10 green still goes to needs-human naming E11 and E12 | `test_unattended_evidence.py`: one case per item, each merges before the change and goes to needs-human after; a "no checks reported" case; a fully green job stopped by E12 |
| 2 | Move the evidence key out of `factory-home` to the `home` root; E5 refuses a key under `$FACTORY_HOME` | RM-021 | `factory/bin/evidence.py`, `deploy/compose.yaml`, `factory/test_evidence.py`, `reference/config.md` | New key made at the new path; an old key under `$FACTORY_HOME` fails E5 with a message saying how to move it | `test_evidence.py`: key under `$FACTORY_HOME` fails, key at the new path passes |
| 3 | Wire `merge.daily_cap` (missing means 0) and `merge.ceiling` (LOW only); save `job["authority"]` before `merge_when_allowed` and log it; hand merges log `unattended: false` | RM-059 | `factory/bin/proc.py`, `factory/bin/job`, `factory/bin/run`, `factory/test_run.py`, `reference/config.md` | With `daily_cap: 1`, the second unattended merge in a UTC day goes to needs-human naming the cap; a missing `daily_cap` allows no unattended merge; `ceiling` above `LOW` behaves as `LOW`; a hand merge during the CI wait logs `unattended: false` and does not fill the cap | `test_run.py`: two approved LOW jobs, cap 1, second stops; missing-cap case; `gh` stand-in reporting MERGED during the CI wait |
| 4 | `factory/bin/autonomy.py` (importable): L1 and L2 criteria and earned L3 first half from logs, `counts: true` only; `factory record` (TTY-only) appends `operator-record.jsonl`; `record_policy` hashes it; `factory autonomy <p>` writes the view with who/via | RM-021 | `factory/bin/autonomy.py` (new), `factory/bin/factory`, `factory/bin/proc.py`, `factory/test_autonomy.py` | Earned level matches fixture logs; a project without `counts: true` is L0; a seed whose expected check did not fail is not counted; a corrupt line makes earned `L0` and is named; `factory record` refuses without a terminal | `test_autonomy.py`: fixtures for 9 and 10 jobs, missing seed, seed with wrong check, L2 miss rate 1 in 10 and 1 in 11, missing `counts`, corrupt row |
| 5 | `factory/bin/allowance.py` (importable) and `factory/bin/allowance`: start trigger, early-escape scan, drop, ack, promote in merge order, hold/release fold, probation cap 1 | RM-063, RM-064 | `factory/bin/allowance.py` (new), `factory/bin/allowance` (new), `factory/bin/grade`, `factory/bin/run`, `factory/test_allowance.py` | Empty log is L0; a revert merged on day 2 drops the allowance in that day's run and blocks the next unattended merge on day 2; no promote or re-`start` before `ack`; lowering and raising the grant does not skip an `ack`; an ungraded merge in the middle stops the streak; `release` never restores a dropped allowance; probation path: earned L3, grant L3, 20 clean unattended merges promote `L3-probation` to `L3` | `test_allowance.py`: sequences of merge, grade, policy-revision and operator rows against the expected fold, including the probation fixture and the ungraded-middle fixture |
| 6 | Operator grant (central `max_level`/`max_daily_cap`, project `level`/`promote_after`) and `merge_authority`: re-reads both configs and logs from disk, fresh policy revision, effective level from `autonomy.py` and `allowance.py`; replaces the `unattended` require at all three callers | RM-059, RM-021 | `factory/bin/proc.py`, `factory/bin/job`, `factory/bin/run`, `factory/test_merge_authority.py`, `reference/config.md` | A project level above central is refused; effective below `L3-probation` means needs-human with reasons; any unreadable input is L0; a grant lowered during a stubbed CI wait refuses the merge and the event row carries the new `policy_id` | `test_merge_authority.py`: table of grant/earned/allowance/central combinations; a CI-wait stand-in that rewrites `config.json` mid-wait |
| 7 | Post-merge watch, hold and release: watch every unattended merge with no result at any age, red per `required_checks`, red after 24h unreadable, hold under `merge.lock` | RM-062 | `factory/bin/run`, `factory/bin/job`, `factory/bin/allowance.py`, `factory/test_postmerge_watch.py` | A red base check after an unattended merge writes the hold and blocks the next unattended merge; a merge unreadable for over 24h trips the hold even when first watched later; a `release` row lifts the hold and leaves the allowance as dropped | `test_postmerge_watch.py` with a `gh` stand-in returning red, green, pending and error |
| 8 | Revert PR via GraphQL `revertPullRequest`, title `Revert "<title>" (#N)`, `human-merge` label, issue fallback | RM-062 | `factory/bin/run`, `factory/bin/job`, `factory/test_postmerge_watch.py` | One revert PR per red merge, never a second; its title and body make `grade` count `reverted`; a failed mutation opens an issue and the hold stands | `test_postmerge_watch.py` with a GraphQL stand-in returning success and conflict |
| 9 | FullAuto selection: `merge.mode: "full_auto"` only, with grant at least L3 and `council: "judge"`; `proc.unattended_merge` accepts `full_auto` | RM-058 | `factory/bin/proc.py`, `factory/bin/run`, `factory/bin/job`, `factory/test_full_auto_select.py`, `reference/config.md` | `full_auto` with grant below L3 or without `council: "judge"` is refused; a `full_auto` project with every other input allowed merges unattended exactly as `unattended` would; a `full-auto` label selects nothing; selection is recorded on event rows | `test_full_auto_select.py`: `full_auto` versus `unattended` with identical inputs, label-only case, grant-too-low case |
| 10 | Judge in shadow: council stage runs the judge only for approver `ESCALATE` with no always-stop, `round < round_limit` and FullAuto selected; every other council entry passes straight to needs-human; fixed first-line contract; verdict logged; job still goes to needs-human | RM-061, RM-060 | `.claude/agents/judge.md` (new), `factory/bin/run`, `factory/bin/job`, `factory/test_run.py` | `MERGE`, `REWRITE`, `DECLINE` and malformed output each log the right event; nothing merges or rewrites while in shadow; the judge is not run for an always-stop job, a gate failure, a `CHANGES` at the cap, or a budget stop | `test_run.py` with a `claude` stand-in writing each verdict, and cases asserting no judge call for the four non-eligible entries |

An eleventh slice, after `RM-089`, turns the judge from shadow to active behind slice 9's selection. It adds the `council -> build` transition with the `round_limit`-unchanged and one-rewrite checks in `advance` and the effective-level gate on `REWRITE` (5.7), and is out of this plan. Judge `MERGE` stays non-merging unless a reviewed policy PR decides otherwise.

## 9. Open questions for the operator

1. **Counted projects.** Is the authored `"autonomy": {"counts": true}` in project `config.json` the right opt-in, or should the list of counted projects be central?
2. **Existing `unattended_merge: true`.** Slice 1 (E11, E12 not available) and slice 3 (missing `daily_cap` is 0) stop every unattended merge that happens today. Accept that (recommended, matches hard rule 7), or keep a named, time-limited operator override?
3. **Ceiling above LOW.** The build plan limits L3 and L4 to the LOW tier. Should `merge.ceiling` values `MEDIUM` and `HIGH` be refused outright instead of treated as `LOW`?
4. **Blind operator review for L2.** Decided in 5.2: `post_evidence` holds verdicts while `measure_l2` is on. Still open: is TTY-gated self-attestation in `operator-record.jsonl` enough, or should L2 rows need a second factor (for example a signed commit to a private repo)?
5. **Label selection of FullAuto.** Dropped in 5.7. Should a later slice add `full_auto_selectors` (logins distinct from the engine's) so a label can select FullAuto per issue?
6. **Automatic revert.** Should the post-merge watch ever merge its own revert PR unattended (for example only when the revert is a clean `revertPullRequest` and base CI passes on it), or does the operator always merge reverts?
7. **Daily cap clock.** UTC day, or the project's schedule window (`RM-015`) as the counting period?
8. **Probation.** Is a daily cap of 1 during `L3-probation` right, and should probation end after `promote_after` clean grades or a fixed 20?
9. **Subscription terms.** The build plan's open question on unattended headless runs under flat-rate subscriptions still gates FullAuto. Should slice 9 refuse `full_auto` until that question is closed in the build plan?
10. **Early-escape window.** The early scan can only see reverts merged before the next run. Should a run that finds an unattended merge with no early-scan result yet (for example the first run after a long gap) also hold until the scan succeeds once?
