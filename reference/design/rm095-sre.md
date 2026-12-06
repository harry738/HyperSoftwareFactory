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
   proves in a clean container that the test fails on the job's base commit for the reported reason.
3. **Regression-tested fix PR.** The fix goes through the existing pipeline (spec, holdouts when on, build, gate,
   reviewers, approver). The gate proves the same test IDs run and pass on the candidate commit, and that the builder
   did not change the test or the project's test configuration. That is a recorded fail-then-pass pair, bound to two
   commit SHAs.
4. **Rollback request.** When operator-written rules match operator-controlled and engine-computed values, the engine
   records a rollback request and alerts the operator. It executes a rollback only through `RM-071`'s rehearsed
   rollback, once that exists, and only where the operator has switched it on.
5. **Root-cause record.** Each closed incident leaves one row naming the alert fingerprint, the reproduction
   commit, the fix PR or rollback, and the builder's stated root cause when it gave one.

## 2. Non-goals

- A webhook server or any listening port. [CONTEXT.md](../../CONTEXT.md) lists "a webhook server" under Not
  building. Alerts arrive as files in a drop folder, written by `factory incidents <project> drop` (4.6 step 0).
  What feeds that command is outside HSF (section 9, question 1).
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
| Job state machine | `factory/bin/job`: `TRANSITIONS`, `advance`, `next_round`, `cmd_create`, `cmd_queue` | The only writer of `job.json`. A job is created from an open issue labelled `labels.queue` (default `factory`); `advance` refuses moves not in `TRANSITIONS`. `advance` from `spec` checks `spec.md` and calls `next_round`. `cmd_queue` advances jobs to `merged` and nothing else. |
| Issue text as quoted data | `factory/bin/job`: `write_issue_md`, `quote` | `issue.md` is written with a header saying the text is data, not instructions. It re-fetches the issue from GitHub each time. Comments are kept only from the issue author and the operator (`operator()`); engine comments carry a marker. |
| Needs-info resume | `factory/bin/job`: `replied_since_question` | An intake `NEEDS-INFO` resumes when the operator replies on the issue; the reply reaches intake through `issue.md`. |
| Follow-up issue marker | `factory/bin/job`: `is_followup_issue` | Precedent for recognising engine-filed issues by a recorded URL or a title/body marker. |
| Labels | `factory/config.json` `labels`, `factory/bin/factory`: `create_labels` | Onboard creates every value under `labels`, and only those. |
| The loop | `factory/bin/run`: `step`, `run_agent`, `attempts`, `OUTPUTS`, `isolated` | One stage at a time, under `work/<project>/run.lock` taken with `proc.try_lock`. `run.step` `spec` calls `acceptance.problems` and then `advance(j, "build")`. `run_agent` passes `--tools` and `--allowedTools` from the agent definition (`attempts` falls back to `definition["tools"]` when the list is empty), and records the tools the CLI offered from its `init` event (`result["offered"]`). |
| Budget reservations | `factory/bin/run`: `reserve(j, agent)`, `release`, `RESERVATIONS` | Every attempt reserves against the job and daily budgets under a lock. Keyed by job; there is no job-less reservation today. |
| Quota gate | `factory/bin/run`: `over_quota`, `QUOTA_FILE`; [docs/specs/2026-12-03-quota-gate-design.md](../../docs/specs/2026-12-03-quota-gate-design.md) | Stages wait when the subscription window is near its limit. |
| Launcher | `factory/bin/launcher`: `plan`, `ROLES`, `SCRIPTS`, `GIT`, `WRITES_WORK`, `GATE` | The only holder of the Docker socket. Fixes image, limits, user, read-only root, networks and mounts per role. Every container today joins the job network and mounts `/work`; agent roles also join the model network. `GIT` roles (`bundle`, `sync`, `head`) run fixed git commands in a job's clone. |
| Service roles and engine records | `factory/bin/proc.py`: `SERVICE_ROLES`, `ENGINE_RECORDS`, `collect` | `SERVICE_ROLES` (in `proc.py`, not the launcher) get the project's test services. `ENGINE_RECORDS` are hidden from agent containers' copy of the job folder; `holdouts.sh` is one. |
| Zero-credential model access | `deploy/proxy.py` (`PROXY_MODE=model`), `deploy/compose.yaml` service `egress-model` | Agent containers hold a placeholder token; `egress-model` injects the real one outside them. compose.yaml notes that containers on a shared network can reach each other and relies on one job container running at a time. |
| Isolation checks | `deploy/verify.py job` | Checks 1 to 7, run by `run.isolated(j)` before a job's first stage in docker mode, with that job's builder mounts. |
| Gate | `factory/bin/gate` | Runs `setup-gate` then `checks.sh` in a clean checkout of the candidate commit (`runs/<job>/gate/work`, cache `caches/gate/<job>`); fails on `protected_paths` and `risk_tiers` "1"; runs `holdouts.sh` after checks when holdouts are on. Writes `round-N/checks.md` with `COMMIT` and `CHECKS_SHA256`. |
| Unseen holdouts | `factory/bin/run` (holdout block inside `build`, round 1), `.claude/agents/holdout.md` | Precedent for a file the builder never writes, run by the gate from the checkout root. Written today at the start of build round 1. |
| Red base and stop-the-line | `factory/bin/job`: `base_red`, `red_recorded`, `held_by_red_base`, `stop_the_line` | Reads GitHub check runs on the current `origin/<base>` tip, falling back to recorded reds when GitHub cannot be read. This design does not reuse it for the reproduction (4.6 step 6 says why). |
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
   │ docker compose exec -T control factory incidents <project> drop --source <name> < alert.txt
   ▼
$FACTORY_HOME/incidents/<project>/inbox/<source>/   (control only; no job container mounts it)
   │ ingest: factory run, or factory incidents <project> ingest — both under work/<project>/run.lock
   ▼
raw sha256 / normalised hash dedup ──► duplicate: occurrences++; no model run
   │ new
   ▼
envelope: raw.txt + meta.json  ──► verify summariser shape ──► summariser container
   │                                (no tools, no /work, model network only)  writes /out/summary.json
   ▼
incident.py validate + fingerprint + dedup table + severity and rollback rules (source config + engine values only)
   │
   ├─ duplicate ─► occurrences++ on the existing incident; nothing filed
   ├─ over cap ─► recorded as held; operator told
   ├─ rollback rule matches ─► rollback-request.json (+ RM-071 hook, off by default)
   └─ new ─► engine files a GitHub issue (nonce marker, labels.incident)
                │ operator adds `factory`, or auto_queue (operator-set) adds it
                ▼
   intake → spec → [holdout] → repro → build → gate → review → approve → needs-human / merging
                            new stage ▲             ▲ gate re-runs the engine-built repro command,
                                                      checks the same test IDs pass, freezes tests and test config
