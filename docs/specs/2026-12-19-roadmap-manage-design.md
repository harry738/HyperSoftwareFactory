# Roadmap: import, edit, propose and approve — design

**Status:** design agreed with the operator on 2026-12-19. This file is waiting for the operator's review. Nothing here is built.
**Builds on:** [2026-11-29-roadmap-sync-design.md](2026-11-29-roadmap-sync-design.md) (RA-1, `RM-023`). That design's format, status rules, rank and mismatches stay as they are.
**Features:** `RM-023` (finish: import and snapshot), `RM-112` (new: edit commands), `RM-084` (dashboard: edit buttons), `RM-024` (RA-2, first slice: propose and approve).

## Why

`factory roadmap check / sync / view / streak` is built, but no project has a `roadmap.json`, so the sync has never run and the 20-run bar has not started. The factory's real roadmap is the Feature register in `reference/build-plan.md`: more than a hundred rows, with status typed by hand. That is the drift RA-1 was written to remove.

Editing `roadmap.json` means hand-editing JSON, and turning an item into work means writing an issue by hand. This design covers four steps:

1. Import the register into the factory's own `roadmap.json` once, and publish the register as the generated snapshot.
2. Edit items with commands that cannot write an invalid file.
3. Give the dashboard's Roadmap view buttons that call those same commands.
4. Let the factory draft the issue for a ready item, and file it only when the operator approves.

There is still no automatic queueing. Auto-approve waits for the 20-run bar and the operator's switch, as decision 11 says.

## 1. Import (`RM-023`, finish)

```text
factory roadmap <project> import <markdown file>
```

It runs once per project and refuses if `roadmap.json` already exists. It reads the first table under `## Feature register` and writes one item per row:

| Register column | Item field |
|---|---|
| `RM` | `id` (unchanged, e.g. `RM-023`) |
| `Old ID` | `notes`: `old id: R1.5` |
| `Phase` | `stage` (`P1`..`P5`); `stages` is `["P1","P2","P3","P4","P5"]`; `current_stage` is `P1` |
| `Feature` | `title`, with Markdown links and backticks kept as text |
| `Status` | read for `closed` only: `implemented`, `verified` or `released` → `{"as": "done"}`; anything else → `null`. Status itself is never stored |
| `Evidence` | `real-project verified` / `release gate met` → an `evidence` entry with ref `build-plan register`; lower levels are dropped, because the sync computes them |

Fields the register does not carry get fixed defaults: `value` 3, `confidence` 0.5, `effort` 5, `depends_on` [], `source` `import`. The operator tunes them later with `set`. The written file passes `check`; if it does not, import writes nothing and prints each problem.

**Snapshot.** The import sets `"snapshot": "reference/build-plan.md"`. The operator then publishes `view --table` between the existing `<!-- roadmap snapshot -->` markers in one PR. The same PR removes the Status and Evidence columns from the hand-kept register: the snapshot carries them now, and mismatch 7 catches a stale copy. Open issues that cite an old ID are retitled to their RM ID in that PR's window, as build-plan.md already requires. The streak starts from the first `factory run` after that merge.

## 2. Edit commands (`RM-112`)

```text
factory roadmap <project> add <id> "<title>" [field=value ...]
factory roadmap <project> set <id> field=value [field=value ...]
factory roadmap <project> pin|unpin|block|unblock <id>
factory roadmap <project> close <id> done
factory roadmap <project> close <id> superseded --reason "<text>"
factory roadmap <project> reopen <id>
factory roadmap <project> evidence <id> "real-project verified"|"release gate met" <ref>
```

- `block` sets `never_queue`. `add` takes `source=operator` unless one is given, and `id` must be new: an ID is never reused.
- `set` takes only the item fields the RA-1 design names, and never `id`, `status` or `score`. Values are parsed as JSON when they parse (`depends_on=["RM-005"]`, `effort=3`), and as a string otherwise.
- There is no `delete`. Closing as superseded is the only way out (mismatch 8 stays meaningful).

Every command does the same five steps, in one function that the dashboard and step 4 call too:

1. Take `roadmap.lock`, the lock the sync already uses.
2. Load `roadmap.json` with the existing strict loader.
3. Apply the change in memory.
4. Run `check` on the result. On any problem, print it, exit 1 and write nothing.
5. Write through a temp file and replace, then append one line to `roadmap.edits.jsonl`: time, origin (`cli`, `dashboard` or `approve`), command, id, and the sha256 of the file before and after.

The edit log is the audit trail that decision 13 requires ("every automatic decision is logged"). The sync never reads it.

## 3. Dashboard edits (`RM-084`)

The Roadmap view already reads `/<slug>/roadmap.json` and has a SYNC button. Each row gets PIN / UNPIN, BLOCK / UNBLOCK and CLOSE (done, or superseded with a reason box). The proposals list from step 4 gets APPROVE and REJECT.

They follow the pattern SYNC and Fix already use:

- The first POST returns what will change, plus an approval bound to the sha256 of `roadmap.json` (and, for approve, of the proposal file).
- The second POST with that approval re-checks the hash. If the file changed in between, it refuses and asks the operator to press again. Then it runs the same `factory roadmap` command as a subprocess, with origin `dashboard`.

