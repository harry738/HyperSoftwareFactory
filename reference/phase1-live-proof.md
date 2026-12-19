# Phase 1 live proof: the operator's runbook

How to stage and record the runs that close Phase 1 (`RM-001`, `RM-032`, `RM-023`).

Phase 1 exits when ten supervised real-project jobs have run end to end from isolated Docker containers, among them a seeded gate failure, a `CHANGES` round, a policy escalation, a runaway-stage kill and restart recovery, and when `factory roadmap <project> streak` reports 20 clean run syncs in a row ([build plan](build-plan.md#phase-1--zero-trust-kernel--first-live-proof)). Four of the ten jobs are done, each a clean single-round `APPROVE`.

Only the operator runs these. The factory never stages a scenario, edits its own limits or counts a run toward this proof. Each scenario below says what to change, the commands, what the engine should do and what to keep as evidence. Most of this behaviour is tested with stand-ins for `gh` and `claude` only (`factory/test_run.py`, `factory/test_recovery.py`); these runs are what prove it on a live repo.

To rehearse first, `factory test-drive --demo` shows a gate failure, a `CHANGES` round and a protected-path stop on stand-ins ([running-the-central-factory.md](running-the-central-factory.md#the-test-drive-demo)). Demo jobs do not count.

## Conventions

Commands run from this repo's root on the host, as in [deploy/README.md](../deploy/README.md), with `alias dc='docker compose -f deploy/compose.yaml'`. `<project>` is the onboarded project's name and `<issue>` an issue number. Paths such as `factory-home/work/<project>/...` are inside `control`, as the deploy README writes them.

`factory` passes only `status` through to `job`. Call `job` directly in `control`; `FACTORY_HOME` is set in the image:

```sh
dc exec -e GH_TOKEN -e FACTORY_PROJECT=<project> control python /opt/factory/factory/bin/job <command> ...
```

The records each scenario names:

| File | In `control` | What it holds |
|---|---|---|
| `events.jsonl` | `factory-home/work/<project>/jobs/events.jsonl` | One file for the whole project. One row per stage change, with `job`, `from`, `to`, `round`, `stopped_in`, `always_stop`, `decision`, `cost_usd` and `minutes`. Other rows carry a `type` (`claim-recovered`, `claim-reclaimed`, `ci-rerun` and others) or an `approval` |
| `usage.jsonl` | `factory-home/work/<project>/jobs/<job-id>/usage.jsonl` | One row per stage attempt, with `agent`, `round`, `ok`, `how`, `class`, `cost_usd`, `estimated`, `seconds`, `run` and `at` |
| `job.json` | `factory-home/work/<project>/jobs/<job-id>/job.json` | The job's state: `stage`, `round`, `round_limit`, `stopped_in`, `retried`, `always_stop`, `gate`, `reviews`, `pr` |
| round files | `factory-home/work/<project>/jobs/<job-id>/round-<n>/` | `checks.md` (first lines `GATE:`, `COMMIT:`, `CHECKS_SHA256:`), `checks.log`, `review-<lens>.md` (first line `VERDICT:`) |

Read them with `dc exec control tail -n 20 <path>` or `dc exec control cat <path>`. Copy what you keep as evidence to a private place, such as a comment on the job's issue or `$FACTORY_HOME`, never into this repo.

`$PRIVATE` below is a folder of yours outside this repo, for the copies of files you change. Use `dc exec -T` when you redirect a file out of `control`, so no terminal changes its line endings.

## Before every run

1. The engine and its isolation:

   ```sh
   dc exec control factory --version                       # record the build identity
   dc exec control cat factory-home/config.json            # "runner": "docker"
   dc exec control python /opt/factory/deploy/verify.py    # exit 0
   dc exec -e GH_TOKEN control factory check <project>     # every row ok
   ```

2. The project stays supervised: `unattended_merge` is `false` (the template's default) in `factory-home/projects/<project>/config.json`, so every job ends with a person.
3. Run one job at a time, by hand. Take the project out of `FACTORY_LOOP_PROJECTS` in `deploy/.env` and recreate `control` with `dc up -d --force-recreate control`, so no loop holds the run lock. A plain `dc restart control` keeps the old environment and the loop starts again. Check with `dc exec control printenv FACTORY_LOOP_PROJECTS`: the project must not be in it. Do not park the loop with the stop file instead: while `work/<project>/stop` exists, the gate cancels every `checks.sh` run, including a hand run's.
4. Pick a low-risk issue: a small change on `risk_paths.low` paths (docs, by default), with a short acceptance list. Label it with the queue label (`factory` by default).
5. Start the run and keep its output:

   ```sh
   dc exec -e GH_TOKEN control factory run <project> <issue>
   dc exec control factory status <project>
   ```

Before the job's first stage in a run, `run` starts `verify.py job` (isolation checks 1 to 7) in a job container with the builder's mounts. Expect `isolation: <job-id>'s job container passed its checks` in the output and a `## <date> UTC: checks passed` heading appended to the job folder's `isolation.md`. A failing check prints its `FAIL` lines and stops the run before any stage: that run does not count, so fix the cause and run again.

## Scenario: seeded gate failure

The gate fails in round 1, the job goes back to the builder, and round 2 passes.

The factory has no switch for this. The seed is your own temporary edit to the project's `checks.sh` in the factory home. The gate's own runs set `FACTORY_GATE=1`; the builder's runs of `/checks/checks.sh` do not. So this seed fails only the gate:

1. Keep a copy of the current file outside this repo:

   ```sh
   dc exec -T control cat factory-home/projects/<project>/checks.sh > "$PRIVATE/checks.before.sh"
   ```

2. Add these lines straight after the shebang line, save with LF endings, and write it back:

   ```sh
   # seeded gate failure (Phase 1 live proof); remove after round 1
   if [ "${FACTORY_GATE:-}" = 1 ]; then echo "seeded gate failure"; exit 1; fi
   ```

   ```sh
   dc exec -T control sh -c 'cat > factory-home/projects/<project>/checks.sh' < "$PRIVATE/checks.seeded.sh"
   ```

3. Run the issue. When `round-1/checks.md` exists and starts with `GATE: FAIL`, write the copy back at once:

   ```sh
   dc exec control cat factory-home/work/<project>/jobs/<job-id>/round-1/checks.md
   dc exec -T control sh -c 'cat > factory-home/projects/<project>/checks.sh' < "$PRIVATE/checks.before.sh"
   ```

What the engine does: the gate runs `checks.sh`, sees it fail, runs it once more (a fail then a pass would be a flake), and fails the round. The job moves from `gate` to `build` with `round` 2, and the builder is told to read `round-1/checks.md` and `checks.log`. Each gate run reads `checks.sh` again, so round 2's gate runs the restored file.

The builder's job container mounts the project's `checks.sh` read-only, so the round 2 builder may read the seed if it started before you removed it. It cannot change it. If it writes `STATUS: BLOCKED`, the job goes to `needs-human`. Tell it the seed is gone, run the issue again, and record that path too:

```sh
echo "The gate failure was seeded by the operator and is removed. Check again." | \
  dc exec -T -e GH_TOKEN -e FACTORY_PROJECT=<project> control python /opt/factory/factory/bin/job feedback <issue>
```

Expect:

- `events.jsonl`: `build` → `gate` (round 1), `gate` → `build` (round 2), `build` → `gate` (round 2), `gate` → `review` (round 2).
- `round-1/checks.md`: `GATE: FAIL`; `round-1/checks.log` holds `seeded gate failure`. `round-2/checks.md`: `GATE: PASS`. The two `CHECKS_SHA256` lines differ, since the gate hashed two different files.
- `usage.jsonl`: `builder` rows for round 1 and round 2.
- `job.json` at the end: `round` 2, `stage` `needs-human`, with the approver's decision in `decision.md`.

Evidence: both `checks.md` headers and the event rows.

## Scenario: CHANGES round

A reviewer returns `VERDICT: CHANGES` in round 1, the builder addresses it, and round 2 passes.

No switch forces a reviewer's verdict, and none should. Two ways raise the odds:

- Pick an issue with a requirement that is easy to miss and that a reviewer can check from the diff.
- Add a plain rule to the project's `policy.md` (`factory-home/projects/<project>/policy.md`, beside `config.json`) that reviewers cite. Add or change it only between jobs: a `policy.md` that changes mid-round makes the engine drop that round's verdicts.

If round 1 passes, the job is still one of the ten, as a clean run. Record it and try another issue.

A `/factory` PR comment from a trusted login also starts a round, from `needs-human` back to `build` ([running-the-central-factory.md](running-the-central-factory.md#asking-for-another-round-from-the-pull-request)). That round is a person's feedback, not a reviewer's `CHANGES`. Record it as such, not as this scenario.

Expect:

- `round-1/review-<lens>.md`: first line `VERDICT: CHANGES`.
- `events.jsonl`: `review` → `build` (round 2), then `build` → `gate`, `gate` → `review` and `review` → `approve` in round 2.
- `usage.jsonl`: `reviewer-<lens>` and `builder` rows with `round` 1 and 2.
- `job.json` at the end: `round` 2, `reviews` all `PASS`, `stage` `needs-human` after the approver.

After three rounds (`max_rounds`) with `CHANGES` still open, the job goes to `needs-human` with "Review rounds exhausted". That is not this scenario either; record it as a run.

Evidence: the round 1 review file, its round 2 counterpart, and the event rows.

## Scenario: policy escalation

A job whose reviews all pass still goes to a person because a scripted always-stop rule applies. No approver is asked.

The lowest-risk way is the `human-merge` label (`labels.human_merge` in `config.json`). Add it to the issue with the queue label before the run. `factory check`'s `labels` row confirms the label exists on the repo.

Other rules that stop a job the same way, if you want one of those instead:

- A changed file matching a `risk_tiers` `"2"` pattern or `sensitive_paths` in the project's `config.json`. For a docs issue, a tier 2 pattern for the one file the issue changes works. Put the config back after the job.
- Not this scenario: a changed file matching `protected_paths` or a tier `"1"` pattern fails the gate in every round, and the job goes to a person only after its last round. That spends three builds.

What the engine does: when the job moves to `approve`, `job` computes the always-stop reasons. With any reason, `run` moves the job to `needs-human` without starting the approver, writes `ESCALATE` in `decision.md` and comments on the PR that an always-stop rule applies.

Expect:

- `job.json`: `always_stop` is ``["the issue is labelled `human-merge`"]`` (or the path reason), `stage` `needs-human`.
- `events.jsonl`: `review` → `approve`, then `approve` → `needs-human` with `always_stop` set and `decision` `ESCALATE`.
- `usage.jsonl`: no `approver` row.
- The PR: a `### Factory: needs a human` comment listing the rule.

Evidence: the `job.json` field, the last event row and the PR comment.

## Scenario: runaway-stage kill

A stage runs past its time limit; the engine kills it, hands the job to a person, and `job retry` puts it back.

Use `stage_timeout_minutes` in the project's `config.json` (default 60). `stage_stall_minutes` (no output for that long, default 35) works the same way but is harder to provoke. The limit is read when a run starts.

1. Pick the limit. Read the `seconds` of the four done jobs' `usage.jsonl` rows and choose a value below the builder's time but above intake's and the spec writer's.
2. Keep it at 5 minutes or more. The isolation check before the first stage runs under the same limit, and its check 7 alone can take two minutes. Too low a limit fails the isolation check and the run stops before any stage, with `isolation: a check failed ... (timeout)`. The gate's `checks.sh` runs under it too, and a run past it fails with exit 124.
3. Keep a copy of `config.json` outside this repo, lower `stage_timeout_minutes`, write it back, and run the issue:

   ```sh
   dc exec -T control cat factory-home/projects/<project>/config.json > "$PRIVATE/config.before.json"
   dc exec -T control sh -c 'cat > factory-home/projects/<project>/config.json' < "$PRIVATE/config.lowered.json"
   dc exec -e GH_TOKEN control factory run <project> <issue>
   ```

What the engine does: past the limit, `run` kills the stage's process tree, and the launcher kills its job container when the caller hangs up. `job stop` moves the job to `needs-human` with `stopped_in` set to the stage, and the issue or PR gets "The `<agent>` stage ran past its `<n>`-minute limit and was stopped." A builder that already wrote `STATUS: READY` in this build goes to the gate instead; if that happens, record it and try again with a lower limit.

Then put the limit back and retry with an approval:

```sh
dc exec -T control sh -c 'cat > factory-home/projects/<project>/config.json' < "$PRIVATE/config.before.json"
dc exec -e GH_TOKEN -e FACTORY_PROJECT=<project> control python /opt/factory/factory/bin/job retry <issue>
dc exec -e GH_TOKEN -e FACTORY_PROJECT=<project> control python /opt/factory/factory/bin/job retry <issue> <approval>
dc exec -e GH_TOKEN control factory run <project> <issue>
```

The first `job retry` only shows the stage, round, PR, head and spend, and prints the approval for exactly that. The second is refused if any of them changed.

Expect:

- `usage.jsonl`: a row for the killed agent with `how` `timeout`, `class` `timeout` and `ok` false. With no cost reported it is charged its reservation, with `estimated` true.
- `events.jsonl`: `<stage>` → `needs-human` with `stopped_in` set; an `approval` row (`"approval": "retry"`, `"ok": true`); `needs-human` → `<stage>`.
- `job.json`: `stopped_in` while stopped; after the retry, `retried` with the stage, round and head.
- A `policy_id` on later rows that differs from the lowered run's, since each `config.json` change is recorded as a policy revision.

Evidence: the usage row, the two event rows, the PR or issue comment, and `docker ps` showing no job container of the job left running.

The stop file is the other kill, and only for a gate's checks: it never stops an agent stage. While `checks.sh` or `setup.sh` runs in the gate, `dc exec control touch factory-home/work/<project>/stop` makes the gate kill it, say `the stop file ... appeared, so checks.sh was cancelled` and exit 2 with no verdict. The job stays in `gate`, with no stage-change row and no `checks.md` verdict for that run. Remove the file and run again; the gate runs from the start. This is `RM-004`, proved in docker mode on stand-ins; it is optional for Phase 1 and needs a `checks.sh` slow enough to catch.

## Scenario: restart recovery

`control` dies while a stage runs; after the restart the job resumes in the stage it was in.

Restart `control`, not one process. `factory run`'s `run` process starts each stage through a separate launch client. Killing `run` alone leaves that client, and the job container, running, so a recovered run could start the same stage beside it. Restarting `control` ends every process in it; the launcher then sees its caller hang up and kills the job container.

1. Start a run and wait until the job is in a long agent stage, best the builder: `factory status <project>` shows the stage, and `docker ps` shows its job container.
2. Note the claim's owner, then restart `control`:

   ```sh
   dc exec control cat factory-home/work/<project>/jobs/claims/<job-id>.json   # "owner": "run-<pid>-<hex>"
   dc restart control
   docker ps                                                                   # the job container is gone
   ```

3. Wait at least five minutes, the claim's lease, then run the issue again:

   ```sh
   dc exec -e GH_TOKEN control factory run <project> <issue>
   ```

What the engine does: the killed attempt held a budget reservation, so its claim holds until its lease runs out. A run started sooner prints `claim: <job-id> is held by run-<pid>-<hex>; this run leaves it` and does nothing for that job. A run after the lease drops the expired claim at its start, prints `recovery: <job-id> was left in <stage> by run-<pid>-<hex>, whose lease expired; this run resumes it`, and runs that stage again from its start.

Expect:

- `events.jsonl`: a `claim-recovered` row with `job`, `stage`, `expired_owner` (the owner you noted), `expired_at` and the new `owner`. If the claim was taken in `claim()` instead, a `claim-reclaimed` row with `reason` `lease expired` or `owner process gone`. No stage-change row for the kill itself.
- `usage.jsonl`: no row for the killed attempt; the resumed attempt's row has a new `run` value.
- `job.json`: the same `stage` and `round` as before the kill.
- `factory-home/work/<project>/jobs/reservations.json`: the killed attempt's reservation stays and counts against the job and daily budgets until it is older than twice `stage_timeout_minutes` plus ten minutes.

Evidence: the owner before the restart, the `recovery:` line, the event row, and the job's next stages through to `needs-human`.

If the project is listed in `FACTORY_LOOP_PROJECTS`, `control` starts its loop again by itself, and the loop's first run starts at once. That run finds the claim held and leaves the job. The next one, `FACTORY_LOOP_EVERY` seconds later (600 by default, past the lease), recovers it, so the same rows appear without a hand run. `dc logs control` and `work/<project>/loop.log` show both runs.

## Twenty clean roadmap syncs

`RM-023`'s bar is 20 clean syncs in a row, counted by:

```sh
dc exec control factory roadmap <project> streak
```

It prints `streak: <n> of 20 clean run syncs`, then `broken at <time>: <why>` when a line ended the count.

It reads `factory-home/projects/<project>/roadmap.runs.jsonl` and walks back from the last line. Only `run` lines count: the sync each `factory run` (and each loop run) makes before any job when the project has a `roadmap.json`. A line counts when its `outcome` is `ok` and every mismatch count is zero. A `manual` line, written by `factory roadmap <project> sync` or the dashboard's SYNC, neither counts nor breaks the count. Any other line ends it: `invalid` (the validator refused `roadmap.json`), `halted` (a `gh` read was incomplete), `error`, or a line with mismatches.

So the 20 come from 20 runs, not from 20 hand syncs. The hand runs for the scenarios above count when they are clean. To check a sync before a run:

```sh
dc exec control factory roadmap <project> check
dc exec -e GH_TOKEN control factory roadmap <project> sync
```

Fix each mismatch it prints in `roadmap.json` (or on GitHub) before the next run; a run sync with a mismatch sets the count back to zero. Evidence: the `streak` output at 20, and the last 20 `run` lines of `roadmap.runs.jsonl`.

## The ten runs

Fill in one row per supervised job. Rows 5 to 10 must include, among them, each of the five scenarios above. Use the issue number and job id from the private project; this public copy stays blank.

| # | Date | Issue | Scenario | Job id | Result | Evidence |
|---|---|---|---|---|---|---|
| 1 | done | | clean single-round APPROVE | | clean single-round APPROVE | |
| 2 | done | | clean single-round APPROVE | | clean single-round APPROVE | |
| 3 | done | | clean single-round APPROVE | | clean single-round APPROVE | |
| 4 | done | | clean single-round APPROVE | | clean single-round APPROVE | |
| 5 | | | | | | |
| 6 | | | | | | |
| 7 | | | | | | |
| 8 | | | | | | |
| 9 | | | | | | |
| 10 | | | | | | |

For each run also note the cycle time and cost (`minutes` and `cost_usd` on the last event row, or `factory status <project>`), any edit you made by hand, and for an escalation its cause. The build plan's L1 level asks for these.
