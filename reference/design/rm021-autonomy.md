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
2. A project's effective autonomy is the lowest of: what it has earned (computed), what the operator granted (authored), and its current allowance (computed from grading). Any input that is missing, unreadable or invalid counts as L0.
3. Only a person raises a grant or selects FullAuto. The factory can lower its own allowance, never raise it above the grant, and never writes `config.json` or `policy.md`.
4. Every always-stop rule is checked by a script on every path to `merging`, and again after the CI wait, as `merge_alone` does today.
5. Every unattended decision writes one row to `events.jsonl` naming the level inputs and the rule or verdict that decided it.
6. Each piece ships as a stacked slice that only tightens what exists until the operator opts in.

## 3. Non-goals

- Unattended deploys to production. L4 "signal to deploy" depends on `RM-016`/`RM-071` and is out of scope beyond naming the evidence it will need.
- Building `RM-066` (Shadow Dev Council), `RM-070` cross-lab holdouts, `RM-089` (cross-lab verification) or `RM-071` (rehearsed rollback). This design consumes their outputs and names the record each must write.
- Letting a council or judge override a failed gate, failed required CI, a protected path or the 3-round cap. The build plan's hard policy precedence stands.
- Changing CONTEXT.md hard rules. Any loosening needs its own reviewed policy PR.
- A merge queue (CONTEXT.md, "Not building").
- Autonomy levels that are shared across projects. Every level, grant and allowance is per project.

## 4. What exists today

All references are to `sprint/weekend` at the time of writing.

| Piece | Where | What it does |
|---|---|---|
| Unattended merge switch | `proc.unattended_merge` in `factory/bin/proc.py` | True only for `unattended_merge: true` and, when a `merge` block exists, `mode: "unattended"`, and a valid run profile. Asked by `factory/bin/job` (`advance`, approve to merging) and `factory/bin/run` (approve stage). |
| Run-profile validation | `proc.PROFILE`, `proc.profile_problem`, `_merge_mode` | Validates `merge.mode` (`supervised`, `unattended`; `full_auto` refused as not built), `merge.ceiling` (`LOW`/`MEDIUM`/`HIGH`, reserved) and `merge.daily_cap` (0 to 100, reserved). Documented in `reference/config.md`, "Run profiles". |
| Always-stop rules | `always_stop(job)` in `factory/bin/job` | Returns reasons: the `human-merge` label, a `sensitive_paths` change, an invalid `risk_tiers` block, a risk tier 2 change. Computed at review to approve and again in `merge_alone` after the CI wait. |
| Risk floor | `risk_floor(names)` in `factory/bin/job` | `high` for sensitive or `risk_paths.high` files, `low` only when every file is on `risk_paths.low`, else `medium`. Intake may raise, never lower (`RM-040`). |
| Protected paths | `protected_patterns` / `protected_changes` in `factory/bin/gate` | `protected_paths` and risk tier 1 files fail the gate. |
| Merge path | `cmd_merge` and `merge_alone` in `factory/bin/job` | Per-project merge lock (`jobs/merge.lock`), sync with base, merge gate (`gate --merge`) bound to the commit recorded in `merge-checks.md`, CI wait, always-stop re-check, red-base hold, `gh pr merge --match-head-commit` in `merge_when_allowed`. |
| Held jobs | `job["held"]` set in `factory/bin/job` | A job that waited for a person before syncing the base never merges unattended. |
| Council slot | `"council"` in `TRANSITIONS` in `factory/bin/job`; `factory/bin/run` approve/council stages | Present when `config.json` has `council`; `run` passes it straight to needs-human (`RM-041`). |
| Event log | `log_event` in `factory/bin/job` | One append-only row per stage change in `jobs/events.jsonl` with risk, `always_stop`, gate, reviews, decision, `policy_id`, `hsf`. |
| Policy revisions | `proc.record_policy`, `proc.POLICY_REVISIONS` | Appends a row to `policy-revisions.jsonl` whenever the central or project `config.json` changes; the policy id is carried on every event row. The factory reads, never edits. |
| Project `policy.md` | `proc.project_policy`, `proc.round_policy` | `RM-060` slice 1: reviewers read a per-round copy of `projects/<project>/policy.md`, hash recorded. |
| Evidence bundle | `factory/bin/evidence.py`; `write_evidence` in `factory/bin/job` | `RM-091` slice 1: HMAC-signed hash chain binding commit, acceptance criteria, gate, reviews, usage and policy ids. `evidence.verify` checks chain, digest and signature. The key is outside `work/`; with the local runner, agent stages could read it (module docstring). |
| Grading | `factory/bin/grade` | `RM-063` slice 1: for each merging to merged row at least 14 days old, writes one row to `jobs/grading.jsonl`: `reverted`, `hot-fixed` or `clean`, with the verdict and rule the merge was made under. Report only. A failed or full-page GitHub search writes no row. |
| Trusted logins | `trusted_logins` in `factory/bin/policy`; `cmd_pr_feedback` in `factory/bin/job` | The operator (the `gh` login) plus `trusted_logins`; nobody else's PR comments or rules act. |
| Containers and credentials | `deploy/compose.yaml`, `factory/bin/launcher` | `control` holds `GH_TOKEN` and `CLAUDE_CODE_OAUTH_TOKEN`. `egress-model` holds the OAuth token for agent stages. Job containers get neither; the launcher mounts only per-job subpaths of the work volume (worktree, `in`, `out`, sessions, checks, cache). The launcher mounts `factory-home` read-only. |

