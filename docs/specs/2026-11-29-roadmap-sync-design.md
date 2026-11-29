# Roadmap format, validator and status sync — design

**Status:** approved by the operator, 2026-11-29. Nothing here is built.
**Build plan:** slice RA-1 of the roadmap autopilot (decision 11 of the v6.9 proposal).
**Scope:** the read-only part of the roadmap autopilot. A roadmap file per project, a validator, and a script that computes each item's status from GitHub and the job records. It queues nothing and calls no model.

## Why

The operator wants each project to have a roadmap that the factory maintains, with high accuracy. Hand-kept roadmaps drift: status typed into a table goes stale, generated views fall behind their source, and a score stored beside its inputs stops matching them.

This slice removes those three causes by construction:

- **Status is computed, never typed.**
- **Views are generated, never edited.**
- **No score is stored.** It is calculated from its inputs each time.

It creates no work, so it can be built before container isolation is finished.

## Files

All of them live in the private factory home, under `projects/<project>/`. No job container sees them.

| File | Written by | Holds |
|---|---|---|
| `roadmap.json` | The operator now; the autopilot's later slices | The items: what is wanted, in what order of importance, and what depends on what |
| `roadmap.status.json` | `factory roadmap sync` only | Everything computed: status, evidence, linked issues and PRs, rank, mismatches |
| `ROADMAP.md` | `factory roadmap sync` only | The readable roadmap, generated from the two files above |
| `roadmap.runs.jsonl` | `factory roadmap sync` only | One line per sync run, including a run that was halted or refused: time, origin (`run` or `manual`), outcome, counts, mismatches. The switch-on test reads it |

Keeping authored and computed data in separate files is what makes "status is never typed" true: nobody edits the computed file, and the sync never edits the authored one.

## The roadmap file

JSON, read with the standard library.

```json
{
  "version": 1,
  "stages": ["R1", "R2", "R3"],
  "current_stage": "R1",
  "scoring": {"value": 1, "confidence": 1, "effort": 1},
  "items": [
    {
      "id": "R1.7",
      "title": "PR policy",
      "stage": "R1",
      "value": 4,
      "confidence": 0.8,
      "effort": 5,
      "depends_on": ["R1.3"],
      "blocker": false,
      "pinned": false,
      "never_queue": false,
      "source": "import",
      "closed": null,
      "evidence": [],
      "notes": ""
    }
  ]
}
```

| Field | Rule |
|---|---|
| `id` | Unique, never reused, never changed. Letters, digits, `.` and `-`, starting with a capital letter and containing a digit, so that every valid ID can be cited in an issue title |
| `stage` | Optional. If present it is one of `stages`. A project with no stages leaves both out |
| `value` | 1 to 5. What "value" means for the project is written in its policy, not here |
| `confidence` | 0 to 1 |
| `effort` | One of 1, 2, 3, 5, 8, 13 |
| `depends_on` | IDs that exist in this file. No cycles |
| `blocker` | A safety or CI blocker. Ranks ahead of everything that is not pinned |
| `pinned` | The operator's override: ranks first |
| `never_queue` | The operator's block: the autopilot may never queue it |
| `source` | One of `operator`, `import`, `review-followup`, `failed-job`, `ci`, `external`. A fixed list, so sources can be counted and trusted or not |
| `closed` | `null`, or `{"as": "done"}`, or `{"as": "superseded", "reason": "..."}`. An item is never deleted |
| `evidence` | Entries the operator records for levels a script cannot compute: `{"level": "real-project verified", "ref": "..."}` or `{"level": "release gate met", "ref": "..."}` |

There is no `status` field and no `score` field. A file that has either is invalid, and so is a file with any other field this design does not name: a misspelt `pinned` must not be ignored silently.

One optional top-level field, `snapshot`, names a file in the project's repo that carries a published copy of the roadmap table (see "The factory's own roadmap").

## Linking issues to items

An issue belongs to an item when its title ends with the item's ID in parentheses, as the repo's issues already do: `(R1.7, first slice)`. The ID is the first token inside the final parentheses. That token counts as a citation only when it starts with a capital letter and contains a digit: `(urgent)` or `(follow-up)` cites nothing, and the issue is unmapped. `(R9.9)` cites an ID, and is a mismatch if no item has it.

- An issue that cites an ID not in the roadmap is a mismatch.
- An issue with no ID is listed as unmapped. That is a count in the report, not an error.
- A PR belongs to an item through its issue: the job record names both, and so does GitHub's closing reference.

## Computed status

The sync reads every issue and PR of the project, in every state, and the project's job records. If any read is incomplete it stops and writes no status file and no view: a source that could not be read is never treated as empty. The one thing it still writes is a line in `roadmap.runs.jsonl` saying the run was halted. The run log arrives with slice 4.

| Status | Rule |
|---|---|
| planned | Not closed, with no linked issue or PR open and no linked PR merged |
| in progress | Not closed, and a linked issue or PR is open, or a linked PR has merged |
| blocked | In progress, and a linked job is waiting for a person or for information |
| implemented | Closed as done, with every linked issue closed and no linked PR open. If work is still open, the item shows as in progress and is reported as mismatch 5 |
| superseded | Closed as superseded |
| verified | Implemented, with an operator evidence entry "real-project verified" |
| released | Verified, with an operator evidence entry "release gate met" |