```

The pipeline after the issue is the existing one with one new stage, `repro`. Everything new runs either as a
script in `control` (which holds `GH_TOKEN`, as today) or in a launcher job container with no credential.

### 4.2 Components

1. **Drop folder.** `$FACTORY_HOME/incidents/<project>/inbox/<source>/`. Outside `$FACTORY_HOME/work`, so no job
   container can mount it (the same placement argument `evidence.py` makes for `evidence.key`). Each file is one
   alert. Files are read once, then moved to `processed/` or `refused/` beside the inbox. In docker mode
   `$FACTORY_HOME` is the named `home` volume, not a host folder, so files arrive only through
   `factory incidents <project> drop` run in `control` (4.6 step 0).
2. **`factory/bin/incident.py`** (new, stdlib only). Pure functions with no I/O beyond what is passed in:
   `validate_summary(obj, tracked_files) -> list[str]`, `normalise(raw) -> str`, `fingerprint(summary, source,
   environment) -> str`, `dedup_action(match, now, config) -> str` (the table in 4.4), `severity(source,
   environment, rules) -> str`, `rollback_matches(source, environment, severity, rules) -> bool`,
   `issue_body(incident, nonce) -> str`, `path_match(pattern, path) -> bool` (4.3), `render_repro(runner, tests)
   -> str`, `parse_junit(data) -> dict`, `repro_verdict(...)` and `fix_verdict(...)` (4.7).
3. **`factory/bin/incidents.py`** (new, stdlib only, imported by `run`). The I/O side: `drop`, `ingest`,
   `file_issue`, `close_pass`, `list`, `dismiss`. It is a module, not a script, so `run` can call `ingest` in-process
   under the run lock it already holds (4.6 step 1).
4. **`factory incidents <project> <command>`** (new subcommands in `factory/bin/factory`): `drop`, `ingest`,
   `list`, `dismiss <id> [<approval>]`. `ingest` runs `factory/bin/run <project> --ingest-only`, which takes
   `run.lock` like any run. `factory run` also calls `incidents.ingest` before the queue when the project has
   `incidents.enabled` true.
5. **`summariser` agent** (`.claude/agents/summariser.md`, new). Reads `/job/raw.txt`, writes `/out/summary.json`
   matching section 4.3. No tools.
6. **`reproducer` agent** (`.claude/agents/reproducer.md`, new). Reads `issue.md`, `spec.md` and `incident.json`,
   adds one or more new regression test files in `/work` under the project's test paths and commits them, and
   writes `repro.md` to `/out`. It never changes or deletes existing files and never writes the command that runs
   the test: the engine builds that (4.3 `repro.sh`).
7. **Launcher roles.** `summariser` (agent role with a new mount and network shape, 4.5), `repro-check` (script
   role in `GATE`, 4.5) and `reset` (a new `GIT` role, 4.5).
8. **Job changes.** A `repro` stage in `TRANSITIONS`, `repro-check.md` as its justifying file in `advance`, an
   `is_incident_issue` check used by `cmd_create` and `write_issue_md`, and evidence entries.
9. **Gate changes.** For an incident job: run the engine's `repro.sh` and require every recorded test ID to pass; the
   files the repro range added, and the project's test configuration paths, are protected for that job.
10. **Label.** `labels.incident` (default `factory:incident`) in the central and template `labels` block, so
    `factory create_labels` (onboard) creates it like every other label.

### 4.3 Data and state files

All paths are under `$FACTORY_HOME`. None is under `work/` unless stated, so none is visible to a job container.

**Raw alert file** (`incidents/<project>/inbox/<source>/<engine-name>`): any bytes, written only by `drop`. `drop`
and `ingest` both refuse (to `refused/` with a reason row) a file larger than `incidents.max_alert_bytes` (central
default 65536), not valid UTF-8, or a link. The engine assigns its own file name and incident id; no name from
outside is used as a path component.

**Envelope** (`incidents/<project>/envelopes/<incident-id>/`):

- `raw.txt`: the alert bytes, with control characters other than newline and tab replaced by U+FFFD.
- `meta.json`:

```json
{"version": 1, "id": "inc-0007", "received_at": "2026-12-06T02:10:00Z", "source": "staging-monitor",
 "environment": "staging", "sha256": "<of raw.txt>", "norm_sha256": "<of normalise(raw.txt)>", "bytes": 1834}
```

`source` is the inbox subfolder name, checked as a plain folder name, else `default`. `environment` is never read
from the alert or the summary: it is `incidents.sources.<source>.environment` from config, and `other` for a source
with no entry. `normalise` lower-cases, collapses whitespace, and replaces digit runs with `N` and hex runs of 8 or
more with `H`, so two copies of one alert that differ only in ids and timestamps share `norm_sha256`.

**Which values may select rules.** Only `source`, the config `environment` of that source, and values the engine
computes (`severity`, from rules that themselves use only `source` and `environment`). Nothing taken from the alert
or the summary selects a severity rule or a rollback rule. In particular `claimed_severity` can never feed
`severity_rules` or `rollback.when`; it is shown in the issue as advisory text and nothing reads it.

**Summary** (`envelopes/<id>/summary.json`, written by the summariser, then validated). Exactly these keys, no others:

| Key | Type and limit | Validation |
|---|---|---|
| `version` | `1` | equals 1 |
| `service` | string, 1–64, `[a-z0-9._-]` | regex |
| `symptom` | string, 1–500, printable, no backticks | length and charset |
| `error_signature` | string, 1–200, `[A-Za-z0-9_.:-]` plus space | regex; used in the fingerprint |
| `first_seen`, `last_seen` | ISO 8601 UTC or null | parse; `first_seen <= last_seen` |
| `count` | integer 1–10^9 or null | range |
| `release` | 7–40 lowercase hex or null | regex |
| `frames` | list, at most 10, of `{"path", "line", "function"}` | `path` must be a file tracked at the base commit (`git ls-files` in the engine's clone); `line` 1–10^6; `function` `[A-Za-z0-9_.<>$]{1,80}` |
| `claimed_severity` | enum `info`, `warning`, `error`, `critical` | enum; advisory text only, never read by a rule |

There is no `environment` key: the summariser does not get to say which environment an alert came from.

A summary with any problem is refused: the envelope stays, the incident is recorded as `refused` with the problems,
and nothing is filed. There is no retry loop that sends the problems back to the summariser, because that would let
crafted alert text iterate against the validator.

**Incident state** (`work/<project>/incidents.json`, written only by `incidents.py` under
`work/<project>/incidents.lock` with `proc.lock`, which guards only this file; the run lock in 4.6 step 1 is what
keeps ingests from overlapping). It sits beside `jobs/` under `work/<project>/`; the launcher mounts only
`worktrees/<job>`, `runs/<job>/...`, `caches/...` and `sessions/<job>` from the work volume (`factory/bin/launcher`
`plan`), never the project folder root, so job containers do not see it. Slice 2's test asserts that no launcher
mount path resolves to it.

```json
{"version": 1, "incidents": {
  "inc-0007": {"fingerprint": "<sha256 hex>", "raw_sha256": "<hex>", "norm_sha256": "<hex>",
               "status": "filed", "source": "staging-monitor", "environment": "staging", "service": "api",
               "severity": "error", "first_received": "2026-12-06T02:10:00Z",
               "last_received": "2026-12-06T02:40:00Z", "occurrences": 3, "summariser_runs": 1,
               "nonce": "<32 hex>", "body_sha256": "<sha256 of the exact body filed>", "issue": 41,
               "job": "012-incident-api-keyerror", "recurrence_of": null,
               "rollback_request": null, "closed": null, "outcome": null, "root_cause": null}},
 "summaries_today": {"date": "2026-12-06", "count": 4}}