What does not exist: any measurement of L1 to L4, an operator grant, an allowance, wiring of `merge.ceiling` or `merge.daily_cap`, FullAuto selection, a judge, or a post-merge watch.

## 5. Design

### 5.1 The ladder

Levels are per project. L0 is new: it names today's default.

| Level | What runs without the operator | Earned by (from the build plan) | Data source |
|---|---|---|---|
| L0 | Nothing merges unattended; every job stops for a person | Default | — |
| L1 | Issue to approved PR; operator merges | 10 real jobs including at least 1 seeded gate failure, 1 `CHANGES` round, 1 escalation; cycle time, cost, operator edits, 14-day reverts and escalation cause logged | `events.jsonl`, `grading.jsonl`, `seeded.jsonl` (new) |
| L2 | As L1, with measured independent verification | 20 jobs where the operator recorded a decision before reading reviewer verdicts; at least 10 issues found in total; reviewers missed fewer than 1 in 10 | `operator-reviews.jsonl` (new) |
| L3 | Unattended merge for the LOW risk tier | 20 jobs where the Shadow Dev Council matched the operator's decision, then 20 LOW-tier merges with zero escapes, plus 1 rehearsed rollback | `council-shadow.jsonl` (`RM-066`), `grading.jsonl`, `rollback-rehearsals.jsonl` (`RM-071`) |
| L4 | Signal to deploy for the LOW tier | L3 sustained 4 weeks with Kaizen feeding the queue | `allowance.jsonl`, Kaizen record (`RM-068`) |

L1 and L2 grant no merge power. They exist so the operator and the dashboard can see progress, and because L3 requires them. Only L3 and above let `merge_authority` (section 5.4) return "may merge unattended".

"Real jobs" excludes jobs on demonstrator projects. The operator marks a project as a demonstrator with `"autonomy": {"counts": false}` in its `config.json`; a missing key counts as real. Open question Q1.

The second half of L3 ("then 20 LOW-tier merges with zero escapes") cannot happen while unattended merge requires L3. Section 5.6 resolves this with a probation allowance: the operator grants L3, and the allowance starts at `L3-probation`, which merges LOW-tier jobs unattended with `daily_cap` forced to 1 until 20 graded clean merges exist.

### 5.2 State files

Authored files are written by a person; the factory reads them and never writes them. Computed files are written only by the scripts named, and are rebuilt from append-only logs.

