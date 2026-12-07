# Remote operations centre, Hermes on Telegram, authenticated remote commands — design

**Status:** proposed, not approved. Docs only; nothing here is built.
**Roadmap:** [`RM-017`](../build-plan.md#feature-register) (Remote Operations Centre and Hermes on Telegram), [`RM-067`](../build-plan.md#feature-register) (Hermes on Telegram Operator Copilot & Watchdog), [`RM-096`](../build-plan.md#feature-register) (authenticated, audited remote console and Hermes actions). Phase 4 in the [5-phase roadmap](../build-plan.md#5-phase-roadmap--authoritative-sequence); exit criterion: "Hermes Telegram alerts and audited remote commands operate with zero GitHub write tokens outside `control`". This spec also answers build-plan open question 5 (the Hermes drop-folder contract) for the Hermes half; the Grok Bot half (`RM-069`) is out of scope.

## Problem

The operator runs the factory from a desk. Away from it, they do not learn that a job is waiting for them, that the line stopped, or that the subscription quota or the daily budget halted the run, until they come back and open the dashboard. When they do learn of it, they cannot act: the dashboard's actions (`RM-094`) accept a POST only from a loopback client with a `localhost`/`127.0.0.1` `Host` and a matching `Origin` (`Handler.do_POST` and `loopback()` in `scripts/factory-dashboard.py`), and the server binds `127.0.0.1` only (`main()`).

The roadmap wants three things: alerts and status on Telegram (`RM-067`), a small set of operator commands from Telegram (`RM-096`), and both without moving a GitHub write token, the model login or any other secret out of the containers that hold them today.

## Goals

1. Alerts on Telegram for the events that need the operator: a job waiting for a person, a stopped line, a quota reading at its threshold or blind, the daily budget reached, a red base, a job ready to merge, a project whose line has gone quiet, and the remote service itself going silent or failing to scan. Limits, stated rather than implied: `run`'s `Halt` is not persisted, so the quota and budget alerts are derived from the readings that cause a halt, not from the halt itself; and a `factory loop` or `factory run` that exits or crashes is detected only indirectly, by the "line quiet" alert (no stage event for `quiet_minutes` while the project has work in a working stage and is not paused). Detecting loop death directly needs a loop heartbeat, which this spec does not add (open question 8).
2. Read-only status on Telegram: projects, jobs by stage, cost today, the quota reading.
3. A fixed, short list of remote commands, each mapped onto an engine path that already exists and already re-checks an approval: pause and resume a project, stop a job, retry a job. Feedback to a job (free text into a write-capable agent) is deliberately left out until a channel exists whose integrity does not rest on `hermes` (open question 9).
4. Every remote command authenticated in `control` (not in the Telegram-facing process), confirmed against exactly what the operator was shown, and written to a tamper-evident audit log.
5. Zero GitHub tokens, zero model login and zero Docker socket in the Telegram-facing container. A Hermes outage or compromise loses no factory state, cannot change configuration, cannot put text in front of an agent, and cannot run a loosening command without a fresh code the operator typed. The residual risk is stated in "Untrusted input paths": a compromised `hermes` can spend each code the operator types on one loosening command of its own choosing from the fixed set (`resume` or `retry` of a listed target).

## Non-goals

- No command changes configuration: no FullAuto, no `merge.mode`, no `unattended_merge`, no budgets, no roadmap autopilot switch-on, no `factory config rollback`, no onboarding, no `factory setup --fix`. Hard rule 7 says only a person at the controls selects FullAuto or autopilot; this spec keeps those to the host.
- No remote merge in the first slices. `approve` (mapping to `job merge`) is an open question below. `rollback` waits for `RM-016`/`RM-071`, which do not exist yet.
- No remote feedback in these slices (goal 3; open question 9).
- No webhook server. CONTEXT.md lists it under "Not building". Hermes uses Telegram's long-polling `getUpdates`, which needs no inbound port.
- No scheduler in Hermes. Scheduled runs stay in `factory loop` and the `RM-015` schedule windows in `control`. Hermes never starts a run; `/resume` only removes the stop file.
- No steering of a stage in progress (CONTEXT.md "Not building").
- No remote mutations from the tunnelled web console in this spec's slices. `RM-057` stays read-only; see "Remote web console" below.
- No free-text model "copilot" answering questions in the first slices. See open question 2.
- No Grok Bot drop folder (`RM-069`) and no external alert intake (`RM-073`).
- No remote service under the local runner. `remote serve` requires `runner: docker` (see "Runner requirement").

## What exists today

| Piece | Where | What it does that this design builds on |
|---|---|---|
| Containers and credentials | `deploy/compose.yaml` | `control` holds `GH_TOKEN` and (for local mode) `CLAUDE_CODE_OAUTH_TOKEN`, and sits on the internal `inside` network behind `egress`. `launcher` holds the Docker socket and has `network_mode: none`. `egress-model` holds the model login and injects it for agent stages only. Job containers are started per stage by the launcher and hold no real credential. |
| Image mount points | `deploy/Dockerfile` | Creates `/run/launcher` and `/run/quota` owned by 10001, because compose fills a new named volume from the image's directory, owner and all; compose's ordering comment relies on it. |
| Allow lists | `deploy/proxy.py` `files()`, `allowed()`; `deploy/allow/base.txt`, `control.txt`; `deploy/allow/.gitignore` | `ALLOW_LIST=control` reads `base.txt` + `control.txt`. Any other value reads `base.txt` + every other `*.txt` (the job list). Project lists are free-named, operator-written `*.txt` files; `.gitignore` ignores `*.txt` except `base.txt` and `control.txt`. A new list name therefore needs a code change, or its file would join the job list. |
| Compose invariants | `scripts/test_compose.py` | Asserts the service set is exactly `control`, `launcher` and the three proxies, that only the launcher has the Docker socket, and network membership. A new service must update these tests. |
| Runner mode | `factory/bin/proc.py` `runner()`; `factory/bin/evidence.py` docstring | `runner` in `$FACTORY_HOME/config.json` is `local` (default) or `docker`. With `local`, agent stages are host processes that can read keys in `$FACTORY_HOME`; only with `docker` do they run in job containers that mount `work/` alone. |
| Approvals | `factory/bin/proc.py` `approval()`, `approved()` | `approval(action, target, shown)` is the first 16 hex characters of a sha256 over the action, the target and exactly what was shown. `approved()` re-hashes at the moment of acting and appends `{"at","approval","target","hash","ok","hsf"}` to the project's `jobs/events.jsonl` under `events.lock`. |
| Dashboard actions (`RM-094`) | `scripts/factory-dashboard.py` `run_retry`, `run_stop`, `run_feedback`, `run_loop`, `run_sync` | Preview without an approval, act with one, refuse when the target changed. `run_loop` writes or removes `work/<project>/stop`. `run_stop` passes the fixed reason `STOP_WHY` on stdin. `FEEDBACK_BODY = 16384` sizes the POST cap for JSON-escaped non-ASCII text. |
| Job commands | `factory/bin/job` `cmd_stop`, `cmd_retry` | `job stop <job>` (reason on stdin; an empty reason fails) moves a running job to `needs-human`. `job retry <job> [<approval>]` previews, then re-checks the approval against `stopped_in`, round, PR, head and cost, and itself calls `proc.approved`. |
| Stage events | `factory/bin/job` `log_event()` | One appended row per stage change in `work/<project>/jobs/events.jsonl`: `at`, `job`, `issue`, `from`, `to`, `round`, `cost_usd`, `pr`, `stopped_in`, `ci_class`, `policy_id`, `hsf`. |
| Stopped line | `factory/bin/job` `stop_the_line()`, `STOPPED` | `jobs/stopped-checks.json`: check name to the open PRs it failed on, written when a check fails on `STOP_LINE_AT` (3) open PRs. |
| Red base | `factory/bin/job` `RED_BASE` | `jobs/red-base.json`: the checks failing on the base's newest commit. |
| Quota | `factory/bin/run` `QUOTA_PCT`, `QUOTA_STATUS`, `over_quota()`; `docs/specs/2026-12-03-quota-gate-design.md` | `work/<project>/quota-status.json`: the last reading (per window `5h`/`7d`: `utilization`, `reset_at`, `status`; plus `observed_at`, `limited_at`) and `blind`. Thresholds are `quota_5h_pct` and `quota_7d_pct`, central in `$FACTORY_HOME/config.json` (95 by default), lowerable per project, never raised. |
| Daily spend | `scripts/factory-dashboard.py` `spent_today()` | Sums today's (UTC) `cost_usd` across `jobs/*/usage.jsonl`, as `run` counts it for `daily_budget_usd`. `run`'s `Halt` is printed, not persisted. |
| Loop and stop file | `factory/bin/factory` `loop()` | Runs the queue, sleeps `--every`, stops when `work/<project>/stop` exists; checks it between runs only (the gate also cancels checks on it). Writes no heartbeat. |
| Keyed, chained records | `factory/bin/evidence.py` | A hash chain signed with HMAC-SHA256 using `$FACTORY_HOME/evidence.key`, mode 0600, outside `work/` so in no job container. The audit log below copies this pattern with its own key. |
| Job-container check | `deploy/verify.py` `job()` | Run before a job's first stage: no GitHub token, no Docker socket, no factory home, read-only root, no way out but the job list. |
| Old config hint | `reference/factory-multi-project-architecture.md` | The legacy `config/projects.yaml` example has an `alert_channel: "telegram:..."` field. The engine does not read it. |

Nothing in the repo talks to Telegram today, and `api.telegram.org` is on no allow list.

## Design

### Shape

```
            Telegram (third party)
                 ▲  getUpdates / sendMessage over HTTPS
                 │
          ┌──────┴───────┐     network: remote (internal)   ┌───────────────┐
          │    hermes    │ ───────────────────────────────▶ │ egress-hermes │ ──▶ api.telegram.org only
          │ TELEGRAM_BOT │                                   └───────────────┘
          │ _TOKEN only  │
          └──┬───────▲───┘
   writes    │       │ reads
 remote-in   ▼       │ remote-out
          ┌──────────┴──────────────────────────────────────┐
          │ control: `factory remote serve`                  │
          │  - parses and authenticates commands             │
          │  - runs them through existing engine paths       │
          │  - watchdog: turns job files into alerts         │
          │  - audit chain in $FACTORY_HOME/remote/          │
          └─────────────────────────────────────────────────┘
```

Two processes, two containers, and two one-way drop folders. `control` never talks to Telegram and never gains a route out. `hermes` never sees the factory home, a GitHub token, the model login, the Docker socket or a job file. The only things that cross are small JSON files with fixed schemas.

### Components

**1. `hermes` container (new compose service).** Same locked anchor as the others (`user: 10001:10001`, `read_only`, `cap_drop: [ALL]`, `no-new-privileges`, `init`). Runs `python /opt/factory/deploy/hermes.py`. Environment: `TELEGRAM_BOT_TOKEN` (passed through from the shell or `deploy/.env`, never in the image), `HTTPS_PROXY=http://egress-hermes:3128`, `HERMES_USER_ID` and `HERMES_CHAT_ID` (a first filter only; `control` re-checks). Networks: `remote` only. Volumes: `remote-in` read-write at `/run/remote-in`, `remote-out` read-only at `/run/remote-out`. Nothing else. `deploy/Dockerfile` creates both mount points owned by 10001, as it does `/run/launcher` and `/run/quota`, so the new named volumes start writable by uid 10001.

`deploy/hermes.py` is a dumb pipe, standard library only:
- Long-polls `getUpdates` (timeout 50 s) through the proxy. For each update that is a `message` in a `private` chat from `HERMES_USER_ID` in `HERMES_CHAT_ID`, it writes one inbox envelope. Everything else is dropped and counted, never forwarded.
- It does not parse commands. The raw text goes to `control`, which owns the grammar.
- Sends each new outbox message with `sendMessage`, plain text (no `parse_mode`, so no Markdown or HTML injection into the operator's chat), in sequence order.
- Writes its own state and heartbeat into `remote-in`.
- Alerts when `control`'s heartbeat or scan in `remote-out` is stale, or reports a failed state (the watchdog's watchdog; see "Liveness").

**2. `egress-hermes` container (new compose service).** `deploy/proxy.py` with `ALLOW_LIST=hermes`, on `remote` and `outside`. The list file is `deploy/allow/_hermes.txt`. A leading underscore is reserved for factory-owned lists: `files("hermes")` returns `[ALLOW / "_hermes.txt"]` only (not `base.txt`), and `files()` for the job list skips every `_*.txt` as it skips `control.txt`, so an operator's project list cannot take the name by accident and silently become the Telegram list (or drop out of the job list). `deploy/allow/.gitignore` gains `!_hermes.txt`. `_hermes.txt` lists `api.telegram.org`. The reserved prefix is documented in `deploy/README.md`. Without the `files()` change, adding the file would put Telegram on every job container's list; slice 6a's test proves it does not.

**3. `factory remote serve` (new, in `control`).** A long-running engine process, started by the operator the same way as `factory loop` (`docker compose exec -d control factory remote serve`). Its code lives in a new `factory/bin/remote.py` (standard library only, docstring with usage, per AGENTS.md). Each tick (2 s) it reloads and validates the config, reads new inbox envelopes, and rewrites its heartbeat; every 30 s it runs the watchdog scan. It runs engine commands only as fixed argv lists through `factory`'s existing entry points (`factory job <project> stop|retry`, and the shared pause/resume helper below), never a shell string and never text from the message as an argument other than validated identifiers.

It holds a lock (`$FACTORY_HOME/remote/serve.lock`, via `proc.try_lock`) so a second `serve` is refused, as `factory run` refuses a second run.

**4. Shared pause/resume helper.** `run_loop` in `scripts/factory-dashboard.py` holds the only stop-file write with an approval. Slice 4c moves its body into `factory/bin/proc.py` (or a small `factory/bin/` helper) so the dashboard and `remote serve` share one implementation, same action names (`pause`, `resume`) and same `shown` (`{"paused": <bool>}`). The helper takes the factory home (or the project's work folder) as an argument read at call time, never a module constant in `proc.py`: `scripts/test_dashboard_loop.py` sets `fd.HOME` at runtime and stubs `fd.FACTORY`, and the dashboard passes its current `HOME` on each call. That is what keeps the test passing unchanged and keeps the moved helper from binding to the real factory home.

### Runner requirement

With `runner: local`, agent stages run as host processes inside `control` with the same uid as `serve` (`evidence.py`'s docstring says so for `evidence.key`). Such an agent could read `remote/totp.key` and mint codes, edit `remote/state.json` (clear `locked`, add pending entries, rewind `totp_last_step`), read `remote/audit.key` and re-sign the audit chain, and write `remote-out` (forged alerts, a fake heartbeat). None of the controls below hold against that.

So `remote serve` refuses to start unless `proc.runner()` is `docker`, and names the reason. It re-reads `runner` on every config reload; if it changes to anything else while running, `serve` stops acting on commands, writes `state: "runner-local"` in its heartbeat (which `hermes` reports, see "Liveness"), and exits. `factory remote init` and `enroll` refuse under the local runner too, so no key is created where an agent could read it.

### State and files

All `control`-side remote state lives in `$FACTORY_HOME/remote/`, outside `work/`, so the launcher never mounts it into a job container (the `evidence.key` precedent).

| File | Writer | Readers | Content |
|---|---|---|---|
| `$FACTORY_HOME/config.json` → `remote` block | operator (host) | `remote serve` | see "Configuration" |
| `remote/totp.key` | `factory remote enroll` (host, TTY) | `remote serve` | 20 random bytes, mode 0600 |
| `remote/audit.key` | `factory remote init` (host, TTY) | `remote serve`, `factory remote audit verify` | 32 random bytes, mode 0600 |
| `remote/audit.jsonl` | `remote serve`; `init`, `unlock`, `reset-state` (each only while `serve.lock` is free) | `factory remote audit verify` | hash-chained rows, below |
| `remote/state.json` | `remote serve`; `init`, `unlock`, `reset-state` (each only while `serve.lock` is free); all by atomic rename | `remote serve`, `audit verify` | see below |
| `remote/status.json` | `remote serve` (atomic rename) | dashboard (read-only) | `{"v", "at", "enabled", "locked", "hermes_at", "hermes_age_s", "last_audit": {"at","command","decision"}, "state"}` |
| `remote/serve.lock` | `remote serve`, host commands | — | the single-instance lock |
| `remote-in/in/<seq>.json` | `hermes` (atomic rename) | `control` (read-only mount) | inbox envelope |
| `remote-in/hermes.json` | `hermes` (atomic rename) | `control` | Hermes state and heartbeat |
| `remote-out/out/<seq>.json` | `control` (atomic rename) | `hermes` (read-only mount) | outbox message |
| `remote-out/heartbeat.json` | `control` (atomic rename) | `hermes` | `control`'s heartbeat |

**Single writer at a time.** Each file has one writer at any moment. `state.json` and `audit.jsonl` are written by `serve` while it runs; the host commands that also write them (`init`, `unlock`, `reset-state`) take `serve.lock` first and refuse while it is held ("stop `remote serve` first"), so an `unlock` cannot be undone by `serve` rewriting `state.json` from memory, and a `reset-state` cannot race it. Neither side deletes the other's files: `hermes` prunes its own `in/` files whose `seq` is at or below `control`'s `acked_through` (in `heartbeat.json`), and `control` prunes `out/` files at or below `hermes.json`'s `sent_through`, and beyond that to the newest 1000 messages (see "Failure modes").

**Atomic writes, both directions.** Every file above is written to a temporary name in the same folder that cannot match the reader's pattern (`.<seq>.json.tmp`, `.heartbeat.json.tmp`), flushed, then renamed into place. Readers list only names matching `^[0-9]+\.json$` (in/out) or the fixed names, and ignore temporary and dot files rather than refusing them, so a half-written file is never seen as `malformed` and never sent. A file that matches the pattern but fails to parse is refused as `malformed`, as before.

**Host-only commands.** `factory remote init`, `enroll`, `unlock`, `reset-state` and `audit verify` run inside `control` through `docker compose exec -it control factory remote <cmd>`. "Host only" is enforced, not assumed: each refuses unless stdin is a terminal, refuses under the local runner, and (except `audit verify`, which only reads) refuses while `serve.lock` is held. Under the docker runner the only other processes in `control` are the engine's own (`factory run`, `loop`), which never call `remote`; job agents run in job containers without the factory home. Each command that changes state appends an audit row (`step: "host"`, `command: "unlock"` etc.), so every lock cleared or state reset is in the chain.

**`factory remote init`** (host, TTY, docker runner). Creates `remote/`, `audit.key`, an empty `audit.jsonl` with one genesis row, and a fresh `state.json` whose `inbox_through` is the highest `seq` present in `remote-in/in/` (or `hermes.json`'s `inbox_next - 1`, whichever is higher) and whose watch offsets are initialised to the current files (see "Watchdog"). It refuses if any of the three files already exists. `serve` never creates any of them:

- `state.json` missing or unreadable: refuse to start, name the file.
- `audit.key` missing: refuse to start. If `audit.jsonl` exists without its key, the message says the chain cannot be verified and the operator decides (archive the log by hand, then `init`).
- `audit.jsonl` missing while `state.json` records a non-zero `audit_head.count`: refuse to start (the log was deleted).
- The chain does not verify, or its last row does not match `state.json`'s `audit_head`: refuse to start.

Deleting `audit.key` and `audit.jsonl` together therefore stops the service rather than silently restarting the chain; starting a new chain is an explicit, TTY-only host step.

**Inbox envelope** (`remote-in/in/<seq>.json`, at most 32 KiB):

```json
{"v": 1, "seq": 41, "at": "2026-12-06T02:10:00Z", "source": "telegram",
 "update_id": 918273645, "from": 123456789, "chat": 123456789, "chat_type": "private",
 "message_id": 77, "text": "/stop alpha 004-dark-mode"}
```

`text` is at most 4096 characters (Telegram's own message limit). `hermes` writes with `ensure_ascii=False` (UTF-8), so 4096 characters is at most 16 KiB of text; the 32 KiB cap on the file's bytes leaves room for the other fields and for escaped control characters, and slice 1 tests a 4000-character non-ASCII text (including astral characters) as accepted. Unknown keys, a missing key, a wrong type, a non-integer `seq`, a `seq` at or below `inbox_through`, a file over the size cap, a symlink, or anything but a regular file is refused and audited as `malformed`. Files are opened without following links, as `proc.read_output` does for job output folders.

**Inbox order and gaps.** `control` processes `seq` values in order, starting at `inbox_through + 1`. If that file is absent but a higher `seq` is present, `control` waits up to 60 s (the file may still be renamed into place), then audits `gap` with the missing range, advances `inbox_through` past it and goes on. Skipping a lost message fails safe: a command that never arrived is a command not run, and the operator sees no reply to it.

**Inbox limits.** A compromised or looping `hermes` must not be able to flood `control` or the audit log. Per tick `control` reads at most 20 envelopes. If `remote-in/in/` holds more than 500 matching files, `control` fails closed: it processes nothing, sets `flooded: true` in `state.json`, writes one critical alert and one audit row, and stays flooded until `factory remote reset-state` at the host. Refusals of the same reason (`malformed`, `identity`) are audited one row each up to 30 per hour; beyond that one summary row per hour carries the count.

**Outbox message** (`remote-out/out/<seq>.json`):

```json
{"v": 1, "seq": 120, "at": "2026-12-06T02:10:01Z", "kind": "reply", "reply_to": 41,
 "severity": null, "key": null, "text": "alpha 004-dark-mode: build, round 2, PR #12. ..."}
```

`kind` is `alert`, `reply` or `notice`. `severity` (alerts only) is `critical`, `high`, `warning` or `info`. `key` (alerts only) is the dedupe key. `text` is plain text, at most 3500 characters. Every job-derived string in it (reasons, check names, job ids from files) is truncated and stripped of control characters (Unicode category `Cc` other than newline, plus bidirectional overrides) before it is written.

**Heartbeats.**

- `remote-out/heartbeat.json`: `{"v": 1, "at", "hsf", "state", "acked_through": <inbox seq>, "locked": <bool>, "scan": {"at", "ok": <bool>, "errors": {"<project>": "<reason>"}}, "audit_head": {"count", "hash"}}`. `state` is `ok`, `disabled`, `config-invalid`, `runner-local` or `flooded`.
- `remote-in/hermes.json`: `{"v": 1, "at", "inbox_next": <next inbox seq>, "sent_through": <outbox seq>, "last_update_id", "dropped": <count>}`. On start, `hermes` sets its next `seq` to the highest of `inbox_next`, (highest `seq` file in `in/`) + 1 and `acked_through` + 1, so a restart after its `in/` files were pruned never reuses a `seq` that `control` would refuse as non-increasing.

**`remote/state.json`:**

```json
{"v": 1,
 "inbox_through": 41,
 "outbox_next": 121,
 "totp_last_step": 58712345,
 "totp_failures": [{"at": "..."}],
 "locked": false,
 "flooded": false,
 "audit_head": {"count": 812, "hash": "<sha256 of the last row>"},
 "hermes_seen": {"at": "...", "sent_through": 119},
 "pending": {"<approval>": {"command": "retry", "project": "alpha", "job": "004-dark-mode",
                              "shown": {...}, "class": "loosen", "expires": "...", "inbox_seq": 40}},
 "watch": {"alpha": {"events_offset": 18234, "events_head": "<sha256 of the first line>",
                     "last_event_at": "...", "stopped": ["lint"], "red_base": "<sha256>",
                     "quota_alerted": null, "budget_alerted_day": null, "quiet_alerted": null}},
 "alerted": {"<key>": "2026-12-06T02:00:00Z"}}
```

`pending` holds at most one `loosen` entry at a time: a second loosening preview while one is pending is refused ("one loosening request at a time; `/cancel` the first"). Tightening entries are not limited to one but expire in `confirm_minutes` like the rest.

`factory remote reset-state` (host, TTY, `serve.lock` free) writes a fresh `state.json` whose `inbox_through` is the highest `seq` present (so nothing old is replayed), whose watch offsets are initialised to the current files with one notice (see "Watchdog"), and which keeps `audit_head`, `totp_last_step` and `locked` from the old file when it is readable (a reset does not clear a lockout or re-open a spent TOTP step; `unlock` does the first, nothing does the second). It also clears `flooded`. It is audited.

**Audit row** (`remote/audit.jsonl`), modelled on `factory/bin/evidence.py`:

```json
{"n": 812, "at": "...", "inbox_seq": 41, "from": 123456789, "chat": 123456789, "command": "stop",
 "project": "alpha", "job": "004-dark-mode", "text_sha256": "...", "class": "tighten",
 "step": "confirm", "approval": "3f9c0d1e2a4b5c6d", "totp": "ok|bad|replay|n/a",
 "decision": "ran|refused|previewed|expired|malformed|locked|gap|flooded|host", "reason": "...",
 "exit": 0, "hsf": "0.x.y+abc1234", "prev": "<sha256 of previous row>", "mac": "<hmac-sha256>"}
```

The TOTP code itself is never written to the audit log; the message text's sha256 is. `n` counts rows from the genesis row (0).

**Tail anchor.** A hash chain with a MAC per row detects an altered, removed or reordered row in the middle, but not the last N rows cut off the end. So `serve` records the last row's `n` and hash as `audit_head` in `state.json` (written after the row, in the same tick) and in `heartbeat.json`. `factory remote audit verify` checks the chain and every MAC, then compares the last row against `state.json`'s `audit_head`, and against `heartbeat.json`'s when it is readable; it names the first bad row, or says "log truncated after row <n>, the anchor records <count>". An attacker would have to change the log, `state.json` and `heartbeat.json` (in another volume) consistently and re-sign with `audit.key`; under the docker runner nothing but `control`'s own processes can write any of them.

Every engine action the command reaches also writes its existing record (`proc.approved`'s row and `log_event`'s row in the project's `events.jsonl`), so the remote audit and the job trail cross-reference by approval hash.

### Configuration

A central-only block in `$FACTORY_HOME/config.json`, validated by `remote serve` at start and on every tick it reloads. On any problem it acts on nothing, names the field in an audit row once per distinct problem, writes `state: "config-invalid"` in its heartbeat (which `hermes` reports, see "Liveness"), and keeps serving heartbeats:

```json
"remote": {
  "enabled": false,
  "telegram": {"user_id": 123456789, "chat_id": 123456789},
  "projects": ["alpha"],
  "commands": ["status", "jobs", "job", "pause", "stop", "resume", "retry"],
  "confirm_minutes": 5,
  "alerts": {"needs_human": true, "line": true, "red_base": true, "quota": true, "budget": true,
             "ready": true, "silent_minutes": 15, "quiet_minutes": 120}
}
```

- `enabled` defaults to `false`. Absent block means off. While off, `serve` acts on nothing and writes `state: "disabled"`.
- `commands` can only list names from the fixed set in code; listing fewer tightens. An unknown name refuses the config. `/ok`, `/cancel` and the read commands' reply to an unknown command are not listable; `/ok` only confirms a pending entry for an enabled command.
- A project's own `config.json` may set `"remote": {"enabled": false}` to opt out of remote commands (tighten); any other `remote` key in a project config is refused, so a project cannot widen the set or change the operator identity.
- Adding a project to `remote.projects` initialises its watch offsets to the current files (see "Watchdog") on the next reload.
- The values are placeholders here; the real ids live only in the private factory home.

### Command grammar and classes

`control` parses `text`. Normalisation, so implementers do not parse it two ways:

- Only the first line is read; any further line refuses the command (`extra lines`). No command takes free text in these slices.
- Leading and trailing whitespace is stripped; runs of spaces and tabs separate tokens.
- The first token must start with `/`. A `@<botname>` suffix on it (`/status@SomeBot`, as Telegram adds in some clients) is removed when `<botname>` matches `[A-Za-z0-9_]{5,32}`; anything else after `@` refuses the command.
- The command name is matched case-insensitively (`/STOP` is `/stop`). Project slugs, job ids and approvals are matched exactly as given (approvals are lower-case hex; TOTP codes are exactly 6 ASCII digits).
- A command with more or fewer tokens than its row below is refused (`wrong arguments`), never parsed by ignoring trailing tokens.

Project and job identifiers must match the existing id patterns (a configured project slug; a job id or issue number as `job` accepts) and be listed in `remote.projects`.

| Command | Class | Engine path | Steps |
|---|---|---|---|
| `/status [<project>]` | read | `factory status`-equivalent read of job files, `spent_today`, `quota-status.json` | immediate reply |
| `/jobs <project>` | read | job files | immediate reply |
| `/job <project> <job>` | read | `job.json`, last `events.jsonl` rows | immediate reply |
| `/pause <project>` | tighten | shared pause helper | preview → `/ok <approval>` |
| `/pause all` | tighten | shared pause helper, once per listed project | preview → `/ok <approval>` (see below) |
| `/stop <project> <job>` | tighten | `proc.approved("stop", ...)` with `run_stop`'s `shown` (stage, round, PR), then `factory job <project> stop <job>` with the fixed reason `REMOTE_STOP_WHY = "Stopped by the operator from Telegram."` on stdin | preview → `/ok <approval>` |
| `/resume <project>` | loosen | shared resume helper | preview → `/ok <approval> <totp>` |
| `/retry <project> <job>` | loosen | `factory job <project> retry <job>` (preview) then `... retry <job> <approval>` | preview → `/ok <approval> <totp>` |
| `/ok <approval> [<totp>]` | — | confirms a pending entry | see "Preview and confirm" |
| `/cancel <approval>` | — | drops a pending request | immediate |

Anything else gets a one-line "unknown command" reply and an audit row. A command name not in `remote.commands` is refused the same way.

**Who computes `shown` and who calls `proc.approved`.** Exactly one place per command, so the approval is logged once and nothing computes `shown` twice:

| Command | Computes `shown` and the approval at preview | Calls `proc.approved` at `/ok` | Then runs |
|---|---|---|---|
| `pause`, `resume` | `control`, through the shared helper (`{"paused": <bool>}`) | `control`, through the shared helper | the helper writes or removes `work/<project>/stop` |
| `stop` | `control`, as `run_stop` does (stage, round, PR) | `control` | `factory job <project> stop <job>` |
| `retry` | `job retry <job>` (preview); `control` takes the printed approval and never computes `shown` itself (it includes the clone head, known only inside `job retry`) | `job retry <job> <approval>` only; `control` does not call it | — |

For `stop`, there is a window between `control`'s `proc.approved` and the `factory job ... stop` subprocess in which a running `factory run` can move the job. The same window exists on the dashboard today. It fails safe: `job stop` only moves a job that is running, and refuses (non-zero exit, reported in the reply and audited `refused`) one that has already left. Holding the job's lock across both steps would need `job` to accept a lock held by its caller, which this spec does not add.

**`/pause all`.** One preview, one approval. `control` lists every project in `remote.projects` that has not opted out, reads each one's paused state, and computes one composite approval: `proc.approval("pause-all", "all", {"<project>": <paused bool>, ...})`. The preview lists which projects will be paused and which are already paused (those are skipped, not refused). On `/ok`, `control` re-reads every project's paused state and recomputes the composite; if any changed, the whole command is refused and nothing is written. Otherwise, for each project not already paused, it calls the shared helper's per-project path (action `pause`, `shown` `{"paused": false}`), so each such project's `events.jsonl` gets its own `proc.approved` row exactly as a single `/pause` would write; already-paused projects get no row. The audit row records the composite approval and the list of projects paused and skipped. If one project's helper call fails (for example its work folder is unwritable), the others still run and the reply names the failure.

**Why the classes differ.** Hard rule 9 and the "controls only tighten" rule: anything that slows or stops the factory errs to the safe side, so it needs the operator's identity and a confirmation but no second factor. Anything that lets work move forward needs a second factor that Telegram does not hold. A stolen Telegram session can therefore pause the factory (a nuisance the operator undoes from the desk) and cannot make it do more.

**Preview and confirm.** For `tighten` and `loosen`, the first message never acts. `control` gets `shown` and the approval as the table above says, stores a pending entry with an expiry of `confirm_minutes` (refusing a second pending `loosen` entry), and replies with what will happen and the approval. The operator replies `/ok <approval>` (tighten) or `/ok <approval> <totp>` (loosen). On `/ok`, `control`:

1. looks up the pending entry (unknown or expired: refuse, audit `expired`);
2. for `loosen`, checks `locked` and then the TOTP (below);
3. runs the per-command confirm path from the table: for `pause`, `resume` and `stop`, re-reads the target and calls `proc.approved(...)`, which re-hashes against the target as it is now and logs the check to the project's `events.jsonl`; for `retry`, passes the approval to `job retry`, which does the same itself. A target that changed since the preview is refused, as on the dashboard;
4. runs the engine command (60 s timeout), captures its exit code and the first line of its output (control characters stripped), and replies with both;
5. removes the pending entry and appends the audit row.

An envelope whose `at` is older than `confirm_minutes` when `control` reads it is refused as `expired` before parsing, so a backlog after an outage cannot replay stale intent.

### Second factor: TOTP

RFC 6238 TOTP (HMAC-SHA1, 30 s step, 6 digits), standard library only (`hmac`, `hashlib`, `struct`, `base64`).

- `factory remote enroll` runs on the host (refused when stdin is not a terminal, under the local runner, or while `serve.lock` is held), writes `remote/totp.key`, and prints the `otpauth://` URI once for the operator's authenticator app. It never goes to Telegram, the outbox or a log.
- Accepted window: the current step and one step either side.
- Replay: a step at or below `totp_last_step` is refused (`totp: replay`), so one code confirms one command.
- Lockout: 5 failed codes within 15 minutes set `locked: true`. While locked, every `loosen` command is refused (`locked`); `read` and `tighten` still work. An alert goes out once. Only `factory remote unlock` on the host clears it (TTY, `serve.lock` free, audited). The lock survives a restart because it is in `state.json`.
- No `totp.key` means no `loosen` command can run; `serve` still serves read and tighten and says why at start.

**What the code does and does not bind.** The TOTP key is in `control` only, and `hermes` cannot mint codes. But the code is not bound to the approval or the command: it is six digits that prove the operator typed something within the last 90 s, and it travels in plain text through `hermes`, which also writes the `from` and `chat` fields and controls everything the operator sees. "Untrusted input paths" states what follows from that.

### Watchdog

The scan reads only files the engine already writes, per project in `remote.projects`:

| Alert | Source | Severity | Dedupe key |
|---|---|---|---|
| Job to `needs-human` | new `events.jsonl` row with `to == "needs-human"` (with `stopped_in` when present) | high | `nh:<project>:<job>:<round>` |
| Job to `needs-info` | new row with `to == "needs-info"` | warning | `ni:<project>:<job>` |
| Job at `approve` (ready for the operator) | new row with `to == "approve"` | info | `ap:<project>:<job>:<round>` |
| Job merged or rejected | new row with `to` in `merged`, `rejected` | info | `end:<project>:<job>` |
| Line stopped | a new key in `stopped-checks.json` | critical | `line:<project>:<check>` |
| Line recovered | a key removed from `stopped-checks.json` | info | `line-ok:<project>:<check>:<at>` |
| Red base | `red-base.json` appears or changes | high | `red:<project>:<sha256 of file>` |
| Quota near or blind | for window `w` in `5h`, `7d`: `quota-status.json`'s `<w>.utilization × 100` ≥ the project's `quota_<w>_pct` (resolved as `run` resolves `QUOTA_PCT`: central value, default 95, lowered by the project's own value, never raised) and `<w>.reset_at` still ahead; or `blind: true` | warning | `quota:<project>:<w>:<w>.reset_at` (`quota:<project>:blind:<observed_at>` for blind) |
| Daily budget reached | `spent_today()` ≥ the project's `daily_budget_usd` | warning | `budget:<project>:<day>` |
| Line quiet | no new `events.jsonl` row for `alerts.quiet_minutes` while the project has a job in a working stage (any stage but `needs-human`, `needs-info`, `approve`, `merged`, `rejected`) and no `work/<project>/stop` | warning | `quiet:<project>:<last_event_at>` |
| Scan failed | the project's scan raised (unreadable file, garbage JSON, a non-object where an object belongs) | high | `scan:<project>:<reason>` |
| Remote lockout | `state.locked` turns true | critical | `lock:<at>` |
| Inbox flooded | `state.flooded` turns true | critical | `flood:<at>` |

**Starting offsets.** Three things would otherwise replay a project's whole history as alerts: a project newly added to `remote.projects`, `reset-state` writing empty `watch` and `alerted`, and `init`. In each case `control` initialises that project's watch entry to the present: `events_offset` to the current file size, `events_head` to the sha256 of the current first line, `stopped` and `red_base` to the current `stopped-checks.json` and `red-base.json`, and `quota_alerted`/`budget_alerted_day` to the current readings' keys. It sends one `notice` per project ("watching alpha from now; earlier events are not alerted").

**Replaced files.** `events.jsonl` is read from the stored byte offset. If the file is shorter than the offset, or its first line's sha256 no longer matches `events_head` (a replaced file of the same length or longer), `control` treats it as replaced: it re-initialises to the present as above and sends one `notice` that events may have been missed. It never rereads from 0. A half-written last line is left for the next scan, as `spent_today()` skips half-written rows.

**Scan errors.** A scan that raises for one project does not stop the others. It writes the project's reason into the heartbeat's `scan.errors`, sets `scan.ok` false, and sends a `scan failed` alert (deduped per reason), not just a log line. The watchdog reads; it never writes into `work/`.

Alert text carries the project slug, job id, stage, round, PR number, cost and the first line of any reason, truncated to 200 characters and stripped of control characters. It never carries issue bodies, diffs, logs, file contents or config values. See open question 3 on project slugs leaving the machine.

### Liveness

- `control` rewrites `remote-out/heartbeat.json` every tick, with the time of the last completed scan in `scan.at`. `hermes` sends "factory silent since <at>" when `at` is older than `silent_minutes`, and "factory not scanning since <at>" when `scan.at` is older than `silent_minutes` even though `at` is fresh (a loop that heartbeats but no longer scans), once each, and "factory back" when it recovers. It sends one message per change of `state` away from `ok` ("remote disabled", "remote config invalid", "remote refuses: local runner", "remote inbox flooded"). This catches `serve` dying, its scan stalling or failing, `control` stopping and the Docker host's containers stalling while `hermes` and the network still run.
- It does not catch `factory loop` or `factory run` exiting while `serve` runs. The "line quiet" alert is the indirect signal for that; open question 8 asks whether to add a loop heartbeat.
- `hermes` rewrites `remote-in/hermes.json` every poll. `control` copies the time it last saw it (and its age) into `remote/status.json` each tick, because the dashboard runs on the host against `FACTORY_HOME` and cannot read the `remote-in` named volume. The dashboard's Settings page shows that age read-only (slice 8). `control` cannot alert the operator that Hermes is down by Telegram, by definition; the dashboard is where that shows.
- If the whole machine or its network is down, nothing can alert. That limit is stated in the operator docs rather than papered over.

### Remote web console

`RM-057`'s tunnelled console stays read-only in these slices. One fact matters for its later design: a local reverse proxy such as a tunnel's `serve` mode connects to the dashboard from `127.0.0.1`, so `loopback()` alone would accept a remote client. Today two further checks refuse it, and both are required: the `Host` check (`localhost` or `127.0.0.1` only) refuses a tunnel that forwards the public host name, and `do_POST`'s `Origin == http://{host}` check refuses a tunnel that rewrites `Host` to `localhost` (many do) but forwards the browser's real `Origin`. A later design must not treat a `Host` rewrite as the only risk. Any future remote listener must be a separate, read-only listener, and remote web actions, if approved later, go through the same inbox contract and TOTP, never by relaxing the dashboard's loopback POST path. This spec does not build either.

### Control flow, one loosening command

1. Operator sends `/retry alpha 004-dark-mode`.
2. `hermes` checks chat type, user and chat id; writes `in/.41.json.tmp`, then renames it to `in/41.json`.
3. `serve` reads it, validates the envelope, checks `from`/`chat` against `remote.telegram`, parses the command, checks it is enabled and the project is listed, that `state.locked` is false and that no other loosening entry is pending.
4. `serve` runs `factory job alpha retry 004-dark-mode` (preview), takes the printed approval, stores a pending entry, writes `out/120.json` with the preview and "reply /ok <approval> <code>", and audits `previewed`.
5. `hermes` sends it.
6. Operator replies `/ok 3f9c0d1e2a4b5c6d 492039`.
7. `serve` finds the pending entry, verifies the TOTP step and records it, runs `factory job alpha retry 004-dark-mode 3f9c0d1e2a4b5c6d` (which re-checks the approval in `cmd_retry` and logs it), replies with the result, audits `ran`.

### Failure modes

Each fails closed: the factory does less, never more.

| Failure | Behaviour |
|---|---|
| `hermes` down or its token revoked | No alerts or commands; the factory runs on unchanged. `control`'s outbox grows; it is pruned to the newest 1000 messages, and a `notice` says how many were dropped when Hermes returns (`sent_through` moves again). |
| `serve` down | Inbox grows unprocessed; `hermes` reports "factory silent". On restart, `serve` processes the backlog in order, but any `/ok` whose pending entry expired is refused, and any envelope older than `confirm_minutes` is refused as `expired`. |
| Malformed, oversized, linked or out-of-order inbox file | Refused, audited `malformed` (rate-limited), `inbox_through` advances past it. A half-written file never reaches this row: it has a temporary name and is ignored until renamed. |
| Missing inbox `seq` | Wait 60 s, then audit `gap` and skip it. |
| More than 500 inbox files | Flooded: nothing processed until `reset-state` at the host; one critical alert. |
| Wrong `from` or `chat` (forged by a compromised `hermes`) | Refused, audited; no reply is sent, so a probe learns nothing. |
| Bad or replayed TOTP | Refused, audited, counted toward lockout. |
| Second loosening preview while one is pending | Refused; reply names the pending approval to `/cancel`. |
| Target changed between preview and `/ok` | `proc.approved` (or `job retry`) refuses; reply says to send the command again. |
| Engine command fails or times out (60 s, as the dashboard's `JOB_TIMEOUT` bounds its calls) | Reply carries the exit code and first line; audited `refused` with the reason. |
| `state.json` missing, `audit.key` missing, `audit.jsonl` missing with a non-zero anchor | `serve` refuses to start and names the file. Only `factory remote init` (TTY, refuses if any file exists) creates them. |
| Audit chain broken or truncated against its anchor | `serve` refuses to start; `factory remote audit verify` names the first bad row or the truncation. The operator decides (host only). |
| Runner is not `docker` | `serve`, `init` and `enroll` refuse; a running `serve` that sees the change stops acting, reports `runner-local`, and exits. |
| Config invalid or `remote.enabled` false | `serve` acts on nothing, still writes heartbeats with `state` naming why, audits the reason once; `hermes` sends one message. |
| A project's scan raises | Other projects still scanned; `scan.ok` false; a `scan failed` alert. |
| Host command while `serve` runs | `init`, `enroll`, `unlock`, `reset-state` refuse: stop `serve` first. |
| Clock skew beyond one TOTP step | Codes fail; lockout after 5; the operator fixes the clock from the desk. Stated in the docs. |
| Telegram delivers an update twice | `update_id` is monotonic; `hermes` keeps `last_update_id` and skips repeats. If a repeat gets through, the second `/ok` finds no pending entry and the TOTP step is already spent. |
| `hermes` restarts with its `in/` pruned | It resumes from the highest of `inbox_next`, its files and `acked_through` + 1; no `seq` is reused. |

## Security and trust boundaries

| Container | Holds | Network | Mounts |
|---|---|---|---|
| `control` | `GH_TOKEN`; `CLAUDE_CODE_OAUTH_TOKEN` (local mode); `remote/totp.key`, `remote/audit.key`, `evidence.key` | `inside` → `egress` (control list) | home, work, launcher socket volume, quota (ro), `remote-in` (ro), `remote-out` (rw) |
| `launcher` | Docker socket | none | launcher, factory-home (ro). That read-only home mount includes `$FACTORY_HOME/remote/`, so the launcher can read `totp.key` and `audit.key`, as it can read `evidence.key` today; it already holds the Docker socket, which is more. It does not mount `remote-in` or `remote-out`. |
| `egress`, `egress-jobs`, `egress-model` | unchanged | unchanged | unchanged |
| `hermes` (new) | `TELEGRAM_BOT_TOKEN` only | `remote` → `egress-hermes` | `remote-in` (rw), `remote-out` (ro) |
| `egress-hermes` (new) | nothing | `remote`, `outside` | `allow/` (ro) |
| job containers | no real credential (unchanged) | unchanged | unchanged; never the home volume, never `remote-*` |

Invariants, each with a test in the slice plan:

1. No GitHub token, model login, Docker socket or factory-home mount in `hermes` or `egress-hermes`. (`scripts/test_compose.py`, and a `verify.py hermes` check run inside the container.)
2. `api.telegram.org` is on the `hermes` list only, never on the control or job list; a project list named `hermes.txt` stays on the job list and `_hermes.txt` never joins it. (`scripts/test_egress_proxy.py`.)
3. `control` gains no route out: it does not join `remote` or `outside`. (`scripts/test_compose.py`.)
4. The launcher never mounts the factory-home volume, `remote-in`, `remote-out` or anything under `$FACTORY_HOME/remote/` into a job container; job mounts come from the work volume by name. (`factory/test_launcher.py`.)
5. Only `control` runs engine commands; `hermes` has no `factory` entry point it can reach that writes state, because it has no factory home.
6. `remote serve`, `init` and `enroll` refuse under the local runner. (`factory/test_remote_serve.py`, `factory/test_remote_host.py`.)

**Untrusted input paths.**

- Everything in `remote-in` is untrusted, including `from` and `chat`: a compromised `hermes` can write any envelope, show the operator any text, and rewrite what the operator sends before it reaches `control`. `control` validates the schema, re-checks identity against fields `hermes` wrote (a check on honest relays and on misconfiguration, not on a compromised one), and requires TOTP for every loosening command.
- **Residual risk, stated honestly.** The TOTP code is not bound to the approval or the command. A compromised `hermes` can create its own pending loosening entry (by writing a `/retry` or `/resume` envelope), show the operator a fake preview of something harmless, and when the operator sends `/ok A 123456`, rewrite it as `/ok B 123456`. The TOTP check passes. So **a compromised relay can spend each code the operator types on one loosening command it picks**. The design bounds what that buys:
  - The loosening set is `resume` and `retry` only, on listed projects and jobs. Each is something the operator might do anyway, and each goes through an engine path that keeps the gate, the protected paths, the always-stop rules and the budgets. No loosening command merges, changes config or carries text.
  - At most one loosening entry is pending at a time, so one code buys at most one command, and a forged pending entry blocks the operator's own loosening request (which the operator notices: their preview is refused, naming an approval they did not ask for).
  - `/feedback` (free text into a write-capable agent) is out of the remote set until a channel exists whose integrity does not rest on `hermes` (open question 9). A compromised relay therefore cannot put attacker text in front of an agent.
  - Every step is in the audit chain, which `hermes` cannot write; the operator can see at the desk which commands ran and against which approval.
  - Binding the code to the command needs the operator's device to see the real approval through a channel `hermes` does not control (for example a TOTP-like code derived from the approval, or a hardware key). Open question 4 asks.
- Outbox text is built by `control` from engine files and is plain text. Job-derived strings (reasons, check names) are truncated and stripped of control characters before they go out.

**What leaves the machine.** Telegram (a third party) sees alert and reply text: project slugs, job ids, stages, PR numbers and costs. It never sees code, diffs, issue bodies, logs, tokens or config. The repo is public and the slugs stay in the private factory home; open question 3 asks whether slugs should be aliased.

## How the operator stays in control

- Remote is off until the operator sets `remote.enabled`, runs `factory remote init` and `enroll`, and starts `serve`, all under the docker runner. Each is a host action; none can be done from Telegram.
- The command set is fixed in code and can only be narrowed in config. No command touches config, merge mode, FullAuto, autopilot, budgets or protected paths, and none carries free text to an agent. Hard rules 6 and 7 are untouched because every command goes through an engine path that already enforces them.
- Every forward-moving command needs a fresh code from the operator's second factor and binds the approval to exactly what was shown. Against a compromised `hermes`, the code limits loosening to one command per code from a two-command set; it does not prove the operator saw the real preview (see "Untrusted input paths").
- Every command, refusal and host action is in a signed, chained audit log anchored at its tail, cross-referenced to the job trail.
- `/pause all` from anywhere, and `docker compose stop hermes` at the desk, are the two kill switches; the first stops work, the second stops remote access. Revoking the bot token in Telegram is the third.
- The operator still merges: no remote merge exists in these slices.

## Slice plan

Stacked PRs, each about 5 files and 150 changed lines or less, each with its own CHANGELOG line and build-plan status update. Tests follow the repo's convention (plain `test_*` functions, bare `assert`, run by `scripts/test.sh`, no network, stand-ins for `gh`, `claude` and Telegram). Each acceptance list has at least one case written first to fail.

**Slice 1 — command contract (`RM-096`).** `factory/bin/remote.py`: envelope validation, inbox file naming (`^[0-9]+\.json$`, temp and dot files ignored), command grammar and normalisation, classes, identity check, config validation (central block, `commands` narrowing, tighten-only project opt-out). Pure functions, no I/O beyond reading a given file without links. Files: `factory/bin/remote.py`, `factory/test_remote.py`, `CHANGELOG.md`, `reference/build-plan.md`.
*Accept:* unknown keys, wrong types, files over 32 KiB, symlinks, `seq` at or below `inbox_through`, wrong `from`/`chat`, group chats, unknown commands, extra lines, extra or missing tokens, an `@` suffix that is not a bot name, unlisted projects, bad job ids, a command not in `commands`, an unknown name in `commands` and a project config that widens `remote` are each refused with a named reason; a 4000-character non-ASCII text (with astral characters) written with `ensure_ascii=False` is accepted; `/STOP@SomeBot  alpha  004-dark-mode` parses as `/stop alpha 004-dark-mode`; `.41.json.tmp` is ignored; valid commands parse to `(command, class, project, job)`.
*Test:* `factory/test_remote.py`, a table of envelopes and texts with the expected parse or refusal.

**Slice 2a — watchdog scan (`RM-067`).** `remote.py` gains `scan(home, state)` returning alerts and the new watch state, including starting offsets, replaced-file detection, the quota threshold resolution and scan errors. Files: `factory/bin/remote.py`, `factory/test_remote_watch.py`, `CHANGELOG.md`.
*Accept:* given fixture `events.jsonl`, `stopped-checks.json`, `red-base.json`, `quota-status.json` and `usage.jsonl` files, one scan yields exactly the alerts in the table, each once; a second yields none; a project with no watch entry starts at the present (no history alerts) with one notice; a shorter `events.jsonl`, and a replaced one of equal or greater length with a different first line, re-initialise to the present with one notice and never reread from 0; a half-written last line is skipped and picked up next scan; quota alerts follow a project's lowered `quota_5h_pct`; "line quiet" fires after `quiet_minutes` only with a working-stage job and no stop file; garbage JSON in one project yields a `scan failed` alert and `scan.ok` false while the other project's alerts still come; nothing under `work/` changes (directory hash before and after).
*Test:* `factory/test_remote_watch.py`.

**Slice 2b — outbox, heartbeat and one tick (`RM-067`).** The atomic outbox writer, `heartbeat.json` (`state`, `acked_through`, `scan`, `audit_head`), `status.json`, outbox pruning, and `factory remote serve --once`. Files: `factory/bin/remote.py`, `factory/bin/factory` (subcommand), `factory/test_remote_tick.py`, `CHANGELOG.md`.
*Accept:* one tick writes outbox files only by rename (no file matching `<seq>.json` is ever partial); the heartbeat carries `acked_through` and the scan result; `out/` files at or below `sent_through` are pruned; with `sent_through` stuck, the outbox is capped at 1000 and the next message after `sent_through` moves is a notice with the dropped count; outbound job-derived text has control characters and bidi overrides stripped; `status.json` copies the Hermes heartbeat age.
*Test:* `factory/test_remote_tick.py`.

**Slice 3a — TOTP (`RM-096`).** RFC 6238 verify, window, replay and lockout over a state dict. Files: `factory/bin/remote.py`, `factory/test_remote_totp.py`, `CHANGELOG.md`.
*Accept:* RFC 6238 Appendix B SHA-1 vectors pass; codes one step either side pass and two steps fail; a reused step fails; 5 failures in 15 minutes lock and survive a save and reload.
*Test:* `factory/test_remote_totp.py`.

**Slice 3b — audit chain and tail anchor (`RM-096`).** Row append, chain and MAC, `audit_head`, and verify. Files: `factory/bin/remote.py`, `factory/test_remote_audit.py`, `CHANGELOG.md`.
*Accept:* verify passes a clean log; names the first altered, removed-from-the-middle or reordered row; reports a log with its last 1 and last 3 rows cut off as truncated against `state.json`'s anchor and against `heartbeat.json`'s; a row whose MAC was made with another key fails; a rate-limited refusal reason writes one summary row per hour beyond 30 rows.
*Test:* `factory/test_remote_audit.py`.

**Slice 3c — host commands (`RM-096`).** `factory remote init|enroll|unlock|reset-state|audit verify`. Files: `factory/bin/remote.py`, `factory/bin/factory`, `factory/test_remote_host.py`, `CHANGELOG.md`.
*Accept:* each refuses without a terminal; `init`, `enroll`, `unlock` and `reset-state` refuse while `serve.lock` is held and under `runner: local`; `init` refuses if any of its files exists, and creates `audit.key` and `totp.key` (via `enroll`) mode 0600 on Linux; `unlock` clears `locked` and writes an audit row; `reset-state` sets `inbox_through` to the highest `seq`, keeps `audit_head`, `totp_last_step` and `locked`, clears `flooded`, initialises watch offsets to the present, and writes an audit row; `enroll` prints the URI to the terminal only.
*Test:* `factory/test_remote_host.py`.

**Slice 4a — serve loop and inbox processing (`RM-096`).** The long-running loop: lock, start checks, config reload every tick, ordered inbox reading with gap handling, per-tick and total-file limits, stale-envelope expiry, and refusals. Files: `factory/bin/remote.py`, `factory/test_remote_serve.py`, `CHANGELOG.md`.
*Accept:* a second `serve` is refused by `serve.lock`; `serve` refuses to start on `runner: local`, a missing `state.json`, a missing `audit.key`, a missing `audit.jsonl` with a non-zero anchor, a broken chain, and a truncated tail; a config edited to invalid between ticks makes the next tick act on nothing with `state: config-invalid`, and a `commands` list narrowed between ticks refuses the removed command on the next tick; a partially written inbox file under a temp name is skipped and processed the tick after it is renamed; a missing `seq` with a later one present is waited on, then audited `gap` and skipped; at most 20 envelopes are processed per tick; 501 inbox files set `flooded` and process nothing; an envelope older than `confirm_minutes` is refused `expired`; `acked_through` in the heartbeat follows `inbox_through`.
*Test:* `factory/test_remote_serve.py`.

**Slice 4b — read commands (`RM-096`).** `status`, `jobs`, `job`, unknown-command replies, `/cancel`. Files: `factory/bin/remote.py`, `factory/test_remote_read.py`, `CHANGELOG.md`.
*Accept:* on a test-drive home, each read command replies with the fields named and no file contents; an unknown command replies once and audits; `/cancel` drops a pending entry; every step has an audit row and the chain verifies.
*Test:* `factory/test_remote_read.py`.

**Slice 4c — tighten commands and the shared helper (`RM-096`).** `pause`, `pause all`, `stop`, `/ok` for tighten. Moves `run_loop`'s body into a shared helper used by both the dashboard and `serve`, taking the home path at call time. Files: `factory/bin/remote.py`, `factory/bin/proc.py`, `scripts/factory-dashboard.py`, `factory/test_remote_tighten.py`, `CHANGELOG.md`.
*Accept:* `/stop` previews; `/ok` with the approval calls `proc.approved` once and moves the job to `needs-human` through `job stop` with `REMOTE_STOP_WHY` on stdin, and `events.jsonl` has exactly one `proc.approved` row; an `/ok` after the job moved is refused; an expired pending entry is refused; `/pause all` with two listed projects, one already paused, previews both, pauses only the other, writes one `proc.approved` row in that project's `events.jsonl` and none in the paused one's; `/pause all` after a project's paused state changed since the preview is refused and writes nothing; `scripts/test_dashboard_loop.py` passes unchanged.
*Test:* `factory/test_remote_tighten.py`, plus the existing `scripts/test_dashboard_loop.py`.

**Slice 5 — loosening commands (`RM-096`).** `resume` and `retry` with TOTP on `/ok`, and the one-pending-loosen rule. Files: `factory/bin/remote.py`, `factory/test_remote_loosen.py`, `CHANGELOG.md`, `reference/build-plan.md`.
*Accept:* each loosening `/ok` without a code, with a bad code, with a replayed code, or while locked is refused and the target is unchanged; a second loosening preview while one is pending is refused; with a good code `retry` runs `job retry <job> <approval>` and `control` writes no `proc.approved` row of its own (only `job retry`'s), and `resume` removes the stop file through the shared helper with one `proc.approved` row; `/feedback` is refused as an unknown command; the audit row never carries the code.
*Test:* `factory/test_remote_loosen.py`.

**Slice 6a — the Hermes allow list (`RM-017`).** `proxy.py`'s `hermes` list and the reserved `_` prefix, `deploy/allow/_hermes.txt`, `.gitignore`. Files: `deploy/proxy.py`, `deploy/allow/_hermes.txt`, `deploy/allow/.gitignore`, `scripts/test_egress_proxy.py`, `CHANGELOG.md`.
*Accept:* `allowed("api.telegram.org", "hermes")` is true and false for `control` and the job list; `allowed("github.com", "hermes")` is false; a project list named `hermes.txt` stays on the job list and does not feed the `hermes` list; any `_*.txt` is never on the job list; `git check-ignore deploy/allow/_hermes.txt` reports it not ignored.
*Test:* `scripts/test_egress_proxy.py` (a new assertion fails before the `files()` change).

**Slice 6b — containers (`RM-017`).** `hermes` and `egress-hermes` services, `remote` network, `remote-in`/`remote-out` volumes, `control`'s two new mounts, and the image's mount points. Files: `deploy/compose.yaml`, `deploy/Dockerfile`, `scripts/test_compose.py`, `factory/test_launcher.py`, `CHANGELOG.md`.
*Accept:* `hermes` has no `GH_TOKEN`, no `CLAUDE_CODE_OAUTH_TOKEN`, no Docker socket, no home or work volume, network `remote` only; `control` is not on `remote` or `outside`; the launcher mounts no `remote-*` volume; the Dockerfile creates `/run/remote-in` and `/run/remote-out` owned by 10001 (asserted on the Dockerfile text, and in the README's manual check that `hermes` can write a file to `remote-in`); `factory/test_launcher.py` asserts a job container's mounts never include the home volume, `remote-*` or a path under `$FACTORY_HOME/remote/`.
*Test:* `scripts/test_compose.py` (the service-set assertion is updated in the same PR), `factory/test_launcher.py`.

**Slice 7a — the Hermes file side (`RM-067`).** `deploy/hermes.py`'s inbox writer, outbox sender loop over an injected send function, `hermes.json`, `seq` recovery, pruning, and the stale-heartbeat, stale-scan and state messages. Files: `deploy/hermes.py`, `scripts/test_hermes_files.py`, `CHANGELOG.md`.
*Accept:* envelopes are written by rename with increasing `seq` and `ensure_ascii=False`; after a restart with `in/` pruned, the next `seq` is above both `inbox_next` and `acked_through`; `in/` files at or below `acked_through` are pruned; outbox messages are sent in order, once, across a restart; a stale `heartbeat.json` produces one "silent" and one "back" message; a fresh heartbeat with a stale `scan.at` produces one "not scanning" message; a heartbeat `state` of `config-invalid`, `disabled`, `runner-local` or `flooded` produces one message per change; a half-written outbox file under a temp name is never sent.
*Test:* `scripts/test_hermes_files.py`.

**Slice 7b — the Telegram side (`RM-067`).** Long-poll `getUpdates` through the proxy, the filter, `sendMessage` plain text, operator steps in `deploy/README.md`. Files: `deploy/hermes.py`, `scripts/test_hermes.py`, `deploy/README.md`, `CHANGELOG.md`.
*Accept:* against a local stand-in Telegram API, messages from the right private chat become envelopes; group chats, other users, edited messages and non-text updates are dropped and counted; a repeated `update_id` is skipped; `sendMessage` is called with no `parse_mode`; the token never appears in any file it writes or in its log.
*Test:* `scripts/test_hermes.py`.

**Slice 8 — operator surface and checks (`RM-017`).** `verify.py hermes` (run in the container: no token but the bot token, no socket, no home, only `api.telegram.org` reachable); dashboard Settings shows remote status read-only from `$FACTORY_HOME/remote/status.json` (enabled, Hermes heartbeat age, locked, last audit row); operator steps in `deploy/README.md`, including the reserved `_` allow-list prefix. Files: `deploy/verify.py`, `scripts/factory-dashboard.py`, `scripts/test_factory_dashboard.py`, `deploy/README.md`, `CHANGELOG.md`.
*Accept:* `verify.py hermes` fails when `GH_TOKEN` is set, when a home path is visible, or when `github.com` is reachable; Settings shows the four fields from `status.json` and no key material, and shows "unknown" when the file is missing; the README's steps go from an empty `remote` block through `init` and `enroll` to a first `/status` reply.
*Test:* `scripts/test_factory_dashboard.py`, plus `verify.py`'s own self-test path.

Exit for these three RM rows: the operator records, on a real project under the docker runner, one alert of each kind delivered, one tightening and one loosening command run and audited, a forged envelope refused, and `audit verify` clean, with `hermes` passing `verify.py hermes`.

## Open questions for the operator

1. **Remote merge.** Should `/approve <project> <job>` (mapping to `job merge`, loosening, TOTP) exist at all? `job merge` keeps the gate, protected paths and always-stop rules, but "operator merges" today means at the desk or on GitHub. Given the residual risk above (a compromised relay can spend a code on a command it picks), the default in this spec is no.
2. **Model copilot.** Do you want natural-language questions answered on Telegram? If so, the proposal is a tool-less agent stage started by `control` through the existing launcher and `egress-model` (so the Claude subscription stays the engine and no login enters `hermes`), reading only an engine-built status digest. It would be a separate RM row. An off-the-shelf Hermes agent holding its own model login inside `hermes` would break goal 5 and is not proposed.
3. **Project names leaving the machine.** Telegram sees project slugs. Keep them, or map each to an alias in the `remote` block?
4. **Second factor.** TOTP from an authenticator app is proposed; it proves freshness, not which command the operator saw. Would you rather bind the code to the approval (for example a hardware key, or an approval-derived code checked on a device `hermes` does not control), or accept Telegram identity alone for `resume` (the least risky loosening command)?
5. **Resume and the loop.** `/resume` removes the stop file but, like the dashboard's RESUME, does not restart an exited `factory loop`. Should `serve` be allowed to start `factory loop` after a TOTP-confirmed resume, or should restarting stay a desk action?
6. **Quiet hours.** Should `info` alerts be held overnight and `critical` ones always sent?
7. **Hermes and the build-plan term.** The reference architecture uses "Hermes" for an orchestrator that triggers runs. This spec narrows it to the Telegram bridge and keeps orchestration in `factory run`. Confirm the narrower meaning, so the glossary can follow.
8. **Loop death.** The "line quiet" alert detects a dead `factory loop` only indirectly and only while work is in a working stage. Should `factory loop` and `factory run` write a heartbeat (and persist `Halt` with its reason) so `serve` can alert directly? That touches `run`, which this spec otherwise leaves alone.
9. **Remote feedback.** `/feedback` was in the first draft and is now out: its text goes to a write-capable agent, and its preview and confirmation both pass through `hermes`, so a compromised relay could substitute attacker text under a code the operator typed. Bring it back only with a channel whose integrity does not rest on `hermes` (open question 4), or not at all?
