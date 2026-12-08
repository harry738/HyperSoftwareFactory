# Design note: engineering journal, guardrail ratchet and property ledger (RM-110, RM-111)

**Status:** proposed design, docs only. Nothing here is built. Roadmap rows: [RM-110](../build-plan.md#feature-register) and [RM-111](../build-plan.md#feature-register), Phase 2, under the [Four Core Operating Principles](../build-plan.md#four-core-operating-principles) (principles 2 and 3).
**Depends on:** RM-068 (`factory kaizen --day`, built), RM-063 (`factory grade`, first slice built), RM-010 (spec contract, built), RM-091 (signed evidence bundles, built), RM-108 (`CHECKS_SHA256`, built), #365 (daily journal file, in build).
**Related:** RM-065 (engine-written learnings) and RM-099 (replay evaluation) read the journal rows; they are consumers only. RM-090 keeps mutation testing and preview checks.
**Credit:** the property ledger, stale/missing-check gate and prove-it step are borrowed from [DeadInternetStudios/100x-engineer-skill](https://github.com/DeadInternetStudios/100x-engineer-skill), by idea only. Nothing from it is installed or run.

## 1. Problem

`factory kaizen <project> --day` shows one day of Worked / Didn't work / Lesson candidates, and #365 keeps that view as a file. Nothing keeps a structured row per job that Kaizen and replay can query. RM-111 asks that every escape closes with a guard and a fail-then-pass test, and that each check proves itself before it counts. Today a check that passed in round 1 still counts after round 3 changed the code it covers, nothing shows a check ever failed, and a `reverted` grade links to no guard.

## 2. Goals

- **G1 Journal rows.** One structured row per finding per job, under the three RM-110 headings, written by a script from engine records, byte-identical for the same inputs.
- **G2 Property ledger.** Each check is a row that hashes the code it covers. It goes stale when that code, its command or the checks script changes, and it counts only after it was seen to fail once.
- **G3 Stale/missing-check gate.** Advisory first, then a deterministic block. It only tightens.
- **G4 Prove-it.** Before a done claim, run the smallest check that could disprove it, and record the result as evidence.
- **G5 Ratchet flag.** `factory kaizen` lists every escape that has no linked guard and test.

## 3. Non-goals

- Model-written lessons (RM-065) and replay (RM-099). They read the rows; they are not built here.
- Mutation testing and preview checks (RM-090).
- Reading the operator's private friction log. The public engine never reads it. The operator copies an incident in (5.5).
- Auto-filing issues or labels from a gap. Kaizen reports only (`reference/design/rm019-kaizen.md`).
- Replacing stop-the-line (RM-008), the narrowing rule (RM-079) or any existing gate check. Everything here adds a reason to stop. Nothing removes one.

## 4. What exists today

| Piece | Where | What this design uses |
|---|---|---|
| Daily report | `factory/bin/kaizen.py` `daily_report(jobs, day, now)` | Returns `worked` (job, issue, rounds, minutes, cost_usd per merged job), `didnt_work` (`jobs` moved to `needs-human`/`rejected` that are not an APPROVE hand-off, `failed_stages` from `usage.jsonl` rows with `ok` not true, `flakes`) and `lesson_candidates` (stage-limit, failure-class and flaky-check patterns seen 2 or more times). The pattern window is the 7 UTC days before the target day plus the day itself. It reads `jobs/events.jsonl`, `jobs/*/usage.jsonl` and `jobs/flakes.jsonl`, prints to stdout and writes nothing. |
| Journal file | #365 (in build) | `factory kaizen <project> --day --write` writes `work/<project>/journal/YYYY-MM-DD.md` with the headings What Worked, What Didn't Work, What To Do Better Next Time. Deterministic, one file per day, replaced on re-run. |
| Grading | `factory/bin/grade` | 14 days after a factory merge, appends one row to `jobs/grading.jsonl` with `job`, `grade` (`reverted`, `hot-fixed` or `clean`) and the verdict and rule it merged under. Report only. Nothing links a grade to a guard. |
| Gate header | `factory/bin/gate` `gate()` | `round-<n>/checks.md` starts `GATE: PASS|FAIL`, then `FLAKY: yes` when it flaked, `COMMIT: <sha>` and `CHECKS_SHA256: <sha256 of the checks.sh snapshot>` (RM-108), then an optional `MUTATION` line. The project's checks.sh lives in the project's factory config, not in the repo. |
| Evidence bundle | `factory/bin/evidence.py`, written by `job` `write_evidence()` | `evidence-bundle.json`: a hash chain of entries (commit, spec, gate, reviews, `criteria` map, usage, policy), HMAC-signed with `evidence.key` outside `work/` (RM-091). Listed in `proc.ENGINE_RECORDS`, so it never enters a stage's inputs. |
| AC ids | `factory/bin/acceptance.py` | The issue's criteria become `AC-1`, `AC-2`, ... (`issue_criteria`). `spec_entries` reads them from the spec, `trace` maps each to reviewer verdicts, and a rescoped job may mark one out of scope (RM-010). |
| Always-stop | `factory/bin/job` `always_stop()` | Script-checked reasons that send a job to a person. approve -> merging refuses while any reason stands, and `job merge` checks again. |

Nothing today records which files a check covers, whether a check ever failed, or a link from an escape to its guard.

## 5. Design

### 5.1 Journal rows (RM-110)

**File and writer.** `work/<project>/journal/rows.jsonl`, append-only, under `journal/rows.lock` taken with `proc.lock`. The only writer is `kaizen.append_journal_rows()`, called by `job` `save()` after `log_event` when a job's stage changes to `merged`, `rejected` or `needs-human` (#386). The operator's incident rows go through the same function (5.5).

**Companion, not replacement.** `rows.jsonl` is a structured companion to the #365 markdown file. The markdown stays the human view of one day. The rows are the queryable record per job. #365 is unchanged.

**Row schema.** One JSON object per finding, so a job has one or more rows on the day it closes:

| Field | Value |
|---|---|
| `v` | `1` |
| `day` | UTC date of `at`, `YYYY-MM-DD` |
| `at` | the `at` of the source row (never the time of writing) |
| `job`, `issue` | job id, issue number (from the event row) |
| `closed_to` | `merged`, `rejected` or `needs-human`: the stage change that wrote the row |
| `heading` | `worked`, `didnt_work` or `do_better` |
| `kind` | `merged` (worked); `stage-failed`, `rejected`, `needs-human`, `flaky-check`, `escape`, `work-loss` (didnt_work); `repeat-class`, `multi-round` (do_better) |
| `text` | one line, as `daily_text` would print it; at most 200 characters |
| `detail` | object with the numbers behind `text`: `rounds`, `minutes`, `cost_usd`, `stage`, `round`, `class`, `count`, as the kind needs |
| `source` | `events`, `usage`, `flakes` or `operator`: the file the row came from |
| `source_key` | the source row's own key: `at` and `to` for an event, `at`, `stage` and `round` for a usage row, `day` and `check` for a flake |
| `ref` | operator incidents only: the incident id |

Rules (#386 builds them): a merged job gives one `worked` row with the same rounds, minutes and cost `daily_report` shows. Each failed usage row gives a `stage-failed` row (`_usage_stage`, `_usage_class`, `_usage_reason`). Each move to `rejected`, and to `needs-human` that is not `_is_approve_handoff`, gives a row with `_event_reason`. A `_usage_class` seen 2 or more times gives one `repeat-class` row, and more than one round gives one `multi-round` row.

**Determinism.** Every field comes from `events.jsonl`, `usage.jsonl`, `flakes.jsonl` or the operator's command. No model call, no `gh`, no `git`, no clock. Rows are serialised with `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`. Within one append they are ordered `worked`, `didnt_work`, `do_better`, then by source file order. A row whose (`job`, `heading`, `text`) is already present is not written again, so closing twice adds only new rows. Same inputs, same bytes.

### 5.2 Property ledger (RM-111)

**File.** `jobs/<job>/properties.jsonl`, append-only, under `jobs/<job>/properties.lock`. Two row types:

- property: `{"type": "property", "id", "ac", "check", "covers", "tests", "commit", "coverage_sha256", "at"}`. `id` is an `AC-<n>` id or a free id. `ac` is the RM-010 AC id it proves, or `null`. `check` is the command. `covers` is the code and test paths it covers. `tests` is the subset of `covers` that is the check's own files.
- result: `{"type": "result", "id", "result", "mode", "commit", "against", "check", "checks_sha256", "coverage_sha256", "at"}`. `result` is `pass` or `fail`. `mode` is `head`, `revert` or `prove-it`. `against` is the merge-base for `revert` and `prove-it`, else `null`.

**Status view.** `ledger.status(job_dir, repo, commit, checks_sha256=None)` returns, per id, `id`, `ac`, `command` (the `check`), `covers`, `coverage_sha256`, `failed_once_at` (commit of the first `fail` under the current `check`), `passed_at` (commit of the latest `pass`) and `status`. Status is `fresh` (the `ok` of #367), `stale`, `unproven`, `failing` or `missing`.

**Coverage hash, exactly.** `ledger.coverage_hash(repo, commit, covers)`:

1. Each path must be repo-relative with `/` separators: no leading `/`, no drive letter, no `\`, no empty, `.` or `..` segment, no `*`, `?` or `[`. Anything else is refused with `ValueError` and no row. Case is kept as written.
2. Paths are de-duplicated and sorted by their UTF-8 bytes.
3. For each path, the object id is `git rev-parse --verify --quiet <commit>:<path>`, read from the engine's clone. A file gives its blob id. A directory gives its tree id, so a folder is covered without globs. A path absent at `commit` gives the literal `missing`, so deleting a covered file changes the hash.
4. The hash is the hex sha256 of the UTF-8 bytes of `"<path>\t<id>\n"` for each path, concatenated in order.

Object ids hash committed content after git's own `eol` and `autocrlf` normalisation, so working-tree line endings never change the hash. Nothing is checked out and nothing in the repo is written.

**Stale.** At the candidate head, a property is `stale` when (a) `coverage_hash` differs from its latest property row, (b) its latest property row's `check` differs from the `check` on its latest `pass`, or (c) the gate's `CHECKS_SHA256` differs from the `checks_sha256` on its latest `pass`. A changed `check` also resets must-fail-once: only fails under the current `check` count.

**Missing.** An AC id from `acceptance.spec_entries(spec.md)` with no property row whose `ac` (or `id`) is that id. A criterion a rescoped job marked out of scope is not missing.

**Must-fail-once.** A property is `unproven` until a `fail` result is recorded for it under its current `check`. A `head` fail from an earlier round counts (test first, then code). Otherwise the gate proves it: in the same clean checkout where checks.sh just passed, it reverts the change under the property's code, `git checkout <merge-base> -- <covers minus tests>`, removing covered paths absent at the merge-base, and runs `check`. A non-zero exit other than 124 (time limit), 126 or 127 (not runnable) is recorded as a `revert` fail. The checkout is then restored and verified clean with the same check the mutation run uses (`left_behind`). If the revert run passes, the property stays `unproven`: the check cannot see the change.

**Engine record.** `properties.jsonl` and `properties.lock` join `proc.ENGINE_RECORDS`, like `evidence-bundle.json`. They are never copied into a stage's inputs, and `collect()` never copies them back. Only the engine writes them: `job` adds property rows from the spec, and the gate adds result rows. Builders and reviewers see the status through the `PROPERTIES` line in `checks.md`.

### 5.3 Stale/missing-check gate

**Phase 1, advisory (default).** When the job has property rows, the gate runs each property's `check` at the head commit in the checks container after checks.sh passes, records a `head` result, runs the revert proof for `unproven` rows, and adds one line after `CHECKS_SHA256`: `PROPERTIES: 3 fresh, 1 stale (AC-2), 1 missing (AC-4)`. `write_evidence()` adds one `{"kind": "properties", "commit", "entries": [status view]}` entry. The verdict is unchanged.

**Phase 2, deterministic.** With project config `property_ledger` on (any value but missing, `null` or `false`, like `holdouts`), any `stale`, `missing`, `unproven` or `failing` row turns the gate verdict to `GATE: FAIL` with `PROPERTIES: FAIL <ids and states>`, so the round fails like any failed check. `always_stop()` adds the same reason as a backstop for commits after the gate (base merges, `job merge`), so approve -> merging is refused (#388). An unreadable ledger or spec is itself a reason: fail closed.

This only tightens. A fresh ledger never turns a FAIL into a PASS, and stop-the-line (RM-008), the narrowing rule (RM-079), always-stop and the round cap are unchanged. Property runs share the stage time limit and the stop file with checks.sh.

### 5.4 Prove-it step

Contract only; sandbox, time and retry details move to a follow-up note. **Who:** the gate, a script, after the property runs in every round; no model chooses. **Which check:** among properties with an `ac` whose `covers` (a directory covers every path under it) meet the files changed between the merge-base and the head, the one with the fewest `covers`, ties broken by `id`. **How:** run it reverted (as in 5.2) and at head. `proved` means the reverted run fails (non-zero, not 124/126/127) and the head run exits 0. **Record:** a `prove-it` result row in `properties.jsonl`, and an evidence entry `{"kind": "prove-it", "id", "check", "commit", "against", "revert_exit", "head_exit", "verdict"}` with `verdict` `proved`, `not-proved` or `none` (no candidate). In phase 2, `not-proved` fails the gate, and `none` fails it when the spec has AC ids.

### 5.5 Unguarded-escape flag

**Incidents.** (a) A `jobs/grading.jsonl` row with `grade` `reverted` or `hot-fixed`, keyed by `job`. (b) A journal row with `kind` `escape` or `work-loss`, keyed by `ref`. The operator records (b) with a command (`factory ratchet <project> incident --kind work-loss --ref <id> --text ...`, a later slice), which writes through `append_journal_rows` with `source` `operator`. The engine never reads the operator's private friction log.

**Link record.** `jobs/ratchet.jsonl` inside the factory home, beside `grading.jsonl`: `{"ref", "kind", "guard", "test", "commit", "at"}`. `guard` is the scripted prevention (hook, gate rule, schema or check, by path or name), `test` is the fail-then-pass regression test, and `commit` is where they landed. The operator writes it (`factory ratchet <project> link ...`, the same later slice). No stage input includes it.

**Flag.** `kaizen.ratchet_gaps(jobs)` lists every incident with no link row whose `guard` and `test` are both non-empty (#389), with `ref`, `kind`, `at` and `missing`. N is 0 days: a gap shows from the day it appears and stays until linked, whatever the report window. `report` and `daily_report` gain `ratchet_gaps`, and the text gains a `Ratchet gaps` section. Kaizen exits as today and writes nothing.

## 6. Security and trust boundaries

- **Engine-only writes.** `rows.jsonl` and `ratchet.jsonl` are written by `kaizen.py` and the operator's commands. `properties.jsonl` is written by `job` and the gate, and is an engine record a docker-mode stage cannot read or write. With the local runner, stages are host processes and could edit it, as with the evidence key today.
- **Untrusted text.** `text` and `detail` can carry reasons taken from `decision.md` and usage rows, which models wrote. They are capped, stored as data, never executed and never posted to GitHub.
- **Model-proposed properties.** The spec writer may propose `covers` and `check`, but the script validates paths (5.2 rule 1), computes every hash and records every result. A model cannot mark a property proven.
- **Property commands** run only in the gate's clean checkout in the checks container (docker mode) with the gate's environment, never in the builder's working copy.
- **No private data.** No row, link or report reads the operator's private log or names a private project. The third-party skill is credited only; none of its code or scripts is installed or run.
- **No credentials move.** Nothing here needs a new token or secret.

## 7. Slice plan

Each slice is one PR of about 5 files, runs `bash scripts/test.sh`, adds a `changelog.d/` fragment, and its new test file uses temporary job folders, a temporary git repo where needed and the existing gh and claude stand-ins: no network, no model calls.

| Slice | Issue | Builds | New test file |
|---|---|---|---|
| 1 | #386 | Journal row writer: `kaizen.job_journal_rows`, `append_journal_rows` to `journal/rows.jsonl` under its lock, called from `save()` on close (5.1). | `factory/test_job_journal.py` |
| 2 | #387 | Property ledger and coverage hash: `factory/bin/ledger.py` `add`, `result`, `status`, `coverage_hash`, CLI (5.2). Adds the `tests` field and the `check`/`checks_sha256` copies on result rows. | `factory/test_property_ledger.py` |
| 3 | #388 | Stale/missing-check gate, advisory then deterministic: the `property_ledger` key, `always_stop` reason, `ENGINE_RECORDS` entries, and (to be added to the issue) the gate's property runs, `PROPERTIES` line and evidence entry (5.3). | `factory/test_property_gate.py` |
| 4 | #389 | Kaizen unguarded-escape flag: `ratchet_gaps` and the report and text sections (5.5). The prove-it record schema is fixed in 5.4; its writer lands with the follow-up prove-it note. | `factory/test_ratchet_check.py` |

Later, outside these four: the `factory ratchet` incident and link commands, the spec writer's `## Properties` section (a protected agent definition, human-merge PR), and the prove-it runner.

## 8. Open questions for the operator

1. **#388 scope.** The filed issue covers the always-stop half. Amend it to add the gate's property runs, the `PROPERTIES` line and the evidence entry, or file them as a separate slice before #388?
2. **Grace period.** N is 0 days (5.5). Should a gap only show after, say, 3 days, so a fix in flight is not flagged?
3. **Default on.** When does `property_ledger` turn on for HSF itself: after one week of advisory lines, or after a fixed number of jobs with no false stale?
4. **Who declares properties.** The spec writer (this design), or the builder with the spec writer's AC ids as the floor?
5. **Globs.** Directories are covered through tree ids, and globs are refused. Is that enough, or should a later version store a glob and hash its expansion?
6. **Per-job cap.** Should a project cap the number of properties per job (for example 20), so property runs stay inside the stage time limit?
7. **One journal source.** Should #365's markdown later render from `rows.jsonl`, so the day view and the rows can never disagree?