| File | Kind | Writer | Readers |
|---|---|---|---|
| `$FACTORY_HOME/config.json`, `merge.max_level`, `merge.max_daily_cap` | Authored, central | Operator | `proc` |
| `$FACTORY_HOME/projects/<p>/config.json`, `merge` block | Authored, project | Operator | `proc`, `job`, `run` |
| `$FACTORY_HOME/projects/<p>/policy.md` | Authored | Operator | reviewers, judge |
| `work/<p>/jobs/events.jsonl` | Append-only | `job` (`log_event`) | everything below |
| `work/<p>/jobs/grading.jsonl` | Append-only | `grade` | `autonomy`, allowance |
| `work/<p>/jobs/seeded.jsonl` | Append-only | `factory seed` (new, operator command) | `autonomy` |
| `work/<p>/jobs/operator-reviews.jsonl` | Append-only | `factory job <p> verdict` (new, operator command) | `autonomy` |
| `work/<p>/jobs/council-shadow.jsonl` | Append-only | `RM-066` council stage | `autonomy` |
| `work/<p>/jobs/rollback-rehearsals.jsonl` | Append-only | `RM-071` | `autonomy` |
| `work/<p>/jobs/allowance.jsonl` | Append-only | `factory/bin/allowance` (new) and operator `ack` | `merge_authority` |
| `work/<p>/jobs/autonomy-hold.json` | Computed | post-merge watch (new) | `merge_authority` |
| `work/<p>/jobs/autonomy.status.json` | Computed view | `factory autonomy <p>` (new) | dashboard only |

`jobs/` is never mounted into a job container (the launcher mounts per-job subpaths only), so no agent stage can write these files when `runner` is `docker`.

#### Project `merge` block (RM-059)

```json
"merge": {
  "mode": "supervised",
  "level": "L0",
  "ceiling": "LOW",
  "daily_cap": 0,
  "promote_after": 20
}
```

| Key | Values | Meaning |
|---|---|---|
| `mode` | `supervised`, `unattended`, `full_auto` | `supervised`: nothing merges unattended. `unattended`: an approved job may merge unattended if `merge_authority` allows. `full_auto`: as `unattended`, and contested cases go to the judge (5.7) instead of a person. |
| `level` | `L0` to `L4` | The operator's grant: the most this project may use. Must be at or below central `merge.max_level`. Missing means `L0`. |
| `ceiling` | `LOW`, `MEDIUM`, `HIGH` | Highest risk tier that may merge unattended. Validated as today; `merge_authority` treats any value above `LOW` as `LOW` until a separate policy PR (Q3). |
| `daily_cap` | 0 to 100 | Most unattended merges per UTC day. Must be at or below central `merge.max_daily_cap`. 0 means none. |
| `promote_after` | 5 to 100 | Consecutive graded clean unattended merges before the allowance climbs one step. Default 20. |

Central `merge` block: `{"max_level": "L0", "max_daily_cap": 0}`. Missing means `L0` and 0. A project value above the central one is invalid and refuses the run, as `proc.run_limits_problem` does for budgets.

`unattended_merge` stays for compatibility and keeps its current meaning: it must still be `true`. After slice 4 it is one more input that can only say no. Removing it is a later migration (Q2).

#### `allowance.jsonl` row

```json
{"at": "2026-12-06T02:00:00Z", "kind": "drop", "from": "L3", "to": "L2",
 "because": {"source": "grading", "pr": 123, "grade": "reverted", "by": [130]},
 "who": "engine", "policy_id": "abc123def456.0123456789ab"}
```

`kind` is one of `start` (operator raised the grant; allowance starts at `L3-probation`), `drop`, `promote`, `ack` (operator records the root cause of an escape; required before any later `promote`), `hold` and `release` (post-merge watch). The current allowance is the fold of the rows in order; an unparseable row makes the allowance `L0` and is reported (fail closed).

#### `operator-reviews.jsonl` row (L2)

```json
{"at": "...", "job": "42-add-x", "pr": 77, "commit": "<sha>", "decision": "merge", "issues": 2,
 "verdicts_posted_at": null, "who": "<operator login>"}
```