Computed evidence is `none`, or `stand-in tested` when a linked PR merged with its required checks green. Higher levels come only from the operator's evidence entries.

For each item the status file also holds its linked issues and PRs, its jobs with their stage and estimated cost, and the date of the last activity.

`closed` is the one judgment in the chain: someone says the item is finished. Now that is the operator. Later it is the slice that cuts items into issues, when it has nothing left to cut. Everything else is derived.

## Rank

Rank is computed, in this order:

1. Pinned items.
2. Blockers.
3. Items in the current stage or an earlier one, as one group; then later stages in order; then items with no stage.
4. Score, highest first: `value × confidence ÷ effort`, each raised to the project's weight. A weight of zero removes that factor.
5. Ties: lower effort first, then ID.

An item is **ready** when it is not closed, not `never_queue`, and everything it depends on is implemented. The view shows ready items first. Nothing uses the rank to queue work in this slice.

## Mismatches

"Zero mismatches" is one of the autopilot's three accuracy numbers. A mismatch is any of:

1. A duplicate ID.
2. A dependency on an ID that does not exist, or a dependency cycle.
3. A field outside its allowed values, an unknown field, or a `status` or `score` field in the roadmap file.
4. An issue title that cites an ID not in the roadmap.
5. An item closed as done that still has an open linked issue or PR.
6. An item closed as superseded with no reason.
7. A published snapshot that differs from what the sync generates now.
8. An ID that was in the last status file and is no longer in the roadmap file. An item is never deleted, and a changed ID shows up as a deleted one. The status file keeps the missing ID listed until the item is back.

Mismatches 1 to 3 make the file invalid, and the sync refuses to run. Mismatches 4 to 8 are reported and counted.

## Commands

```text
factory roadmap <project> check     validate roadmap.json; no network; exit 1 on an invalid file
factory roadmap <project> sync      read GitHub and the job records; write the status file, ROADMAP.md and one line in roadmap.runs.jsonl
factory roadmap <project> view      print ROADMAP.md, or with --table the backlog table for a published snapshot
```

`factory run` calls `sync` at the start of every run. In this slice a failed or halted sync is reported and the run continues, because the sync drives nothing yet. When later slices queue work from it, a failed sync stops the queueing.

The code is one new script, `factory/bin/roadmap`, standard library only. It reads job records and never writes them: `factory/bin/job` stays the only writer of job state.

## The factory's own roadmap

The factory's own project is the pilot. Its roadmap file is written once by an assistant session with the operator, in the factory home. It holds the 22 rows of the build plan's priority backlog, keeping their IDs, plus one item for every other identifier an issue title already cites (two issues cite `E6.3`) and one for this slice, `RA-1`. Without those, the first sync would report mismatch 4 on every run. It is not a factory job, because the factory home is private.

After that, the backlog table in `reference/build-plan.md` is a dated snapshot printed by `factory roadmap view --table` and published by a PR the operator merges. The roadmap file's `snapshot` field names that file, and the table sits between two marker comments in it. An item added to the roadmap later appears in the next snapshot. The build plan keeps the releases, the exit criteria, the decisions and the safety rules. The sync compares the published table with what it would generate and reports a stale snapshot as mismatch 7.

## How it is proved

- The validator: one test per rule in the field table and per mismatch 1 to 3, each with a file that breaks only that rule.
- The sync: a stand-in for `gh`, as `factory/test_run.py` already uses, serving canned issues, PRs and job records. One test per status rule and per mismatch 4 to 8.
- A halted read: the stand-in returns a short page, and the test shows that no status file or view is written and that the run log gets one line.
- Determinism: the same inputs give byte-identical output files.
- No test calls a model or the network.

## Slices

Each slice is one issue and one PR.

| # | Slice | Done when |
|---|---|---|
| 1 | The roadmap file format and `factory roadmap check` | Every field rule and mismatches 1 to 3 are enforced and tested |
| 2 | `factory roadmap sync`: read issues, PRs and job records, write the status file | Every status rule and mismatches 4 to 6 and 8 are tested; a halted read writes no status file |
| 3 | Rank and the generated views | `ROADMAP.md` and the backlog table are generated; output is byte-identical for the same inputs |
| 4 | Sync at the start of `factory run`, in dry-run, with `roadmap.runs.jsonl` | A run reports the sync's counts and continues when the sync fails |
| 5 | The factory's own roadmap file, and the build plan's table as a snapshot | Mismatch 7 is tested; the operator has merged the first generated table |

**RA-1 is finished** when the factory's own project has completed twenty runs in a row with no validator failure and zero mismatches. A halted or refused run is a line in the run log, and it breaks the count. Only lines written by `factory run` count; a sync started by hand does not.

## Not in this design

- Queueing or labelling any issue.
- Any model step: intake, slicing, the second look.
- The project policy file, the caps and the self-stop. They arrive with the slice that queues work.
- A dashboard page (R4.2) and the daily digest.
- GitHub milestones and GitHub Projects. The ID in the issue title, read by the sync, replaces both.
- Importing a roadmap a project already has in another format. That belongs to that project's onboarding.

## Decided at approval

1. **Old planning issue.** The issue that proposed a GitHub Project and milestones for this repo is superseded by this design and is closed.
2. **Priority classes.** The build plan's P0, P1 and P2 are not a field here. `blocker`, the stage and the score carry the same intent.