```

`status` is one of `refused`, `held` (over a cap), `filing` (body and nonce fixed, issue number not yet known),
`filed`, `dismissed`, `closed`. `outcome` on close is one of `fixed` (job merged), `rejected`, `not-reproduced`,
`abandoned` (issue closed, or `labels.incident` removed, by the operator), `rolled-back`, `dismissed`.

**Incident log** (`work/<project>/jobs/events.jsonl`, existing file): one row per ingest decision, filing,
dismissal, rollback request and close, with `"incident": "<id>"` and `hsf` (as `approved` writes today).

**Job files** (existing job folder, `work/<project>/jobs/<job>/`):

- `incident.json`: copy of the validated summary plus `id`, `fingerprint`, `source`, `environment`, written by
  `cmd_create` from the envelope when it links the job. Read by the reproducer and spec-writer as data.
- `incident-body.md`: the exact body the engine filed, copied from the envelope at link time. `write_issue_md` uses
  it, not the live GitHub body, for incident jobs (4.6 step 4).
- `repro.md` (reproducer output, copied by `run` from `/out` like `OUTPUTS` today). First line fixed, `REPRO: yes |
  no`, then a free-text section `## How the test shows the symptom`. Any `TESTS` or `COMMIT` line the model writes
  is ignored; the engine computes both.
- `repro.sh`: written by the engine only, never by an agent: `set -u` and then `render_repro(incidents.runner,
  tests)`, where `tests` is the engine's added-file list (4.6 step 6), each path shell-quoted. No role's `proc.collect`
  names include it. It is **not** in `proc.ENGINE_RECORDS`: the builder and reviewers see it and may run it, which
  goal 3 needs. The gate runs it as role `repro-check`, never as `checks`.