Written by `factory job <p> verdict <id> merge|changes --issues N`. The command refuses when the PR already carries the factory's evidence comment for that round, because `post_evidence` posts reviewer verdicts on the PR (`verdicts_posted_at` records when the engine posted them, filled in afterwards). This can only show the operator recorded first; it cannot prove the operator did not look in the job folder. Q4.

#### `autonomy.status.json`

```json
{"version": 1, "project": "<p>", "computed_at": "...", "policy_id": "...",
 "earned": "L1",
 "levels": {"L1": {"met": true, "criteria": [
   {"id": "real-jobs", "need": 10, "have": 12, "evidence": ["42-add-x", "..."]},
   {"id": "seeded-gate-failure", "need": 1, "have": 1, "evidence": ["45-seed"]}]},
   "L2": {"met": false, "criteria": [{"id": "blind-reviews", "need": 20, "have": 3, "evidence": ["..."]}]}},
 "inputs": {"events.jsonl": "<sha256>", "grading.jsonl": "<sha256>"}}
```

This file is a view. `merge_authority` never reads it; it recomputes the earned level from the logs in-process, so a stale or edited view cannot grant anything.

#### New `events.jsonl` fields

Every row from approve onwards gains `"authority"`: `{"mode", "grant", "earned", "allowance", "effective", "unattended": bool, "reasons": [..]}`. `reasons` lists every check that said no, or is empty when the merge was unattended. `grade` already copies verdict and rule fields into `grading.jsonl`; it adds `authority.unattended` so the allowance counts only unattended merges.

### 5.3 Evidence required before any unattended merge

`proc.unattended_evidence(facts)` returns the list of missing items; an empty list is the only pass. `facts` is assembled by `factory/bin/job` at the approve to merging transition, and again in `merge_alone` after the merge gate, from files the engine owns.

| # | Evidence | Source today |
|---|---|---|
| E1 | `decision.md` first line is exactly `APPROVE`, written after this round's reviews | `first_line`, `decided_this_round` |
| E2 | Every reviewer verdict is `PASS` and each review's `COMMIT` header equals the reviewed head | `job["reviews"]`, `review-<r>.md` headers |
| E3 | The round's gate is `PASS` on the reviewed head | `checks.md` `GATE`, `COMMIT` |
| E4 | The merge gate passed on the exact commit GitHub will merge | `merge-checks.md` `COMMIT` equals tip (already in `merge_alone`) |
| E5 | `evidence-bundle.json` exists, `evidence.verify` returns None, and its `commit` entry equals the reviewed head | `factory/bin/evidence.py`, `write_evidence` |
| E6 | `runner` is `docker` | `proc.runner()`; the evidence key is readable by local agent stages |
| E7 | `risk_floor` of the changed files is `low` and the intake risk is `low` | `risk_floor`, `job["intake"]["risk"]` |
| E8 | `always_stop(job)` is empty, re-checked after the CI wait | `always_stop` (already in `merge_alone`) |
| E9 | Required CI passed on the head (`wait_for_ci` returned no failure) | `wait_for_ci` |
| E10 | The job is not `held`, the base is not red, and no stop-the-line record names its checks | `job["held"]`, `held_by_red_base`, `stopped-checks.json` |
| E11 | Unseen holdouts ran and passed, once `RM-070` holdouts are on for the project | `proc.holdouts_on`, gate output |
| E12 | Builder lab differs from every verifier lab and the holdout lab, once `RM-089` exists | usage rows; until then this item is "not available", which fails |

E12 failing until `RM-089` exists means no unattended merge is possible before Phase 2 assurance lands. That matches the build plan's "Known limits" paragraph and is intended.

### 5.4 Merge authority

One pure function decides, so every caller gets the same answer:

```python
def merge_authority(central, config, logs, job_facts, today):
    """(True, []) only when every input allows an unattended merge of this job now; otherwise (False, reasons).
    Never raises on bad input: an unreadable or invalid input is a reason."""
```

It returns false, with a reason for each, when any of these hold:

