# Design spec: durable scheduler (RM-014, with RM-049 and RM-051)

Status: proposed. Docs only; nothing here is built unless the "What exists today" section says so.
Roadmap rows: [RM-014](../build-plan.md#feature-register) (durable scheduler), [RM-049](../build-plan.md#feature-register) (concurrency 2, then 3+), [RM-051](../build-plan.md#feature-register) (scheduled run). Phase 3 exit criterion in the [build plan](../build-plan.md): "Three concurrent jobs run cleanly across two real projects ... with zero state corruption or budget-reservation violations; worker-loss recovery proved."

## 1. Problem

Today the factory works one job at a time per project, inside one `factory run` process, and only while a person or `factory loop` keeps starting runs. The Phase 3 goal needs three jobs running at once across two projects on one Docker host, and it needs a crashed run to be picked up without a person and without two runs ever working the same job.

The pieces that make that safe exist only in part:

- A claim on a job exists (RM-014 slice 1), but its lease is renewed only before each step, so the lease has to be hours long. A run that dies leaves its jobs held for that long.
- Nothing counts how much of the Docker host the running job containers use.
- Two runs in the same project can race on the engine's clone and on job numbering.
- `factory loop` runs one project on an interval and ignores the `schedule.windows` the project config already validates.

## 2. Goals

1. **Atomic claims.** At most one worker works a job at a time, across processes, and a crash never lets two workers hold it.
2. **Leases with a heartbeat.** A live worker keeps its claim for as long as it is working; a dead worker's claim expires within minutes, not hours.
3. **Crash recovery.** After a worker or scheduler crash, the job resumes at the stage recorded in `job.json`. A job that keeps crashing goes to the operator instead of looping.
4. **Host capacity.** The scheduler starts a job only when the CPU and memory limits of its job containers fit in the host budget the operator declared.
5. **Reserved budgets.** Concurrent workers never reserve past a job, daily or quota limit. That holds today within one project; it must keep holding with more workers, and a job that cannot get room is not started.
6. **Three concurrent jobs across two projects** (RM-049), raised in steps: 1 (today), then 2, then 3, each step set by the operator.
7. **Scheduled runs** (RM-051): dispatch only inside a project's `schedule.windows`, and stop cleanly at the end of a window.

## 3. Non-goals

- No change to the stage pipeline, gate, reviewers, approver or merge rules. The scheduler decides when a job runs, never what happens to it.
- No same-project parallel builders on overlapping files. Same-project concurrency above 1 waits for disjoint ownership (RM-092); see open question 5.
- No multi-host scheduling. One Docker host, one `control` container.
- No Cursor overflow pool (RM-093), no multi-lab routing (RM-074, RM-088).
- No webhook server or daemon outside `control` (CONTEXT.md "Not building").
- No steering of a running stage. The scheduler can stop a worker; it cannot change what a stage does.
- No new credential anywhere.

## 4. What exists today

Everything in this section is on `sprint/weekend` and is cited from the code.

| Piece | Where | What it does |
|---|---|---|
| Job claims | `factory/bin/claim.py`: `claim()`, `renew()`, `release()` | One file per job, `jobs/claims/<job>.json` = `{"job", "owner", "at", "expires_at"}`, written with `os.replace` while `jobs/claims/claims.lock` is held. An expired claim is reclaimed and logged as a `claim-reclaimed` row in `jobs/events.jsonl`. An unreadable or invalid claim file (`_valid()`) is treated as held forever (`UNREADABLE`): fail closed. Tested in `factory/test_claims.py`, including a two-process race. |
| Claim use in the loop | `factory/bin/run`: `main()`, `process()` | `main()` claims each job before it moves (`claim.claim`), leaves a job another run holds, and releases in `finally`. `process()` renews before every step and stops the job when renewal fails. `OWNER` is `run-<pid>-<uuid8>`; `LEASE` is `2 * RESERVATION_LIFE`, where `RESERVATION_LIFE = 2 * TIMEOUT + 600` (about 4.3 hours with the 60-minute default stage timeout). The code marks this with a `# ponytail:` comment: "renewed per step, not by a heartbeat". |
| Per-project run lock | `factory/bin/factory`: `run()`, `loop()` | `work/<project>/run.lock`, taken with `proc.try_lock`. A second `factory run` for the same project is refused. `loop()` runs the queue every N seconds until `work/<project>/stop` exists. Tested in `factory/test_run_lock.py`. |
| Concurrency slots | `factory/bin/job`: `CONCURRENCY`, `running()`, `require_slot()`, `cmd_queue()` | Project `concurrency` (default 1, `factory/config.json`). Jobs not in `TERMINAL` or `WAITING` hold a slot; `job create` refuses past it and `job queue` prints `hold` rows. The run still works its rows one after another. |
| Job numbering | `factory/bin/job`: `cmd_create()` | The id is `max(existing numbers) + 1` plus a slug of the title, computed with no lock. `proc.port()` derives ports from that number. |
| Per-job lock | `factory/bin/job`: `load()` | Each `job` process holds `jobs/<job>/.lock` for the jobs it loaded. `save()` writes `job.json` through a temporary file and `replace`. `job` is the only writer of `job.json` (AGENTS.md). |
| Event log | `factory/bin/job`: `log_event()`; `claim.py`; `run`: `mcp_event()` | Appends to `jobs/events.jsonl` under `jobs/events.lock`. |
| Budget reservations | `factory/bin/run`: `budget_lock()`, `budget_room()`, `reserve()`, `release()`, `save()` | Before each attempt, its cost is reserved in `jobs/reservations.json` under `jobs/budget.lock` (an OS file lock, so it holds across processes). Room is the smallest of `stage_budget_usd`, job room and today's room, counting open reservations. A reservation older than `RESERVATION_LIFE` no longer counts. Today's spend reaching `daily_budget_usd` raises `Halt`, which ends the run. |
| Central limits | `factory/bin/proc.py`: `RUN_LIMITS`, `run_limits_problem()`, `containers()`, `DEFAULT_LIMITS` | The central `config.json` caps project values (lower is tighter). Container limits per job container: `cpus` 2, `memory_mb` 4096, `pids` 512 unless set lower. |
| Quota gate | `factory/bin/run`: `over_quota()`, `QUOTA_PCT`; `deploy/proxy.py` | `egress-model` writes the subscription window readings to `/run/quota/quota.json`. Before each stage the run halts if a 5-hour or 7-day window is at its threshold (central 95, a project only lower). One subscription serves every project. |
| Merge lock | `factory/bin/job`: `cmd_merge()` | `jobs/merge.lock`, one merge at a time per project (RM-009). |
| Gate cancel on stop | `factory/bin/gate`: `STOP` | A running `checks.sh`/`setup.sh` is cancelled when `work/<project>/stop` appears; the job stays in its stage. |
| Dependency release | `factory/bin/frontier` | Labels `ready-for-agent` issues `factory` once their GitHub `blocked_by` dependencies are closed. Called at the start of every run. |
| Launcher hang-up | `factory/bin/launcher`: `handle()`, `kill()` | When the caller hangs up first, the job container is killed and removed. A dead worker process therefore takes its running container with it in docker mode. |
| Schedule windows | `factory/bin/proc.py`: `_windows()`, `PROFILE`, `profile_problem()`; `reference/config.md` | `schedule.windows` is validated on onboard, every run and `factory check`. Nothing reads it yet. |
| Containers | `deploy/compose.yaml`, `deploy/README.md` | `control` runs the engine and holds `GH_TOKEN` and `CLAUDE_CODE_OAUTH_TOKEN` in its environment; `launcher` holds the Docker socket and has no network; `egress-model` holds the model login for agent stages; job containers hold no secret. |

Gaps this design closes:

1. Lease is per step, so recovery after a crash takes hours (`run`, `OWNER, LEASE`).
2. `cmd_create()` numbering races: two concurrent creates in one project can both pick number N with different slugs, so two jobs share ports from `proc.port()`.
3. `update_checkout()` (fetch and fast-forward of the engine clone), `job create` (clone in docker mode), `job import` and the pushes all write the engine's clone with no shared lock between processes.
4. `Halt` ends the whole run, which is right for one project and one process; a scheduler needs to know whether to pause one project or all of them.
5. No host capacity accounting: `concurrency` counts jobs, not CPU or memory.
6. `schedule.windows` is reserved and unread.

## 5. Design

### 5.1 Components

```
control container
 ├─ factory scheduler            one process per factory home (new: factory/bin/scheduler)
 │    ├─ per-project preamble    update_checkout, roadmap sync, policy, frontier, waiting, queue  (existing code)
 │    ├─ admission               windows, stop files, capacity, budget and quota room           (new)
 │    ├─ dispatcher              create (serial), claim, spawn worker                            (new)
 │    └─ reaper                  exit codes, ledger, reclaim limit                                (new)
 └─ worker = `run --worker`      one per job, a child of the scheduler                            (existing run, new mode)
      ├─ heartbeat thread        renews the claim every lease/3                                    (new)
      └─ process(job_id)         the existing step loop                                            (existing)
launcher                         unchanged: starts each stage's job container
```

- **Scheduler** (`factory/bin/scheduler`, started as `factory scheduler`): owns admission and dispatch. It never runs a stage, never writes `job.json` (only `job` does), and never calls a model. It calls existing scripts (`job`, `frontier`, `roadmap`, `policy`) the way `run` does today.
- **Worker**: the existing `run` with a new `--worker <job_id>` mode. It skips the per-project preamble (the scheduler did it), checks that it holds the claim the scheduler took, runs `process(job_id)`, and exits with a code the scheduler reads (5.4).
- **`factory run` and `factory loop`** stay as they are for one project. While the scheduler holds its lock they refuse to start, and the scheduler refuses a project whose `run.lock` is held, so the two modes never overlap (5.6).

### 5.2 State files

All new files live in `$FACTORY_HOME/work/.scheduler/`. The leading dot makes it impossible for a project to take the name: `proc.PROJECT_NAME` requires a first character that is a letter or digit. It is inside the `work` volume, so `control` sees it; no launcher mount may include it (5.7).

| File | Writer | Schema | Write rule |
|---|---|---|---|
| `scheduler.lock` | scheduler | empty; OS lock via `proc.try_lock` | held for the scheduler's lifetime; the OS frees it when the process dies |
| `workers.json` | scheduler | `{"<owner>": {"project", "job", "pid", "started" (epoch s), "footprint": {"cpus", "memory_mb"}}}` | under `workers.lock`, one `os.replace` per change |
| `events.jsonl` | scheduler | one row per event: `{"at", "type", "project", "job", "owner", ...}`; `type` in `dispatch`, `exit`, `adopt`, `reclaim`, `reclaim-limit`, `pause`, `resume`, `refuse`, `drain` | append under `events.lock`, the same pattern as `jobs/events.jsonl` |
| `status.json` | scheduler | `{"at", "max_jobs", "running": [...], "paused": {"<project>": {"why", "until"}}, "capacity": {"cpus_used", "cpus", "memory_mb_used", "memory_mb"}}` | `os.replace` each tick; read only by the dashboard |
| `stop` | the operator | empty | the scheduler never creates or deletes it |

Unchanged files: `jobs/claims/<job>.json` keeps its schema. Slice 1 adds an optional `"pid"` key for diagnostics only; `claim._valid()` does not depend on it, so older files stay valid. `jobs/reservations.json`, `jobs/events.jsonl` and `job.json` keep their schemas.

New per-project lock: `work/<project>/repo.lock`, taken around every write to the engine's clone (5.5).

### 5.3 Configuration

A new central block in `$FACTORY_HOME/config.json`. Projects cannot set it: `proc.containers()` already rejects unknown keys in a project's `containers` block, and the scheduler block is read from the central file only.

```json
"scheduler": {
  "max_jobs": 1,
  "lease_seconds": 300,
  "host_cpus": 8,
  "host_memory_mb": 16384,
  "containers_per_job": 4,
  "max_reclaims": 2
}
```

| Key | Meaning | Default | Validation (fails closed) |
|---|---|---|---|
| `max_jobs` | Most workers at once, all projects together | `1`: today's behaviour | whole number 1 to 10 |
| `lease_seconds` | Claim lease; the heartbeat renews at a third of it | `300` | whole number 60 to 3600 |
| `host_cpus`, `host_memory_mb` | The share of the Docker host job containers may use | none | required when `max_jobs` > 1; positive numbers. Without them the scheduler refuses to start with `max_jobs` above 1 |
| `containers_per_job` | How many job containers one job may run at once (parallel reviewers, services, the dev server) | `4` | whole number 1 to 16 |
| `max_reclaims` | Crash reclaims of one job before it goes to the operator | `2` | whole number 0 to 5 |

A project's own `concurrency` still applies (`job require_slot()`), and so does every RUN_LIMITS cap. The effective limit is the lowest of all of them.

### 5.4 Contracts

**Worker invocation.** The scheduler spawns, per job:

```
run --worker <job_id>
env: FACTORY_HOME, FACTORY_PROJECT, FACTORY_WORKER_OWNER=<owner>, FACTORY_LEASE=<seconds>
```

The worker inherits `control`'s environment, as `factory run` does today; `run` already strips `TOKENS` before any agent stage. Before anything else, the worker calls `claim.renew(JOBS, job_id, owner, lease)`. If that returns False it exits 5 without touching the job.

**Worker exit codes.**

| Code | Meaning | Scheduler action |
|---|---|---|
| 0 | job done, waiting for a person, or handed to a person | free the slot |
| 1 | a failed stage (as `run` exits today) | free the slot; do not redispatch this job in this tick |
| 3 | project halt: daily budget spent (`Halt` from `budget_room()`) | pause the project until the next UTC day |
| 4 | quota halt (`Halt` from the quota gate) | pause every project until the window's reset time in `quota.json` |
| 5 | lost claim | free the slot; log; never redispatch in the same tick |
| 6 | drained at a window end or stop | free the slot |
| other, or killed | crash | free the slot only after the claim expires or is released (5.8) |

Codes 3 and 4 need `Halt` to carry its kind; today it is one exception class with a message. Slice 3 adds the kind; `factory run` keeps exiting as it does now.

**Heartbeat.** A daemon thread in the worker calls `claim.renew()` every `lease_seconds / 3`. On a False return it sets a `lost` event. The step loop in `process()` checks the event between steps (as it checks `renew` today), and the watcher in `watch()` checks it between output lines and kills the stage's process tree when it is set. In docker mode killing the `launcher` client hangs up the socket, and `launcher.handle()` kills the container. After `lost` is set the worker writes nothing further to the job: it exits 5.

The heartbeat renews only while the worker process is alive and its thread runs. A hung stage is still bounded by the existing stage timeout and stall limit in `watch()`, so a live heartbeat cannot hold a job forever.

**Scheduler to `job`.** The scheduler calls `job queue`, `job create`, `job line`, `job pr-feedback`, `job merge-main` and `job stop` exactly as `run` does. It reads `job.json` for the stage and never writes it.

### 5.5 Control flow

One tick, every `tick_seconds` (fixed at 15 s in the first slices):

1. **Stop check.** If `work/.scheduler/stop` exists: dispatch nothing, write a drain request for every worker (5.9), and exit once no worker is left.
2. **Reap.** `waitpid` every child. Record its exit code (5.4). Remove it from `workers.json`. Release its claim if the worker did not (`claim.release` with its owner, which is a no-op if someone else holds the claim).
3. **For each project, in round-robin order starting after the last project dispatched:**
   1. Skip it if `work/<project>/stop` exists, if `run.lock` is held by a `factory run`, if it is paused (code 3 or 4), or if the current host time is outside its `schedule.windows` (when it has any).
   2. Preamble, at most once per `preamble_seconds` (fixed at 300 s): take `work/<project>/run.lock` with `try_lock`, then `repo.lock`; run the same steps as `run.main()` before its loop: `update_checkout()`, `roadmap_sync()`, `policy`, `frontier`, `waiting()`. These are moved out of `run.main()` into functions both callers use. A failed `update_checkout()` or `policy` pauses only that project, with the reason.
   3. Read `job queue`. Take `resume` and `new` rows in order.
4. **Admission, per candidate row**, all of which must pass:
   - Running workers < `max_jobs`.
   - Footprint fits: the sum of running footprints plus this job's footprint is within `host_cpus` and `host_memory_mb`. A job's footprint is `containers_per_job * (cpus, memory_mb)` from `proc.containers(central, project)`, plus the project's declared services at the same per-container limit.
   - Budget room: a read-only call of the same logic as `budget_room()` under `budget_lock()` says the job could reserve at least a minimum stage amount (open question 4). This is advisory; the real reservation stays in the worker's `reserve()` before each attempt.
   - Quota room: the same check as `over_quota()` passes.
5. **Dispatch.**
   1. For a `new` row: `job create <issue>` under `repo.lock`, which closes the numbering race and the clone race.
   2. `claim.claim(JOBS, job_id, owner, lease)`, with `owner = sched-<pid>-<uuid8>-<n>`. A held claim means another process works the job: skip it.
   3. Write the `workers.json` entry, then spawn the worker. If the spawn fails, release the claim and remove the entry.
   4. Append a `dispatch` row.
6. Write `status.json`.

The engine clone lock covers: `update_checkout()`, `job create` (number and clone), `job import`, the branch pushes in `job`, and `merge_main`. Lock order is fixed and documented in `proc.py`: `scheduler.lock` → `run.lock` → `repo.lock` → `merge.lock` → `jobs/<job>/.lock` → `budget.lock` → `claims.lock` → `events.lock`. A lock is never taken while one later in this order is held. `budget.lock`, `claims.lock` and `events.lock` are only ever held for one short read-modify-write, which already holds today.

### 5.6 Interaction with `factory run` and `factory loop`

- `factory run <project>` and `factory loop` check `work/.scheduler/scheduler.lock` with `try_lock`. If the scheduler holds it, they refuse with `the scheduler is running; stop it first (work/.scheduler/stop)`.
- The scheduler skips a project whose `run.lock` is held.
- Both keep claiming every job, so even if both modes ran, the claims would still prevent two processes from working one job. The lock check is a second layer, not the only one.

`factory loop` stays as the single-project path. Once the scheduler has proved itself on the Phase 3 run, the operator can decide whether to retire it (open question 7).

### 5.7 Failure modes

| Failure | Detection | Outcome (fail closed) |
|---|---|---|
| Worker process killed (OOM, `kill -9`) | `waitpid` reports a signal | Its claim is not released by the scheduler; it expires after `lease_seconds`. The launcher killed its container on hang-up. Its open reservation keeps counting until `RESERVATION_LIFE`, which is today's rule and errs toward less spend. After expiry, the next tick reclaims the job (`claim-reclaimed` row) and resumes it at its recorded stage. |
| A job crashes repeatedly | count of `claim-reclaimed` rows for the job in `jobs/events.jsonl` since its last stage change | Above `max_reclaims`: the scheduler calls `job stop <job>` with the reason "the worker crashed N times in <stage>" and does not dispatch it again. The job is in `needs-human`; `job retry` brings it back. |
| Scheduler killed | the OS frees `scheduler.lock` | Workers keep running and keep their claims. A restarted scheduler reads `workers.json`, checks each `pid` (alive, and its command line is `run --worker <job>`), and adopts the live ones (an `adopt` row; their footprint counts). An entry whose pid is gone is dropped; its claim expires on its own. A live pid it cannot confirm counts against capacity and blocks that job until its claim expires: unknown means busy. |
| `control` restarted | all processes gone | Claims expire after `lease_seconds`; the scheduler is started again by the operator (it does not start itself, 5.9); jobs resume at their recorded stages. |
| Heartbeat thread stalls while the stage runs | the claim expires | Another worker may reclaim the job after expiry. The first worker's next `renew` fails, `lost` is set, its stage is killed and it exits 5 without writing. The window where both run a stage is bounded by one heartbeat interval; both write only through `job`, which takes the per-job lock. Slice 1's test covers this path. |
| Clock jump on the host | claims use `time.time()` | A forward jump can expire live claims early; the owner's next renew fails and it stops (no double work, at worst a lost stage). A backward jump delays recovery. Open question 1 asks whether to move to `time.monotonic()` plus a boot id. |
| Unreadable or invalid claim file | `claim._valid()` | Held forever, as today. The scheduler reports it in `status.json` and never reclaims it. |
| Unreadable `workers.json` or invalid scheduler block | JSON or validation error | The scheduler refuses to start, naming the file and key. It never guesses capacity. |
| Daily budget spent | worker exits 3 | Project paused until the next UTC day; other projects continue. |
| Quota window full | worker exits 4, or admission check | All projects paused until the reset in `quota.json`; with no reset time, until the next reading shows room. |
| Disk full while writing state | `os.replace` raises | The tick aborts before dispatch; nothing half-written is read, since every file is written whole and then replaced. |
| Capacity over-declared by the operator | Docker OOM-kills a container | Treated as a stage failure by the existing failure classes. The scheduler cannot see the real host; open question 2. |
| Two creates in one project | `repo.lock` | Serialised; numbers are unique. Slice 2 proves it. |

### 5.8 Reserved budgets

The per-project reservation ledger already holds across processes: `reserve()` takes `jobs/budget.lock`, an OS lock, and writes `reservations.json` in one replace. More workers in the same project do not change that; more projects each have their own ledger and their own daily budget.

What the scheduler adds:

1. **Admission.** It does not start a worker whose project has no room for one more stage. Today a run finds this out only when a stage's `reserve()` fails.
2. **Halt kinds.** A daily-budget halt pauses one project; a quota halt pauses all of them, since one subscription serves every project.
3. **No early release.** A crashed worker's reservation keeps counting until `RESERVATION_LIFE`, as now. Releasing it when the claim expires would be faster, but it would loosen a control, and the CLI's `--max-budget-usd` can overshoot by its last turn. Any change here is the operator's call (open question 4).

A cross-project daily budget does not exist today. The design leaves room for one central ledger (`work/.scheduler/reservations.json`, taken after the project's `budget.lock` in the lock order), but does not build it unless the operator asks (open question 4).

### 5.9 Windows and drain (RM-051)

- A project with `schedule.windows` gets new dispatches only while the host clock is inside one of them; the rule is the one `reference/config.md` already documents ("the host clock times between which runs may start").
- At the end of a window, or when either stop file appears, the scheduler writes `work/.scheduler/drain/<owner>` for each affected worker. The worker checks for it between steps in `process()` and exits 6, leaving the job in its recorded stage. A running stage is not killed at the window end, so a stage can run past the end by up to `stage_timeout_minutes` (open question 8).
- A project without windows is dispatched at any time, as `factory loop` does today.
- The scheduler does not start itself. The operator starts it in `control` (`dc exec -d control factory scheduler`), as with `factory loop` today.

## 6. Security and trust boundaries

| Container | Holds | Role in this design |
|---|---|---|
| `control` | `GH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` (compose environment), the factory home, job records | runs the scheduler and its workers. No new credential. Workers inherit the environment as `factory run` does; `run` strips `TOKENS` before agent stages, and in docker mode agent stages run in job containers that get only `proc.JOB_ENV` names. |
| `launcher` | the Docker socket; no network | unchanged. The scheduler never talks to it; workers do, as now. It decides the image and limits itself from the central config (`proc.containers`), so a worker cannot ask for more than the central limit. |
| `egress-model` | the model login | unchanged. |
| job containers | no secret | unchanged. They must never see `work/.scheduler/` or `jobs/claims/`. The launcher mounts only a job's working copy, its output folder, its input copy, its session folder, `checks.sh` and the cache (`launcher` docstring); slice 4 adds a test that no mount source is under `work/.scheduler/` or `jobs/claims/`. |

Untrusted input paths, and how each is handled:

- **Issue titles** become job ids through `slugify()` (lowercase ASCII words, at most four). The scheduler uses the id only as a file name it got from `job create`, never in a shell string; workers get it as one `argv` entry.
- **`job queue` output** is tab-separated and its last column is the title. The scheduler reads only the first four columns, as `run.main()` does, and checks that the issue column is digits and the action is one of the known words.
- **Agent outputs** (`/out` files copied by `proc.collect`) are never read by the scheduler. It reads `job.json` (written only by `job`), claim files and `workers.json` (written only by the engine), and `quota.json` (written by `egress-model` from response headers, already parsed defensively by `run`).
- **Exit codes** come from the worker process, which is engine code. An agent cannot set them: stages run in containers, and their results reach the worker only as files `job` validates.
- **`workers.json` pids** are checked against the process's command line before adoption, so a recycled pid is not taken for a worker.

The scheduler adds no network access, no GitHub call of its own beyond the existing scripts, and no model call.

## 7. How the operator stays in control

- **Off by default in effect.** `max_jobs` defaults to 1, which is today's behaviour. Raising it is a central-config edit, recorded by `proc.record_policy()` as a policy revision like any other change.
- **Only the operator starts it.** Nothing in the engine starts the scheduler, raises `max_jobs`, or edits the scheduler block.
- **Controls only tighten.** A project cannot set the scheduler block. A project's `concurrency`, budgets and quota thresholds still apply and can only lower the effective limit. Windows can only reduce when a project runs.
- **Stop at any time.** `work/.scheduler/stop` drains every worker at its next step boundary. `work/<project>/stop` stops one project and cancels its running checks (existing gate behaviour). Killing the scheduler stops new dispatch at once; running workers finish their current step and the operator can stop them with the stop files.
- **Visible.** `factory scheduler status` prints workers, footprints, pauses and the last events, read-only. `status.json` feeds the dashboard. Every dispatch, reclaim, pause and refusal is a row in `work/.scheduler/events.jsonl`.
- **Every job that stops still stops for the operator.** Merge rules, always-stop rules and `unattended_merge` are untouched. A job past `max_reclaims` goes to `needs-human`.
- **The Claude subscription stays the only engine.** Workers run stages through the existing `run` path; no API key or provider is added.

## 8. Slice plan

Each slice is one stacked PR, about 5 files and 150 changed lines at most, with the RM number in its title, a CHANGELOG line and the build plan status updated when behaviour changes. Every test is a plain `test_*` function run by `scripts/test.sh`, with stand-ins for `gh` and `claude` and no network.

### Slice 1: heartbeat lease (RM-014)

- Files: `factory/bin/run`, `factory/bin/claim.py`, `factory/test_claims.py`, `reference/build-plan.md`, `CHANGELOG.md`.
- Change: a heartbeat thread renews the claim every `lease / 3`; `LEASE` comes from the central `scheduler.lease_seconds` (default 300) instead of `2 * RESERVATION_LIFE`; a lost claim kills the running stage and stops the worker without further writes; the claim file records `pid`. Removes the `# ponytail:` comment on `LEASE`.
- Acceptance: a stage longer than the lease keeps its claim; a claim overwritten by another owner stops the stage within one heartbeat interval and `job.json` is unchanged afterwards.
- Test: `test_a_stage_longer_than_the_lease_keeps_its_claim` and `test_a_lost_claim_kills_the_stage_and_writes_nothing`, with a stand-in `claude` that sleeps past a 6-second test lease. Fails on `sprint/weekend` today (the claim expires mid-stage), passes after.

### Slice 2: engine clone lock and unique job numbers (RM-014)

- Files: `factory/bin/proc.py` (a `repo_lock()` helper and the lock-order comment), `factory/bin/job` (`cmd_create`, import, pushes, merge-main), `factory/bin/run` (`update_checkout`), `factory/test_claims.py` or a new `factory/test_repo_lock.py`.
- Acceptance: two `job create` processes started together for two issues get different numbers; a fetch and an import in one project never overlap.
- Test: `test_two_creates_get_different_numbers`, a two-process race with a `go` file, like `test_two_processes_never_both_take_a_job`. Fails today (both can pick the same number), passes after.

### Slice 3: worker mode and halt kinds (RM-014)

- Files: `factory/bin/run`, `factory/test_run.py` or a new `factory/test_worker.py`, `reference/build-plan.md`.
- Change: split `run.main()` into `preamble()` and the loop; add `run --worker <job_id>`, which requires `FACTORY_WORKER_OWNER` to hold the claim, skips the preamble, runs `process()` and exits with the codes in 5.4; `Halt` gains a `kind` (`daily` or `quota`).
- Acceptance: a worker without its claim exits 5 and does not touch the job; a daily-budget halt exits 3; a quota halt exits 4; `factory run` output and exit codes are unchanged.
- Test: three cases with the existing stand-ins; the existing `test_run.py` suite still passes unchanged.

### Slice 4: scheduler config, ledger and single instance (RM-014)

- Files: `factory/bin/proc.py` (`scheduler_settings(central)` with the validation in 5.3), `factory/bin/scheduler` (lock, `workers.json`, `events.jsonl`, `status` subcommand), `factory/bin/factory` (`factory scheduler` and the refusal in `run()`/`loop()`), `factory/test_scheduler.py`, `reference/config.md`.
- Acceptance: an invalid block refuses to start, naming the key; `max_jobs` above 1 without host capacity refuses; a second scheduler is refused; `factory run` is refused while the scheduler runs; no launcher mount source is under `work/.scheduler/` or `jobs/claims/`.
- Test: one function per acceptance line; the mount check builds the launcher's docker arguments for every role and reads their `--mount` subpaths, as the `mounts()` helper in `factory/test_launcher.py` does.

### Slice 5: dispatch and reap with host capacity (RM-014, RM-049)

- Files: `factory/bin/scheduler`, `factory/test_scheduler.py`.
- Change: the tick in 5.5 without windows: preamble per project, round-robin, admission by `max_jobs` and footprint, serial create, claim, spawn, reap.
- Acceptance: with `max_jobs` 2 and two stand-in projects, two workers run at once and a third job waits with a `refuse` row naming capacity; a footprint over `host_memory_mb` is refused even under `max_jobs`.
- Test: `test_two_projects_two_workers_and_a_held_third`, with a stand-in `claude` that sleeps, and a pure test of the footprint function.

### Slice 6: budget and quota admission and pauses (RM-014)

- Files: `factory/bin/scheduler`, `factory/bin/run` (a read-only `room()` beside `budget_room()`), `factory/test_scheduler.py`.
- Acceptance: a project with no daily room is not dispatched and others are; exit 3 pauses one project until the next UTC day; exit 4 pauses all until the reset; reservations across three concurrent workers never sum past either budget.
- Test: `test_concurrent_reservations_never_pass_the_budget`, three worker processes reserving in a loop against one `reservations.json`, then a sum check; plus pause cases with a fixed clock (`FACTORY_NOW` for tests only).

### Slice 7: crash recovery and the reclaim limit (RM-014)

- Files: `factory/bin/scheduler`, `factory/test_scheduler.py`, `reference/build-plan.md`.
- Change: adoption on start, claim expiry handling, `max_reclaims` with `job stop`.
- Acceptance: `kill -9` of a worker mid-stage, then a restarted scheduler, resumes the job at its recorded stage after the lease; the reclaim is a row in `jobs/events.jsonl`; the third crash of one job puts it in `needs-human` with the reason; killing the scheduler alone leaves workers running and the restarted scheduler adopts them.
- Test: `test_a_killed_worker_is_recovered` and `test_a_job_that_keeps_crashing_goes_to_a_person` (Linux; on Windows the kill uses `taskkill /F`, as `test_run_lock.py` does).

### Slice 8: schedule windows and drain (RM-051, with RM-015)

- Files: `factory/bin/scheduler`, `factory/bin/run` (drain check in `process()`), `factory/test_scheduler.py`, `reference/config.md` (the `schedule.windows` row stops saying "Reserved"), `reference/build-plan.md`.
- Acceptance: outside its windows a project is not dispatched; at a window end a worker exits 6 at its next step boundary with the job in its stage; the stop file drains every worker and the scheduler exits.
- Test: fixed-clock cases, including a window that crosses midnight and the week end (`fri 22:00` to `mon 05:00`).

### Slice 9: status, docs and the Phase 3 proof run (RM-014, RM-049, RM-051)

- Files: `factory/bin/scheduler` (`status` output), `factory/test_scheduler_e2e.py`, `reference/running-the-central-factory.md`, `deploy/README.md`, `README.md`.
- Acceptance: with stand-ins, three jobs across two projects run concurrently to `needs-human` or `merged`, with no two claims on one job at any sampled moment, every `job.json` valid JSON at the end, and no reservation sum above a budget; the docs describe how to start, stop and read the scheduler.
- Test: `test_three_jobs_two_projects` samples `jobs/claims/` and `workers.json` every 100 ms during the run. The real-project evidence (RM-072, two real projects) is gathered by the operator afterwards; the build plan status says "stand-in tested" until then.

## 9. Open questions for the operator

1. **Lease and clock.** Is a 300-second lease with a 100-second heartbeat right? Should claims move from wall-clock time to a monotonic clock plus a boot id, so a host clock jump cannot expire live claims?
2. **Host capacity source.** The design uses numbers you declare (`host_cpus`, `host_memory_mb`), because `control` has no Docker socket. Should the launcher instead report `docker info` totals on a new read-only request type? That adds a request to the one process holding the socket.
3. **Footprint per job.** Is `containers_per_job` 4 the right default, given that reviewers run in parallel (`run review()`, one thread per reviewer) and page reviewers share one dev server and one set of services?
4. **Budgets.** Should a crashed worker's reservation be released when its claim expires (faster recovery, looser) or keep counting until `RESERVATION_LIFE` (today, tighter)? Do you want a cross-project daily budget, given that stage costs are estimates on a flat-rate subscription and the quota gate already covers the shared limit? What minimum room should admission require before it starts a job?
5. **Same-project concurrency.** RM-049 says "on disjoint packages". Until RM-092 enforces file ownership, should a project's `concurrency` stay capped at 1 under the scheduler, so the 3 jobs come from at least two projects (for example 2 + 1 only once RM-092 lands), or may a project run 2 jobs now and rely on the merge lock and `merge-main` for conflicts?
6. **Reclaim limit.** Is 2 crash reclaims before `needs-human` right?
7. **`factory loop`.** Keep it as the single-project path after the scheduler is proved, or retire it?
8. **Window end.** Drain at the next step boundary (a stage may run up to `stage_timeout_minutes` past the window), or kill the running stage at the window end?
9. **Fairness.** Round-robin across projects, or a priority order you set per project?

## 10. Rules this design keeps

- CONTEXT.md rule 5: no secret enters a job container; the scheduler adds none.
- Rule 6 and 7: always-stop rules, merge modes and supervised defaults are untouched; nothing here can turn on FullAuto or autopilot.
- Rule 8: every limit is enforced in scripts (locks, admission, exit codes), not in prompts.
- Rule 9: capacity, budget and quota admission land before concurrency is raised.
- Rule 10: no real project, repo, path or person is named; examples use placeholders.
- AGENTS.md: `job` stays the only writer of `job.json`; `factory/` stays standard-library Python; each slice stays within the size cap.