- `repro-check.md` (engine only, from the `repro-check` run; no role's `collect` names include it):
  `REPRO-CHECK: FAIL-AS-EXPECTED | PASSED | ERROR`, `COMMIT` (repro head), `BASE` (the job's merge-base SHA `B`,
  4.6 step 6), `BASE_STATE` (`green`), `TESTS` (engine-computed added files), `TEST_IDS` (from the runner's report),
  `REPRO_SHA256` (of `repro.sh`), `SIGNATURE_MATCH: yes | no`, `FRAME: <path>:<line> | none`, exit code, and the
  last 200 lines of output.

**Path matcher.** `incident.path_match(pattern, path)` matches a whole repo-relative POSIX path. `*` matches any run
of characters except `/`; `?` matches one character except `/`; `**` as a whole segment matches zero or more whole
segments; nothing else is special. Unlike `fnmatch`, `*` never crosses `/`, so `**/*_test.py` accepts
`pkg/pay_test.py` and refuses `src/pay_test.d/__init__.py`. Every path the reproducer adds must also match
`[A-Za-z0-9._/-]{1,200}`.

**Project config** (`$FACTORY_HOME/projects/<project>/config.json`, new `incidents` block; central defaults in
`$FACTORY_HOME/config.json`):

```json
"incidents": {
  "enabled": false,
  "auto_queue": false,
  "allow_local": false,
  "max_open": 1,
  "max_new_per_day": 3,
  "max_summaries_per_day": 20,
  "max_alert_bytes": 65536,
  "dedup_days": 7,
  "dismiss_days": 30,
  "sources": {"staging-monitor": {"environment": "staging"}},
  "test_paths": ["tests/**", "test/**", "**/test_*.py", "**/*_test.py", "**/*_test.go", "**/*.test.js", "**/*.test.ts"],
  "test_config_paths": ["**/conftest.py", "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", "package.json",
                        "jest.config.*", "vitest.config.*", "**/fixtures/**", "**/testdata/**"],
  "runner": "python -m pytest -p no:cacheprovider -o junit_family=xunit1 --junitxml={report} -- {tests}",
  "frame_pattern": "File \"([^\"]+)\", line (\\d+)",
  "error_markers": ["ERROR collecting", "ImportError while importing"],
  "require_signature_match": true,
  "severity_rules": [{"if": {"environment": "production"}, "severity": "critical"}],
  "rollback": {"when": [{"environment": "production", "severity": "critical"}], "execute": false}
}
```

Tighten-only, field by field, as `proc.containers` and the quota thresholds do today:

- `enabled`, `auto_queue` and `rollback.execute` may be true in a project only when the central value allows it
  (central `false` forces `false`).
- `allow_local`, `severity_rules`, `rollback.when` and `test_config_paths` are central-only; a project value is a
  schema error. So a project cannot add a rule that raises severity or creates a rollback request, and cannot shrink
  the protected test configuration. (A project-only additive `test_config_paths` is a later option; adding paths
  would be a tightening.)
- `max_*` take the lower value; `dedup_days` and `dismiss_days` take the higher value (longer suppression files
  less); `require_signature_match` true wins.
- `test_paths`: every project pattern must be string-equal to a central pattern, so the project list is a subset
  (narrower or equal). A project `["*"]` or any pattern not in the central list is a schema error naming it.
- `error_markers`: the union of central and project lists (more markers classify more runs as `ERROR`, which is
  stricter).
- `sources`, `runner` and `frame_pattern` are per project (they describe that project's alert sources and test
  runner). Only the operator edits `$FACTORY_HOME`. `sources` only labels a source's environment; what a label leads
  to is decided by the central rules.

`proc.schema_problem` refuses the run on an invalid block and names the field, like other config blocks today.
`runner` must contain `{tests}` and `{report}` exactly once each.

### 4.4 Severity and dedup

- **Pre-summary dedup.** Before an envelope is made, the inbox file's `sha256` and `norm_sha256` are looked up among
  incidents (including `refused` ones) received within `dedup_days`. A match increments that incident's
  `occurrences` and `last_received`, moves the file to `processed/` and runs no model. A flood of identical or
  near-identical alerts therefore costs one summariser run, not one per file.
- **Summary budget.** `max_summaries_per_day` counts every summariser launch (valid, refused or failed), in
  `summaries_today`. When it is reached, files stay in the inbox and the ingest says so. This sits under, not in
  place of, the daily budget reservation (4.5).
- **Fingerprint** = sha256 of `source`, config `environment`, `service` and `error_signature` lower-cased with digit
  runs replaced by `N` (so ids and line numbers in messages do not split one fault into many incidents).
- **Post-summary dedup.** The most recent incident with the same fingerprint decides, by this table
  (`incident.dedup_action`). "Window" is `dedup_days` from that incident's `last_received` (or `closed` for closed
  rows); "dismiss window" is `dismiss_days` from its dismissal.

  | Matched incident's status | Outcome | Inside window | Action |
  |---|---|---|---|
  | none | — | — | file a new incident (subject to caps) |
  | `held`, `filing`, `filed` | — | any time | `occurrences++`, nothing filed |
  | `refused` | — | yes | `occurrences++`, nothing filed |
  | `refused` | — | no | new incident |
  | `dismissed` | `dismissed` | inside dismiss window | `occurrences++`, nothing filed |
  | `dismissed` | `dismissed` | after dismiss window | new incident |
  | `closed` | `fixed` | yes | new incident, `recurrence_of` set to the matched id, recorded and visible to `factory grade` |
  | `closed` | `fixed` | no | new incident, no recurrence link |
  | `closed` | `rejected`, `not-reproduced`, `abandoned`, `rolled-back` | yes | `occurrences++`, nothing filed |
  | `closed` | `rejected`, `not-reproduced`, `abandoned`, `rolled-back` | no | new incident |

  Slice 4b has one acceptance test per row.
- **Severity** is computed by the engine: the first `severity_rules` entry whose `if` keys (only `source` and
  `environment` are allowed) all equal the incident's values wins; with no match the severity is `error` for
  production and `warning` otherwise. No summary field is an input.
- **Caps.** A new fingerprint when `max_open` incidents are in `filing` or `filed`, or when `max_new_per_day` were
  filed today (UTC), is recorded as `held`. Held incidents are filed oldest first on a later ingest when room opens.

### 4.5 Contracts

**Summariser launcher request.** As today's requests (`project`, `job`, `role`, `command`, `env`), with
`role: "summariser"` and `job` set to the incident id (a plain folder name). The launcher's `plan` gives this role:

- no `/work` mount (a new branch in `plan`: today every role mounts `/work`);
- `/job` = `runs/<incident-id>/summariser/in`, containing only `raw.txt`;
- `/out` = `runs/<incident-id>/summariser/out`;
- the model network, **not** the job network, so it reaches `egress-model` and nothing else;
- no cache, no services, no `/checks`, no session mount (a fresh session each time; nothing to resume);
- no env values (the launcher refuses a non-empty `env` for this role).

**Summariser isolation check.** `deploy/verify.py` gains a `summariser` mode (`check_summariser()`): no `/work`,
`/job` holds only `raw.txt`, not attached to the job network, egress only to `egress-model`. `incidents.ingest` runs
it through the launcher with the summariser plan (function `incidents.isolated_summariser(project)`, the analogue of
`run.isolated(j)`) once per ingest, before that ingest's first summariser, and stops the ingest on failure with the
envelopes kept. Slice 4a's test uses a stand-in verify that fails and asserts no summariser ran; the verify checks
themselves run only in the operator's docker run (slice 3).

**Summariser CLI call.** Built by a new function `run.summarise(project, incident_id)` in `factory/bin/run`, not by
`run_agent`/`attempts`, because those take a job and fall back to `definition["tools"]` when the tool list is
empty. It passes `--tools ""` and `--allowedTools ""` literally and never consults the agent definition for tools,
plus `--max-turns 2` and `--max-budget-usd` from `run.reserve_daily(key, agent)`, a new job-less reservation keyed
`incident:<id>` in `RESERVATIONS` that counts against the daily budget only, under the same lock as `reserve`, and
released by the same `release`. After the run the engine reads the CLI's `init` event: if the offered tool list is
not empty, the output is discarded and the incident is `refused` with "summariser was offered tools". Slice 4a's
test asserts the stand-in `claude` argv contains `--tools` followed by an empty string, and that a summariser
definition with a non-empty `tools` list still yields `--tools ""`.

**Reproducer.** An ordinary agent stage through `run_agent(j, "reproducer", ...)`. The agent definition lists
`Read, Grep, Glob, Bash, Write, Edit` (it must run the test to see it fail). It is added to the launcher's
`WRITES_WORK` and to `proc.SERVICE_ROLES` (it may need the project's test services), with the job's private cache,
like the builder; no `/checks` mount.

**reset.** A new `GIT` role in the launcher: `git reset --hard <sha> && git clean -fdx` in the job's clone, where
`<sha>` is 40 lowercase hex supplied by the engine and must equal the job's recorded `repro_base`; any other command
is refused, as for the other `GIT` roles.

**repro-check.** A script role, added to `SCRIPTS` and `GATE`, and to `proc.SERVICE_ROLES` (the regression test may
need the project's test services). It runs on the gate's clean checkout of a commit the engine names
(`runs/<job>/gate/work`), mounted **writable**, as `checks` is (runners write `.pytest_cache`, `__pycache__`,
`node_modules/.cache`). Before it, the engine runs `setup-gate` on that checkout exactly as the gate does, with cache
`caches/gate/<job>`, and `repro-check` mounts that cache in the same mode `checks` does. `/job` holds only
`repro.sh`; `/out` = `runs/<job>/repro-check/out` receives the runner's report (`{report}` renders to
`/out/junit.xml`). No environment values, no model network. Its command is fixed, `bash /job/repro.sh`, and the
launcher refuses any other.

**Stage contract in `job`.**

```
TRANSITIONS["spec"]  = {"build", "repro"}
TRANSITIONS["repro"] = {"build", "needs-human"}
```

| Move | Allowed when | What `advance` does |
|---|---|---|
| `spec → repro` | `job["incident"]` is set, and the same `spec.md` checks `spec → build` makes today pass | records `repro_base` (4.6 step 6); does **not** call `next_round` |
| `spec → build` | as today, and `job["incident"]` is not set | as today (`next_round`) |
| `repro → build` | `repro-check.md` exists with `REPRO-CHECK: FAIL-AS-EXPECTED`, `BASE` equal to `repro_base`, `BASE_STATE: green`, `COMMIT` equal to the job branch head in the engine's clone, `REPRO_SHA256` equal to the sha256 of the job folder's `repro.sh`, a non-empty `TEST_IDS`, and, when `require_signature_match`, `SIGNATURE_MATCH: yes` | calls `next_round`, so build starts at round 1 as it does from `spec` today |
| `repro → needs-human` | always | records `outcome: not-reproduced` in the job for the close pass |

`run.step`'s `spec` branch changes in the same slice (slice 5): after `acceptance.problems`, it calls
`advance(j, "repro")` for an incident job and `advance(j, "build")` otherwise. Until slice 7c lands, `run.step`'s
`repro` branch sends the job to `needs-human` with "reproduction stage not built yet", so an incident job never
sticks at `spec` and never reaches build unreproduced.

### 4.6 Control flow

0. **Drop** (`factory incidents <project> drop --source <name>`, in control): reads the alert from stdin, applies
   the size, UTF-8 and source-name checks, and writes it atomically (temp file, then rename) into
   `inbox/<source>/` under an engine-made name. From the host: `docker compose exec -T control factory incidents
   <project> drop --source staging-monitor < alert.txt`. This is how any forwarder, export or manual step gets an
   alert in.
1. **Ingest and locking.** There is one lock for ingest: `work/<project>/run.lock`. `factory run` takes it with
   `proc.try_lock` as today and calls `incidents.ingest` in-process, so ingest runs under the parent's held lock and
   never tries to take it again. `factory incidents <project> ingest` runs `factory/bin/run <project>
   --ingest-only`, which takes `run.lock` with `proc.try_lock` and refuses ("a run is in progress") if it is held.
   So a summariser container (attacker text) never runs at the same time as a job's agent container on the shared
   model network. `incidents.lock` guards only `incidents.json` writes.
   Then, for each inbox file, oldest first, at most 10 per call: refuse it, or match it by `sha256`/`norm_sha256`
   (4.4), or envelope it; before the first summariser of this ingest, `isolated_summariser`; check
   `max_summaries_per_day`; run the summariser; validate; fingerprint; dedup table; caps; compute severity and the
   rollback match; write `incidents.json` and an event row. Then run the close pass (step 9).
2. **File.** For a new incident: the engine generates a nonce (`secrets.token_hex(16)`), builds the body, and writes
   the state row as `filing` with `nonce` and `body_sha256` before calling `gh issue create`. Title:
   `Incident <id>: <service> <error_signature, truncated to 80>`. Body: an `<!-- factory-incident <id> <nonce> -->`
   marker line, then `issue_body`, which quotes every summary field as data (the same `quote` used by
   `write_issue_md`), shows the config `environment` and the computed severity, and ends with an acceptance criteria
   list the engine writes, not the model:
   - `AC-1`: a regression test that reproduces the symptom fails on the job's base and passes after the fix.
   - `AC-2`: no change to the regression test or the project's test configuration after it was recorded.
   Labels: `labels.incident`, plus `labels.queue` only when `incidents.auto_queue` is true. With auto-queue off the
   operator queues it by adding the label, as for any issue. The envelope keeps the exact body as `issue-body.md`.
   On success the row becomes `filed` with the issue number.
3. **Job creation** is `job create <issue>` unchanged, plus: when the issue body's first line is an incident marker,
   `cmd_create` links the job only when `incidents.json` has a `filed` row with that id, that nonce and that issue
   number, **and** the sha256 of the live body equals the row's `body_sha256`. On a match it sets
   `job["incident"] = <id>` and writes `incident.json` and `incident-body.md` into the job folder. A marker without a
   matching row is ignored (anyone can paste a marker into an issue body), so the job is an ordinary job. A matching
   id and nonce with a different body means someone edited the filed issue: `cmd_create` refuses to create the job,
   writes an event row, and `factory status` shows "incident issue edited after filing".
4. **Intake and spec** run unchanged. For an incident job, `write_issue_md` takes the body from the job folder's
   `incident-body.md`, not from GitHub, so later edits to the issue body never reach an agent. Comments are handled
   as today: only the operator's login (`operator()`) and the issue author are kept, and the author of an incident
   issue is the engine's token. Those comments are either the operator's own words or engine comments, which already
   carry the marker; the untrusted part is the body, which is quoted. Keeping operator comments keeps the existing
   `NEEDS-INFO` resume working: intake asks, the operator replies on the issue, `replied_since_question` resumes, and
   the reply reaches intake through `issue.md`. Slice 4b's test runs that loop on an incident job.
5. **Holdouts**, when on, are written for an incident job right after `spec → repro`, before the reproducer runs:
   the holdout block moves out of `run.build()` round 1 into a helper `run.write_holdouts(j)`, called from the
   `spec` branch for incident jobs and, unchanged, at build round 1 for other jobs (it skips when `holdouts.sh`
   already exists). So the holdout agent sees the clone at `repro_base`, with no repro commit, which keeps
   `RM-070`'s "no diff to see" premise.
6. **Repro stage** (`step` in `run`, new branch).
   - **Base.** On `spec → repro` the engine records `repro_base` = `B` = `git merge-base origin/<base> HEAD` in its
     own clone of the job branch: the commit the job's clone was cut from, not the current base tip. It then reads
     the check state of `B` itself (`job.base_state(sha)`, new: GitHub check runs for that SHA). `green` proceeds;
     `red` or unknown (`None`, GitHub unreadable, no check runs) holds the stage, with an event row and a line in
     `factory status`, and is re-read on the next run. `base_red()`/`held_by_red_base` are not used: they read the
     current tip and treat unreadable as green when nothing is recorded. The green reading says the project's own CI
     passed on `B`; it does not say the test environment works inside `repro-check`. That is what the `ERROR`
     classification and the frame check in 4.7 are for.
   - **Run.** Run the reproducer; take its commits through the existing bundle path (`job import`, `BundleRefused`
     on failure).
   - **Range check.** In the engine's own clone, over the whole range `B..head` (not only the newest commit):
     `git diff --name-status B..head` must list only `A` (added) entries, so nothing existing is modified, deleted or
     renamed; every added path must match at least one `incidents.test_paths` pattern under `path_match`, match the
     path charset, and match no `test_config_paths` pattern (a new `conftest.py` could skip the whole suite). The
     added-path list from `git diff --name-status --diff-filter=A B..head` is `TESTS`; the model's own claims are
     ignored. An empty list is a refusal.
   - **Check.** The engine writes `repro.sh` from `runner` and `TESTS`, makes the gate's clean checkout of `head`
     (which is `B` plus the added files only), runs `setup-gate`, then `repro-check`, and applies `repro_verdict`
     (4.7). It writes `repro-check.md`.
   - **Outcome.** On `FAIL-AS-EXPECTED`, advance to `build`. On a refused range, `PASSED` (the test does not fail)
     or `ERROR` (4.7), allow one more reproducer attempt with the reason: first the engine runs the `reset` git role
     to put the job's clone back to `B` and clears the job branch's recorded head, so the second attempt starts from
     the base and the range check again covers everything the reproducer committed. After a second failure,
     `needs-human` with outcome `not-reproduced`.
7. **Build, gate, review, approve** run unchanged, with gate additions for incident jobs, all in the same clean
   checkout of the candidate commit, after `checks.sh` (and after holdouts):
   - the `TESTS` files from `repro-check.md` are protected for this job and must be byte-identical to `COMMIT`'s;
   - no path matching `test_config_paths` may differ between `B` and the candidate (so the builder cannot neutralise
     the test through `conftest.py`, helpers under `fixtures/`, `pytest.ini`, `package.json` test scripts, or
     skip/xfail configuration);
   - `repro.sh` (sha256 equal to `REPRO_SHA256`) runs as `repro-check` and `fix_verdict` (4.7) must pass.
   `checks.md` gains `REPRO: PASS | FAIL` and `REPRO_SHA256`.
8. **Evidence.** `write_evidence` adds entries of kind `incident` (fingerprint, summary sha256, envelope sha256,
   `body_sha256`), `repro-check` (repro commit, `B`, `TEST_IDS`, exit code, output sha256), and the gate's existing
   entry carries the `REPRO` line. The chain then binds: alert digest → failing commit → passing candidate commit.
9. **Close** (`incidents.close_pass`, run at the end of every ingest; `cmd_queue` is not changed and still advances
   only to `merged`). For each `filing`/`filed` incident:
   - with a job: job `merged` → `fixed`; job `rejected` → `rejected`; job in `needs-human` with
     `outcome: not-reproduced` → `not-reproduced`. Other `needs-human` states (for example the supervised merge
     stop) leave the incident open: the operator is acting on it, and it rightly holds a `max_open` slot;
   - with or without a job: `gh issue view <n> --json state,labels` shows the issue closed, or `labels.incident`
     removed → `abandoned`.
   On close the row gets `closed`, `outcome`, and `root_cause`: the text under a `## Root cause` heading in the
   builder's last `build.md`, or `null` when absent. The heading is optional: the builder prompt asks for it,
   nothing in `advance` or the gate checks it, and a missing heading is not a failure.
10. **Rollback request.** At step 1, when `rollback_matches(source, environment, severity, rollback.when)`, the
    engine writes `envelopes/<id>/rollback-request.json`:

    ```json
    {"version": 1, "incident": "inc-0007", "environment": "production", "service": "api",
     "release": "<summary release or null>", "requested_at": "...", "executed": false, "reason": "rule 0 matched"}
    ```

    and an event row, and `factory status` lists it. The match uses only `source`, the source's config
    `environment` and the engine-computed severity, so alert text cannot create a rollback request. Until `RM-071`
    exists there is no executor; `rollback.execute` true is refused by the schema check with "rollback execution
    needs RM-071". After `RM-071`, execution happens in control through `RM-071`'s rehearsed rollback and only when
    `execute` is true and `RM-071` reports a rehearsal for that project and environment. `release` is display text
    for the operator; an executor must not take its target from it. The fix job proceeds either way.

### 4.7 How "fails for the reported reason" is checked

A test that fails because it has a syntax error, or because it raises the expected exception itself, proves
nothing. The engine applies these checks, all in scripts, to inputs it controls:

1. **The engine runs the tests, not a model's script.** `repro.sh` is `runner` (operator config) with `{tests}` set
   to the engine-computed added files and `{report}` to `/out/junit.xml`. The reproducer writes no command.
2. **Report, not text.** `parse_junit` reads the JUnit XML report (at most 1 MiB; a report containing `<!DOCTYPE`
   or `<!ENTITY` is refused before parsing). Test IDs are `classname::name` of the `testcase` elements whose `file`
   attribute is in `TESTS` (the default pytest runner sets `junit_family=xunit1` so `file` is present). A run with no
   report, or with no testcase from `TESTS`, is `ERROR`.
3. **Fails, not errors.** At least one testcase from `TESTS` must have a `<failure>`; any `<error>` among them, an
   exit code of 0, or any `error_markers` string in the output makes the result `ERROR`. A run where every testcase
   from `TESTS` passes is `PASSED`.
4. **The failure comes from code under test.** In the failure text of a failing testcase from `TESTS`: the
   signature token (the last `[A-Za-z_][A-Za-z0-9_.]*` word of `error_signature`, such as `KeyError`) must appear
   on the exception line, and the innermost frame above that line matched by `frame_pattern` must name a file that
   is tracked at `B`, matches no `test_paths` or `test_config_paths` pattern, and, when the summary has `frames`, is
   one of their `path`s. A test that does `raise KeyError`, prints the word, or fails in its own body has a test file
   as its innermost frame and does not match. That sets `SIGNATURE_MATCH: yes` and `FRAME`. Required when
   `require_signature_match` is true, which is the central default; with it false, `SIGNATURE_MATCH: no` is
   recorded and does not block.
5. Only checks 2–4 passing gives `FAIL-AS-EXPECTED`. `TEST_IDS` records the testcases from `TESTS`.

**After the fix** (`fix_verdict`, in the gate): `repro.sh` exits 0; the report contains every ID in `TEST_IDS`
exactly once, each passed, with no `<failure>`, `<error>` or `<skipped>`, so a test that was deselected, skipped or
xfailed does not count; the `TESTS` files are byte-identical to the repro commit; and no `test_config_paths` file
changed since `B` (4.6 step 7). That is the fail-then-pass pair, with both SHAs in the evidence bundle.

Residual: `frame_pattern` reads text, so a test that prints a forged traceback line naming a source file could pass
check 4. The reproducer is our own agent reading quoted data, not the attacker, and its test is reviewed by the
reviewers and the operator; section 9 question 9 asks whether to also require the fix to touch the frame's file.

### 4.8 Failure modes

Each fails closed: no issue filed, no job advanced, or the job goes to `needs-human`.

| Failure | Detection | Result |
|---|---|---|
| Alert too large, not UTF-8, or a link | `drop`/`ingest` size, decode and `is_symlink` checks | refused with a reason row, nothing filed |
| Inbox flood of identical or near-identical alerts | `sha256`/`norm_sha256` match before summarising | `occurrences++`, no model run |
| Inbox flood of distinct alerts | 10 files per ingest, `max_summaries_per_day` (counts refused runs), `max_new_per_day`, `max_open` | extra files stay in the inbox or are `held` |
| Summariser isolation check fails | `isolated_summariser` | ingest stops, envelopes kept, operator told |
| Summariser offered tools | `init` event offered list non-empty | output discarded, incident `refused` |
| Summariser output invalid, or a frame path not tracked | `validate_summary` | incident `refused`; no retry |
| Summariser run fails, times out or hits quota | exit status, `failure_class`, `over_quota` | envelope kept; retried on a later ingest, at most 3 times, then `refused` |
| Daily budget reached | `reserve_daily` | ingest stops; files stay in the inbox |
| Ingest started while a run holds the lock | `proc.try_lock` on `run.lock` | standalone ingest refuses and changes nothing |
| `gh issue create` fails | non-zero exit | row stays `filing`; next ingest searches open issues for the exact marker with the row's nonce and adopts a match only if its author is `operator()`, it carries `labels.incident`, and its body's sha256 equals `body_sha256`; otherwise it files again. A pre-filed issue cannot guess the nonce |
| `labels.incident` missing on the repo | onboard creates it (`labels` block); if still missing, `gh issue create` fails | row stays `filing`, event row and `factory status` say "label missing" |
| Marker pasted into a non-incident issue | no `filed` row with that id, nonce and issue | treated as an ordinary issue |
| Incident issue body edited after filing | live body sha256 ≠ `body_sha256` in `cmd_create` | job not created, event row; agents only ever see `incident-body.md` |
| Base commit `B` red or unknown | `job.base_state(B)` returns red or `None` | repro stage holds; re-read next run |
| Reproducer modifies, deletes or renames an existing file, or adds outside `test_paths` or inside `test_config_paths` | engine range check on `B..head` | attempt refused; clone reset to `B`; second failure → `needs-human` |
| Reproducer's bundle fails checks | existing `BundleRefused` | `needs-human`, as today |
| Test does not fail on base | `repro_verdict` `PASSED` | one retry after reset, then `needs-human`, outcome `not-reproduced` |
| Test errors, or no report | `repro_verdict` `ERROR` | same as above |
| Test fails in its own code, or raises the exception itself | frame check (4.7 check 4) | `SIGNATURE_MATCH: no` → same as above |
| `repro.sh` changed after the check | `REPRO_SHA256` mismatch in `advance` and gate | advance refused; gate FAIL |
| Builder edits the regression test | gate byte-identity check on `TESTS` | gate FAIL → normal build round, round limit applies |
| Builder neutralises the test through config, fixtures or skip markers | gate `test_config_paths` check; `fix_verdict` needs every `TEST_IDS` entry passed, not skipped or deselected | gate FAIL |
| Fix passes `checks.sh` but not the regression test | `fix_verdict` | gate FAIL |
| Fix needs a change to a `test_config_paths` file (for example a dependency in `pyproject.toml`) | gate | gate FAIL; the operator takes it from `needs-human` (section 9 question 10) |
| Job stops `not-reproduced`, or the operator closes or unlabels the issue | `close_pass` | incident closed; its `max_open` slot frees |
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
| `repro-check` job container | none | the clean checkout, `repro.sh`, and the job's test services |

No new credential enters any container. Hard rule 5 holds: `deploy/verify.py job` checks 1–7 run before the
reproducer's job like any first stage, and `deploy/verify.py summariser` runs before the first summariser of every
ingest (4.5), so the one container that reads raw attacker text is checked before it starts. The run lock keeps the
summariser from sharing the model network with a running job container (4.6 step 1).

### 5.2 Untrusted input paths

1. **Raw alert text** is attacker-reachable: error messages often embed user input. It is read by exactly one
   model, the summariser, which has no tools, no code, no network but the model API, and one output file.
2. **The summary** is still derived from untrusted text. Its free-text fields are bounded (`symptom` 500 chars,
   `error_signature` 200, restricted charsets), frame paths must be tracked files, and every field is quoted as data
   in the issue and in `incident.json`. No summary field selects a severity or rollback rule (4.3). Agents
   downstream (intake, spec-writer, reproducer) are told it is data, as `write_issue_md` does today. This reduces,
   but does not remove, prompt-injection risk; the remaining controls are that no downstream agent holds a
   credential and that every change still passes the gate, the independent reviewers and the operator's merge.
3. **The alert file name and folder** are not trusted. `drop` assigns names; `source` is checked as a plain folder
   name and its environment comes from operator config.
4. **The filed issue body** can be edited by anyone with write access after filing. Agents never read the live body
   of an incident issue (4.6 steps 3 and 4).
5. **The reproducer's output** (test code, `repro.md`) runs only in job containers (reproducer, `repro-check`,
   gate), never in control. The command that runs it is the engine's (4.3 `repro.sh`), and the files it may add are
   computed and checked by the engine (4.6 step 6).

### 5.3 The operator-token trap

The engine files issues with `GH_TOKEN`. If that token is the operator's own account, the issue author is the
operator, and `write_issue_md` trusts comments by the author and the operator. That is fine for comments: they are
the operator's own words or engine comments with the marker. The untrusted part is the body, and for an incident job
`issue.md` takes it from `incident-body.md` (the exact text the engine filed, sha-checked at link time), under the
data header, with intake's prompt input marking it as an alert summary. Slice 4b's test files an incident issue as
the operator, edits the live body, and asserts `issue.md` still shows the filed body under the data header; and runs
an intake `NEEDS-INFO` → operator reply → resume loop on it.

## 6. How the operator stays in control

- **Off by default.** `incidents.enabled` false centrally and per project. Only the operator edits
  `$FACTORY_HOME` config; `factory run` records every policy revision (`proc.record_policy`), and
  `factory config rollback` undoes one. Severity and rollback rules are central-only.
- **Queueing is the operator's.** With `auto_queue` false (default), an incident issue waits until the operator adds
  the `factory` label. Auto-queue is a per-project operator choice, bounded by `max_open` and `max_new_per_day`.
- **Merging is unchanged.** Supervised mode stops every incident job for the operator. Always-stop labels and paths,
  `human-merge`, and the round limit bind incident jobs like all jobs (hard rules 4, 6, 7).
- **Rollback is never executed by this design.** It is a recorded request until `RM-071`, and then only with an
  operator-set `execute: true` on a rehearsed path.
- **Kill switches.** `work/<project>/incidents-stop` stops ingest without stopping the rest of the factory;
  `work/<project>/stop` stops both. Removing `enabled` stops everything new; filed issues stay as plain issues.
  Closing an incident issue, or removing `labels.incident`, closes the incident as `abandoned`.
- **Dismiss.** `factory incidents <project> dismiss <id>` prints what it would change and an approval hash
  (`proc.approval`); with the hash it marks the incident `dismissed`, removes `factory` from its issue if present and
  comments why. The approval is re-checked (`proc.approved`) and logged. Identical alerts stay suppressed for
  `dismiss_days`.
- **Visibility.** `factory incidents <project> list` and `factory status` show open, held, refused and edited
  incidents, held reproductions, and rollback requests. Dashboard cards are a later slice under `RM-075`, out of
  scope here.

## 7. Slice plan

Each slice is one stacked PR within about 5 files and 150 changed lines, each with tests that fail before and pass
after (`bash scripts/test.sh`). Issue titles end with `(RM-073, slice N)` or `(RM-095, slice N)`.

| # | Title | Files (about) | Acceptance criteria | Test that proves it |
|---|---|---|---|---|
| 1 | Summary schema, fingerprint, matcher and rules (`RM-073`, slice 1) | `factory/bin/incident.py`, `factory/test_incident.py` | `validate_summary` rejects unknown keys (including `environment`), over-long fields, bad charsets, untracked frame paths; `fingerprint` is stable under digit changes; `normalise` folds ids; `path_match` never lets `*` cross `/`; `severity`/`rollback_matches` take only `source`, `environment`, `severity` | table tests; `path_match("**/*_test.py", "src/pay_test.d/__init__.py")` is false; a rule keyed on `claimed_severity` is a schema error |
| 2 | Drop, ingest skeleton, state file and config schema (`RM-073`, slice 2) | `factory/bin/incidents.py`, `factory/bin/factory`, `factory/bin/run` (`--ingest-only`), `factory/bin/proc.py` (schema), `factory/test_incident_ingest.py` | `drop` writes stdin into `inbox/<source>/` atomically and refuses large/non-UTF-8 input; `ingest` envelopes valid files, refuses links, dedups by `sha256`/`norm_sha256`, writes `incidents.json` under `incidents.lock`, honours the stop files and the 10-per-call limit; standalone ingest refuses while `run.lock` is held; schema enforces the tighten-only rules of 4.3; no launcher mount path resolves to `incidents.json` | lock test: the test process takes `run.lock` with `proc.try_lock`, runs `factory incidents p ingest`, asserts exit non-zero, "a run is in progress", inbox unchanged; releases and reruns, asserts one envelope per file. No `claude` or `gh` stand-in is needed (no summariser yet). Schema: project `test_paths: ["*"]` and project `severity_rules` refused. Mount-path assertion against `launcher.plan` |
| 3 | Summariser launcher role and verify mode (`RM-073`, slice 3) | `factory/bin/launcher`, `.claude/agents/summariser.md`, `deploy/verify.py`, `factory/test_launcher.py` | role `summariser` has no `/work`, no job network, model network only, `/job` holds only `raw.txt`; refuses env values; `verify.py summariser` exists | `factory/test_launcher.py` asserts the planned docker argv only. The verify checks run in a real container and are left to the operator's docker run |
| 4a | Summariser run, tool check and daily reservation (`RM-073`, slice 4) | `factory/bin/run` (`summarise`, `reserve_daily`), `factory/bin/incidents.py`, `factory/test_run.py` | summariser called with `--tools ""` and `--allowedTools ""` regardless of the definition; non-empty offered tools discards output; reservation counts against the daily budget only and is released; `max_summaries_per_day` counts refused runs; `isolated_summariser` runs first and a failure stops ingest | stand-in `claude` records argv (asserts `--tools` then `""` with a definition listing tools) and reports offered tools → refused; stand-in verify fails → no summariser launched; 21st summary in a day not launched |
| 4b | Dedup table, caps, filing and incident `issue.md` (`RM-073`, slice 5) | `factory/bin/incidents.py`, `factory/bin/job` (`is_incident_issue`, `write_issue_md`), `factory/config.json` (`labels.incident`), `factory/test_incident_ingest.py` | one test per row of the 4.4 table; caps hold; `filing` row with nonce and `body_sha256` written before `gh issue create`; retry adopts only an operator-authored, labelled, byte-equal issue with the nonce; `factory` label only with `auto_queue`; `labels.incident` is created by `create_labels`; incident `issue.md` uses the filed body and keeps operator comments | stand-in `gh`: records one `issue create`; a pre-filed issue with the marker but wrong nonce or author is not adopted; live body edited → `issue.md` unchanged; NEEDS-INFO → operator reply → resume; `create_labels` creates `factory:incident` |
| 5 | Job link and repro stage in the state machine (`RM-095`, slice 1) | `factory/bin/job`, `factory/bin/run` (`step` spec branch, stub `repro` branch), `factory/test_run.py` | `cmd_create` links only with a matching `filed` row, nonce, issue and body sha; edited body refuses the job; `spec→repro` keeps the `spec.md` checks and records `repro_base`; `spec→build` refused for incident jobs; `repro→build` needs a valid `repro-check.md` and calls `next_round`; `run.step` sends incident jobs to `repro`, and the stub sends them to `needs-human` | refusal tests: forged marker, wrong nonce, edited body, missing check, stale COMMIT or BASE, changed `repro.sh`; round is 1 after `repro→build`; an incident job does not stick at `spec` |
| 6 | Reproducer agent, holdout move and range check (`RM-095`, slice 2) | `.claude/agents/reproducer.md`, `factory/bin/run` (`write_holdouts`, repro branch up to the range check), `factory/bin/launcher` (`WRITES_WORK`, `reset`), `factory/bin/proc.py` (`SERVICE_ROLES`), `factory/test_run.py` | reproducer runs as a writing service role; holdouts for incident jobs are written before the reproducer, with the clone at `repro_base`; commits imported by bundle; range `B..head` must be add-only, inside `test_paths`, outside `test_config_paths`; a refused attempt resets the clone to `B` through `reset`; second failure → `needs-human` `not-reproduced` | stand-in holdout agent asserts clone HEAD equals `repro_base`; stand-in reproducer that edits `src/`, then on retry adds `tests/test_x.py`, passes only because the reset removed the first commit; one that modifies `tests/conftest.py` or adds `src/pay_test.d/__init__.py` is refused |
| 7a | repro-check launcher role (`RM-095`, slice 3) | `factory/bin/launcher`, `factory/bin/proc.py`, `factory/test_launcher.py` | `repro-check` in `SCRIPTS`, `GATE` and `proc.SERVICE_ROLES`; writable `/work` on the gate checkout; gate cache mounted as for `checks`; `/out` for the report; only `bash /job/repro.sh`; no model network, no env | `launcher.plan` argv assertions; any other command refused |
| 7b | Repro verdicts and JUnit parsing (`RM-095`, slice 4) | `factory/bin/incident.py`, `factory/test_incident.py` | `render_repro` quotes paths and needs both placeholders; `parse_junit` refuses DOCTYPE/ENTITY and over-size; `repro_verdict` gives `FAIL-AS-EXPECTED` only for a `<failure>` from `TESTS` whose innermost frame is a non-test tracked file in `frames`, with the token on the exception line; `fix_verdict` needs every `TEST_IDS` entry passed and none skipped | table tests over fixture reports: `raise KeyError` in the test → no match; `echo KeyError` → `ERROR` (no report); collection error → `ERROR`; skipped after fix → fail |
| 7c | Repro run branch and base hold (`RM-095`, slice 5) | `factory/bin/run`, `factory/bin/job` (`base_state`), `factory/test_run.py` | repro branch writes `repro.sh`, runs `setup-gate` then `repro-check`, writes `repro-check.md` with `BASE`, `TESTS`, `TEST_IDS`; red or unknown `B` holds the stage; retry after `PASSED`/`ERROR` resets to `B` | stand-in test passing on base → `PASSED` → retry → `needs-human`; failing from a source frame → advance to build; `base_state` returning `None` holds |
| 8 | Gate: regression passes, tests and config frozen (`RM-095`, slice 6) | `factory/bin/gate`, `factory/bin/job` (`write_evidence`), new `factory/test_repro_gate.py` | gate runs `repro.sh` as `repro-check` after checks and holdouts and applies `fix_verdict`; editing a `TESTS` file or any `test_config_paths` file fails the gate; `checks.md` has `REPRO` and `REPRO_SHA256`; evidence bundle has `incident` and `repro-check` entries that verify | builder stand-in that deletes the test, edits `conftest.py`, or adds a skip marker in config → gate FAIL; honest fix → PASS; `factory evidence verify` passes on the job |
| 9 | Close pass, root cause, rollback request, list and dismiss (`RM-095`, slice 7) | `factory/bin/incidents.py`, `factory/bin/factory`, `factory/test_incident_ingest.py` | merged/rejected/not-reproduced jobs close incidents; closed or unlabelled issues close as `abandoned`; root cause read when present, else null; matching rules write `rollback-request.json`; `rollback.execute: true` is refused with the RM-071 message; `dismiss` needs a matching approval and suppresses for `dismiss_days` | `max_open: 1` slot frees after `not-reproduced`; stand-in `gh` reports the issue closed → `abandoned`; dismiss with a stale approval refused and logged; close test with and without `## Root cause` |
| 10 | Docs and status (`RM-073`, `RM-095`) | `reference/build-plan.md`, `README.md`, `CHANGELOG.md`, `reference/config.md` | status columns and config reference describe what exists | `factory/test_config_doc.py` covers the new `incidents` keys and `labels.incident` |

The Phase 4 exit proof ("one seeded staging incident triggers an isolated reproduction and regression PR") is an
operator run after slice 9 on a real project in docker mode: a seeded fault; one alert delivered with
`docker compose exec -T control factory incidents <project> drop --source <staging source> < alert.txt`; and the
resulting PR with its evidence bundle. Acceptance criteria of the proof: the alert lands in
`incidents/<project>/inbox/<source>/` only through `drop`; the evidence bundle verifies and contains the `incident`
and `repro-check` entries; `repro-check.md` shows `FAIL-AS-EXPECTED` at `B` and the gate's `checks.md` shows
`REPRO: PASS` at the candidate commit.

## 8. Dependencies and ordering

- Needs docker mode (`RM-005`, `RM-087`) for the isolation claims. In local mode the summariser and reproducer run
  as host processes with the same weaknesses `evidence.py` and the holdout block already document; `ingest` refuses
  to run with `runner` other than `docker` unless the operator sets the central-only `incidents.allow_local: true`
  for testing (open question 5).
- In docker mode `$FACTORY_HOME` is the `home` volume, so alerts arrive only through `drop` in `control`.
- Independent of `RM-088` (multi-lab); the reproducer uses Claude Code like every stage today.
- Rollback execution waits for `RM-071`. Hermes alerts wait for `RM-067`.
- Slice 6 depends on `RM-070`'s holdout block being present on `sprint/weekend` (it moves it).

## 9. Open questions for the operator

1. **Feeding `drop`.** What runs `factory incidents <project> drop` with each alert? Options: an operator-run
   forwarder on the host that pipes into `docker compose exec -T control ...`, a monitoring tool's export handled the
   same way, or a manual drop. This design builds `drop` and no receiver.
2. **Pull adapters.** Should a later slice poll an error tracker's API from control? That puts a new read-only
   credential in control, which is allowed by hard rule 5 but widens control's allow list.
3. **Auto-queue default.** Is `auto_queue` false the right central default for staging incidents too, or should
   staging be allowed to auto-queue while production never does?
4. **Wrong-reason detection.** Is the frame check plus the signature token strict enough, or too strict for projects
   whose runner does not print a recognisable traceback or does not emit JUnit XML with a `file` attribute? Should
   `error_markers` and a tested `frame_pattern` be required before `enabled` can be true?
5. **Local mode.** Refuse ingest entirely outside docker mode, or allow it behind the central-only `allow_local`?
6. **Budget.** Should incident work have its own daily budget line, separate from `daily_budget_usd`, so a burst of
   incidents cannot starve roadmap work (or the reverse)? `max_summaries_per_day` bounds the summariser only.
7. **Windows.** Are `dedup_days` 7 and `dismiss_days` 30 right, and should a recurrence after a `fixed` close always
   file, or stop for the operator?
8. **Root cause source.** Is the builder's optional `## Root cause` section enough, or should the approver (or a
   later `RM-098` knowledge-graph step) write it?
9. **Forged frame text.** Should `fix_verdict` also require the fix diff to touch the file named by `FRAME`, closing
   the residual in 4.7 at the cost of refusing fixes that land elsewhere?
10. **Protected test configuration.** Freezing `pyproject.toml` and `package.json` also blocks fixes that need a
    dependency change; those go to the operator. Narrow the central list to test sections only (which needs a
    parser per format), or keep the whole files frozen?
11. **Base with no CI.** A base branch without check runs leaves `base_state(B)` unknown, so the repro stage holds.
    Allow an operator-set central override to treat a base with no check runs as green, or keep the hold?
12. **Project sources.** `sources` (which environment each source is) lives in project config. Is that acceptable,
    given rules are central-only, or should source-to-environment mapping also be central?