1. `proc.unattended_merge(config)` is false (existing switch).
2. `merge.mode` is `supervised`, or the profile or central `merge` block is invalid.
3. `effective = min(grant, central max_level, earned, allowance)` is below L3. Any input that cannot be computed is L0.
4. `autonomy-hold.json` exists (post-merge watch tripped).
5. Today's count of `authority.unattended: true` merged rows in `events.jsonl` is at or above `daily_cap` (or 1 while the allowance is `L3-probation`).
6. `unattended_evidence(job_facts)` is not empty.

Callers: `advance` in `factory/bin/job` (approve to merging, replacing the `unattended` require), `run`'s approve stage (replacing its `proc.unattended_merge` call), and `merge_alone` immediately before `merge_when_allowed`, because grants, holds and allowance can change during the CI wait. When it says no at that last point the job goes to needs-human with the reasons, as the existing always-stop re-check does.

### 5.5 Always-stop rules

These send a job to a person, or keep it from merging, in every mode and at every level. `merge_authority` cannot reach `True` while any holds, and no model verdict is consulted first. Rules 1 to 9 exist today; 10 to 13 are added by this design.

1. The `human-merge` label (`always_stop`).
2. A `sensitive_paths` change (`always_stop`).
3. A risk tier 2 change, or an invalid `risk_tiers` block (`always_stop`).
4. A protected path or risk tier 1 change: the gate fails (`gate`).
5. A failed gate or merge gate (`merge_alone`).
6. Failed required CI on the head (`wait_for_ci`).
7. The round cap: `round >= round_limit` sends the job to needs-human (`advance`, review stage).
8. Budget, turn, timeout and quota caps (`run`, `RM-033`, `RM-050`, `RM-101`).
9. A held job, a red base, a stopped line, or the `stop` file (`job`, `run`).
10. A missing or failing evidence bundle (E5).
11. The local runner (E6).
12. Any authority input missing, unreadable or invalid (5.4).
13. An active `autonomy-hold.json`.

The judge (5.7) runs only after rules 1 to 13 have been checked and none hold. A judge `MERGE` is followed by a fresh `merge_authority` call, so the judge cannot merge what the scripts refuse.

### 5.6 Allowance (RM-063, RM-064)

`factory/bin/allowance` runs after `grade` in each `factory run` and folds new grading rows:

- A `reverted` or `hot-fixed` grade on an unattended merge appends `drop` by one level at once (L3 to L2 removes unattended merge). This also covers the build plan's "any escape on an unattended merge drops that project one autonomy level".
- After a drop, no `promote` row is written until an operator `ack` row names the escape PR and a root cause (`factory allowance <p> ack <pr> --root-cause "..."`, run by a person in `control`).
- After `promote_after` consecutive `clean` grades on unattended merges since the last `start`, `drop` or `promote`, it appends `promote` by one step, never above `min(grant, central max_level, earned)`. `L3-probation` to `L3` is the first promotion.
- A grade can only add rows. A missing grade (a failed GitHub search) adds nothing, so the streak waits; it never counts as clean.

Known limit: grading sees only escapes that a later PR cites as a revert or a fix. An escape fixed without citing the PR is missed, and the streak can grow on it. The post-merge watch narrows this for CI-visible failures only.

### 5.7 FullAuto (RM-058, RM-061)

FullAuto changes one thing: where a job goes when the approver says `ESCALATE` or a reviewer wants `CHANGES` in the last round without an always-stop. In `supervised` and `unattended` modes it goes to a person. In FullAuto it goes to the judge in the `council` slot.

Selection. FullAuto is active for a job when the project grant is at least L3 and one of these holds:

- project `merge.mode` is `full_auto` (authored by the operator in `$FACTORY_HOME`);
- `factory run <p> --full-auto` started the current run (recorded on every event row of that run);
- the issue carries the `full-auto` label and the GitHub timeline shows the label was added by the operator or a `trusted_logins` member. The engine reads the `labeled` event's actor with the `GH_TOKEN` in `control`. Any other actor, or a timeline the engine cannot read, means not selected.