There is no writer of its own. `FACTORY_DASHBOARD_READONLY=1` refuses these POSTs as it refuses every other one. The buttons work only from this machine, like the existing writes.

## 4. Propose and approve (`RM-024`, first slice)

```text
factory roadmap <project> propose [--max N]
factory roadmap <project> approve <id>
factory roadmap <project> reject <id> --reason "<text>"
```

**propose** takes the top ready items by rank (as `view` orders them) and skips any item that:

- has an open linked issue or PR,
- has `never_queue` set, or
- already has a proposal file.

It stops when `proposals/` holds `--max` drafts (default 3; a central cap `roadmap.max_open_proposals` is the ceiling, and a project may set lower).

For each chosen item, one model step drafts **one slice issue**: a title ending `(<id>, slice <n>)`, then Why, Scope, Acceptance criteria and Not in scope. The step runs the way spec and review stages run now: the Claude subscription login, a job container with the project's read-only checkout, the item, its `notes`, the linked closed issues and the build plan as input, no GitHub token, and its cost reserved and recorded against the daily budget like any stage. The draft is written to `projects/<project>/proposals/<id>.md` in the factory home, with a front-matter line holding the sha256 of the item it was drafted from. Nothing touches GitHub.

**approve** is the only path that files an issue:

1. Refuse if the item changed since the draft (hash mismatch), or the item is no longer ready, or it now has an open linked issue.
2. `gh issue create` with the draft's title and body.
3. Set `blocked_by` from the item's open dependencies' issues.
4. Add `ready-for-agent`. The frontier step adds `factory` once the blockers close, as now.
5. Move the draft to `proposals/filed/`, and log an edit line with origin `approve`.

Approval is the operator's yes to file a public issue. The command checks the draft for the public-repo rule before filing: it refuses a body that names a path under the factory home or a project not marked public. The rule is the existing publish denylist, not a new list.

**reject** moves the draft to `proposals/rejected/` with the reason, and appends a row to the friction log. Discarded paid-for work always has a stated reason.

**Auto-approve** is not in this slice. When it comes, it is a per-project policy switch that only the operator sets. It refuses to turn on until `streak` reads 20, and it is covered by RA-2's caps and self-stop (three bad outcomes in the last ten auto-queued jobs halt it).

## How it is proved

The tests follow `factory/test_run.py`: a stand-in `gh`, a stand-in model, a temporary factory home, and no network.

- **Import:** a cut-down register (one row per status and evidence value) gives the expected `roadmap.json` byte for byte. The real `reference/build-plan.md` imports to a file that passes `check`. A second import refuses.
- **Edits:** one test per command. For each command, a change that breaks a rule (unknown field, cycle, reused ID, superseded with no reason) exits 1 and leaves `roadmap.json` byte-identical. Every accepted edit writes one `roadmap.edits.jsonl` line.
- **Dashboard:** an edit POST with a stale approval hash is refused. With `FACTORY_DASHBOARD_READONLY=1`, every edit POST is refused.
- **Propose:** it skips non-ready items, blocked items, items with open issues and items with drafts, and it respects the cap. It makes no `gh` write call at all.
- **Approve:** it refuses on a changed item, a no-longer-ready item and a denylisted body. On success it makes exactly one `issue create`, one `blocked_by` set and one label call. A test asserts that `approve` is the only code path that calls `gh issue create` in `factory/bin/roadmap`.

## Slices

Each slice is one issue and one PR. They are listed in dependency order.

| # | Slice | Feature | Done when |
|---|---|---|---|
| 1 | Shared edit function, lock and edit log, plus `add / set / pin / unpin / block / unblock / close / reopen / evidence` | `RM-112` | The edit tests pass |
| 2 | `import` from the Feature register | `RM-023` | The import tests pass; the operator has run it once for the factory's own project |
| 3 | Snapshot PR: the generated table between the markers, Status/Evidence columns dropped from the register, issues retitled | `RM-023` | Merged by the operator; the next run's sync reports zero mismatches; the streak is counting |
| 4 | Dashboard edit buttons | `RM-084` | The dashboard tests pass |
| 5 | `propose` (drafts only) | `RM-024` | The propose tests pass |
| 6 | `approve` / `reject`, plus APPROVE / REJECT on the dashboard | `RM-024` | The approve tests pass; the operator has approved one real proposal end to end |

Slice 3 is a docs and retitling PR from an assistant session, not a factory job: the import step reads the private factory home. Slices 1, 2, 4, 5 and 6 touch `factory/bin` and the dashboard, so each carries `human-merge`.

## Not in this design

- Auto-approve and auto-queueing (later RA-2 slices, after the 20-run bar).
- Trusted-signal intake (RA-3) and outcome-linked ranking (RA-4, `RM-097`).
- Importing another project's roadmap format. That belongs to the project's onboarding; `import` reads only the Feature register shape.
- Editing `value`, `confidence` or `effort` from the dashboard. The CLI `set` covers those for now.
- Splitting one item into several slice issues in one proposal. Each proposal is one slice; propose again after it closes.
