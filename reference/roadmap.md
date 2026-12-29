# The roadmap file

A project's roadmap is one JSON file the operator writes and keeps: the items of work, how much each is worth, what each depends on, and which are closed. `factory roadmap <project> check` checks that the file follows the format below, `factory roadmap <project> sync` computes each item's status and [rank](#rank-and-ready) into [a status file](#the-status-file) and writes [the readable roadmap](#roadmapmd), and `factory roadmap <project> view` prints it. Every sync appends a line to [the run log](#the-run-log) and checks a [published snapshot](#publishing-a-snapshot) of the table, and `factory run` [syncs at its start](#in-factory-run). The operator can write the file by hand or with [the edit commands](#editing) (`add`, `set`, `pin`, `unpin`, `block`, `unblock`, `close`, `reopen`, `evidence`), which check every change before they write it and log each one in [the edit log](#the-edit-log). The design behind it is [docs/specs/2026-11-29-roadmap-sync-design.md](../docs/specs/2026-11-29-roadmap-sync-design.md).

## Where it lives

`$FACTORY_HOME/projects/<project>/roadmap.json`, next to the project's `config.json`. It is never in a repo: like the rest of the factory home, it can name a real project and its plans.

## Example

```json
{
  "version": 1,
  "stages": ["R1", "R2", "R3"],
  "current_stage": "R1",
  "stage_info": {"R1": {"title": "Foundations", "outcome": "One job runs from issue to merged pull request"}},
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
    },
    {
      "id": "R1.3",
      "title": "CI failure classes",
      "stage": "R1",
      "value": 5,
      "confidence": 0.6,
      "effort": 8,
      "depends_on": [],
      "blocker": true,
      "pinned": false,
      "never_queue": false,
      "source": "operator",
      "closed": {"as": "superseded", "reason": "split into smaller items"},
      "evidence": [{"level": "release gate met", "ref": "your-org/project-alpha#12"}],
      "notes": "Placeholder content."
    }
  ]
}
```

## Top-level fields

| Field | Required | Rule |
|---|---|---|
| `version` | yes | The integer `1`. Not `1.0`, `"1"` or `true` |
| `stages` | with `current_stage` | A non-empty list of distinct, non-empty strings. A project with no stages leaves out both `stages` and `current_stage` |
| `current_stage` | with `stages` | One of `stages` |
| `stage_info` | no | An object keyed by stage, each key one of `stages`. Each value is an object with exactly `title` and `outcome`, both non-empty strings. It may leave stages out, and may be empty (`{}`). A file with no `stages` has no `stage_info`. Only `ROADMAP.html` shows it |
| `scoring` | yes | An object with exactly `value`, `confidence` and `effort`, each a number of zero or more |
| `items` | yes | A list of items. It may be empty |
| `snapshot` | no | A string: the file in the project's repo that carries a published copy of the roadmap table, as a path from the repo's root. See [Publishing a snapshot](#publishing-a-snapshot) |

## Item fields

Every field is required except `stage`.

| Field | Rule |
|---|---|
| `id` | A string of ASCII letters, digits, `.` and `-`, starting with a capital letter and containing a digit, such as `R1.7`. Unique in the file. For this repo, use the RM-NNN numbers from the [Feature register](build-plan.md#feature-register), such as `RM-007`. Old IDs such as `R1.7` still pass this format check, but the sync does not treat them as aliases: an issue links only to the item whose `id` matches its cited ID exactly, so moving a file to RM-NNN ids means retitling the issues that cite the old ones |
| `title` | A non-empty string |
| `stage` | Optional. One of `stages`; a file with no `stages` has no item `stage` |
| `value` | An integer from 1 to 5 |
| `confidence` | A number from 0 to 1 |
| `effort` | An integer, one of 1, 2, 3, 5, 8, 13 |
| `depends_on` | A list of IDs of items in this file. No cycles, and no item depends on itself |
| `blocker` | `true` or `false`: a safety or CI blocker |
| `pinned` | `true` or `false`: the operator's override |
| `never_queue` | `true` or `false`: the operator's block |
| `source` | One of `operator`, `import`, `review-followup`, `failed-job`, `ci`, `external` |
| `closed` | `null`, `{"as": "done"}`, or `{"as": "superseded"}` with an optional string `reason` |
| `evidence` | A list, possibly empty, of `{"level": ..., "ref": ...}` with `level` one of `real-project verified` and `release gate met`, and `ref` a string |
| `notes` | A string, possibly empty |

Numbers that must be whole are JSON integers (`4`, not `4.0`), and a boolean never counts as a number. The flags take only `true` and `false`: `0`, `1`, `"true"` and `null` are refused.

## Refused fields

A file with `status` or `score`, at the top level or on an item, is invalid. Status and score are computed from GitHub and the job records; a written copy would go stale and contradict them. Any other field the format does not name is refused too, at the top level, on an item, and inside `scoring`, `stage_info` values, `closed` and `evidence` entries, so a misspelt `pinned` is reported instead of being silently ignored.

## The command

```bash
python factory/bin/factory roadmap project-alpha check
```

It reads only `roadmap.json`: it runs no `gh` and no `git` and writes nothing.

| Exit | Output |
|---|---|
| 0 | `ok: <path>` |
| 1 | The file is missing or is not readable JSON: one line with its path. A key twice in one object, `NaN` or `Infinity`, or lists and objects nested more than 100 levels deep counts as not readable |
| 1 | The file breaks the format: one line per problem, every problem in one run, the top level first and then the items in file order |

A top-level problem is `<field>: <what is wrong>`. An item problem is `<item id>: <field>: <what is wrong>`; an item without a usable `id` is named `items[<index>]`, counting from 0. For example:

```text
version: must be the integer 1, not 2
R1.7: pined: not an item field
R1.7: depends_on: R9.9 is not an item in this file
```

## The status file

`$FACTORY_HOME/projects/<project>/roadmap.status.json`, next to `roadmap.json`. Only `factory roadmap <project> sync` writes it, and nobody edits it: each sync replaces it whole. It holds what the sync computed from `roadmap.json`, GitHub, the job records and the previous status file, and nothing that changes between two syncs of the same inputs (no time of the run, no path, no project name), so the same inputs and the same previous status file give the same bytes. `changes` compares with the previous file, so a sync straight after one with nothing new writes `"changes": []`.

```json
{
 "version": 1,
 "items": [
  {
   "id": "R1.1",
   "status": "in progress",
   "evidence": "none",
   "issues": [{"number": 12, "state": "OPEN", "title": "Do the thing (R1.1, first slice)"}],
   "prs": [{"number": 30, "state": "MERGED"}],
   "jobs": [{"id": "004-do-the-thing", "issue": 12, "stage": "merged", "cost_usd": 1.25}],
   "last_activity": "2026-01-02T03:04:05Z",
   "rank": 1,
   "ready": true
  }
 ],
 "missing": ["R1.9"],
 "unmapped": [{"number": 14, "state": "OPEN", "title": "Tidy up (follow-up)"}],
 "mismatches": [
  {"kind": 4, "issue": 15, "id": "R9.9"},
  {"kind": 5, "id": "R1.2", "issues": [16], "prs": []},
  {"kind": 6, "id": "R1.3"},
  {"kind": 7, "file": "reference/plan.md", "reason": "has no snapshot markers"},
  {"kind": 8, "id": "R1.9"}
 ],
 "mismatch_counts": {"4": 1, "5": 1, "6": 1, "7": 1, "8": 1, "total": 5},
 "changes": [
  {"id": "R1.1", "from": {"status": "planned", "evidence": "none"}, "to": {"status": "in progress", "evidence": "none"}},
  {"id": "R1.4", "from": null, "to": {"status": "planned", "evidence": "none"}}
 ]
}
```

- `items`: one entry per item of `roadmap.json`, in file order. `issues` and `prs` are by number, `jobs` by ID. A job's `cost_usd` is the value in its record. `last_activity` is the latest of the linked issues' and PRs' `updatedAt` and the linked jobs' `started` and `ended`, or `null` when nothing is linked. `rank` and `ready` are described in [Rank and ready](#rank-and-ready).
- `missing`: IDs the previous status file knew that are not in `roadmap.json` (mismatch 8), sorted.
- `unmapped`: issues whose title cites no ID, by number.
- `mismatches`: by kind, then ID, then issue. `mismatch_counts` always has `"4"`, `"5"`, `"6"`, `"7"`, `"8"` and `"total"`.
- `changes`: what changed since the previous status file, the last key. One `{"id", "from", "to"}` entry per item of `roadmap.json` whose `status` or computed `evidence` differs from the previous file's entry, or that the previous file's `items` did not list (an added item, including one back from `missing`). `from` and `to` are each `{"status", "evidence"}`, with both values even when only one moved; `from` is `null` for an added item. Rank, readiness, linked work and `last_activity` do not count. With no previous file it is `[]`; an ID no longer in `roadmap.json` is never listed (it is in `missing`). Sorted by ID with numbers as numbers, so `R1.9` comes before `R1.10`. Only the last sync is compared: there is no history.

The file holds each item's rank and readiness, but no score: the score is computed from the item's fields each time, and neither file stores it.

### Linking

An issue is linked by its title. The sync takes the last `(...)` pair in the title that holds no other parenthesis; its token is the text inside, up to the first space or comma. The token is a citation when it starts with an ASCII capital letter and contains a digit, so `Do the thing (R1.1, first slice)` cites `R1.1`, and in `Fix (R1.2) the thing (R1.1)` only `R1.1` counts.

- A title with no parentheses, or whose token is not a citation (`(urgent)`, `(follow-up)`), is unmapped. That is not a mismatch.
- A citation of an item's `id` links the issue to that item.
- A citation of an ID that is no item's is mismatch 4. The issue is not also listed as unmapped.

A job is linked when its `issue` is a linked issue. A PR is linked when a job record names a linked issue and that PR, or when the PR's closing references name a linked issue. PR titles are not read.

### Status

| `closed` | Condition | Status |
|---|---|---|
| `null` | No linked issue or PR is open, and no linked PR is merged | `planned` |
| `null` | A linked issue or PR is open, or a linked PR is merged; no linked job waits for a person | `in progress` |
| `null` | As above, and a linked job is in `needs-info` or `needs-human` | `blocked` |
| `{"as": "done"}` | A linked issue or PR is open | `in progress`, and mismatch 5 |
| `{"as": "done"}` | Nothing open, no `real-project verified` entry | `implemented` |
| `{"as": "done"}` | Nothing open, `real-project verified` but no `release gate met` | `verified` |
| `{"as": "done"}` | Nothing open, both entries | `released` |
| `{"as": "superseded"}` | Always | `superseded`, and mismatch 6 when `reason` is missing, empty or only spaces |

A `release gate met` entry without `real-project verified` leaves the item `implemented`.

### Evidence

An item's computed `evidence` is `stand-in tested` when a linked PR is merged and every check in its status rollup passed (a check run that succeeded, was neutral or was skipped, or a status context that succeeded); a merged PR with no checks does not count. Otherwise it is `none`. The list call cannot tell required checks from optional ones, so every reported check counts.

### Mismatches

| Kind | When | Line |
|---|---|---|
| 4 | An issue cites an ID that is not in the roadmap | `mismatch 4: issue #<n> cites <id>, which is not in the roadmap`, with Markdown and HTML punctuation in the ID escaped and control characters dropped, since anyone can write an issue title |
| 5 | An item closed as done has an open linked issue or PR | `mismatch 5: <id> is closed as done with open work: #<n>, ...` |
| 6 | An item closed as superseded has no reason | `mismatch 6: <id> is closed as superseded with no reason` |
| 7 | The [published snapshot](#publishing-a-snapshot) differs from the table `view --table` prints now, or cannot be compared | `mismatch 7: <file> <reason>` |
| 8 | An ID in the previous status file is not in the roadmap | `mismatch 8: <id> was in the last status file and is not in the roadmap` |

An ID that disappears from `roadmap.json` goes into `missing` and is reported as mismatch 8 on every sync until an item with that ID is back. Mismatches are reported and counted; they do not change the exit code.

## Sync

```bash
python factory/bin/factory roadmap project-alpha sync
```

It validates `roadmap.json` as `check` does, then reads, in the project's clone:

- `gh issue list --state all --limit 1000 --json number,title,state,updatedAt`
- `gh pr list --state all --limit 1000 --json number,title,state,updatedAt,closingIssuesReferences,statusCheckRollup`
- every `work/<project>/jobs/*/job.json`, read-only and without a lock (no jobs folder means no jobs)
- the previous `roadmap.status.json`, if there is one
- with `snapshot` set, that file at `origin/<base>`: `git --no-optional-locks show origin/<base>:<snapshot>`, where `<base>` is `base_branch` in `config.json` (`main` when it is not set). See [Publishing a snapshot](#publishing-a-snapshot)

The read is incomplete, and the sync halts with nothing written, when a `gh` call cannot start or fails, prints something other than a JSON list or text that is not UTF-8, or returns 1000 rows or more (the list may be cut short), or when a `job.json` or the previous status file is not readable, or the previous status file has an item whose `status` or `evidence` is not one the sync writes. Only after every read succeeds does it write the status file, through `roadmap.status.json.tmp` in the same folder and one rename. It makes no other `gh` call and no other `git` call, and never writes `roadmap.json`, a job record, anything in the project's clone or anything on GitHub. With no `snapshot` it reads nothing from the repo.

| Exit | Output |
|---|---|
| 0 | One line per mismatch, then `synced: <path>: <n> items, <u> unmapped, <m> mismatches` |
| 1 | `roadmap.json` is missing, unparsable or invalid: the lines `check` prints; nothing read from GitHub; nothing written but a line in [the run log](#the-run-log) when the file exists |
| 2 | A read was incomplete: one line on stderr starting `roadmap: ` that names it, with control characters from `gh`'s error replaced by spaces; nothing written but a line in the run log |
| 3 | Any other error: `roadmap: unexpected error: ...` and a traceback on stderr |

After the status file, it writes `ROADMAP.md` the same way, and then, third, [`ROADMAP.html`](#roadmaphtml), each through a temp file of its own beside it and one rename. All three are rendered before the first is written, so an error in rendering leaves every file as it was. A halted read writes none of them.

## Rank and ready

Every item gets a `rank`, from 1, in this order:

1. Pinned items.
2. Blockers.
3. Items in `current_stage` or an earlier stage, as one group; then each later stage in the order of `stages`; then items with no stage.
4. Score, highest first: `value^v × confidence^c ÷ effort^e`, where `v`, `c` and `e` are the weights in `scoring`. A weight of zero removes its factor (any number to the power 0 is 1, so a confidence of 0 with weight 0 counts as 1).
5. Lower `effort` first, then `id`, compared as text.

Closed items are ranked too. An item is `ready` when it is not closed, not `never_queue`, and every item in its `depends_on` is `implemented`, `verified` or `released`. Nothing uses the rank to queue work yet.

## ROADMAP.md

`$FACTORY_HOME/projects/<project>/ROADMAP.md`, generated by `sync` from `roadmap.json` and the status file. Nobody edits it. It has four sections:

- **Ready** and **Not ready**: a table each, ready items first, each by rank, with the columns Rank, ID, Title, Stage, Status, Evidence, Issues and PRs. Evidence is the computed evidence and the levels of the operator's entries; Stage is `-` for an item with no stage. A `|` in a title is written `\|`.
- **Unmapped issues**: `- #<n> (<state>) <title>`, by number.
- **Mismatches**: the lines `sync` prints, in the same order.

An empty section says `None.` Nothing in it depends on the time of the run or on the order GitHub returned rows, so the same inputs give the same bytes.

## ROADMAP.html

`$FACTORY_HOME/projects/<project>/ROADMAP.html`, generated by `sync` from the same values as `ROADMAP.md`. It is one file that opens in a browser on its own: plain HTML with one inline style block and one small inline script, and no URL of any kind, so it fetches nothing and uses no network. It has five sections:

- **Status totals** (`id="totals"`): the count of each status, zero counts included, the number of items, and a bar with one segment per status that has items. The bar is decorative; the numbers carry the information, and a status's name is always written beside its colour.
- **Stations** (`id="stations"`): one per entry of `stages`, in order, with its item count and how many are `implemented`, `verified` or `released`. The `current_stage` station is marked `current`. A stage with a `stage_info` entry shows its title and outcome on its station. Items with no stage get a last `No stage` station when there are any. A file with no `stages` has one station, `All items`.
- **In flight** (`id="inflight"`): every item that is `in progress` or ready, by rank, with a `ready` mark on ready ones; or `Nothing in flight.`
- **Changed since the last sync** (`id="changes"`): one line per entry of the status file's `changes`, in its order: the ID and title, then `was` with the previous status and evidence and `now` with the current ones, or `new` with the current ones for an added item, then the item's issues and PRs as `#<n> (<state>)` or `-`. Numbers are text, not links. The section is left out when nothing changed.
- **Register** (`id="register"`): one row per item in `ROADMAP.md`'s order, with its columns plus Ready (`yes` or `no`), and a status filter and an ID-or-title search above it. The filter runs in the browser; with scripting off the whole table is still there. With no items it says `No items.`

Text from `roadmap.json` and GitHub reaches the page only as escaped HTML text or double-quoted attribute values: control characters become spaces, then `html.escape` applies. The style and script are the same bytes for every roadmap. The page has light and dark colours (`prefers-color-scheme`) and a narrow-screen layout in which only the register scrolls sideways. It holds no time, path, host, project name or version, so the same inputs and the same previous status file give the same bytes: UTF-8, LF line endings, one final newline.

## View

```bash
python factory/bin/factory roadmap project-alpha view
python factory/bin/factory roadmap project-alpha view --table
python factory/bin/factory roadmap project-alpha view --html
```

`view` prints `ROADMAP.md` as the last sync wrote it, and `view --html` prints `ROADMAP.html` byte for byte; `view --html` reads no other file, so it works without `roadmap.json` or the status file. `view --table` validates `roadmap.json` as `check` does and prints one Markdown table of every item, ready items first, then by rank, with the columns Rank, ID, Title, Stage, Status, Evidence and Ready (`yes` or `no`), for a published snapshot. Both only read files: no `gh`, no `git`, no network, nothing written. The dashboard's Roadmap view (`scripts/factory-dashboard.py`, `/<project>/roadmap.json`) shows the same status, rank and readiness, and also only reads. The output is UTF-8 with LF line endings on every system.

| Exit | Output |
|---|---|
| 0 | The file, or the table |
| 0 | `--html`: the bytes of `ROADMAP.html`, unchanged |
| 1 | `--html`: `ROADMAP.html` does not exist yet: one line that says to run `sync` |
| 1 | `ROADMAP.md` or the status file does not exist yet, or the status file has no rank for an item of `roadmap.json`: one line that says to run `sync` |
| 1 | `--table` only: the lines `check` prints for an invalid `roadmap.json` |

## Publishing a snapshot

A project can publish the table `view --table` prints in a file of its own repo, such as a plan in `reference/`. `snapshot` in `roadmap.json` names that file, as a path from the repo's root. The table sits between two marker lines, with a date line and an empty line before it:

```markdown
<!-- roadmap snapshot: start -->
Snapshot of 2026-12-01, printed by `factory roadmap view --table`.

| Rank | ID | Title | Stage | Status | Evidence | Ready |
|---|---|---|---|---|---|---|
| 1 | R1.7 | PR policy | R1 | planned | none | yes |
<!-- roadmap snapshot: end -->
```

Every sync reads the file at `origin/<base>` in the project's clone and compares the lines between the markers with the table it generates. The first line, the date line, is not compared, whatever it says. Everything else is: the empty line, every row and every space. The text outside the markers is not compared. The sync reports mismatch 7, with the reason, when:

| Reason | When |
|---|---|
| `cannot be read at origin/<base> (...)` | The file is not on the base branch, or `git` failed; the parentheses hold git's last line |
| `is not UTF-8 text` | The file cannot be decoded |
| `has no snapshot markers` | Neither marker line is in the file |
| `has more than one pair of snapshot markers` | Either marker line is there more than once |
| `does not have a start marker followed by an end marker` | One marker is missing, or the end comes first |
| `is stale: the published table differs from what view --table prints now, from line <n> between the markers` | The table is not the one the sync generates now |

A marker is a whole line, exactly as above. The sync never writes the file: publishing is a PR a person merges. The operator's steps:

1. Run `python factory/bin/factory roadmap <project> sync`, then `python factory/bin/factory roadmap <project> view --table > table.md` (in Git Bash: Windows PowerShell 5.1's `>` writes UTF-16).
2. On a branch of the project's repo, replace the lines between the markers with a date line for today, an empty line and the contents of `table.md`. Change nothing else.
3. Open a PR and merge it once CI is green.
4. The next sync, after the main checkout has fetched the merge, reports no mismatch 7.

Any later change to an item's status, rank or fields makes the published table stale again, and the sync reports it until the next snapshot is merged.

## The run log

`$FACTORY_HOME/projects/<project>/roadmap.runs.jsonl`. Every `sync` of an existing `roadmap.json` appends one line to it, whatever the outcome: a refused file, a halted read and an unexpected error each get a line too. With no `roadmap.json` nothing is synced and nothing is logged. Only `sync` writes the file, and only by appending; `check` and `view` never touch it.

```json
{"time": "2026-01-01T00:00:00Z", "origin": "run", "outcome": "ok", "items": {"planned": 3, "in progress": 1, "blocked": 0, "implemented": 2, "superseded": 0, "verified": 0, "released": 0}, "unmapped": 4, "mismatches": {"4": 0, "5": 0, "6": 0, "7": 0, "8": 0, "total": 0}, "reason": null}
```

| Key | Holds |
|---|---|
| `time` | When the line was written, UTC |
| `origin` | `run` for the sync `factory run` starts, `manual` for `factory roadmap <project> sync` |
| `outcome` | `ok`; `invalid` when `roadmap.json` is unparsable or invalid (exit 1); `halted` when a read was incomplete (exit 2); `error` for anything else (exit 3) |
| `items` | The count of items in each status. `null` unless `ok` |
| `unmapped` | The count of unmapped issues. `null` unless `ok` |
| `mismatches` | `mismatch_counts` from the status file. `null` unless `ok` |
| `reason` | What went wrong, in one line. `null` when `ok` |

Counting runs in a row reads only the `run` lines, and any outcome other than `ok` breaks the count. `python factory/bin/factory roadmap project-alpha streak` does that count toward RA-1's bar of 20: walking back from the last line, it counts each `run` line with outcome `ok` and every mismatch count zero and skips each `manual` line; any other line, including one that is not a JSON object, ends the count. It prints `streak: <n> of 20 clean run syncs`, then `broken at <time>: <why>` when a line ended it, and exits 0; a missing or unreadable log is one line and exit 1. It only reads the log: no process, no network, nothing written.

## Editing

The edit commands and [import](#importing-the-feature-register) are the only commands that write `roadmap.json` (RM-112, design: [docs/specs/2026-12-19-roadmap-manage-design.md](../docs/specs/2026-12-19-roadmap-manage-design.md), section 2):

```bash
python factory/bin/factory roadmap project-alpha add R9.1 "New thing" value=4 effort=3
python factory/bin/factory roadmap project-alpha set R9.1 "notes=plain text" 'depends_on=["R1.3"]'
python factory/bin/factory roadmap project-alpha pin R9.1
python factory/bin/factory roadmap project-alpha unpin R9.1
python factory/bin/factory roadmap project-alpha block R9.1
python factory/bin/factory roadmap project-alpha unblock R9.1
python factory/bin/factory roadmap project-alpha close R9.1 done
python factory/bin/factory roadmap project-alpha close R9.1 superseded --reason "split into R9.2 and R9.3"
python factory/bin/factory roadmap project-alpha reopen R9.1
python factory/bin/factory roadmap project-alpha evidence R9.1 "release gate met" your-org/project-alpha#12
```

| Command | Change |
|---|---|
| `add <id> <title> [field=value ...]` | Appends a new item at the end of `items`, from the defaults below, then the title, then the pairs as `set` takes them. An ID already in the file is refused |
| `set <id> field=value [field=value ...]` | Sets each field |
| `pin <id>`, `unpin <id>` | Sets `pinned` to `true` or `false` |
| `block <id>`, `unblock <id>` | Sets `never_queue` to `true` or `false` |
| `close <id> done` | Sets `closed` to `{"as": "done"}` |
| `close <id> superseded --reason <text>` | Sets `closed` to `{"as": "superseded", "reason": "<text>"}` |
| `reopen <id>` | Sets `closed` to `null` |
| `evidence <id> <level> <ref>` | Appends `{"level": <level>, "ref": <ref>}` to `evidence` |

`add` starts every new item with `value` 3, `confidence` 0.5, `effort` 5, `depends_on` `[]`, `blocker`, `pinned` and `never_queue` `false`, `source` `"operator"`, `closed` `null`, `evidence` `[]` and `notes` `""`, and no `stage` unless a pair gives one.

`set` splits each pair at its first `=`. The value is read as JSON under the same strict rules as the file (no `NaN` or `Infinity`, no key twice); when it is not JSON it is the string as typed, so `notes=` sets an empty string and `"notes=plain text"` (one argument) sets `plain text`. When one field is given twice, the last pair wins. `set` refuses `id`, `status`, `score` and any name that is not an item field, each with a line naming the item and the field.

An edit that leaves an item's `closed` as `{"as": "superseded"}` with no reason, or an empty or whitespace-only one, is refused when that `closed` is new: `close <id> superseded` without `--reason` and `set <id> closed=...` alike. `check` still accepts such an item, so an item already in that state can still be pinned or otherwise edited. There is no delete: an item that is no longer wanted is closed as superseded.

Each edit takes `roadmap.lock`, so a sync or a second edit waits, and holds it until both files are written. It reads `roadmap.json` once and refuses it as `check` does, makes the change in memory, and runs `check` on the result. Only then does it append one line to the edit log, and after that write `roadmap.json` as 2-space-indented JSON with LF line endings through a temp file of its own and one rename, keeping the key and item order. When either write fails, `roadmap.json` is as it was, the line is taken back and the exit code is 3. A process killed between the two leaves a line whose edit never happened: its `after_sha256` is not the next line's `before_sha256`. The first edit of a hand-formatted file reformats all of it. An edit runs no `gh` and no `git` and writes no other file.

| Exit | Output |
|---|---|
| 0 | `edited: <path>: <command> <id>`. An edit that changes nothing, such as `pin` on a pinned item, still writes the file and logs a line |
| 1 | A refusal: the lines `check` prints for a missing, unparsable or invalid file or result, `<id>: not an item in this file` for an unknown ID (every command but `add`), or `<id>: <field>: <what is wrong>`. `roadmap.json` is left byte for byte as it was, and no line is logged |
| 1 | An argument list that matches no command: the usage, before the lock is taken |
| 3 | An unexpected error: `roadmap: unexpected error: <type>: <message>` and a traceback on stderr |

## Importing the Feature register

`import` writes a project's first `roadmap.json` from a Markdown file's `## Feature register` table, once (RM-023, design: [docs/specs/2026-12-19-roadmap-manage-design.md](../docs/specs/2026-12-19-roadmap-manage-design.md), section 1). A relative path is relative to where you run it:

```bash
python factory/bin/factory roadmap project-alpha import reference/build-plan.md
```

It reads the file as UTF-8 and finds the first line that is exactly `## Feature register`. The table is the first run of lines starting with `|` after it and before the next `## ` heading: a header, a separator, then one row per line. Columns are found by header name: `RM`, `Old ID`, `Phase`, `Feature`, `Status` and `Evidence`. Each row becomes one item, in row order; `**` is taken out of the `RM`, `Phase`, `Status` and `Evidence` cells first.

| Column | Item field |
|---|---|
| `RM` | `id`, unchanged. A row whose id is `RM-TBD` makes no item: import prints `skipped: line <n>: RM-TBD has no number yet` |
| `Old ID` | `notes`: `old id: <value>`, or `""` when the cell is `—` or empty |
| `Phase` | `stage`; of several phases joined by `/`, the first (`P1/P2` gives `P1`) |
| `Feature` | `title`, the cell text as written: links, backticks and bold stay |
| `Status` | `closed`: `{"as": "done"}` when the cell starts with `implemented`, `verified` or `released` (any letter case, then the end or a non-letter), otherwise `null`. The status itself is not stored |
| `Evidence` | `evidence`: `[{"level": <level>, "ref": "build-plan register"}]` when the cell starts with `real-project verified` or `release gate met` (the same rule), otherwise `[]` |

Every item also gets `value` 3, `confidence` 0.5, `effort` 5, `depends_on` `[]`, `blocker`, `pinned` and `never_queue` `false` and `source` `"import"`. The top level is `version` 1, `stages` `P1` to `P5`, `current_stage` `"P1"`, equal `scoring` weights of 1, the items and `snapshot` `"reference/build-plan.md"`, with no `stage_info`.

Import holds `roadmap.lock` from its first look at `roadmap.json` until both files are written. When `roadmap.json` already exists it prints `roadmap: <path> exists; import runs once per project` and exits 1. A file it cannot read, no heading, no table, a missing column or a row with the wrong number of cells prints one line per problem and exits 1; so does a result `check` refuses, with `check`'s lines. Nothing is written then. Otherwise it writes `roadmap.json` and one edit-log line through the same path as an edit, prints any `skipped:` lines and `imported: <path>: <n> items`, and exits 0. A failed write leaves no `roadmap.json` and no log line, and exits 3, as an edit does. Import runs no `gh` and no `git`, never writes `roadmap.runs.jsonl`, and leaves the Markdown file as it was.

## The edit log

`$FACTORY_HOME/projects/<project>/roadmap.edits.jsonl`, next to `roadmap.json`. Every edit that writes `roadmap.json` appends one line to it; a refusal appends none.

```json
{"time": "2026-01-01T00:00:00Z", "origin": "cli", "command": "pin", "id": "R1.7", "before_sha256": "3b1f...", "after_sha256": "9c2e..."}
```

| Key | Holds |
|---|---|
| `time` | When the line was written, UTC |
| `origin` | `cli` for `factory roadmap <project> <command>`, `import` for an import |
| `command` | The command word: `add`, `set`, `pin`, `unpin`, `block`, `unblock`, `close`, `reopen`, `evidence` or `import` |
| `id` | The item's ID; `null` for an import |
| `before_sha256` | The hex sha256 of `roadmap.json`'s bytes before the edit; for an import, of empty content (`e3b0c442...b855`) |
| `after_sha256` | The hex sha256 of `roadmap.json`'s bytes after the edit |

The sync never reads the edit log.

## In `factory run`

`factory run <project>` syncs the roadmap of a project that has a `roadmap.json` right after it updates the main checkout, before the PR policy, the frontier and any job, and prints the sync's output. In this slice the sync drives nothing: when it exits with anything but 0, the run prints `roadmap: the sync failed (exit <n>); the run goes on` and does its jobs as usual. A project with no `roadmap.json` runs exactly as before. The sync is a plain script: it calls no model and adds nothing to any stage's environment.