None of these is an agent action: agent stages hold no GitHub token and cannot write `config.json`. The `--full-auto` flag can be typed by anyone with a shell in `control`, which includes an operator's assistant session; Q5 asks whether to require the label or config only.

Judge contract. The judge is an agent stage (`.claude/agents/judge.md`) with read-only inputs: spec, diff, reviews, gate output and the round's `policy.md` copy. It writes `judge.md` whose first line is exactly one of:

- `MERGE` — `run` calls `merge_authority`; if it says no, the job goes to needs-human with its reasons.
- `REWRITE` — allowed only when `round < round_limit`; `run` writes the judge's findings as feedback and starts the next round. At the cap it is treated as `DECLINE`.
- `DECLINE` — needs-human.

Any other first line, a missing file, a stage failure or a timeout is `DECLINE`. Each verdict is an event row with the policy rule the judge cited. Until `RM-089` gives a judge from a different lab than the builder, the judge runs in shadow: it writes `judge.md` and its event row, and the job goes to needs-human regardless.

### 5.8 Post-merge watch (RM-062)

After `merged`, `factory run` checks the base branch's CI on the merge commit for each unattended merge from the last 24 hours (and, once `RM-071` exists, the deploy health check). On a failed required check:

1. write `autonomy-hold.json` (`{"at", "pr", "commit", "check", "link"}`) and append a `hold` row to `allowance.jsonl`;
2. open a revert PR from `control` with the `human-merge` label, citing the PR (so grading counts it as `reverted`);
3. notify the operator.

The engine does not merge the revert itself: an unattended merge of unreviewed output would break hard rule 1 (Q6). The hold stays until the operator runs `factory allowance <p> release`, which appends `release`. CI the engine cannot read counts as not green and keeps the watch pending; after 24 hours without an answer it trips the hold.

### 5.9 Failure modes

| Failure | Result |
|---|---|
| A log line in `events.jsonl`, `grading.jsonl` or `allowance.jsonl` does not parse | The input it feeds is L0; the run reports the file and line |
| `config.json` `merge` block invalid, or above the central cap | Run refused, as `profile_problem` does today |
| Evidence key missing or bundle tampered | E5 fails; needs-human |
| GitHub call fails while reading labels, timeline or CI | Not selected / not green; needs-human or watch pending |
| Grant raised and lowered during a job's CI wait | The last `merge_authority` call in `merge_alone` uses the config at that moment |
| Two runs merge at once | Already serialised by `jobs/merge.lock`; the daily cap count is read under that lock |
| Judge output malformed | `DECLINE` |
| Clock skew on the daily cap | UTC from the host clock; at worst one extra or one fewer merge on a day boundary (Q7) |
| A policy revision row is missing for the current `policy_id` | `record_policy` writes it before any event; if writing fails the job command fails and the job stays in its stage |

## 6. Security and trust boundaries

| Container | Holds | Can write autonomy state |
|---|---|---|
| `control` | `GH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`, the factory home, the evidence key | Yes: engine scripts and operator commands run here |
| `launcher` | Docker socket; `factory-home` read-only | No |
| `egress`, `egress-jobs` | Allowlists | No |
| `egress-model` | `CLAUDE_CODE_OAUTH_TOKEN`, quota volume | No |
| Job containers | Placeholder model token; per-job worktree, `in`, `out`, sessions, checks, cache | No: `jobs/`, `config.json`, `policy.md` and the evidence key are not mounted |

Untrusted inputs and how each is contained:

