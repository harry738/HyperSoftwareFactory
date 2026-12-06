# Design spec: durable scheduler (RM-014, with RM-049 and RM-051)

Status: proposed. Docs only; nothing here is built unless the "What exists today" section says so.
Roadmap rows: [RM-014](../build-plan.md#feature-register) (durable scheduler), [RM-049](../build-plan.md#feature-register) (concurrency 2, then 3+), [RM-051](../build-plan.md#feature-register) (scheduled run). Phase 3 exit criterion in the [build plan](../build-plan.md): "Three concurrent jobs run cleanly across two real projects ... with zero state corruption or budget-reservation violations; worker-loss recovery proved."

## 1. Problem

Today the factory works one job at a time per project, inside one `factory run` process, and only while a person or `factory loop` keeps starting runs. The Phase 3 goal needs three jobs running at once across two projects on one Docker host. It also needs a crashed run to be picked up without a person, and two runs must never work the same job.

The pieces that make that safe exist only in part:

- A claim on a job exists (RM-014 slice 1), but its lease is renewed only before each step, so the lease has to be hours long. A run that dies leaves its jobs held for that long.
- Nothing counts how much of the Docker host the running job containers use, and nothing limits how many containers one job starts.
- Two runs in the same project can race on the engine's clone and on job numbering.
- `factory loop` runs one project on an interval and ignores the `schedule.windows` the project config already validates.
- On Linux a stage's process tree is not tied to the worker that started it, so a killed worker leaves its stage running (section 4, "Stage processes").

## 2. Goals

1. **Atomic claims.** At most one worker works a job at a time, across processes. A crash never lets two workers hold it, and a worker that lost its claim cannot write the job afterwards (fencing, 5.4).
2. **Leases with a heartbeat.** A live worker keeps its claim for as long as it is working; a dead worker's claim expires within minutes, not hours.
3. **Crash recovery.** After a worker or scheduler crash, the job resumes at the stage recorded in `job.json`, and only once the dead worker's containers and processes are gone. A job that keeps crashing, or keeps failing, goes to the operator instead of looping.
4. **Host capacity.** The scheduler starts a job only when `containers_per_job` job containers at the central per-container limits fit in the host budget the operator declared. The launcher refuses a job's container beyond `containers_per_job` (slice 5a), so that footprint is an upper bound that is enforced, not an estimate.
5. **Reserved budgets.** Concurrent workers never reserve past a job, daily or quota limit. That holds today within one project; it must keep holding with more workers, and a job that cannot get room is not started.
6. **Three concurrent jobs across two projects** (RM-049), raised in steps: 1, then 2, then 3, each step set by the operator. One worker per project until RM-092 lands (5.3).
7. **Scheduled runs** (RM-051): dispatch only inside a project's `schedule.windows`, and stop cleanly at the end of a window.

## 3. Non-goals

- No change to the stage pipeline, gate, reviewers, approver or merge rules. The scheduler decides when a job runs, never what happens to it.
- No same-project parallel builders. CONTEXT.md "Not building" excludes "Unstructured parallel builders editing overlapping files" until disjoint file ownership (RM-092) exists, so the scheduler runs at most one worker per project until then (5.3).
- No multi-host scheduling. One Docker host, one `control` container.
- No Cursor overflow pool (RM-093), no multi-lab routing (RM-074, RM-088).
- No webhook server or merge queue (CONTEXT.md "Not building"). The scheduler is a process inside `control`, started by the operator; this design adds no service, container or listening socket.
- No steering of a running stage (CONTEXT.md "Not building"). The scheduler can stop a worker; it cannot change what a stage does.
- No new credential anywhere.

## 4. What exists today

Everything in this section is on `sprint/weekend` and is cited from the code.

| Piece | Where | What it does |
|---|---|---|
| Job claims | `factory/bin/claim.py`: `claim()`, `renew()`, `release()` | One file per job, `jobs/claims/<job>.json` = `{"job", "owner", "at", "expires_at"}`, written with `os.replace` while `jobs/claims/claims.lock` is held. An expired claim is reclaimed and logged as a `claim-reclaimed` row in `jobs/events.jsonl`. An unreadable or invalid claim file (`_valid()`) is treated as held forever (`UNREADABLE`): fail closed. Tested in `factory/test_claims.py`, including a two-process race. |
| Claim use in the loop | `factory/bin/run`: `main()`, `process()` | `main()` claims each job before it moves (`claim.claim`), leaves a job another run holds, and releases in `finally`. `process()` renews before every step and stops the job when renewal fails (it returns False, as it does for "no progress"). `OWNER` is `run-<pid>-<uuid8>`; `LEASE` is `2 * RESERVATION_LIFE`, where `RESERVATION_LIFE = 2 * TIMEOUT + 600` (about 4.3 hours with the 60-minute default stage timeout). The code marks this with a `# ponytail:` comment: "renewed per step, not by a heartbeat". |
| Per-project run lock | `factory/bin/factory`: `run()`, `loop()` | `work/<project>/run.lock`, taken with `proc.try_lock`. A second `factory run` for the same project is refused; two projects can each run a `factory run` or `factory loop` at once. `loop()` runs the queue every N seconds (`--every`) until `work/<project>/stop` exists. Tested in `factory/test_run_lock.py`. |
| Concurrency slots | `factory/bin/job`: `CONCURRENCY`, `running()`, `require_slot()`, `cmd_queue()` | Project `concurrency` (default 1, `factory/config.json`). Jobs not in `TERMINAL` or `WAITING` hold a slot; `job create` refuses past it and `job queue` prints `hold` rows. The run still works its rows one after another, so `concurrency` limits jobs in flight, not parallel work. |
| Job numbering | `factory/bin/job`: `cmd_create()` | The id is `max(existing numbers) + 1` plus a slug of the title, computed with no lock. `proc.port()` derives ports from that number. |
| Per-job lock | `factory/bin/job`: `load()`, `all_jobs()` | `load()` takes `jobs/<job>/.lock` and holds it until the `job` process exits. `all_jobs()` calls `load()` on every job, so any command that lists jobs (`cmd_create()` directly and through `require_slot()`, `cmd_queue()`) takes every job's lock and waits behind any process holding one. `save()` writes `job.json` through a temporary file and `replace`, so a reader without the lock sees either the old or the new file whole. `job` is the only writer of `job.json` (AGENTS.md). |
| `job queue` writes | `factory/bin/job`: `cmd_queue()` | Besides printing rows, it advances a job whose PR merged on GitHub to `merged` (`save(advance(sync(j), "merged"))`). |
| Event log | `factory/bin/job`: `log_event()`; `claim.py`; `run`: `mcp_event()` | Appends to `jobs/events.jsonl` under `jobs/events.lock`. |
| Budget reservations | `factory/bin/run`: `budget_lock()`, `budget_room()`, `reserve()`, `release()`, `save()` | Before each attempt, its cost is reserved in `jobs/reservations.json` under `jobs/budget.lock` (an OS file lock, so it holds across processes). Room is the smallest of `stage_budget_usd`, job room and today's room, counting open reservations. A reservation older than `RESERVATION_LIFE` no longer counts. `budget_room()` raises `Halt` both when today's spend reached `daily_budget_usd` and when open reservations of stages still running fill today's room ("a run after the stages running now finish"). |
| Halts and waits | `factory/bin/run`: `Halt`, `Wait` | `Halt` is one exception class with a message, raised for the daily budget, the quota gate (`over_quota()`), a CLI usage-limit reply in `attempts` (possibly with no `quota.json` reading), and "CI is not running on GitHub ... No other job merges until it does". `Wait` keeps a job in `merging` while the base branch is red. Each ends the run today. |
| Preamble | `factory/bin/run`: `main()`, `update_checkout()`, `isolated()` | `run` builds `CONFIG`, `JOBS`, `REPO`, `DAILY_BUDGET` and `QUOTA_PCT` for one project at import time, from `FACTORY_PROJECT`. `update_checkout()` and `isolated()` call `sys.exit(<message>)` on failure (exit 1), and so do `queue()` and the policy step. An `isolated()` failure stops the run before any stage. |
| Central limits | `factory/bin/proc.py`: `RUN_LIMITS`, `run_limits_problem()`, `containers()`, `DEFAULT_LIMITS` | The central `config.json` caps project values (lower is tighter). Container limits per job container: `cpus` 2, `memory_mb` 4096, `pids` 512 unless set lower. `containers()` validates only the `containers` blocks. |
| Project config keys | `factory/bin/proc.py`: `PROFILE`, `profile_problem()` | Checks the `schedule`, `tests` and `merge` blocks and rejects unknown keys inside them. Nothing rejects an unknown top-level key in a project's `config.json`: a `scheduler` block there would be ignored silently today. |
| Quota gate | `factory/bin/run`: `over_quota()`, `QUOTA_PCT`; `deploy/proxy.py` | `egress-model` writes the subscription window readings to `/run/quota/quota.json`, only when a model call returns. Before each stage the run halts if a 5-hour or 7-day window is at its threshold (central 95, a project only lower). With no reading, `over_quota()` lets the stage run. One subscription serves every project. |
| Merge lock | `factory/bin/job`: `cmd_merge()` | Takes the job's lock, then `jobs/merge.lock` (one merge at a time per project, RM-009), then pushes and waits for CI (`wait_for_ci`, up to `MERGE_CYCLES` cycles), holding both locks throughout. |
| Gate cancel on stop | `factory/bin/gate`: `STOP` | A running `checks.sh`/`setup.sh` is cancelled when `work/<project>/stop` appears; the job stays in its stage. |
| Dependency release | `factory/bin/frontier` | Labels `ready-for-agent` issues `factory` once their GitHub `blocked_by` dependencies are closed. Called at the start of every run. |
| Launcher hang-up | `factory/bin/launcher`: `handle()`, `kill()` | When the caller (`proc.py launch`) hangs up first, the job container is killed and removed. Containers carry `factory.project`, `factory.job` and `factory.role` labels. |
| Stage processes | `factory/bin/proc.py`: `setup()`, `run_command()`; `run`: `watch()` | On Linux, stage clients (`proc.py launch` in docker mode, the agent and checks in local mode) start with `start_new_session=True`. `proc.setup()` ties children to the parent only on Windows (a job object that kills them with it); Linux has no `PR_SET_PDEATHSIG` and no group kill on exit. A `kill -9` of the run leaves its launch client alive with the launcher socket open, so the container keeps running until the client next writes to the dead pipe, or until the stall limit (35 minutes by default) or the stage timeout (60 minutes). |
| Schedule windows | `factory/bin/proc.py`: `_windows()`, `PROFILE`, `profile_problem()`; `reference/config.md` | `schedule.windows` is validated on onboard, every run and `factory check`. Nothing reads it yet. |
| Containers | `deploy/compose.yaml`, `deploy/README.md` | `control` runs the engine and holds `GH_TOKEN` and `CLAUDE_CODE_OAUTH_TOKEN` in its environment; `launcher` holds the Docker socket and has no network; `egress-model` holds the model login for agent stages; job containers hold no secret. `control` sets no time zone. |

Gaps this design closes:

1. Lease is per step, so recovery after a crash takes hours (`run`, `OWNER, LEASE`).
2. `cmd_create()` numbering races: two concurrent creates in one project can both pick number N with different slugs, so two jobs share ports from `proc.port()`.
3. `update_checkout()` (fetch and fast-forward of the engine clone), `job create` (clone in docker mode), `job import` and the pushes all write the engine's clone with no shared lock between processes.
4. `Halt` and `Wait` end the whole run, which is right for one project and one process; a scheduler needs to know whether to pause one job, one project or all of them.
5. No host capacity accounting and no per-job container cap: `concurrency` counts jobs, not CPU or memory.
6. A killed worker's stage outlives it on Linux, and nothing stops a worker that lost its claim from writing the job.
7. `schedule.windows` is reserved and unread.

## 5. Design

### 5.1 Components

```
control container
 ├─ factory scheduler            one process per factory home (new: factory/bin/scheduler)
 │    ├─ per-project preamble    `run --preamble` subprocess, with a timeout                       (existing code, new mode)
 │    ├─ admission               windows, stop files, pauses, backoff, capacity, `run --room`      (new)
 │    ├─ dispatcher              create (serial), claim, spawn worker                               (new)
 │    └─ reaper                  result files, ledger, backoff, reclaim limit                       (new)
 └─ worker = `run --worker`      one per job, own session, log file, result file                    (existing run, new mode)
      ├─ heartbeat thread        renews the claim every lease/3; kills the stage on loss            (new)
      └─ process(job_id)         the existing step loop, every `job` write fenced by owner          (existing)
launcher                         starts each stage's job container; per-job container cap; count query (two small additions)
```

- **Scheduler** (`factory/bin/scheduler`, started as `factory scheduler`): owns admission and dispatch. It never runs a stage, never writes `job.json` (only `job` does), never calls a model, and never imports `run`. Everything that needs one project's settings runs as a subprocess with that project's `FACTORY_PROJECT` and a timeout, so one project's failure (including a `sys.exit` or a traceback in `run`) pauses that project and never kills the scheduler.
- **Worker**: the existing `run` with a new `--worker <job_id>` mode. It skips the per-project preamble (the scheduler ran it), checks that it holds the claim the scheduler took, runs `process(job_id)`, writes a result file and exits with a code (5.4).
- **`factory run` and `factory loop`** stay as they are for one project. While the scheduler holds its lock they refuse to start, and a `factory loop` already running exits at its next interval (5.6).

### 5.2 State files

All new files live in `$FACTORY_HOME/work/.scheduler/`. The leading dot makes it impossible for a project to take the name: `proc.PROJECT_NAME` requires a first character that is a letter or digit. It is inside the `work` volume, so `control` sees it; no launcher mount may include it (6).

| File | Writer | Schema | Write rule and cleanup |
|---|---|---|---|
| `scheduler.lock` | scheduler | empty; OS lock via `proc.try_lock` | held for the scheduler's lifetime; the OS frees it when the process dies |
| `workers.json` | scheduler | `{"<owner>": {"project", "job", "pid", "started" (epoch s), "footprint": {"cpus", "memory_mb"}}}` | under `workers.lock`, one `os.replace` per change; an entry is removed when its worker is reaped |
| `results/<owner>.json` | worker | `{"owner", "job", "code", "kind", "until" (epoch s or null), "why", "at"}` | written with `os.replace` just before the worker exits (5.4); deleted by the scheduler after it records the `exit` row |
| `pauses.json` | scheduler | `{"all": {"why", "until"} or null, "<project>": {"why", "until", "kind"}}`; `until` is epoch s, or null for "until the operator resumes" | under `workers.lock`, `os.replace`; re-read on start, so a restart keeps every pause; an expired entry is removed on the next tick; `factory scheduler resume [<project>]` clears one |
| `backoff.json` | scheduler | `{"<project>/<job>": {"stage", "failures", "next_at"}}` | under `workers.lock`, `os.replace`; an entry is dropped when the job's stage changes or it goes to `needs-human` |
| `drain/<owner>` | scheduler | empty | created at a window end or a stop (5.9); deleted by the scheduler when it reaps that owner, and at start for owners not in `workers.json` |
| `logs/<owner>.log` | worker (stdout and stderr) | text | opened by the scheduler before spawn and passed as the worker's stdout and stderr, never a pipe; logs older than 14 days are deleted at start |
| `events.jsonl` | scheduler | one row per event: `{"at", "type", "project", "job", "owner", ...}`; `type` in `dispatch`, `exit`, `adopt`, `reclaim`, `reclaim-limit`, `fail-limit`, `pause`, `resume`, `refuse`, `drain`, `timeout` | append under `events.lock`, the same pattern as `jobs/events.jsonl` |
| `status.json` | scheduler | `{"at", "max_jobs", "running": [...], "paused": {...}, "backoff": {...}, "capacity": {"cpus_used", "cpus", "memory_mb_used", "memory_mb"}}` | `os.replace` each tick; read only by the dashboard and `factory scheduler status` |
| `stop` | the operator | empty | the scheduler never creates or deletes it (5.9 covers finding it at start) |

Unchanged files: `jobs/claims/<job>.json` keeps its schema. Slice 1 adds an optional `"pid"` key for diagnostics only; `claim._valid()` does not depend on it, so older files stay valid. `jobs/reservations.json`, `jobs/events.jsonl` and `job.json` keep their schemas.

New per-project lock: `work/<project>/repo.lock`, taken around every write to the engine's clone (5.5).

### 5.3 Configuration

A new central block in `$FACTORY_HOME/config.json`, read by `proc.scheduler_settings(central)`. Projects cannot set it: slice 4a adds to `proc.profile_problem()` a refusal of a top-level `scheduler` key in a project's `config.json` ("scheduler: a central setting; a project's config.json cannot set it"). Onboarding, every run and `factory check` already call `profile_problem()`, so the block is refused there, not silently ignored.

```json
"scheduler": {
  "max_jobs": 1,
  "max_jobs_per_project": 1,
  "lease_seconds": 300,
  "host_cpus": 8,
  "host_memory_mb": 16384,
  "containers_per_job": 4,
  "max_reclaims": 2,
  "max_failed_dispatches": 5
}
```

| Key | Meaning | Default | Validation (fails closed) |
|---|---|---|---|
| `max_jobs` | Most workers at once, all projects together | `1` | whole number 1 to 10. Above 1 needs `runner` `"docker"` in the central config and the host numbers below; otherwise the scheduler refuses to start, naming the key |
| `max_jobs_per_project` | Most workers at once in one project | `1` | whole number; until RM-092 lands the only valid value is 1. RM-092's PR widens the range; raising it is then a central edit only the operator makes. A project's `concurrency` does not raise it |
| `lease_seconds` | Claim lease; the heartbeat renews at a third of it | `300` | whole number 60 to 3600 (slice 1 validates this key on its own, 5.10) |
| `host_cpus`, `host_memory_mb` | The share of the Docker host job containers may use | none | required when `max_jobs` > 1; positive numbers |
| `containers_per_job` | Most job containers one job may run at once: the stage, parallel reviewers, services, the dev server | `4` | whole number 1 to 16. The launcher enforces it (5.5) |
| `max_reclaims` | Crashes of one job in one stage before it goes to the operator | `2` | whole number 0 to 5 |
| `max_failed_dispatches` | Failed dispatches of one job in one stage before it goes to the operator | `5` | whole number 1 to 20 |

A project's own `concurrency` still applies (`job require_slot()`), and so does every RUN_LIMITS cap. The effective limit is the lowest of all of them.

`max_jobs` 1 is not the same as today: today two projects can run at once with two `factory run` or `factory loop` processes, because `run.lock` is per project. Under the scheduler with the default, one worker runs across all projects. The default is therefore tighter than today; the operator raises it to get back two at once or more.

**When settings are read.** The scheduler re-reads the central config at the start of every tick and calls `proc.record_policy()` when it changed, as `run` does. An invalid block found on a later tick pauses dispatch for every project (`pause` row naming the key) and keeps reaping; it does not fall back to old values. Lowering `max_jobs`, `max_jobs_per_project` or the host numbers takes effect on the next tick: no new dispatch until the running set fits, and running workers are not stopped. Raising them takes effect on the next tick too.

### 5.4 Contracts

**Worker invocation.** The scheduler spawns, per job:

```
run --worker <job_id>
env: FACTORY_HOME, FACTORY_PROJECT, FACTORY_WORKER_OWNER=<owner>, FACTORY_LEASE=<seconds>
stdin: /dev/null; stdout and stderr: work/.scheduler/logs/<owner>.log; start_new_session=True
```

The worker inherits `control`'s environment, as `factory run` does today; `run` already strips `TOKENS` before any agent stage. `max_jobs` above 1 requires docker mode (5.3), so with several workers no agent stage or checks run as a local process on `control`. Before anything else, the worker calls `claim.renew(JOBS, job_id, owner, lease)`. If that returns False it exits 5 without touching the job.

**Worker exit codes.** Every way a worker can end maps to one code. The worker catches everything at the top of `--worker` (including `SystemExit` from `sys.exit(<message>)` and `BaseException`), writes `results/<owner>.json` with the code, kind, `until` and reason, and then exits with that code. The reaper reads the result file, not `waitpid`, so an adopted worker's code is read the same way (5.7). A missing result file for a worker whose pid is gone is a crash.

| Code | Cause in the worker | Kind | Releases claim | Scheduler action |
|---|---|---|---|---|
| 0 | `process()` returned True: job done, waiting for a person, or handed to a person | `done` | yes | free the slot; drop the job's backoff |
| 1 | `process()` returned False with the claim still held: a failed stage, or no progress (the job stays in its stage) | `failed` | yes | free the slot; job backoff (below) |
| 3 | `Halt` from `budget_room()`: today's spend reached `daily_budget_usd` | `daily` | yes | pause the project until 00:00 UTC next day |
| 4 | `Halt` from the quota gate or a CLI usage-limit reply | `quota` | yes | pause every project until the reset time in `quota.json`; with no reading or no reset time, for a fixed 30 minutes (persisted in `pauses.json`) |
| 5 | claim lost: the start `renew`, the per-step `renew` in `process()`, the heartbeat, or a fenced `job` write refused (exit 75 from `job`) | `lost` | no (not ours) | free the slot; log; no backoff, since another owner may hold the job |
| 6 | drain file seen at a step boundary | `drained` | yes | free the slot |
| 7 | anything else: an uncaught exception, a `sys.exit(<message>)` from `update_checkout()` or elsewhere | `crash` | no | crash (5.7): the claim is left to expire; counts toward `max_reclaims` |
| 8 | `Halt` "CI is not running on GitHub" | `ci` | yes | pause the project for 10 minutes (persisted), so none of its jobs merge while CI is down; the next dispatch re-checks |
| 9 | `Halt` from `budget_room()` because open reservations of running stages fill today's room | `daily-held` | yes | pause the project until a worker of that project exits or a reservation expires; the scheduler re-checks with `run --room` each tick, never later than 00:00 UTC |
| 10 | `Wait`: the job waits in `merging` while the base branch is red | `wait` | yes | free the slot; hold the job 10 minutes; does not count toward `max_failed_dispatches` |
| 11 | `isolated()` failed | `isolation` | yes | pause every project until the operator runs `factory scheduler resume` (today it stops the run before any stage; the scheduler keeps that fail-closed effect for all projects) |
| killed by a signal, no result file | crash | `crash` | no | as code 7 |

`Halt` gains a `kind` attribute (`daily`, `daily-held`, `quota`, `ci`) and an optional `until`; `factory run` keeps its output and exit codes. The map from `Halt` kind to code lives in one table in `run`, and slice 3 tests every row.

**Job backoff.** A job that ends with code 1 gets `failures += 1` and `next_at = now + 300 * 2^(failures-1)` seconds, capped at 3600, in `backoff.json`. The entry records the stage; a stage change resets it. At `max_failed_dispatches` failures in one stage the scheduler calls `job stop <job>` with the reason "the job failed N dispatches in <stage>" (a `fail-limit` row) and does not dispatch it again; `job retry` brings it back. With the defaults a failing job is dispatched at most 4 times in any hour.

**Heartbeat.** A daemon thread in the worker calls `claim.renew()` every `lease_seconds / 3`. On a False return it sets a `lost` event and at once kills the process group of whatever child the worker is running: a stage, a gate run (`script('gate')`, which runs `checks.sh` and `setup.sh`), `job merge` and its CI wait, `import_commits` or `sync_clone`. The step loop in `process()` checks the event between steps, and `watch()` checks it between output lines. After `lost` is set the worker writes nothing further: it exits 5.

**Fencing.** Checking `lost` cannot stop a write already under way: a `job` call can be running when the claim is lost, and `step()` writes through `job` after a long call returns. So every `job` command that writes (`advance`, `merge`, `line`, `stop`, `import`, `pr-feedback`, `merge-main` and any other that calls `save()`) checks the owner under the job's lock before `save()`: when `FACTORY_WORKER_OWNER` is set, `job` calls `claim.renew(JOBS, job, owner, lease)` and, on False, refuses with exit 75 and writes nothing. The worker passes its owner in the environment of every `job` call, and `factory run` passes its `OWNER` too. A person running `job` by hand sets no owner and is not fenced, as today. The per-job lock serialises writes; the owner check rejects stale ones.

**Stage processes on Linux.** Every child the worker starts through `watch()` or `run_command` (launch clients, local agent and checks processes, gate runs) gets `PR_SET_PDEATHSIG = SIGKILL` through `ctypes` in a `preexec_fn`, and the worker kills each child's process group when it exits. `PR_SET_PDEATHSIG` fires when the thread that started the child ends, so children are started from a thread that lives as long as the child (the main thread or the `watch()` thread). A killed launch client hangs up the socket, and `launcher.handle()` kills the container. Windows keeps its job object.

**Proof before reclaim.** Lease expiry alone does not prove a dead worker's stage stopped. Before the scheduler dispatches a job whose claim expired (a crash, 5.7), it asks the launcher, on a new read-only `count` request, how many containers carry `factory.job=<job>` and `factory.project=<project>`, and dispatches only when the answer is 0. Any other answer, or no answer, holds the job for the next tick: unknown means busy. In local mode (`max_jobs` 1) the check is that no process with the dead worker's session id is alive.

**Scheduler to `job` and `run`.** The scheduler runs only these, each as a subprocess with a timeout:

| Command | Purpose | Locks | Timeout |
|---|---|---|---|
| `job queue --read` | the queue rows | none: reads `job.json` files without `load()`'s lock and writes nothing | 30 s |
| `job create <issue>` | a new job | `repo.lock`, then the lock-free read of existing jobs (5.5) | 600 s (clone) |
| `job stop <job>` | `max_reclaims` and `max_failed_dispatches` | the job's lock, with the scheduler's own owner after it claims the job | 30 s |
| `run --preamble` | per project: `update_checkout()`, roadmap sync, policy, frontier, `waiting()`, and the `merged` transitions `job queue` makes today | `run.lock`, `repo.lock`; a `merged` transition first takes the job's claim with `claim.claim` and skips the job if another owner holds it | 300 s |
| `run --room [<job>]` | read-only budget and quota room for admission | `budget.lock` for one read | 30 s |

`run --preamble` exits 0 when done, 20 when `update_checkout()` failed, 21 when the policy step failed, 11 when `isolated()` failed, 4 for a quota halt; anything else, or a timeout (the scheduler kills its process group), pauses the project for 10 minutes with the reason. `run --room` prints one JSON line `{"today_usd", "job_usd" (or null), "stage_usd", "daily_spent", "held_by_reservations", "over_quota", "quota_until"}` using the project's own `stage_budget_usd`, `daily_budget_usd` and `QUOTA_PCT`, and exits 0; any other exit refuses admission for that project this tick. A stop or drain check never waits behind a `job` or `run` subprocess: the scheduler checks the stop files at the start of each tick and again before each project's subprocesses, and a subprocess timeout bounds the wait between checks.

### 5.5 Control flow

One tick, every `tick_seconds` (fixed at 15 s in the first slices):

1. **Settings.** Re-read the central config (5.3). Read `pauses.json` and `backoff.json`; drop expired entries.
2. **Stop check.** If `work/.scheduler/stop` exists: dispatch nothing, write a drain file for every worker (5.9), reap, and exit once no worker is left.
3. **Reap.** For each `workers.json` entry: if `results/<owner>.json` exists, record an `exit` row with its code and kind, apply the action in 5.4, release the claim (`claim.release` with that owner, a no-op if another owner holds it) only for codes that release, and delete the result and drain files. If the pid is gone with no result file, record an `exit` row with kind `crash` and leave the claim to expire. Remove the entry. On Linux the scheduler also calls `waitpid(WNOHANG)` on its own children so they do not stay zombies; the exit status is not used.
4. **For each project, in round-robin order starting after the last project dispatched:**
   1. Skip it if `work/<project>/stop` exists, if `run.lock` is held by a `factory run`, if it or all projects are paused, if it already has `max_jobs_per_project` workers, or if the current UTC time is outside its `schedule.windows` (when it has any).
   2. Preamble, at most once per `preamble_seconds` (fixed at 300 s) and only when the project has no worker running: `run --preamble` (5.4).
   3. Read `job queue --read`. Take `resume` and `new` rows in order. Skip a job with a running worker, a `backoff.json` entry whose `next_at` is in the future, or a crash under reclaim proof (5.4).
5. **Admission, per candidate row**, all of which must pass:
   - Running workers < `max_jobs`, and the project's workers < `max_jobs_per_project`.
   - Footprint fits: the sum of running footprints plus this job's footprint is within `host_cpus` and `host_memory_mb`. A job's footprint is `containers_per_job * (cpus, memory_mb)`, where `cpus` and `memory_mb` are the per-container limits from `proc.containers(central, project)`. Services and the dev server are among the `containers_per_job`, not added again. The launcher refuses a container start for a job that already has `containers_per_job` running containers labelled `factory.job=<job>`, so a job with more parallel reviewers than the cap gets a failed stage with that reason, never more containers than its footprint.
   - Budget room from `run --room`: today's room is at least the project's effective `stage_budget_usd`; for a `resume` row, the job's room is above 0. A `daily_spent` answer pauses the project as code 3 would; a `held_by_reservations` answer pauses it as code 9 would. This is advisory; the real reservation stays in the worker's `reserve()` before each attempt.
   - Quota room from the same answer, at the project's own `QUOTA_PCT`. With no reading, admission passes unless a quota pause is in force.
6. **Dispatch.**
   1. For a `new` row: `job create <issue>` under `repo.lock`, which closes the numbering race and the clone race.
   2. `claim.claim(JOBS, job_id, owner, lease)`, with `owner = sched-<pid>-<uuid8>-<n>`. A held claim means another process works the job: skip it.
   3. Write the `workers.json` entry, then spawn the worker (5.4). If the spawn fails, release the claim and remove the entry.
   4. Append a `dispatch` row.
7. Write `status.json`.

**Locks.** The engine clone lock `repo.lock` covers `update_checkout()`, `job create` (number and clone), `job import`, the branch pushes in `job`, and `merge_main`. The lock order is fixed and documented in `proc.py`, matching what `job` does today:

`scheduler.lock` → `run.lock` → `jobs/<job>/.lock` → `merge.lock` → `repo.lock` → `budget.lock` → `claims.lock` → `events.lock`

A process holding a lock takes only locks to its right. `cmd_merge` today takes the job's lock, then `merge.lock`, then pushes; with `repo.lock` around the push that is job lock → `merge.lock` → `repo.lock`, in order. A worker's `job advance X` holds X's lock and then `repo.lock` for its push, in order. Two changes in slice 2 make the rest follow the order:

- `cmd_create()` and `cmd_queue()` (and `require_slot()`) read other jobs' `job.json` without `load()`'s lock, through a new lock-free `peek_all()`. `save()` replaces the file whole, so a lock-free read is never half-written; a slot count read a moment early errs the same way it does today across two processes. So `job create` under `repo.lock` takes no other job's lock.
- `job create` writes the new job's `job.json` while holding `repo.lock`, before any other process can know the id (creates are serialised by `repo.lock`, and the claim is taken after `create` returns). It takes the new job's lock only after it has released `repo.lock`. This is the one documented exception, and it cannot deadlock because no other process can hold that lock yet.

`budget.lock`, `claims.lock` and `events.lock` are only ever held for one short read-modify-write. `claim.renew` from `job`'s fencing runs under the job lock, which is before `claims.lock` in the order.

### 5.6 Interaction with `factory run` and `factory loop`

- `factory run <project>` and `factory loop` check `work/.scheduler/scheduler.lock` with `try_lock`. If the scheduler holds it, they refuse with `the scheduler is running; stop it first (work/.scheduler/stop)`.
- A `factory loop` started before the scheduler makes the same check at each interval and exits with that message, instead of looping on refusals.
- The scheduler skips a project whose `run.lock` is held.
- Both keep claiming every job, and both pass their owner to `job` (5.4), so even if both modes ran, claims and fencing would still prevent two processes from working one job. The lock check is a second layer, not the only one.

`factory loop` stays as the single-project path. Once the scheduler has proved itself on the Phase 3 run, the operator can decide whether to retire it (open question 7).

### 5.7 Failure modes

| Failure | Detection | Outcome (fail closed) |
|---|---|---|
| Worker process killed (OOM, `kill -9`) | pid gone, no result file | An `exit` row with kind `crash`. Its claim is not released; it expires after `lease_seconds`. On Linux its children die with it (`PR_SET_PDEATHSIG`), the launch client hangs up and the launcher kills the container. The job is dispatched again only after the claim expired and the launcher's `count` for the job is 0 (5.4). Its open reservation keeps counting until `RESERVATION_LIFE`, which is today's rule and errs toward less spend. The new worker reclaims the claim (`claim-reclaimed` row) and resumes at the recorded stage. |
| Worker traceback or `sys.exit(<message>)` | result file with code 7 | As above: a crash, never a failed stage. The claim is left to expire. |
| A job crashes repeatedly | `exit` rows with kind `crash` for the job in `work/.scheduler/events.jsonl` since its last stage change | Above `max_reclaims`: the scheduler claims the job, calls `job stop <job>` with the reason "the worker crashed N times in <stage>" (a `reclaim-limit` row) and does not dispatch it again. The job is in `needs-human`; `job retry` brings it back. |
| A job fails repeatedly | `backoff.json` | Backoff between dispatches, and `needs-human` at `max_failed_dispatches` (5.4). |
| Scheduler killed | the OS frees `scheduler.lock` | On Linux, workers run in their own session with their output in log files, so they keep running and keep their claims. A restarted scheduler reads `workers.json`, `pauses.json` and `backoff.json`, checks each `pid` (alive, and `/proc/<pid>/cmdline` is `run --worker <job>`), and adopts the live ones (an `adopt` row; their footprint counts). It reads their codes later from their result files. An entry whose pid is gone is reaped by its result file, or as a crash without one. A live pid it cannot confirm counts against capacity and blocks that job until its claim expires: unknown means busy. On Windows, `proc.setup()`'s job object kills workers with the scheduler; their claims expire and they are recovered as crashes. Adoption is Linux-only (slice 7b). |
| Scheduler starts and finds `work/.scheduler/stop` | stop file present at start | It refuses to start with `work/.scheduler/stop exists; delete it to start the scheduler`. It never deletes the file itself. |
| `control` restarted | all processes gone | Claims expire after `lease_seconds`; job containers are gone with their launch clients, which the `count` check confirms. The operator starts the scheduler again (5.9); it re-reads pauses and backoff; jobs resume at their recorded stages. |
| Heartbeat thread stalls while a stage or other long call runs | the claim expires | Another worker may reclaim the job, but only after the `count` check shows the first worker's containers gone. If the first worker's process is still alive, its next `renew` fails, `lost` is set and its child is killed; any `job` write it then attempts is refused by fencing (exit 75), so it writes nothing. Slice 1 tests the heartbeat path; slice 2b tests fencing. |
| A worker's `job merge` waits for CI for minutes | none needed | The scheduler never waits on a job lock: it reads the queue with `job queue --read` and every subprocess has a timeout (5.4). Reaping, stop and drain checks and other projects carry on. |
| Clock jump on the host | claims use `time.time()` | A forward jump can expire live claims early; the owner's next renew fails, fencing refuses its writes and it stops (no double work, at worst a lost stage). A backward jump delays recovery. Open question 1 asks whether to move to `time.monotonic()` plus a boot id. |
| Unreadable or invalid claim file | `claim._valid()` | Held forever, as today. The scheduler reports it in `status.json` and never reclaims it. |
| Unreadable `workers.json`, `pauses.json` or `backoff.json`, or an invalid scheduler block | JSON or validation error | At start the scheduler refuses to start, naming the file and key. On a later tick it pauses all dispatch and keeps reaping. It never guesses capacity or drops a pause. |
| Daily budget spent | worker exits 3, or admission | Project paused until 00:00 UTC; other projects continue. |
| Today's room held by running stages | worker exits 9, or admission | Project paused until a reservation settles, re-checked each tick. |
| Quota window full | worker exits 4, or admission | All projects paused until the reset in `quota.json`, or for a fixed 30 minutes when there is no reading or no reset time; the pause is persisted. |
| CI not running on GitHub | worker exits 8 | The project is paused for 10 minutes, so none of its jobs merge while CI is down. |
| Isolation check fails | worker or preamble exits 11 | Every project paused until the operator runs `factory scheduler resume`. |
| A preamble or `job` call hangs | subprocess timeout | Its process group is killed, a `timeout` row is written, and the project is paused for 10 minutes. |
| Disk full while writing state | `os.replace` raises | The tick aborts before dispatch; nothing half-written is read, since every file is written whole and then replaced. |
| Capacity over-declared by the operator | Docker OOM-kills a container | Treated as a stage failure by the existing failure classes. The scheduler cannot see the real host; open question 2. |
| Two creates in one project | `repo.lock` | Serialised; numbers are unique. Slice 2a proves it. |

### 5.8 Reserved budgets

The per-project reservation ledger already holds across processes: `reserve()` takes `jobs/budget.lock`, an OS lock, and writes `reservations.json` in one replace. More workers in the same project do not change that; more projects each have their own ledger and their own daily budget.

What the scheduler adds:

1. **Admission.** It does not start a worker whose project has less than one stage's room (`stage_budget_usd`) left today. Today a run finds this out only when a stage's `reserve()` fails.
2. **Halt kinds.** A daily-budget halt pauses one project until the next UTC day; a halt because running stages hold today's room pauses it only until those reservations settle; a quota halt pauses all projects, since one subscription serves every project.
3. **No early release.** A crashed worker's reservation keeps counting until `RESERVATION_LIFE`, as now. Releasing it when the claim expires would be faster, but it would loosen a control, and the CLI's `--max-budget-usd` can overshoot by its last turn. Any change here is the operator's call (open question 4).

A cross-project daily budget does not exist today. The design leaves room for one central ledger (`work/.scheduler/reservations.json`, taken after the project's `budget.lock` in the lock order), but does not build it unless the operator asks (open question 4).

### 5.9 Windows and drain (RM-051)

- A project with `schedule.windows` gets new dispatches only while the current time is inside one of them. Times are UTC, matching the budget days; `reference/config.md`'s "host clock" wording is changed to "UTC" in slice 8b. The scheduler computes the time with `datetime.now(timezone.utc)`, so the `control` container's time zone does not matter.
- A window is `[start, end)`. When its end is earlier in the week than its start (for example `fri 22:00` to `mon 05:00`), it wraps over the week end: it covers from the start to the end of the week and from the start of the week to the end. A window whose end equals its start is refused by `_windows()` today and stays refused.
- At the end of a window, or when either stop file appears, the scheduler writes `work/.scheduler/drain/<owner>` for each affected worker. The worker checks for it between steps in `process()` and exits 6, leaving the job in its recorded stage. A running stage is not killed at the window end, so a stage can run past the end by up to `stage_timeout_minutes` (open question 8).
- A project without windows is dispatched at any time, as `factory loop` does today.
- The scheduler does not start itself. The operator starts it in `control` (`dc exec -d control factory scheduler`), as with `factory loop` today.

### 5.10 Test hooks

No environment variable moves the clock, shortens a lease or changes a limit in production code.

- **Clock.** The scheduler takes the time from a module-level `now()` function. Tests import the scheduler as a module and replace `now()`; workers never decide pauses, so no subprocess needs a fake clock. The slice 6 and 8 cases run in-process.
- **Lease.** `proc.lease_seconds(central)` validates 60 to 3600. The heartbeat is `claim.heartbeat(jobs, job, owner, lease, lost)`, which takes its lease as an argument; slice 1's tests import it and call it with a 6-second lease directly. The stage-kill test loads `run` as a module and calls `watch()` with a stand-in child and the `lost` event set.

## 6. Security and trust boundaries

| Container | Holds | Role in this design |
|---|---|---|
| `control` | `GH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` (compose environment), the factory home, job records | runs the scheduler and its workers. No new credential. Workers inherit the environment as `factory run` does; `run` strips `TOKENS` (the GitHub tokens) before agent stages, and in docker mode agent stages run in job containers that get only `proc.JOB_ENV` names. Workers still hold `CLAUDE_CODE_OAUTH_TOKEN` in their own environment, so `max_jobs` above 1 is refused unless `runner` is `docker`: in local mode, agent stages and checks run as processes on `control`, without the launcher's hang-up kill. |
| `launcher` | the Docker socket; no network | Two additions: it refuses a container start for a job that already has `containers_per_job` running containers (counted by the `factory.job` and `factory.project` labels), and it answers a read-only `count` request with that number. It decides the image and limits itself from the central config (`proc.containers`), so a worker cannot ask for more than the central limit. The scheduler sends only `count`. |
| `egress-model` | the model login | unchanged. |
| job containers | no secret | unchanged. They must never see `work/.scheduler/` or `jobs/claims/`. The launcher mounts only a job's working copy, its output folder, its input copy, its session folder, `checks.sh` and the cache (`launcher` docstring); slice 4a adds a test that no mount source is under `work/.scheduler/` or `jobs/claims/`. |

Untrusted input paths, and how each is handled:

- **Issue titles** become job ids through `slugify()` (lowercase ASCII words, at most four). The scheduler uses the id only as a file name it got from `job create`, never in a shell string; workers get it as one `argv` entry.
- **`job queue --read` output** is tab-separated and its last column is the title. The scheduler reads only the first four columns, as `run.main()` does, and checks that the issue column is digits and the action is one of the known words.
- **Agent outputs** (`/out` files copied by `proc.collect`) are never read by the scheduler. It reads `job.json` (written only by `job`), claim files, `workers.json`, result files and its own state (written only by the engine), and `run --room` output (engine code).
- **Exit codes and result files** come from the worker process, which is engine code. An agent cannot set them: stages run in containers, and their results reach the worker only as files `job` validates. A result file that fails to parse, or whose owner or job does not match the `workers.json` entry, is treated as a crash.
- **`workers.json` pids** are checked against the process's command line before adoption, so a recycled pid is not taken for a worker.

The scheduler adds no network access, no GitHub call of its own beyond the existing scripts, and no model call.

## 7. How the operator stays in control

- **Tighter than today by default.** `max_jobs` defaults to 1 across all projects, where today each project can run its own `factory run` at once (5.3). `max_jobs_per_project` is 1 until RM-092. Raising either is a central-config edit, recorded by `proc.record_policy()` as a policy revision like any other change, and read on the next tick.
- **Only the operator starts it.** Nothing in the engine starts the scheduler, raises `max_jobs`, or edits the scheduler block.
- **Controls only tighten.** A project cannot set the scheduler block: `profile_problem()` refuses it. A project's `concurrency`, budgets and quota thresholds still apply and can only lower the effective limit. Windows can only reduce when a project runs.
- **Stop at any time.** `work/.scheduler/stop` drains every worker at its next step boundary. `work/<project>/stop` stops one project and cancels its running checks (existing gate behaviour). Killing the scheduler stops new dispatch at once; running workers finish their current step and the operator can stop them with the stop files.
- **Pauses survive restarts.** Budget, quota, CI and isolation pauses are in `pauses.json`; an isolation pause lifts only with `factory scheduler resume`.
- **Visible.** `factory scheduler status` prints workers, footprints, pauses, backoff and the last events, read-only. `status.json` feeds the dashboard. Every dispatch, exit, reclaim, pause and refusal is a row in `work/.scheduler/events.jsonl`; each worker's output is in `work/.scheduler/logs/`.
- **Every job that stops still stops for the operator.** Merge rules, always-stop rules and `unattended_merge` are untouched. A job past `max_reclaims` or `max_failed_dispatches` goes to `needs-human`.
- **The Claude subscription stays the only engine.** Workers run stages through the existing `run` path; no API key or provider is added.

## 8. Slice plan

Each slice is one stacked PR, about 5 files and 150 changed lines at most, with the RM number in its title, a CHANGELOG line and the build plan status updated when behaviour changes. Every test is a plain `test_*` function run by `scripts/test.sh`, with stand-ins for `gh` and `claude` and no network. A slice that would pass the cap is split again before it is built.

### Slice 1: heartbeat lease (RM-014)

- Files: `factory/bin/run`, `factory/bin/claim.py`, `factory/bin/proc.py` (`lease_seconds()`), `factory/test_claims.py`, `CHANGELOG.md`.
- Change: `claim.heartbeat()` renews the claim every `lease / 3`; `LEASE` comes from `proc.lease_seconds(central)`, which reads `scheduler.lease_seconds` (default 300) and refuses the run, naming the key, unless it is a whole number from 60 to 3600 (so 0, a string, a negative number or `1e9` never reach `LEASE`); a lost claim kills the running child's process group; the claim file records `pid`. Removes the `# ponytail:` comment on `LEASE`.
- Acceptance: a heartbeat longer than the lease keeps its claim; a claim overwritten by another owner sets `lost` within one heartbeat interval and kills the child; an invalid `lease_seconds` refuses the run.
- Test: `test_a_heartbeat_keeps_a_claim_past_its_lease` and `test_a_lost_claim_kills_the_child`, calling `claim.heartbeat` and `watch()` in-process with a 6-second lease (5.10); `test_an_invalid_lease_refuses_the_run` for 0, `"300"`, -5 and `1e9`. The first fails on `sprint/weekend` today (no heartbeat), passes after.

### Slice 1b: stage processes die with the worker on Linux (RM-014)

- Files: `factory/bin/proc.py` (`PR_SET_PDEATHSIG` in a `preexec_fn` for `run_command` and `watch()` children; group kill on exit), `factory/bin/run`, `factory/test_launcher.py` or a new `factory/test_orphans.py`.
- Acceptance: after `kill -9` of a worker running a stand-in stage that sleeps silently, the stage process and its launch client are gone within 5 seconds.
- Test: `test_a_killed_worker_takes_its_stage_with_it` (Linux; skipped on Windows, where the job object already does this). Fails today (the child survives), passes after.

### Slice 2a: engine clone lock, lock order and unique job numbers (RM-014)

- Files: `factory/bin/proc.py` (`repo_lock()` and the lock-order comment), `factory/bin/job` (`peek_all()` for `cmd_create`, `require_slot` and `cmd_queue`; `repo.lock` around create, import, pushes and merge-main), `factory/bin/run` (`update_checkout`), a new `factory/test_repo_lock.py`.
- Acceptance: two `job create` processes started together for two issues get different numbers; a fetch and an import in one project never overlap; `job create` finishes while another process holds a job's lock and waits for `repo.lock`.
- Test: `test_two_creates_get_different_numbers`, a two-process race with a `go` file, like `test_two_processes_never_both_take_a_job` (fails today: both can pick the same number); `test_create_does_not_deadlock_with_a_pushing_worker`, where one process holds job X's lock and then takes `repo.lock` to push while `job create` runs, both finishing within 30 seconds.

### Slice 2b: fencing `job` writes by owner (RM-014)

- Files: `factory/bin/job` (owner check before `save()`, exit 75), `factory/bin/run` (pass `FACTORY_WORKER_OWNER` to every `job` call), `factory/test_claims.py`.
- Acceptance: a `job advance` with an owner that no longer holds the claim exits 75 and leaves `job.json` byte-identical; with the right owner it writes; with no owner set it writes, as today.
- Test: `test_a_stale_owner_cannot_write_the_job`. Fails today (the write goes through), passes after.

### Slice 3: worker mode, result files and the exit-code map (RM-014)

- Files: `factory/bin/run`, a new `factory/test_worker.py`, `reference/build-plan.md`.
- Change: `run --worker <job_id>` (5.4), the top-level catch, `results/<owner>.json`, `Halt.kind` (`daily`, `daily-held`, `quota`, `ci`) and the one table from cause to code.
- Acceptance: one case per row of the exit-code table: codes 0, 1, 3, 4, 5 (start renew, per-step renew, fenced write), 6, 7 (a traceback and a `sys.exit(<message>)`), 8, 9, 10 and 11, each with the right result file; `factory run` output and exit codes are unchanged.
- Test: the cases above with the existing stand-ins; the existing `test_run.py` suite still passes unchanged. If the cases pass 150 lines, the `Halt` kinds (3, 4, 8, 9) move to a slice 3b.

### Slice 3c: preamble and room as subprocess modes (RM-014)

- Files: `factory/bin/run` (`--preamble`, `--room`; `job queue`'s `merged` transitions moved into the preamble, behind a claim), `factory/bin/job` (`queue --read`), `factory/test_worker.py`.
- Acceptance: `run --preamble` exits 20 when the checkout fails and 11 when isolation fails, without raising past `main`; `run --room` prints the JSON line with the project's own `QUOTA_PCT`; `job queue --read` takes no lock (it returns while another process holds a job's lock) and writes nothing.
- Test: one function per acceptance line.

### Slice 4a: scheduler config validation and refusals (RM-014)

- Files: `factory/bin/proc.py` (`scheduler_settings(central)`, the `scheduler` refusal in `profile_problem()`), `factory/bin/factory` (refusal in `run()` and `loop()`, and `loop()` exiting at its next interval), `factory/test_scheduler.py`, `reference/config.md`.
- Acceptance: an invalid block refuses, naming the key; `max_jobs` above 1 without host capacity refuses; `max_jobs` above 1 with `runner` not `docker` refuses; `max_jobs_per_project` other than 1 refuses; a project `config.json` with a `scheduler` block is refused by `profile_problem()`; `factory run` is refused, and a running `factory loop` exits, while `scheduler.lock` is held; no launcher mount source is under `work/.scheduler/` or `jobs/claims/`.
- Test: one function per acceptance line; the mount check builds the launcher's docker arguments for every role and reads their `--mount` subpaths, as the `mounts()` helper in `factory/test_launcher.py` does.

### Slice 4b: scheduler ledger, single instance and status (RM-014)

- Files: `factory/bin/scheduler` (lock, `workers.json`, `pauses.json`, `backoff.json`, `events.jsonl`, `status` and `resume` subcommands, refusal when `stop` exists at start), `factory/bin/factory` (`factory scheduler`), `factory/test_scheduler.py`.
- Acceptance: a second scheduler is refused; a scheduler started with `work/.scheduler/stop` present refuses; an unreadable state file refuses, naming it; `status` prints and writes nothing.
- Test: one function per acceptance line.

### Slice 5a: footprint and the launcher's per-job cap (RM-014, RM-049)

- Files: `factory/bin/scheduler` (pure `footprint(central, project)` and `fits(running, candidate, settings)`), `factory/bin/launcher` (per-job container cap, `count` request), `factory/test_scheduler.py`, `factory/test_launcher.py`.
- Acceptance: a footprint over `host_memory_mb` is refused even under `max_jobs`; the launcher refuses the container past `containers_per_job` for one job and accepts it for another job; `count` returns the number of a job's running containers.
- Test: pure tests of `footprint` and `fits`; launcher tests with the stand-in docker used by `test_launcher.py`.

### Slice 5b: the dispatch and reap loop (RM-014, RM-049)

- Files: `factory/bin/scheduler`, `factory/test_scheduler.py`.
- Change: the tick in 5.5 without windows: preamble subprocess per project with timeouts, round-robin, admission by `max_jobs`, `max_jobs_per_project` and footprint, serial create, claim, spawn with log files, reap by result file, job backoff and `max_failed_dispatches`.
- Acceptance: with `max_jobs` 2 and two stand-in projects, two workers run at once and a third job waits with a `refuse` row naming capacity; a project with two queued jobs and `concurrency` 2 still gets one worker; a job whose stage keeps failing is dispatched at most 4 times in an hour of fake time and goes to `needs-human` at `max_failed_dispatches`; a preamble that hangs is killed at its timeout and only its project is paused.
- Test: `test_two_projects_two_workers_and_a_held_third`, `test_one_worker_per_project_whatever_concurrency_says`, `test_a_failing_job_backs_off_then_goes_to_a_person` (fake `now()`), `test_a_hung_preamble_pauses_only_its_project`.

### Slice 6: budget and quota admission and pauses (RM-014)

- Files: `factory/bin/scheduler`, `factory/test_scheduler.py`.
- Acceptance: a project whose today's room is below its `stage_budget_usd` is not dispatched and others are; exit 3 pauses one project until 00:00 UTC; exit 9 pauses it only until a reservation settles; exit 4 pauses all until the reset, and for 30 minutes with no reading; exit 8 pauses one project for 10 minutes; exit 11 pauses all until `resume`; every pause survives a scheduler restart; reservations across three concurrent workers never sum past either budget.
- Test: `test_concurrent_reservations_never_pass_the_budget`, three worker processes reserving in a loop against one `reservations.json`, then a sum check; pause cases with a replaced `now()` (5.10).

### Slice 7a: crash detection and the reclaim limit (RM-014)

- Files: `factory/bin/scheduler`, `factory/test_scheduler.py`, `reference/build-plan.md`.
- Change: crash classification (code 7, no result file, signal), the launcher `count` check before reclaim, `max_reclaims` with `job stop`.
- Acceptance: `kill -9` of a worker mid-stage, then the lease, then a `count` of 0, resumes the job at its recorded stage; a `count` above 0 holds it; a worker traceback counts as a crash, not a failed stage; the third crash of one job puts it in `needs-human` with the reason.
- Test: `test_a_killed_worker_is_recovered`, `test_a_traceback_is_a_crash`, `test_a_job_that_keeps_crashing_goes_to_a_person`. On Windows the kill uses `taskkill /F`, as `test_run_lock.py` does.

### Slice 7b: adoption after a scheduler restart (RM-014)

- Files: `factory/bin/scheduler`, `factory/test_scheduler.py`.
- Change: adoption on start (pid alive and `/proc/<pid>/cmdline` is `run --worker <job>`), result files read for adopted workers.
- Acceptance: killing the scheduler alone leaves workers running; the restarted scheduler adopts them, counts their footprint and applies a code 3 or 4 an adopted worker writes; a live pid with another command line is not adopted and blocks its job.
- Test: `test_a_restarted_scheduler_adopts_its_workers`. Linux only: skipped on Windows, where `proc.setup()`'s job object kills workers with the scheduler (5.7).

### Slice 8a: window evaluation (RM-051)

- Files: `factory/bin/scheduler` (pure `in_window(windows, now_utc)`), `factory/test_scheduler.py`.
- Acceptance: UTC times; `[start, end)`; a window across midnight and one across the week end (`fri 22:00` to `mon 05:00`) behave as 5.9 says.
- Test: fixed-time cases.

### Slice 8b: drain (RM-051, with RM-015)

- Files: `factory/bin/scheduler`, `factory/bin/run` (drain check in `process()`), `factory/test_scheduler.py`, `reference/config.md` (the `schedule.windows` row stops saying "Reserved" and says UTC), `reference/build-plan.md`.
- Acceptance: outside its windows a project is not dispatched; at a window end a worker exits 6 at its next step boundary with the job in its stage; the stop file drains every worker and the scheduler exits.
- Test: replaced `now()` cases.

### Slice 9: docs and the Phase 3 proof run (RM-014, RM-049, RM-051)

- Files: `factory/test_scheduler_e2e.py`, `reference/running-the-central-factory.md`, `deploy/README.md`, `README.md`.
- Acceptance: with stand-ins and `max_jobs` 3, three jobs across three projects (one per project until RM-092) run concurrently to `needs-human` or `merged`, with no two claims on one job at any sampled moment, every `job.json` valid JSON at the end, and no reservation sum above a budget; the docs describe how to start, stop, resume and read the scheduler.
- Test: `test_three_jobs_three_projects` samples `jobs/claims/` and `workers.json` every 100 ms during the run. The real-project evidence (RM-072) is gathered by the operator afterwards; the build plan status says "stand-in tested" until then. The Phase 3 criterion's "two real projects" with three jobs needs `max_jobs_per_project` 2 on one of them, so it waits for RM-092 (open question 5).

## 9. Open questions for the operator

1. **Lease and clock.** Is a 300-second lease with a 100-second heartbeat right? Should claims move from wall-clock time to a monotonic clock plus a boot id, so a host clock jump cannot expire live claims?
2. **Host capacity source.** The design uses numbers you declare (`host_cpus`, `host_memory_mb`), because `control` has no Docker socket. Should the launcher instead report `docker info` totals on a new read-only request type? That adds a request to the one process holding the socket.
3. **Footprint per job.** Is `containers_per_job` 4 the right default? The launcher now refuses a fifth container, so a job routed to more parallel reviewers than the cap leaves (`job['agents']['reviewers']`, set by `route`) gets a failed stage. The alternative, computing the footprint per job from its routed reviewers plus services plus the dev server, is tighter for small jobs but cannot be known for a `new` row before `route` runs.
4. **Budgets.** Should a crashed worker's reservation be released when its claim expires (faster recovery, looser) or keep counting until `RESERVATION_LIFE` (today, tighter)? Do you want a cross-project daily budget, given that stage costs are estimates on a flat-rate subscription and the quota gate already covers the shared limit? Admission requires one `stage_budget_usd` of today's room; is that the right minimum?
5. **Same-project concurrency.** Settled for now: one worker per project until RM-092 (5.3), so three concurrent jobs need three projects, or RM-092 for two. Do you want RM-092 before the Phase 3 proof run, or a proof run on three projects first?
6. **Limits.** Are 2 crash reclaims and 5 failed dispatches before `needs-human` right? Are the fixed pauses right: 30 minutes for a quota halt with no reset time, 10 minutes for CI down, a preamble failure or a held job in `merging`?
7. **`factory loop`.** Keep it as the single-project path after the scheduler is proved, or retire it?
8. **Window end.** Drain at the next step boundary (a stage may run up to `stage_timeout_minutes` past the window), or kill the running stage at the window end?
9. **Fairness.** Round-robin across projects, or a priority order you set per project?
10. **Windows support.** On Windows the scheduler cannot outlive its workers' job object, so a scheduler restart recovers its workers as crashes. Is that acceptable, given that production runs in the Linux `control` container, or should workers be spawned outside the job object (`CREATE_BREAKAWAY_FROM_JOB`)?

## 10. Rules this design keeps

- CONTEXT.md rule 5: no secret enters a job container; the scheduler adds none, and `max_jobs` above 1 requires docker mode.
- Rule 6 and 7: always-stop rules, merge modes and supervised defaults are untouched; nothing here can turn on FullAuto or autopilot.
- Rule 8: every limit is enforced in scripts (locks, fencing, admission, the launcher's container cap, exit codes), not in prompts.
- Rule 9: capacity, budget and quota admission land before concurrency is raised.
- Rule 10: no real project, repo, path or person is named; examples use placeholders.
- CONTEXT.md "Not building": no parallel builders in one project before RM-092, no webhook server, no merge queue, no steering of a running stage.
- AGENTS.md: `job` stays the only writer of `job.json`; `factory/` stays standard-library Python (`ctypes` for `PR_SET_PDEATHSIG` is standard library); each slice stays within the size cap.
