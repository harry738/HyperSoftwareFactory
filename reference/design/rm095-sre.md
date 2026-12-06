# Incident-to-fix SRE loop with alert intake — design (RM-095, RM-073)

Status: proposed design, docs only. Nothing here is built. Roadmap rows: `RM-095` and `RM-073` in the
[Feature register](../build-plan.md#feature-register), and the Phase 4 section of the
[build plan](../build-plan.md#phase-4--autonomous-delivery-sre--remote-copilot).

## 1. Problem and goals

Today a production or staging failure reaches the factory only when the operator reads an alert, writes a GitHub
issue by hand and labels it `factory`. The build plan's Phase 4 exit criterion asks for more: "one seeded staging
incident triggers an isolated reproduction and regression PR via `RM-095`".

Goals:

1. **Alert intake (`RM-073`).** An alert or error report from the operator's monitoring becomes a structured,
   size-bounded, deduplicated incident record, with the raw text read only by a model run that has no tools.
2. **Isolated reproduction.** Before any fix is built, a job container writes a regression test, and the engine
   proves in a clean container that the test fails on the current base commit for the reported reason.
3. **Regression-tested fix PR.** The fix goes through the existing pipeline (spec, holdouts when on, build, gate,
   reviewers, approver). The gate proves the same test passes on the candidate commit, and that the builder did not
   change it. That is a recorded fail-then-pass pair, bound to two commit SHAs.
4. **Rollback request.** When operator-written severity rules match, the engine records a rollback request and
   alerts the operator. It executes a rollback only through `RM-071`'s rehearsed rollback, once that exists, and only
   where the operator has switched it on for the project.
5. **Root-cause record.** Each closed incident leaves one row naming the alert fingerprint, the reproduction
   commit, the fix PR or rollback, and the builder's stated root cause.

## 2. Non-goals

- A webhook server or any listening port. [CONTEXT.md](../../CONTEXT.md) lists "a webhook server" under Not
  building. Alerts arrive as files in a drop folder; how they get there is outside HSF (section 9, question 1).
- Pulling from monitoring or error-tracker APIs with a credential held by HSF. Not in this design (question 2).
- Executing a deploy or rollback. That is `RM-016` / `RM-071` / `RM-062`. This design only defines the request
  record and the hook point.
- Merging without the operator. Incident PRs follow the project's merge mode and the always-stop rules like any
  other job; the default, `supervised`, stops every job for the operator.
- Live debugging against production (attaching to processes, reading production data or logs from a job
  container). Reproduction happens only against the project's code and its declared test services.
- Paging, on-call rotation, or Telegram delivery. Alerts to the operator use what exists (`factory status`, the
  dashboard, `events.jsonl`) until `RM-067` lands.
- Fixes for incidents that cannot be reproduced as a test. Those stop for the operator.

## 3. What exists today

Each item below is on `sprint/weekend` as of this writing.

| Piece | Where | What it gives this design |
|---|---|---|
| Job state machine | `factory/bin/job`: `TRANSITIONS`, `advance`, `cmd_create`, `cmd_queue` | The only writer of `job.json`. A job is created from an open issue labelled `labels.queue` (default `factory`); `advance` refuses moves not in `TRANSITIONS`. |
| Issue text as quoted data | `factory/bin/job`: `write_issue_md`, `quote` | `issue.md` is written with a header saying the text is data, not instructions. Comments are kept only from the issue author and the operator (`operator()`). |
| Follow-up issue marker | `factory/bin/job`: `is_followup_issue` | Precedent for recognising engine-filed issues by a recorded URL or a title/body marker. |
| The loop | `factory/bin/run`: `step`, `run_agent`, `attempts`, `OUTPUTS` | One stage at a time. `run_agent` passes `--tools` and `--allowedTools` from the agent definition, and records the tools the CLI actually offered from its `init` event (`result["offered"]`). |
| Budget reservations | `factory/bin/run`: `reserve`, `release`, `RESERVATIONS` | Every attempt reserves against the job and daily budgets under a lock. |
| Quota gate | `factory/bin/run`: `over_quota`, `QUOTA_FILE`; [docs/specs/2026-12-03-quota-gate-design.md](../../docs/specs/2026-12-03-quota-gate-design.md) | Stages wait when the subscription window is near its limit. |
| Launcher | `factory/bin/launcher`: `plan`, `ROLES`, `SCRIPTS`, `WRITES_WORK`, `GATE` | The only holder of the Docker socket. Fixes image, limits, user, read-only root, networks and mounts per role. Every container today joins the job network and mounts `/work`; agent roles also join the model network. |
| Zero-credential model access | `deploy/proxy.py` (`PROXY_MODE=model`), `deploy/compose.yaml` service `egress-model` | Agent containers hold a placeholder token; `egress-model` injects the real one outside them. |
| Isolation checks | `deploy/verify.py job` | Checks 1 to 7, run by `factory/bin/run` before a job's first stage in docker mode. |
| Gate | `factory/bin/gate` | Runs `checks.sh` in a clean checkout of the candidate commit; fails on `protected_paths` and `risk_tiers` "1"; runs `holdouts.sh` after checks when holdouts are on. Writes `round-N/checks.md` with `COMMIT` and `CHECKS_SHA256`. |
| Unseen holdouts | `factory/bin/run` (holdout block in `build`), `.claude/agents/holdout.md` | Precedent for a file the builder never writes, run by the gate from the checkout root. |
| Red base and stop-the-line | `factory/bin/job`: `base_red`, `held_by_red_base`, `stop_the_line` | A red base commit holds merges; the same reading tells us whether a base baseline is green. |
| Signed evidence bundle | `factory/bin/evidence.py`, `job`'s `write_evidence` | Hash-chained, HMAC-signed `evidence-bundle.json` per job; entries have a `kind`. The key is outside `work/`, so no job container can sign. |
| Operator approvals | `factory/bin/proc.py`: `approval`, `approved` | Hash of action, target and exactly what was shown, re-checked at the moment of acting and logged. |
| Stop file | `factory/bin/factory` (`loop`) | `work/<project>/stop` ends `factory loop` between runs. |
| Post-merge grading | `factory/bin/grade` | Report-only 14-day grading; an incident fix PR is graded like any other. |

What does not exist: any alert intake, any tool-less summariser, any reproduction stage, any deploy or rollback
machinery (`RM-016`, `RM-062`, `RM-071` are Planned), and Hermes (`RM-067`).

## 4. Design

### 4.1 Overview

```
monitoring (outside HSF)
   │ writes a file
   ▼
$FACTORY_HOME/incidents/<project>/inbox/           (control reads; no job container mounts it)
   │ factory incidents <project> ingest            (script, control container)
   ▼
envelope: raw.txt + meta.json  ──► summariser job container (no tools, no /work, model network only)
   │                                   writes /out/summary.json
   ▼
incident.py validate + fingerprint + severity rules   (script, control)
   │
   ├─ duplicate ─► count++ on the existing incident; nothing filed
   ├─ over cap ─► recorded as held; operator told
   ├─ rollback rule matches ─► rollback-request.json (+ RM-071 hook, off by default)
   └─ new ─► engine files a GitHub issue (incident marker, `factory:incident` label)
                │ operator adds `factory`, or auto_queue (operator-set) adds it
                ▼
   intake → spec → [holdout] → repro → build → gate → review → approve → needs-human / merging
                            new stage ▲             ▲ gate also runs repro.sh and freezes the repro test files
```

The pipeline after the issue is the existing one with one new stage, `repro`. Everything new runs either as a
script in `control` (which holds `GH_TOKEN`, as today) or in a launcher job container with no credential.

### 4.2 Components

1. **Drop folder.** `$FACTORY_HOME/incidents/<project>/inbox/`. Outside `$FACTORY_HOME/work`, so no job container
   can mount it (the same placement argument `evidence.py` makes for `evidence.key`). Each file is one alert.
   Files are read once, then moved to `processed/` or `refused/` beside it.
2. **`factory/bin/incident.py`** (new, stdlib only). Pure functions with no I/O beyond what is passed in:
   `validate_summary(obj, tracked_files) -> list[str]` (problems; empty means valid), `fingerprint(summary) -> str`,
   `severity(summary, rules) -> str`, `rollback_matches(summary, rules) -> bool`, `issue_body(incident) -> str`.
3. **`factory incidents <project> <command>`** (new subcommands in `factory/bin/factory`, or a new
   `factory/bin/incidents` script it calls, matching how `factory grade` calls `factory/bin/grade`):
   `ingest`, `list`, `dismiss <id> [<approval>]`. `ingest` is also called by `factory run` before the queue when the
   project has `incidents.enabled` true.
4. **`summariser` agent** (`.claude/agents/summariser.md`, new). Reads `/job/raw.txt`, writes `/out/summary.json`
   matching section 4.3. No tools.
5. **`reproducer` agent** (`.claude/agents/reproducer.md`, new). Reads `issue.md` and `spec.md`, writes one
   regression test in `/work` under the project's test paths and commits it, and writes `repro.sh` (the single command
   that runs that test) and `repro.md` to `/out`. It never changes non-test files.
6. **Launcher roles.** `summariser` (agent role with a new mount and network shape, 4.6) and `repro-check` (script
   role, like `checks`, that runs `repro.sh` in the gate's clean checkout).
7. **Job changes.** A `repro` stage in `TRANSITIONS`, `repro.md` as its justifying file in `advance`, an
   `is_incident_issue` check used by `write_issue_md`, and evidence entries.
8. **Gate changes.** For an incident job: `repro.sh` must exit 0 on the candidate commit; the files the repro commit
   added are protected for that job.

### 4.3 Data and state files

All paths are under `$FACTORY_HOME`. None is under `work/` unless stated, so none is visible to a job container.

**Raw alert file** (`incidents/<project>/inbox/<name>`): any bytes. Refused (moved to `refused/` with a reason row)
when larger than `incidents.max_alert_bytes` (central default 65536), not valid UTF-8, or a link. The file name is
never used as a path component downstream; the engine assigns its own id.

**Envelope** (`incidents/<project>/envelopes/<incident-id>/`):

- `raw.txt`: the alert bytes, with control characters other than newline and tab replaced by U+FFFD.
- `meta.json`:

```json
{"version": 1, "id": "inc-0007", "received_at": "2026-12-06T02:10:00Z", "source": "staging-monitor",
 "sha256": "<of raw.txt>", "bytes": 1834}
```

`source` is the inbox subfolder name when the operator uses one (`inbox/<source>/`), checked as a plain folder name,
else `default`. It is operator-controlled, so it is the only field in this design that may select rules.

**Summary** (`envelopes/<id>/summary.json`, written by the summariser, then validated). Exactly these keys, no others:

| Key | Type and limit | Validation |
|---|---|---|
| `version` | `1` | equals 1 |
| `environment` | enum `staging`, `production`, `other` | enum |
| `service` | string, 1–64, `[a-z0-9._-]` | regex |
| `symptom` | string, 1–500, printable, no backticks | length and charset |
| `error_signature` | string, 1–200, `[A-Za-z0-9_.:-]` plus space | regex; used in the fingerprint |
| `first_seen`, `last_seen` | ISO 8601 UTC or null | parse; `first_seen <= last_seen` |
| `count` | integer 1–10^9 or null | range |
| `release` | 7–40 lowercase hex or null | regex |
| `frames` | list, at most 10, of `{"path", "line", "function"}` | `path` must be a file tracked at the base commit (`git ls-files` in the engine's clone); `line` 1–10^6; `function` `[A-Za-z0-9_.<>$]{1,80}` |
| `claimed_severity` | enum `info`, `warning`, `error`, `critical` | enum; advisory only (4.4) |

A summary with any problem is refused: the envelope stays, the incident is recorded as `refused` with the problems,
and nothing is filed. There is no retry loop that sends the problems back to the summariser, because that would let
crafted alert text iterate against the validator.

**Incident state** (`work/<project>/incidents.json`, written only by `factory incidents` under
`work/<project>/incidents.lock` with `proc.lock`). It sits beside `jobs/` under `work/<project>/`; the launcher
mounts only `worktrees/<job>`, `runs/<job>/...`, `caches/...` and `sessions/<job>` from the work volume
(`factory/bin/launcher` `plan`), never the project folder root, so job containers do not see it. Slice 2's test
asserts that no launcher mount path resolves to it.

```json
{"version": 1, "incidents": {
  "inc-0007": {"fingerprint": "<sha256 hex>", "status": "filed", "source": "staging-monitor",
               "environment": "staging", "service": "api", "severity": "error",
               "first_received": "2026-12-06T02:10:00Z", "last_received": "2026-12-06T02:40:00Z",
               "occurrences": 3, "issue": 41, "job": "012-incident-api-keyerror",
               "rollback_request": null, "closed": null, "outcome": null}}}
```

`status` is one of `refused`, `held` (over a cap), `filed`, `dismissed`, `closed`. `outcome` on close is one of
`fixed` (job merged), `rejected`, `not-reproduced`, `rolled-back`, `dismissed`.

**Incident log** (`work/<project>/jobs/events.jsonl`, existing file): one row per ingest decision, filing,
dismissal, rollback request and close, with `"incident": "<id>"` and `hsf` (as `approved` writes today).

**Job files** (existing job folder, `work/<project>/jobs/<job>/`):

- `incident.json`: copy of the validated summary plus `id` and `fingerprint`, written by `factory incidents` when
  the job is created. Read by the reproducer and spec-writer as data.
- `repro.md` (reproducer output, copied by `run` from `/out` like `OUTPUTS` today). First lines fixed:

```
REPRO: yes | no
COMMIT: <sha of the repro commit>
TESTS: <comma-separated test file paths the commit added>
```

  then a free-text section `## How the test shows the symptom`.
- `repro.sh`: one command, run with bash from the checkout root. Same handling as `holdouts.sh`.
- `repro-check.md` (engine, from the `repro-check` run): `REPRO-CHECK: FAIL-AS-EXPECTED | PASSED | ERROR`,
  `COMMIT`, `BASE`, `REPRO_SHA256` (of `repro.sh`), `SIGNATURE_MATCH: yes | no`, exit code, and the last 200 lines
  of output.

**Project config** (`$FACTORY_HOME/projects/<project>/config.json`, new `incidents` block; central defaults in
`$FACTORY_HOME/config.json`; a project value can only tighten the central one, as `proc.containers` and the quota
thresholds do today):

```json
"incidents": {
  "enabled": false,
  "auto_queue": false,
  "max_open": 1,
  "max_new_per_day": 3,
  "max_alert_bytes": 65536,
  "test_paths": ["tests/*", "*_test.*", "test_*"],
  "require_signature_match": true,
  "severity_rules": [{"if": {"environment": "production", "claimed_severity": "critical"}, "severity": "critical"}],
  "rollback": {"when": [{"environment": "production", "severity": "critical"}], "execute": false}
}
```

Tighten-only, field by field: `enabled`, `auto_queue` and `rollback.execute` may be true in a project only when
the central value allows it (central `false` forces `false`); `max_*` take the lower value; `require_signature_match`
true wins; `test_paths` is the project's list (it narrows what the reproducer may write, which is a tightening).
`proc.schema_problem` refuses the run on an invalid block and names the field, like other config blocks today.

### 4.4 Severity and dedup

- **Fingerprint** = sha256 of `source`, `environment`, `service` and `error_signature` lower-cased with digit runs
  replaced by `N` (so ids and line numbers in messages do not split one fault into many incidents).
- **Dedup.** A fingerprint that matches an incident in `held`, `filed` or `closed` within the last 7 days increments
  `occurrences` and `last_received` and files nothing. A match on a `closed` incident whose outcome was `fixed` is a
  recurrence: it is recorded with `"recurrence": true` and filed as a new incident that links the earlier one, so a
  fix that did not hold is visible (and `factory grade` can later count it).
- **Severity** is computed by the engine: the first `severity_rules` entry whose `if` keys all equal the summary's
  values wins; with no match the severity is `error` for production and `warning` otherwise. `claimed_severity` is
  attacker-influenced text, so it can raise severity only through a rule the operator wrote, and the default rules
  never lower a production incident below `error`.
- **Caps.** A new fingerprint when `max_open` filed-and-unclosed incidents exist, or when `max_new_per_day` were
  filed today (UTC), is recorded as `held`. Held incidents are filed oldest first on a later ingest when room opens.

### 4.5 Contracts

**Summariser launcher request.** As today's requests (`project`, `job`, `role`, `command`, `env`), with
`role: "summariser"` and `job` set to the incident id (a plain folder name). The launcher's `plan` gives this role:

- no `/work` mount (a new branch in `plan`: today every role mounts `/work`);
- `/job` = `runs/<incident-id>/summariser/in`, containing only `raw.txt`;
- `/out` = `runs/<incident-id>/summariser/out`;
- the model network, **not** the job network, so it reaches `egress-model` and nothing else;
- no cache, no services, no `/checks`, no session mount (a fresh session each time; nothing to resume).

**Summariser CLI call.** Built by a new function in `factory/bin/run` (or `factory/bin/incidents`), not by
`run_agent`, because `run_agent` takes a job. It uses the same flags as `attempts` with `--tools ""` and
`--allowedTools ""`, `--max-turns 2`, and `--max-budget-usd` from a reservation against the daily budget only (no job
exists yet). After the run the engine reads the CLI's `init` event: if the offered tool list is not empty, the
output is discarded and the incident is `refused` with "summariser was offered tools". This is a script check, not a
prompt rule.

**Reproducer.** An ordinary agent stage through `run_agent(j, "reproducer", ...)`. The agent definition lists
`Read, Grep, Glob, Bash, Write, Edit` (it must run the test to see it fail). Launcher: in `WRITES_WORK` and
`SERVICE_ROLES` (it may need the project's test services), with the job's private cache, like the builder; no
`/checks` mount.

**repro-check.** A script role, added to `SCRIPTS` and `GATE`: `/work` is the gate's clean checkout of a commit the
engine names (`runs/<job>/gate/work`), `/job` holds only `repro.sh`, no environment values, no model network.
Its command is fixed: `bash /job/repro.sh`, and the launcher refuses any other, as it does for `GIT` roles.

**Stage contract in `job`.**

```
TRANSITIONS["spec"]  = {"build", "repro"}
TRANSITIONS["repro"] = {"build", "needs-human"}
```

`advance(job, "repro")` is allowed only when `job["incident"]` is set. `advance(job, "build")` from `spec` is refused
for an incident job, so the reproduction cannot be skipped. `advance(job, "build")` from `repro` requires
`repro-check.md` with `REPRO-CHECK: FAIL-AS-EXPECTED`, a `COMMIT` equal to the job branch head in the engine's clone,
`REPRO_SHA256` equal to the sha256 of the job folder's `repro.sh`, and, when `require_signature_match`,
`SIGNATURE_MATCH: yes`.

### 4.6 Control flow

1. **Ingest** (`factory incidents <project> ingest`, in control, run lock held as `factory run` does):
   for each inbox file, oldest first, at most 10 per call: refuse or envelope it; run the summariser; validate;
   fingerprint; dedup; cap; compute severity and the rollback match; write `incidents.json` and an event row.
2. **File.** For a new incident: the engine creates the issue with `gh issue create`. Title:
   `Incident <id>: <service> <error_signature, truncated to 80>`. Body: an `<!-- factory-incident <id> -->` marker
   line, then `issue_body`, which quotes every summary field as data (the same `quote` used by `write_issue_md`),
   then an acceptance criteria list the engine writes, not the model:
   - `AC-1`: a regression test that reproduces the symptom fails on the current base and passes after the fix.
   - `AC-2`: no change to the regression test after it was recorded.
   Labels: `factory:incident`, plus `labels.queue` only when `incidents.auto_queue` is true. With auto-queue off the
   operator queues it by adding the label, as for any issue.
3. **Job creation** is `job create <issue>` unchanged, plus: when the issue body starts with the incident marker and
   the incident id is in `incidents.json` as `filed` for this issue number, `cmd_create` sets
   `job["incident"] = <id>` and writes `incident.json` into the job folder. A marker without a matching state row is
   ignored (anyone can paste a marker into an issue body), so the job is an ordinary job.
4. **Intake and spec** run unchanged. `write_issue_md` already marks the body as quoted data. Change: for an incident
   issue (step 3's check), comments are not kept even from the operator's own login, because the engine files the
   issue with the operator's token (section 5.3).
5. **Holdouts**, when on, are written from `spec.md` before the reproduction, as today.
6. **Repro stage** (`step` in `run`, new branch): run the reproducer; take its commit through the existing bundle
   path (`job import`, `BundleRefused` on failure); refuse when the commit touches any path outside
   `incidents.test_paths` (checked by the engine in its own clone, like the gate's protected-path check); then
   run `repro-check` on a clean checkout of the repro commit, which is the base plus the new test files only, and
   expect a non-zero exit with the checks in 4.7. No separate run on the base without the test files is needed:
   the base baseline is the existing green-base reading (`base_red`), and a red base holds the stage
   (`held_by_red_base`), as it holds merges today. On `FAIL-AS-EXPECTED`, advance to `build`. On `PASSED` (the test does not fail) or `ERROR` (the script errored
   in a way that is not a test failure, 4.7), allow one more reproducer attempt with the reason; after that,
   `needs-human` with outcome `not-reproduced`.
7. **Build, gate, review, approve** run unchanged, with two gate additions for incident jobs: run `repro.sh` after
   `checks.sh` (and after holdouts) in the same clean checkout and require exit 0; and treat the files in
   `repro.md`'s `TESTS` as protected for this job, so the builder cannot edit or delete them. `checks.md` gains
   `REPRO: PASS | FAIL` and `REPRO_SHA256`.
8. **Evidence.** `write_evidence` adds entries of kind `incident` (fingerprint, summary sha256, envelope sha256),
   `repro-check` (repro commit, base commit, exit code, output sha256), and the gate's existing entry carries the
   `REPRO` line. The chain then binds: alert digest → failing commit → passing candidate commit.
9. **Close.** When the job reaches `merged` or `rejected` (seen by `cmd_queue`'s existing pass over jobs), the next
   ingest closes the incident with the outcome and appends the root cause: the `## Root cause` section of the
   builder's `build.md` (a new required heading for incident jobs; a missing heading is recorded as
   `root_cause: null`, not a failure).
10. **Rollback request.** At step 1, when `rollback_matches`, the engine writes
    `envelopes/<id>/rollback-request.json`:

    ```json
    {"version": 1, "incident": "inc-0007", "environment": "production", "service": "api",
     "release": "<summary release or null>", "requested_at": "...", "executed": false, "reason": "rule 0 matched"}
    ```

    and an event row, and `factory status` lists it. Until `RM-071` exists there is no executor; `rollback.execute`
    true is refused by the schema check with "rollback execution needs RM-071". After `RM-071`, execution happens in
    control through `RM-071`'s rehearsed rollback and only when `execute` is true and `RM-071` reports a rehearsal
    for that project and environment. The fix job proceeds either way.

### 4.7 How "fails for the reported reason" is checked

A test that fails because it has a syntax error proves nothing. The engine applies three checks, all in scripts:

1. `repro-check` runs on the repro commit, which is base plus test files only (enforced in step 6). The base
   baseline is green, so a failure comes from the new test.
2. The exit code must be non-zero and the output must not contain the runner's collection or import error markers.
   The markers are a project setting (`incidents.error_markers`, default empty); with none set, this check records
   `unknown` and the signature check carries the weight. (Open question 4.)
3. `SIGNATURE_MATCH`: the output contains the exception or error token of `error_signature` (its last
   `[A-Za-z_][A-Za-z0-9_.]*` word, such as `KeyError` or `TimeoutError`). Required when
   `require_signature_match` is true, which is the central default.

After the fix, the gate's run of `repro.sh` must exit 0, and the test files must be byte-identical to the repro
commit (step 7). That is the fail-then-pass pair, with both SHAs in the evidence bundle.

### 4.8 Failure modes

Each fails closed: no issue filed, no job advanced, or the job goes to `needs-human`.

| Failure | Detection | Result |
|---|---|---|
| Alert too large, not UTF-8, or a link | `ingest` size/decode/`is_symlink` checks | moved to `refused/`, event row, nothing filed |
| Inbox flood | 10 files per ingest, `max_new_per_day`, `max_open` | extra files stay in the inbox or are `held` |
| Summariser offered tools | `init` event offered list non-empty | output discarded, incident `refused` |
| Summariser output invalid, or a frame path not tracked | `validate_summary` | incident `refused`; no retry |
| Summariser run fails, times out or hits quota | exit status, `failure_class`, `over_quota` | envelope kept; retried on a later ingest, at most 3 times, then `refused` |
| Daily budget reached | `reserve` | ingest stops; files stay in the inbox |
| `gh issue create` fails | non-zero exit | incident stays `held`; retried on the next ingest; no duplicate because the state row is written only after the issue number is known, and before that the ingest searches open issues for the marker |
| Marker pasted into a non-incident issue | no matching `filed` state row | treated as an ordinary issue |
| Reproducer edits non-test files | engine path check on the imported commit | repro attempt refused; second failure → `needs-human` |
| Reproducer's bundle fails checks | existing `BundleRefused` | `needs-human`, as today |
| Test does not fail on base | `repro-check` `PASSED` | one retry, then `needs-human`, outcome `not-reproduced` |
| Test fails for the wrong reason | error markers / no signature match | same as above |
| Base is red | `held_by_red_base` | repro stage waits, as merges wait today |
| `repro.sh` changed after the check | `REPRO_SHA256` mismatch in `advance` and gate | advance refused; gate FAIL |
| Builder edits the regression test | gate protected-paths check with the job's `TESTS` | gate FAIL → normal build round, round limit applies |
| Fix passes `checks.sh` but not `repro.sh` | gate | gate FAIL |
| Rollback rule matches, `RM-071` absent | schema refuses `execute: true` | request recorded and shown; no action |
| `incidents.json` corrupt | JSON parse error under lock | ingest exits 1 and changes nothing; operator fixes or restores it |
| Stop file present | `work/<project>/stop` or `work/<project>/incidents-stop` | ingest does nothing and says so |

## 5. Security and trust boundaries

### 5.1 Who holds what

| Container | Credentials | Sees incident data |
|---|---|---|
| `control` | `GH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` (local mode only, as today) | inbox, envelopes, `incidents.json`; files issues |
| `launcher` | Docker socket; no network | none (it mounts only `factory-home` read-only for config) |
| `egress-model` | `CLAUDE_CODE_OAUTH_TOKEN` | request bodies in transit only, as today |
| `egress-jobs` | none | none |
| summariser job container | placeholder token only | `raw.txt` only; no code, no network but model |
| reproducer job container | placeholder token only | `issue.md`, `spec.md`, `incident.json`, the job's clone |
| `repro-check` job container | none | the clean checkout and `repro.sh` |

No new credential enters any container. Hard rule 5 holds: `deploy/verify.py job` checks 1–7 run before the
reproducer's job like any first stage. Slice 3 extends verify for the summariser shape (no `/work`, not on the job
network).

### 5.2 Untrusted input paths

1. **Raw alert text** is attacker-reachable: error messages often embed user input. It is read by exactly one
   model, the summariser, which has no tools, no code, no network but the model API, and one output file.
2. **The summary** is still derived from untrusted text. Its free-text fields are bounded (`symptom` 500 chars,
   `error_signature` 200, restricted charsets), frame paths must be tracked files, and every field is quoted as data
   in the issue and in `incident.json`. Agents downstream (intake, spec-writer, reproducer) are told it is data, as
   `write_issue_md` does today. This reduces, but does not remove, prompt-injection risk; the remaining controls
   are that no downstream agent holds a credential and that every change still passes the gate, the independent
   reviewers and the operator's merge.
3. **The alert file name and folder** are not trusted, except the `source` subfolder, which only the operator can
   create, and which is checked as a plain folder name.
4. **The reproducer's output** (test code, `repro.sh`) runs only in job containers (reproducer, `repro-check`,
   gate), never in control.

### 5.3 The operator-token trap

The engine files issues with `GH_TOKEN`. If that token is the operator's own account, the issue author is the
operator, and `write_issue_md` trusts comments by the author and the operator. An incident issue's body is
untrusted content even though the operator's account posted it. So: incident issues keep no comments in
`issue.md` (step 4), and intake's prompt input marks the body as an alert summary. Slice 4's test files an incident
issue as the operator and asserts `issue.md` contains no comment section and carries the data header.

## 6. How the operator stays in control

- **Off by default.** `incidents.enabled` false centrally and per project. Only the operator edits
  `$FACTORY_HOME` config; `factory run` records every policy revision (`proc.record_policy`), and
  `factory config rollback` undoes one.
- **Queueing is the operator's.** With `auto_queue` false (default), an incident issue waits until the operator adds
  the `factory` label. Auto-queue is a per-project operator choice, bounded by `max_open` and `max_new_per_day`.
- **Merging is unchanged.** Supervised mode stops every incident job for the operator. Always-stop labels and paths,
  `human-merge`, and the round limit bind incident jobs like all jobs (hard rules 4, 6, 7).
- **Rollback is never executed by this design.** It is a recorded request until `RM-071`, and then only with an
  operator-set `execute: true` on a rehearsed path.
- **Kill switches.** `work/<project>/incidents-stop` stops ingest without stopping the rest of the factory;
  `work/<project>/stop` stops both. Removing `enabled` stops everything new; filed issues stay as plain issues.
- **Dismiss.** `factory incidents <project> dismiss <id>` prints what it would change and an approval hash
  (`proc.approval`); with the hash it marks the incident `dismissed`, removes `factory` from its issue if present and
  comments why. The approval is re-checked (`proc.approved`) and logged.
- **Visibility.** `factory incidents <project> list` and `factory status` show open, held and refused incidents and
  rollback requests. Dashboard cards are a later slice under `RM-075`, out of scope here.

## 7. Slice plan

Each slice is one stacked PR within about 5 files and 150 changed lines, each with tests that fail before and pass
after (`bash scripts/test.sh`). Issue titles end with `(RM-073, slice N)` or `(RM-095, slice N)`.

| # | Title | Files (about) | Acceptance criteria | Test that proves it |
|---|---|---|---|---|
| 1 | Summary schema, fingerprint and severity (`RM-073`, slice 1) | `factory/bin/incident.py`, `factory/test_incident.py` | `validate_summary` rejects unknown keys, over-long fields, bad charsets, untracked frame paths; `fingerprint` is stable under digit changes; `severity` applies the first matching rule and never drops production below `error` by default | `factory/test_incident.py`: table of valid and invalid summaries; two signatures differing only in digits share a fingerprint |
| 2 | Drop folder ingest and state file (`RM-073`, slice 2) | `factory/bin/incident.py`, `factory/bin/factory`, `factory/test_incident_ingest.py` | `factory incidents <p> ingest` envelopes valid files, refuses large/non-UTF-8/link files, writes `incidents.json` under lock, honours the stop files and the 10-per-call limit; no launcher mount path resolves to `incidents.json` | two-process ingest race leaves one envelope per file; refused files land in `refused/` with an event row; mount-path assertion against `launcher.plan` |
| 3 | Summariser launcher role (`RM-073`, slice 3) | `factory/bin/launcher`, `.claude/agents/summariser.md`, `deploy/verify.py`, `factory/test_launcher.py` | role `summariser` has no `/work`, no job network, model network only, `/job` holds only `raw.txt`; refuses env values | `factory/test_launcher.py` asserts the planned docker args; verify gains a check that `/work` is absent |
| 4 | Summariser run, dedup, caps and filing (`RM-073`, slice 4) | `factory/bin/incident.py`, `factory/bin/factory` (or `bin/incidents`), `factory/bin/job` (`is_incident_issue`, `write_issue_md`), `factory/test_run.py` | summariser called with `--tools ""`; non-empty offered tools discards output; duplicates increment; caps hold; issue filed with marker and engine-written ACs; `factory` label only with `auto_queue`; incident `issue.md` has no comments even from the operator | stand-in `claude` that reports offered tools → refused; stand-in `gh` records one `issue create`; operator-authored incident issue yields comment-free `issue.md` |
| 5 | Job link and repro stage in the state machine (`RM-095`, slice 1) | `factory/bin/job`, `factory/test_run.py` | `cmd_create` sets `job["incident"]` only with a matching `filed` row; `spec→build` refused for incident jobs; `repro→build` needs a valid `repro-check.md` bound to head and `repro.sh` sha | `advance` refusal tests: forged marker, missing check, stale COMMIT, changed `repro.sh` |
| 6 | Reproducer agent and test-path check (`RM-095`, slice 2) | `.claude/agents/reproducer.md`, `factory/bin/run`, `factory/bin/launcher`, `factory/test_run.py` | reproducer runs as a writing agent role; its commit is imported by bundle; a commit touching a path outside `test_paths` is refused; second failure → `needs-human` `not-reproduced` | stand-in reproducer that edits `src/` is refused; one that adds `tests/test_x.py` passes the path check |
| 7 | repro-check role and fail-before verification (`RM-095`, slice 3) | `factory/bin/launcher`, `factory/bin/proc.py`, `factory/bin/run`, `factory/test_launcher.py`, `factory/test_run.py` | `repro-check` runs only `bash /job/repro.sh` on the engine-made checkout, no model network; writes `repro-check.md` with `FAIL-AS-EXPECTED` only on non-zero exit plus signature match; red base holds the stage | stand-in test passing on base → `PASSED` → retry → `needs-human`; failing with matching token → advance to build |
| 8 | Gate: repro passes and tests frozen (`RM-095`, slice 4) | `factory/bin/gate`, `factory/bin/job` (`write_evidence`), `factory/test_holdouts.py` or new `factory/test_repro_gate.py` | gate runs `repro.sh` after checks and holdouts and requires 0; editing a `TESTS` file fails the gate; `checks.md` has `REPRO` and `REPRO_SHA256`; evidence bundle has `incident` and `repro-check` entries that verify | builder stand-in that deletes the test → gate FAIL; honest fix → PASS; `factory evidence verify` passes on the job |
| 9 | Close, root cause, rollback request, list and dismiss (`RM-095`, slice 5) | `factory/bin/incident.py`, `factory/bin/factory`, `factory/test_incident_ingest.py` | merged/rejected jobs close incidents with outcome and root cause; matching rules write `rollback-request.json`; `rollback.execute: true` is refused with the RM-071 message; `dismiss` needs a matching approval | dismiss with a stale approval refused and logged; schema refusal test; close test reads `## Root cause` |
| 10 | Docs and status (`RM-073`, `RM-095`) | `reference/build-plan.md`, `README.md`, `CHANGELOG.md`, `reference/config.md` | status columns and config reference describe what exists | `factory/test_config_doc.py` covers the new `incidents` keys |

The Phase 4 exit proof ("one seeded staging incident triggers an isolated reproduction and regression PR") is an
operator run after slice 8 on a real project: a seeded fault, one alert file, and the resulting PR with its evidence
bundle.

## 8. Dependencies and ordering

- Needs docker mode (`RM-005`, `RM-087`) for the isolation claims. In local mode the summariser and reproducer run
  as host processes with the same weaknesses `evidence.py` and the holdout block already document; `ingest` refuses
  to run with `runner` other than `docker` unless the operator sets a central `incidents.allow_local: true` for
  testing (open question 5).
- Independent of `RM-088` (multi-lab); the reproducer uses Claude Code like every stage today.
- Rollback execution waits for `RM-071`. Hermes alerts wait for `RM-067`.

## 9. Open questions for the operator

1. **Delivery to the drop folder.** What writes alert files into `incidents/<project>/inbox/`? Options: an
   operator-run forwarder on the host (outside HSF), a monitoring tool's file or email export, or a manual drop.
   This design assumes files appear and does not build a receiver.
2. **Pull adapters.** Should a later slice poll an error tracker's API from control? That puts a new read-only
   credential in control, which is allowed by hard rule 5 but widens control's allow list.
3. **Auto-queue default.** Is `auto_queue` false the right central default for staging incidents too, or should
   staging be allowed to auto-queue while production never does?
4. **Wrong-reason detection.** Is the signature-token match strict enough, or too strict for projects whose test
   output does not include exception names? Should `error_markers` be required before `enabled` can be true?
5. **Local mode.** Refuse ingest entirely outside docker mode, or allow it behind a central test-only flag?
6. **Budget.** Should incident work have its own daily budget line, separate from `daily_budget_usd`, so a burst of
   incidents cannot starve roadmap work (or the reverse)?
7. **Recurrence window.** Is 7 days right for dedup, and should a recurrence after a `fixed` close always file, or
   stop for the operator?
8. **Root cause source.** Is the builder's `## Root cause` section enough, or should the approver (or a later
   `RM-098` knowledge-graph step) write it?