- Issue title and body: read by intake and spec agents only. They cannot select FullAuto; only a label added by a trusted actor can, checked by the engine.
- Labels: anyone with triage rights can add `full-auto`. The timeline actor check (5.7) is what makes it a person's choice. `human-merge` added by anyone tightens, so no actor check is needed there.
- PR comments and reviews: acted on only from the operator and `trusted_logins` (`cmd_pr_feedback`, `factory/bin/policy`).
- Agent outputs (`decision.md`, `review-*.md`, `judge.md`): parsed by first line only, against a fixed set; anything else is the safe outcome.
- Branch content: cannot change `checks.sh`, path rules or policy, which live in `$FACTORY_HOME` (CONTEXT.md, "How it runs").
- Grading search results: another PR titled "Revert..." that cites a factory PR marks it `reverted`. A forged result can only tighten. Hiding an escape needs the escape to go uncited, which is the known limit in 5.6.

Remaining trust: whoever has a shell in `control` can edit `config.json` and raise a grant. Every such change is a row in `policy-revisions.jsonl` with its hash and is carried as `policy_id` on every later event, so it is visible, not prevented. Hard rule 7 is held by the agent stages having no path to these files, not by the files being immutable.

## 7. How the operator stays in control

- Default is L0 everywhere. Nothing in this design changes behaviour for a project whose `config.json` has no `merge.level`.
- Raising autonomy is two edits by a person: central `merge.max_level` and the project's `merge.level`. Lowering is one edit, and takes effect at the next `merge_authority` call, including mid-merge.
- `merge.mode: "supervised"` or `merge.level: "L0"` stops all unattended merges at once. The existing `stop` file stops the run.
- `factory autonomy <p>` prints each level's criteria, counts and the job ids behind them, so the operator can audit the evidence before opting in.
- Every unattended merge and every refusal is an event row with reasons; the dashboard can show them from `events.jsonl` without new state.
- The factory never raises its own allowance above the grant, never writes `config.json` or `policy.md`, and never merges a revert.

## 8. Slice plan

Each slice is one stacked PR on the previous, within about 5 files and 150 changed lines, and updates `reference/config.md`, `CHANGELOG.md` and the build plan status column where behaviour changes. Each test is a plain `test_*` function run by `bash scripts/test.sh`, with stand-ins for `gh` and `claude`.

