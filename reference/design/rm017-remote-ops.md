# Remote operations centre, Hermes on Telegram, authenticated remote commands — design

**Status:** proposed, not approved. Docs only; nothing here is built.
**Roadmap:** [`RM-017`](../build-plan.md#feature-register) (Remote Operations Centre and Hermes on Telegram), [`RM-067`](../build-plan.md#feature-register) (Hermes on Telegram Operator Copilot & Watchdog), [`RM-096`](../build-plan.md#feature-register) (authenticated, audited remote console and Hermes actions). Phase 4 in the [5-phase roadmap](../build-plan.md#5-phase-roadmap--authoritative-sequence); exit criterion: "Hermes Telegram alerts and audited remote commands operate with zero GitHub write tokens outside `control`". This spec also answers build-plan open question 5 (the Hermes drop-folder contract) for the Hermes half; the Grok Bot half (`RM-069`) is out of scope.

## Problem

The operator runs the factory from a desk. Away from it, they do not learn that a job is waiting for them, that the line stopped, or that the subscription quota or the daily budget halted the run, until they come back and open the dashboard. When they do learn of it, they cannot act: the dashboard's actions (`RM-094`) accept a POST only from a loopback client with a `localhost`/`127.0.0.1` `Host` and a matching `Origin` (`Handler.do_POST` and `loopback()` in `scripts/factory-dashboard.py`), and the server binds `127.0.0.1` only (`main()`).

The roadmap wants three things: alerts and status on Telegram (`RM-067`), a small set of operator commands from Telegram (`RM-096`), and both without moving a GitHub write token, the model login or any other secret out of the containers that hold them today.

## Goals

1. Alerts on Telegram for the events that need the operator: a job waiting for a person, a stopped line, a halted run (quota or daily budget), a red base, a job ready to merge, and the factory itself going silent.
2. Read-only status on Telegram: projects, jobs by stage, cost today, the quota reading.
3. A fixed, short list of remote commands, each mapped onto an engine path that already exists and already re-checks an approval: pause and resume a project, stop a job, retry a job, give feedback to a job.
4. Every remote command authenticated in `control` (not in the Telegram-facing process), confirmed against exactly what the operator was shown, and written to a tamper-evident audit log.
5. Zero GitHub tokens, zero model login and zero Docker socket in the Telegram-facing container. A Hermes outage or compromise loses no factory state and cannot loosen any control.

## Non-goals

- No command changes configuration: no FullAuto, no `merge.mode`, no `unattended_merge`, no budgets, no roadmap autopilot switch-on, no `factory config rollback`, no onboarding, no `factory setup --fix`. Hard rule 7 says only a person at the controls selects FullAuto or autopilot; this spec keeps those to the host.
- No remote merge in the first slices. `approve` (mapping to `job merge`) is an open question below. `rollback` waits for `RM-016`/`RM-071`, which do not exist yet.
- No webhook server. CONTEXT.md lists it under "Not building". Hermes uses Telegram's long-polling `getUpdates`, which needs no inbound port.
- No scheduler in Hermes. Scheduled runs stay in `factory loop` and the `RM-015` schedule windows in `control`. Hermes never starts a run; `/resume` only removes the stop file.
- No steering of a stage in progress (CONTEXT.md "Not building"). Feedback still lands between rounds, as `job feedback` does today.
- No remote mutations from the tunnelled web console in this spec's slices. `RM-057` stays read-only; see "Remote web console" below.
- No free-text model "copilot" answering questions in the first slices. See open question 2.
- No Grok Bot drop folder (`RM-069`) and no external alert intake (`RM-073`).

## What exists today

| Piece | Where | What it does that this design builds on |
|---|---|---|
| Containers and credentials | `deploy/compose.yaml` | `control` holds `GH_TOKEN` and (for local mode) `CLAUDE_CODE_OAUTH_TOKEN`, and sits on the internal `inside` network behind `egress`. `launcher` holds the Docker socket and has `network_mode: none`. `egress-model` holds the model login and injects it for agent stages only. Job containers are started per stage by the launcher and hold no real credential. |
| Allow lists | `deploy/proxy.py` `files()`, `allowed()`; `deploy/allow/base.txt`, `control.txt` | `ALLOW_LIST=control` reads `base.txt` + `control.txt`. Any other value reads `base.txt` + every other `*.txt` (the job list). A new list name therefore needs a code change, or its file would join the job list. |
| Compose invariants | `scripts/test_compose.py` | Asserts the service set is exactly `control`, `launcher` and the three proxies, that only the launcher has the Docker socket, and network membership. A new service must update these tests. |
| Approvals | `factory/bin/proc.py` `approval()`, `approved()` | `approval(action, target, shown)` is the first 16 hex characters of a sha256 over the action, the target and exactly what was shown. `approved()` re-hashes at the moment of acting and appends `{"at","approval","target","hash","ok","hsf"}` to the project's `jobs/events.jsonl` under `events.lock`. |
| Dashboard actions (`RM-094`) | `scripts/factory-dashboard.py` `run_retry`, `run_stop`, `run_feedback`, `run_loop`, `run_sync` | Preview without an approval, act with one, refuse when the target changed. `run_loop` writes or removes `work/<project>/stop`. `run_feedback` caps text at 4000 characters and passes it on stdin. |
| Job commands | `factory/bin/job` `cmd_stop`, `cmd_retry`, the `feedback` command | `job stop <job>` (reason on stdin) moves a running job to `needs-human`. `job retry <job> [<approval>]` previews, then re-checks the approval against `stopped_in`, round, PR, head and cost. `job feedback <job>` writes `feedback-<k>.md` and starts a round. |
| Stage events | `factory/bin/job` `log_event()` | One appended row per stage change in `work/<project>/jobs/events.jsonl`: `at`, `job`, `issue`, `from`, `to`, `round`, `cost_usd`, `pr`, `stopped_in`, `ci_class`, `policy_id`, `hsf`. |
| Stopped line | `factory/bin/job` `stop_the_line()`, `STOPPED` | `jobs/stopped-checks.json`: check name to the open PRs it failed on, written when a check fails on `STOP_LINE_AT` (3) open PRs. |
| Red base | `factory/bin/job` `RED_BASE` | `jobs/red-base.json`: the checks failing on the base's newest commit. |
| Quota | `factory/bin/run` `QUOTA_STATUS`; `docs/specs/2026-12-03-quota-gate-design.md` | `work/<project>/quota-status.json`: the last 5h/7d reading plus `blind`. |
| Daily spend | `scripts/factory-dashboard.py` `spent_today()` | Sums today's (UTC) `cost_usd` across `jobs/*/usage.jsonl`, as `run` counts it for `daily_budget_usd`. `run`'s `Halt` is printed, not persisted. |
| Loop and stop file | `factory/bin/factory` `loop()` | Runs the queue, sleeps `--every`, stops when `work/<project>/stop` exists; checks it between runs only (the gate also cancels checks on it). |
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

**1. `hermes` container (new compose service).** Same locked anchor as the others (`user: 10001:10001`, `read_only`, `cap_drop: [ALL]`, `no-new-privileges`, `init`). Runs `python /opt/factory/deploy/hermes.py`. Environment: `TELEGRAM_BOT_TOKEN` (passed through from the shell or `deploy/.env`, never in the image), `HTTPS_PROXY=http://egress-hermes:3128`, `HERMES_USER_ID` and `HERMES_CHAT_ID` (a first filter only; `control` re-checks). Networks: `remote` only. Volumes: `remote-in` read-write at `/run/remote-in`, `remote-out` read-only at `/run/remote-out`. Nothing else.

`deploy/hermes.py` is a dumb pipe, standard library only:
- Long-polls `getUpdates` (timeout 50 s) through the proxy. For each update that is a `message` in a `private` chat from `HERMES_USER_ID` in `HERMES_CHAT_ID`, it writes one inbox envelope. Everything else is dropped and counted, never forwarded.
- It does not parse commands. The raw text goes to `control`, which owns the grammar.
- Sends each new outbox message with `sendMessage`, plain text (no `parse_mode`, so no Markdown or HTML injection into the operator's chat), in sequence order.
- Writes its own state and heartbeat into `remote-in`.
- Alerts when `control`'s heartbeat in `remote-out` is stale (the watchdog's watchdog; see "Liveness").

**2. `egress-hermes` container (new compose service).** `deploy/proxy.py` with `ALLOW_LIST=hermes`, on `remote` and `outside`. `files("hermes")` returns `[ALLOW / "hermes.txt"]` only (not `base.txt`), and `files()` for the job list excludes `hermes.txt` as it excludes `control.txt`. `deploy/allow/hermes.txt` lists `api.telegram.org`. Without the `files()` change, adding `hermes.txt` would put Telegram on every job container's list; slice 6's test proves it does not.

**3. `factory remote serve` (new, in `control`).** A long-running engine process, started by the operator the same way as `factory loop` (`docker compose exec -d control factory remote serve`). Its code lives in a new `factory/bin/remote.py` (standard library only, docstring with usage, per AGENTS.md). Each tick (2 s) it reads new inbox envelopes; every 30 s it runs the watchdog scan; every tick it rewrites its heartbeat. It runs engine commands only as fixed argv lists through `factory`'s existing entry points (`factory job <project> stop|retry|feedback`, and the shared pause/resume helper below), never a shell string and never text from the message as an argument other than validated identifiers.

It holds a lock (`$FACTORY_HOME/remote/serve.lock`, via `proc.try_lock`) so a second `serve` is refused, as `factory run` refuses a second run.

**4. Shared pause/resume helper.** `run_loop` in `scripts/factory-dashboard.py` holds the only stop-file write with an approval. Slice 4 moves its body into `factory/bin/proc.py` (or a small `factory/bin/` helper) so the dashboard and `remote serve` share one implementation, same action names (`pause`, `resume`) and same `shown` (`{"paused": <bool>}`). Behaviour of the dashboard does not change; `scripts/test_dashboard_loop.py` keeps passing unchanged.

### State and files

All `control`-side remote state lives in `$FACTORY_HOME/remote/`, outside `work/`, so the launcher can never mount it into a job container (the `evidence.key` precedent).

| File | Writer | Readers | Content |
|---|---|---|---|
| `$FACTORY_HOME/config.json` → `remote` block | operator (host) | `remote serve` | see "Configuration" |
| `remote/totp.key` | `factory remote enroll` (host, operator) | `remote serve` | 20 random bytes, mode 0600 |
| `remote/audit.key` | `remote serve`, first use | `remote serve`, `factory remote audit verify` | 32 random bytes, mode 0600 |
| `remote/audit.jsonl` | `remote serve` | `factory remote audit verify`, dashboard (read-only) | hash-chained rows, below |
| `remote/state.json` | `remote serve` (atomic rename) | `remote serve` | see below |
| `remote/serve.lock` | `remote serve` | — | the single-instance lock |
| `remote-in/in/<seq>.json` | `hermes` | `control` (read-only mount) | inbox envelope |
| `remote-in/hermes.json` | `hermes` (atomic rename) | `control` | Hermes state and heartbeat |
| `remote-out/out/<seq>.json` | `control` | `hermes` (read-only mount) | outbox message |
| `remote-out/heartbeat.json` | `control` (atomic rename) | `hermes` | `control`'s heartbeat |

Each file has exactly one writer, matching the repo's single-writer rule for job state. Neither side deletes the other's files: `hermes` prunes its own `in/` files whose `seq` is at or below `control`'s acknowledged sequence (published in `heartbeat.json`), and `control` prunes `out/` files at or below `hermes.json`'s `sent_through`.

**Inbox envelope** (`remote-in/in/<seq>.json`, at most 8 KiB):

```json
{"v": 1, "seq": 41, "at": "2026-12-06T02:10:00Z", "source": "telegram",
 "update_id": 918273645, "from": 123456789, "chat": 123456789, "chat_type": "private",
 "message_id": 77, "text": "/stop alpha 004-dark-mode"}
```

`text` is at most 4096 characters (Telegram's own message limit). Unknown keys, a missing key, a wrong type, a non-integer or non-increasing `seq`, a file over the size cap, a symlink, or anything but a regular file is refused and audited as `malformed`. Files are opened without following links, as `proc.read_output` does for job output folders.

**Outbox message** (`remote-out/out/<seq>.json`):

```json
{"v": 1, "seq": 120, "at": "2026-12-06T02:10:01Z", "kind": "reply", "reply_to": 41,
 "severity": null, "key": null, "text": "alpha 004-dark-mode: build, round 2, PR #12. ..."}
```

`kind` is `alert`, `reply` or `notice`. `severity` (alerts only) is `critical`, `high`, `warning` or `info`. `key` (alerts only) is the dedupe key. `text` is plain text, at most 3500 characters.

**Heartbeats.** `remote-out/heartbeat.json`: `{"v": 1, "at", "hsf", "acked_through": <inbox seq>, "locked": <bool>}`. `remote-in/hermes.json`: `{"v": 1, "at", "sent_through": <outbox seq>, "last_update_id", "dropped": <count>}`.

**`remote/state.json`:**

```json
{"v": 1,
 "inbox_through": 41,
 "outbox_next": 121,
 "totp_last_step": 58712345,
 "totp_failures": [{"at": "..."}],
 "locked": false,
 "pending": {"<approval>": {"command": "retry", "project": "alpha", "job": "004-dark-mode",
                              "shown": {...}, "class": "loosen", "expires": "...", "inbox_seq": 40}},
 "watch": {"alpha": {"events_offset": 18234, "stopped": ["lint"], "red_base": [], "quota_alerted": null,
                     "budget_alerted_day": null}},
 "alerted": {"<key>": "2026-12-06T02:00:00Z"}}
```

A missing or unreadable `state.json` fails closed: `serve` refuses to start and names the file, rather than starting from zero and replaying the whole inbox. `factory remote reset-state` (host only) writes a fresh one whose `inbox_through` is the highest `seq` present, so nothing old is replayed.

**Audit row** (`remote/audit.jsonl`), modelled on `factory/bin/evidence.py`:

```json
{"at": "...", "inbox_seq": 41, "from": 123456789, "chat": 123456789, "command": "stop",
 "project": "alpha", "job": "004-dark-mode", "text_sha256": "...", "class": "tighten",
 "step": "confirm", "approval": "3f9c0d1e2a4b5c6d", "totp": "ok|bad|replay|n/a",
 "decision": "ran|refused|previewed|expired|malformed|locked", "reason": "...",
 "exit": 0, "hsf": "0.x.y+abc1234", "prev": "<sha256 of previous row>", "mac": "<hmac-sha256>"}
```

The TOTP code itself and the feedback text are never written to the audit log; the text's sha256 is. `factory remote audit verify` checks the chain and every MAC and names the first bad row. Every engine action the command reaches also writes its existing record (`proc.approved`'s row and `log_event`'s row in the project's `events.jsonl`), so the remote audit and the job trail cross-reference by approval hash.

### Configuration

A central-only block in `$FACTORY_HOME/config.json`, validated by `remote serve` at start and on every tick it reloads (refuse to act and name the field on any problem):

```json
"remote": {
  "enabled": false,
  "telegram": {"user_id": 123456789, "chat_id": 123456789},
  "projects": ["alpha"],
  "commands": ["status", "jobs", "job", "pause", "stop", "resume", "retry", "feedback"],
  "confirm_minutes": 5,
  "alerts": {"needs_human": true, "line": true, "red_base": true, "quota": true, "budget": true,
             "ready": true, "silent_minutes": 15}
}
```

- `enabled` defaults to `false`. Absent block means off.
- `commands` can only list names from the fixed set in code; listing fewer tightens. An unknown name refuses the config.
- A project's own `config.json` may set `"remote": {"enabled": false}` to opt out of remote commands (tighten); any other `remote` key in a project config is refused, so a project cannot widen the set or change the operator identity.
- The values are placeholders here; the real ids live only in the private factory home.

### Command grammar and classes

`control` parses `text`. A command is the first line; only `feedback` reads more lines. Project and job identifiers must match the existing id patterns (a configured project slug; a job id or issue number as `job` accepts) and be listed in `remote.projects`.

| Command | Class | Engine path | Steps |
|---|---|---|---|
| `/status [<project>]` | read | `factory status`-equivalent read of job files, `spent_today`, `quota-status.json` | immediate reply |
| `/jobs <project>` | read | job files | immediate reply |
| `/job <project> <job>` | read | `job.json`, last `events.jsonl` rows | immediate reply |
| `/pause <project>` or `/pause all` | tighten | shared pause helper | preview → `/ok <approval>` |
| `/stop <project> <job>` | tighten | `factory job <project> stop <job>` after `proc.approved("stop", ...)` with `run_stop`'s `shown` (stage, round, PR) | preview → `/ok <approval>` |
| `/resume <project>` | loosen | shared resume helper | preview → `/ok <approval> <totp>` |
| `/retry <project> <job>` | loosen | `factory job <project> retry <job>` (preview) then `... retry <job> <approval>` | preview → `/ok <approval> <totp>` |
| `/feedback <project> <job>` + text on following lines | loosen | `factory job <project> feedback <job>`, text on stdin, `run_feedback`'s `shown` (stage, round, PR, exact text, ≤ 4000 chars, plain text) | preview → `/ok <approval> <totp>` |
| `/cancel <approval>` | — | drops a pending request | immediate |

Anything else gets a one-line "unknown command" reply and an audit row. A command name not in `remote.commands` is refused the same way.

**Why the classes differ.** Hard rule 9 and the "controls only tighten" rule: anything that slows or stops the factory errs to the safe side, so it needs the operator's identity and a confirmation but no second factor. Anything that lets work move forward needs a second factor that Telegram does not hold. A stolen Telegram session can therefore pause the factory (a nuisance the operator undoes from the desk) and cannot make it do more.

**Preview and confirm.** For `tighten` and `loosen`, the first message never acts. `control` computes `shown` exactly as the dashboard does for the same action, computes `proc.approval(action, target, shown)`, stores a pending entry with an expiry of `confirm_minutes`, and replies with what will happen and the approval. The operator replies `/ok <approval>` (tighten) or `/ok <approval> <totp>` (loosen). On `/ok`, `control`:

1. looks up the pending entry (unknown or expired: refuse, audit `expired`);
2. for `loosen`, checks the TOTP (below);
3. re-reads the target and calls `proc.approved(...)`, which re-hashes against the target as it is now and logs the check to the project's `events.jsonl`; a target that changed since the preview is refused, as on the dashboard;
4. runs the engine command, captures its exit code and the first line of its output, and replies with both;
5. removes the pending entry and appends the audit row.

### Second factor: TOTP

RFC 6238 TOTP (HMAC-SHA1, 30 s step, 6 digits), standard library only (`hmac`, `hashlib`, `struct`, `base64`).

- `factory remote enroll` runs on the host (refused when stdin is not a terminal), writes `remote/totp.key`, and prints the `otpauth://` URI once for the operator's authenticator app. It never goes to Telegram, the outbox or a log.
- Accepted window: the current step and one step either side.
- Replay: a step at or below `totp_last_step` is refused (`totp: replay`), so one code confirms one command.
- Lockout: 5 failed codes within 15 minutes set `locked: true`. While locked, every `loosen` command is refused (`locked`); `read` and `tighten` still work. An alert goes out once. Only `factory remote unlock` on the host clears it. The lock survives a restart because it is in `state.json`.
- No `totp.key` means no `loosen` command can run; `serve` still serves read and tighten and says why at start.

The TOTP key is in `control` only. `hermes` relays the six digits as part of the message text and cannot mint them.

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
| Quota near or blind | `quota-status.json` at or over the configured threshold, or `blind: true` | warning | `quota:<project>:<window>:<reset_at>` |
| Daily budget reached | `spent_today()` ≥ the project's `daily_budget_usd` | warning | `budget:<project>:<day>` |
| Remote lockout | `state.locked` turns true | critical | `lock:<at>` |

`events.jsonl` is read from the stored byte offset; a file shorter than the offset (rotated or replaced) resets the offset to 0 and sends one `notice` that alerts may repeat. A half-written last line is left for the next scan, as `spent_today()` skips half-written rows. The watchdog reads; it never writes into `work/`. The daily-budget alert is derived from usage rows because `run`'s `Halt` is not persisted; this spec adds no new writer to `run`.

Alert text carries the project slug, job id, stage, round, PR number, cost and the first line of any reason, truncated to 200 characters. It never carries issue bodies, diffs, logs, file contents, feedback text or config values. See open question 3 on project slugs leaving the machine.

### Liveness

- `control` rewrites `remote-out/heartbeat.json` every tick. `hermes` sends "factory silent since <at>" when it is older than `silent_minutes`, once, and "factory back" when it recovers. This catches `serve` dying, `control` stopping and the Docker host's containers stalling while `hermes` and the network still run.
- `hermes` rewrites `remote-in/hermes.json` every poll. The dashboard's Settings page shows its age read-only (slice 8). `control` cannot alert the operator that Hermes is down by Telegram, by definition; the dashboard is where that shows.
- If the whole machine or its network is down, nothing can alert. That limit is stated in the operator docs rather than papered over.

### Remote web console

`RM-057`'s tunnelled console stays read-only in these slices. One fact matters for its later design: a local reverse proxy such as a tunnel's `serve` mode connects to the dashboard from `127.0.0.1`, so `loopback()` alone would accept a remote client. Today the `Host` check (`localhost` or `127.0.0.1` only) is what refuses it. Any future remote listener must be a separate, read-only listener, and remote web actions, if approved later, go through the same inbox contract and TOTP, never by relaxing the dashboard's loopback POST path. This spec does not build either.

### Control flow, one loosening command

1. Operator sends `/retry alpha 004-dark-mode`.
2. `hermes` checks chat type, user and chat id; writes `in/41.json`.
3. `serve` reads it, validates the envelope, checks `from`/`chat` against `remote.telegram`, parses the command, checks it is enabled and the project is listed, and that `state.locked` is false.
4. `serve` runs `factory job alpha retry 004-dark-mode` (preview), takes the printed approval, stores a pending entry, writes `out/120.json` with the preview and "reply /ok <approval> <code>", and audits `previewed`.
5. `hermes` sends it.
6. Operator replies `/ok 3f9c0d1e2a4b5c6d 492039`.
7. `serve` finds the pending entry, verifies the TOTP step and records it, runs `factory job alpha retry 004-dark-mode 3f9c0d1e2a4b5c6d` (which re-checks the approval in `cmd_retry` and logs it), replies with the result, audits `ran`.

### Failure modes

Each fails closed: the factory does less, never more.

| Failure | Behaviour |
|---|---|
| `hermes` down or its token revoked | No alerts or commands; the factory runs on unchanged. `control`'s outbox grows; it is pruned to the newest 1000 messages, and a `notice` says how many were dropped when Hermes returns. |
| `serve` down | Inbox grows unprocessed; `hermes` reports "factory silent". On restart, `serve` processes the backlog in order, but any `/ok` whose pending entry expired is refused. Commands older than `confirm_minutes` at read time are refused as `expired`, so a backlog cannot replay stale intent. |
| Malformed, oversized, linked or out-of-order inbox file | Refused, audited `malformed`, `inbox_through` advances past it. |
| Wrong `from` or `chat` (forged by a compromised `hermes`) | Refused, audited; no reply is sent, so a probe learns nothing. |
| Bad or replayed TOTP | Refused, audited, counted toward lockout. |
| Target changed between preview and `/ok` | `proc.approved` refuses; reply says to send the command again. |
| Engine command fails or times out (60 s, as the dashboard's `JOB_TIMEOUT` bounds its calls) | Reply carries the exit code and first line; audited `refused` with the reason. |
| `state.json` or `audit.key` missing or unreadable | `serve` refuses to start and names the file. |
| Audit chain broken | `serve` refuses to start; `factory remote audit verify` names the first bad row. The operator decides (host only). |
| Config invalid or `remote.enabled` false | `serve` acts on nothing, still writes heartbeats, and says why once. |
| Clock skew beyond one TOTP step | Codes fail; lockout after 5; the operator fixes the clock from the desk. Stated in the docs. |
| Telegram delivers an update twice | `update_id` is monotonic; `hermes` keeps `last_update_id` and skips repeats. If a repeat gets through, the second `/ok` finds no pending entry and the TOTP step is already spent. |

## Security and trust boundaries

| Container | Holds | Network | Mounts |
|---|---|---|---|
| `control` | `GH_TOKEN`; `CLAUDE_CODE_OAUTH_TOKEN` (local mode); `remote/totp.key`, `remote/audit.key`, `evidence.key` | `inside` → `egress` (control list) | home, work, launcher socket volume, quota (ro), `remote-in` (ro), `remote-out` (rw) |
| `launcher` | Docker socket | none | launcher, factory-home (ro). Not `remote-*` |
| `egress`, `egress-jobs`, `egress-model` | unchanged | unchanged | unchanged |
| `hermes` (new) | `TELEGRAM_BOT_TOKEN` only | `remote` → `egress-hermes` | `remote-in` (rw), `remote-out` (ro) |
| `egress-hermes` (new) | nothing | `remote`, `outside` | `allow/` (ro) |
| job containers | no real credential (unchanged) | unchanged | unchanged; never `remote-*` |

Invariants, each with a test in the slice plan:

1. No GitHub token, model login, Docker socket or factory-home mount in `hermes` or `egress-hermes`. (`scripts/test_compose.py`, and a `verify.py hermes` check run inside the container.)
2. `api.telegram.org` is on the `hermes` list only, never on the control or job list. (`scripts/test_egress_proxy.py`.)
3. `control` gains no route out: it does not join `remote` or `outside`. (`scripts/test_compose.py`.)
4. The launcher never mounts `remote-in`, `remote-out` or `$FACTORY_HOME/remote/` into a job container. (`factory/test_launcher.py`.)
5. Only `control` runs engine commands; `hermes` has no `factory` entry point it can reach that writes state, because it has no factory home.

**Untrusted input paths.**

- Everything in `remote-in` is untrusted, including `from` and `chat`: a compromised `hermes` can write any envelope. `control` validates the schema, re-checks identity, and requires TOTP for every loosening command, so a compromised `hermes` gets at most read replies (which it can already read in `remote-out`) and tightening commands.
- Feedback text is the one path from Telegram into a write-capable agent. It is the operator's own text, confirmed by TOTP with its exact bytes bound into the approval, and it takes the same path a `/factory` PR comment takes today (`job feedback`, stdin, `feedback-<k>.md`). It is never interpreted by `control` and never placed on a command line.
- Outbox text is built by `control` from engine files and is plain text. Job-derived strings (reasons, check names) are truncated and stripped of control characters before they go out.

**What leaves the machine.** Telegram (a third party) sees alert and reply text: project slugs, job ids, stages, PR numbers and costs. It never sees code, diffs, issue bodies, logs, tokens or config. The repo is public and the slugs stay in the private factory home; open question 3 asks whether slugs should be aliased.

## How the operator stays in control

- Remote is off until the operator sets `remote.enabled`, enrolls TOTP and starts `serve`. Each is a host action; none can be done from Telegram.
- The command set is fixed in code and can only be narrowed in config. No command touches config, merge mode, FullAuto, autopilot, budgets or protected paths. Hard rules 6 and 7 are untouched because every command goes through an engine path that already enforces them.
- Every forward-moving command needs the operator's second factor and binds to exactly what they were shown.
- Every command and every refusal is in a signed, chained audit log, cross-referenced to the job trail.
- `/pause all` from anywhere, and `docker compose stop hermes` at the desk, are the two kill switches; the first stops work, the second stops remote access. Revoking the bot token in Telegram is the third.
- The operator still merges: no remote merge exists in these slices.

## Slice plan

Stacked PRs, each about 5 files and 150 changed lines or less, each with its own CHANGELOG line and build-plan status update. Tests follow the repo's convention (plain `test_*` functions, bare `assert`, run by `scripts/test.sh`, no network, stand-ins for `gh`, `claude` and Telegram).

**Slice 1 — command contract (`RM-096`).** `factory/bin/remote.py`: envelope validation, command grammar, classes, identity check, config validation (central block, tighten-only project opt-out). Pure functions, no I/O beyond reading a given file without links. Files: `factory/bin/remote.py`, `factory/test_remote.py`, `CHANGELOG.md`, `reference/build-plan.md`.
*Accept:* unknown keys, wrong types, oversize, symlinks, non-increasing `seq`, wrong `from`/`chat`, group chats, unknown commands, unlisted projects, bad job ids and a project config that widens `remote` are each refused with a named reason; valid commands parse to `(command, class, project, job, text)`.
*Test:* `factory/test_remote.py`, a table of envelopes and texts with the expected parse or refusal; one case written first to fail against a stub that accepts everything.

**Slice 2 — watchdog and outbox (`RM-067`).** `remote.py` gains `scan(home, state)` and the outbox writer; `factory remote serve --once` runs one tick. Files: `factory/bin/remote.py`, `factory/bin/factory` (subcommand), `factory/test_remote_watch.py`, `CHANGELOG.md`.
*Accept:* given fixture `events.jsonl`, `stopped-checks.json`, `red-base.json`, `quota-status.json` and `usage.jsonl` files, one tick writes exactly the alerts in the table, each once; a second tick writes none; a truncated `events.jsonl` resets the offset and writes one notice; a half-written last line is skipped and picked up next tick; nothing under `work/` changes (directory hash before and after).
*Test:* `factory/test_remote_watch.py`.

**Slice 3 — TOTP, audit chain, host commands (`RM-096`).** `remote.py` gains TOTP verify, replay and lockout, and the audit chain; `factory remote enroll|unlock|audit verify|reset-state`. Files: `factory/bin/remote.py`, `factory/bin/factory`, `factory/test_remote_auth.py`, `CHANGELOG.md`.
*Accept:* RFC 6238 Appendix B SHA-1 vectors pass; codes one step either side pass and two steps fail; a reused step fails; 5 failures in 15 minutes lock and survive a reload; `enroll` refuses without a terminal; `audit verify` passes a clean log and names the first altered, removed or reordered row; key files are mode 0600 on Linux.
*Test:* `factory/test_remote_auth.py`.

**Slice 4 — read and tighten commands end to end (`RM-096`).** `serve` processes the inbox: `status`, `jobs`, `job`, `pause`, `stop`, `/ok`, `/cancel`. Moves `run_loop`'s body into a shared helper used by both the dashboard and `serve`. Files: `factory/bin/remote.py`, `factory/bin/proc.py`, `scripts/factory-dashboard.py`, `factory/test_remote_serve.py`, `CHANGELOG.md`.
*Accept:* on a test-drive home with the existing stand-ins, `/stop` previews, `/ok` with the approval moves the job to `needs-human` through `job stop`, and `events.jsonl` has the `proc.approved` row; an `/ok` after the job moved is refused; an expired pending entry is refused; `/pause all` writes every listed project's stop file; every step has an audit row and the chain verifies; `scripts/test_dashboard_loop.py` passes unchanged.
*Test:* `factory/test_remote_serve.py`.

**Slice 5 — loosening commands (`RM-096`).** `resume`, `retry`, `feedback` with TOTP on `/ok`. Files: `factory/bin/remote.py`, `factory/test_remote_loosen.py`, `CHANGELOG.md`, `reference/build-plan.md`.
*Accept:* each loosening `/ok` without a code, with a bad code, with a replayed code, or while locked is refused and the target is unchanged; with a good code it runs the same engine path as the dashboard (`job retry <job> <approval>`, `job feedback <job>` with the text on stdin, stop-file removal); feedback over 4000 characters or with control characters is refused at preview; the audit row carries the text's sha256 and never the text or the code.
*Test:* `factory/test_remote_loosen.py`.

**Slice 6 — containers and allow list (`RM-017`).** `hermes` and `egress-hermes` services, `remote` network, `remote-in`/`remote-out` volumes, `control`'s two new mounts, `proxy.py`'s `hermes` list, `deploy/allow/hermes.txt`. Files: `deploy/compose.yaml`, `deploy/proxy.py`, `deploy/allow/hermes.txt`, `scripts/test_compose.py`, `scripts/test_egress_proxy.py`.
*Accept:* `hermes` has no `GH_TOKEN`, no `CLAUDE_CODE_OAUTH_TOKEN`, no Docker socket, no home or work volume, network `remote` only; `control` is not on `remote` or `outside`; the launcher mounts no `remote-*` volume; `allowed("api.telegram.org", "hermes")` is true and false for `control` and `job`; `allowed("github.com", "hermes")` is false.
*Test:* `scripts/test_compose.py`, `scripts/test_egress_proxy.py` (the service-set assertion is updated in the same PR, and a new assertion fails before the `files()` change).

**Slice 7 — the Hermes bridge (`RM-067`).** `deploy/hermes.py`: long-poll, filter, inbox writer, outbox sender, heartbeat, stale-`control` alert. Files: `deploy/hermes.py`, `scripts/test_hermes.py`, `deploy/README.md`, `CHANGELOG.md`.
*Accept:* against a local stand-in Telegram API, messages from the right private chat become envelopes with increasing `seq`; group chats, other users, edited messages and non-text updates are dropped and counted; outbox messages are sent in order, plain text, once, across a restart; a stale `heartbeat.json` produces one "silent" message and one "back" message; the token never appears in any file it writes or in its log.
*Test:* `scripts/test_hermes.py`.

**Slice 8 — operator surface and checks (`RM-017`).** `verify.py hermes` (run in the container: no token but the bot token, no socket, no home, only `api.telegram.org` reachable); dashboard Settings shows remote status read-only (enabled, Hermes heartbeat age, locked, last audit row); operator steps in `deploy/README.md`. Files: `deploy/verify.py`, `scripts/factory-dashboard.py`, `scripts/test_factory_dashboard.py`, `deploy/README.md`, `CHANGELOG.md`.
*Accept:* `verify.py hermes` fails when `GH_TOKEN` is set, when a home path is visible, or when `github.com` is reachable; Settings shows the four fields and no key material; the README's steps go from an empty `remote` block to a first `/status` reply.
*Test:* `scripts/test_factory_dashboard.py`, plus `verify.py`'s own self-test path.

Exit for these three RM rows: the operator records, on a real project, one alert of each kind delivered, one tightening and one loosening command run and audited, a forged envelope refused, and `audit verify` clean, with `hermes` passing `verify.py hermes`.

## Open questions for the operator

1. **Remote merge.** Should `/approve <project> <job>` (mapping to `job merge`, loosening, TOTP) exist at all? `job merge` keeps the gate, protected paths and always-stop rules, but "operator merges" today means at the desk or on GitHub. The default in this spec is no.
2. **Model copilot.** Do you want natural-language questions answered on Telegram? If so, the proposal is a tool-less agent stage started by `control` through the existing launcher and `egress-model` (so the Claude subscription stays the engine and no login enters `hermes`), reading only an engine-built status digest. It would be a separate RM row. An off-the-shelf Hermes agent holding its own model login inside `hermes` would break goal 5 and is not proposed.
3. **Project names leaving the machine.** Telegram sees project slugs. Keep them, or map each to an alias in the `remote` block?
4. **Second factor.** TOTP from an authenticator app is proposed. Would you rather use a hardware key through a different channel, or accept Telegram identity alone for `resume` (the least risky loosening command)?
5. **Resume and the loop.** `/resume` removes the stop file but, like the dashboard's RESUME, does not restart an exited `factory loop`. Should `serve` be allowed to start `factory loop` after a TOTP-confirmed resume, or should restarting stay a desk action?
6. **Quiet hours.** Should `info` alerts be held overnight and `critical` ones always sent?
7. **Hermes and the build-plan term.** The reference architecture uses "Hermes" for an orchestrator that triggers runs. This spec narrows it to the Telegram bridge and keeps orchestration in `factory run`. Confirm the narrower meaning, so the glossary can follow.