| # | Slice | RM | Files (approx.) | Acceptance criteria | Proving test |
|---|---|---|---|---|---|
| 1 | Evidence checklist E1 to E10 as `proc.unattended_evidence`, called where `unattended` is required today | RM-021 | `factory/bin/proc.py`, `factory/bin/job`, `factory/test_unattended_evidence.py`, `reference/config.md` | With `unattended_merge: true`, a job whose bundle fails `evidence.verify`, whose bundle commit differs from head, whose risk is not `low`, or that ran on the local runner goes to needs-human with the missing item named; a job with every item merges as before | `test_unattended_evidence.py`: one case per item, each fails before the change (merges) and passes after (needs-human) |
| 2 | Wire `merge.daily_cap` and `merge.ceiling` (LOW only); add `authority` to event rows | RM-059 | `factory/bin/proc.py`, `factory/bin/job`, `factory/bin/run`, `factory/test_run.py`, `reference/config.md` | With `daily_cap: 1`, the second unattended merge in a UTC day goes to needs-human naming the cap; `ceiling` above `LOW` behaves as `LOW`; every approve-onwards row has `authority` | `test_run.py`: two approved LOW jobs, cap 1, second stops; event rows carry `authority.unattended` |
| 3 | `factory autonomy <p>`: computes L1 and L2 criteria from logs, writes `autonomy.status.json`; `factory seed` and `factory job <p> verdict` append their logs | RM-021 | `factory/bin/autonomy` (new), `factory/bin/factory`, `factory/bin/job`, `factory/test_autonomy.py` | Earned level matches fixture logs; a corrupt line makes earned `L0` and is named; nothing reads the status file at merge time | `test_autonomy.py`: fixtures for 9 and 10 jobs, missing seeded failure, corrupt row |
| 4 | Operator grant: central `merge.max_level`/`max_daily_cap`, project `merge.level`/`promote_after`; `merge_authority` with effective level; L3 needs `RM-066` and `RM-071` records, so it reports "not earned" until they exist | RM-059, RM-021 | `factory/bin/proc.py`, `factory/bin/job`, `factory/bin/run`, `factory/test_merge_authority.py`, `reference/config.md` | A project level above central is refused; effective below L3 means needs-human with reasons; any unreadable input is L0 | `test_merge_authority.py`: table of grant/earned/allowance/central combinations against expected result |
| 5 | Allowance: `factory/bin/allowance` folds grading into `allowance.jsonl`; drop on escape, `ack`, promote after streak, probation cap 1 | RM-063, RM-064 | `factory/bin/allowance` (new), `factory/bin/grade`, `factory/bin/run`, `factory/test_allowance.py` | A `reverted` unattended merge drops one level at once; no promote before `ack`; promote only after `promote_after` clean grades and never above the grant | `test_allowance.py`: sequences of grade rows against expected fold |
| 6 | Post-merge watch: base CI on merge commit, `autonomy-hold.json`, revert PR with `human-merge`, `release` command | RM-062 | `factory/bin/run`, `factory/bin/job`, `factory/bin/allowance`, `factory/test_postmerge_watch.py` | A red base check after an unattended merge writes the hold, opens one revert PR and blocks the next unattended merge; unreadable CI after 24 hours trips the hold; `release` clears it | `test_postmerge_watch.py` with a `gh` stand-in returning red, green and error |
| 7 | FullAuto selection: accept `merge.mode: "full_auto"` only with grant at least L3; `--full-auto` flag; `full-auto` label with timeline actor check | RM-058 | `factory/bin/proc.py`, `factory/bin/run`, `factory/bin/job`, `factory/test_full_auto_select.py`, `reference/config.md` | A label added by an untrusted actor, or an unreadable timeline, does not select; `full_auto` with grant below L3 is refused; selection is recorded on event rows | `test_full_auto_select.py` with timeline fixtures |
| 8 | Judge in shadow: `judge` stage in the `council` slot, fixed first-line contract, round cap respected, verdict logged, job still goes to needs-human | RM-061, RM-060 | `.claude/agents/judge.md` (new), `factory/bin/run`, `factory/bin/job`, `factory/test_run.py` | `MERGE`, `REWRITE`, `DECLINE` and malformed output each log the right event; nothing merges or rewrites while in shadow | `test_run.py` with a `claude` stand-in writing each verdict |

A ninth slice, after `RM-089`, turns the judge from shadow to active behind the selection of slice 7, and is out of this plan.

## 9. Open questions for the operator

1. **Real jobs.** Is `"autonomy": {"counts": false}` in project `config.json` the right way to exclude demonstrator projects from L1 to L4 counts, or should exclusion be central?
2. **Existing `unattended_merge: true`.** Slice 4 makes unattended merge need L3, which no project has earned. Any project relying on `unattended_merge: true` today would stop merging unattended. Accept that (recommended, matches hard rule 7), or keep a named, time-limited operator override?
3. **Ceiling above LOW.** The build plan limits L3 and L4 to the LOW tier. Should `merge.ceiling` values `MEDIUM` and `HIGH` be refused outright instead of treated as `LOW`?
4. **Blind operator review for L2.** The verdict command can show the operator recorded a decision before the engine posted verdicts on the PR, not that the operator did not read the job folder. Is self-attestation acceptable, or should `post_evidence` hold verdicts back until the operator records a decision when L2 measurement is on?
5. **`--full-auto` flag.** Anyone with a shell in `control`, including an assistant session, can pass it. Drop the flag and allow only the config key and the trusted label?
6. **Automatic revert.** Should the post-merge watch ever merge its own revert PR unattended (for example only when the revert is a clean `git revert` and base CI passes on it), or does the operator always merge reverts?
7. **Daily cap clock.** UTC day, or the project's schedule window (`RM-015`) as the counting period?
8. **Probation.** Is a daily cap of 1 during `L3-probation` right, and should probation end after `promote_after` clean grades or a fixed 20?
9. **Subscription terms.** The build plan's open question on unattended headless runs under flat-rate subscriptions still gates FullAuto. Should slice 7 refuse `full_auto` until that question is closed in the build plan?
