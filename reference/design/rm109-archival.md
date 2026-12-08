# Design note: Zero-Lost-Work archival (RM-109)

**Status:** proposed design, docs only. Slice 1 (`factory/bin/archive.py`) is built; nothing else here is. Roadmap row: [RM-109](../build-plan.md#feature-register), Core Principle 1 ([Four Core Operating Principles](../build-plan.md#four-core-operating-principles)).
**Depends on:** RM-083 (background cleanup, built), RM-005 / RM-087 (job containers, built), RM-109 slice 1 (`archive_unmerged`, built).
**Related:** Issue #334 (closed-PR dispositions). Build slices: #371 (slice 2, archive before cleanup) and #372 (slice 3, disposition record).

## 1. Problem and goals

Core Principle 1 says the factory never throws work away. Slice 1 saves a rejected job's unmerged commits and dirty files before its copy is deleted. Five gaps remain. A merged job's copy is deleted by `cleanup.sweep()` without any archive. A failed archive is not yet a clean refusal on every path. Squash- and rebase-merged branches look unmerged to today's test. No closed PR gets a disposition record. The archive sits in the job folder, which `proc.stage_folders()` copies into every later stage's inputs.

- **G1 Archive before every delete.** No job copy, local branch or remote branch is deleted until its work is archived, or a script has shown there is nothing to archive.
- **G2 Fail closed.** If archiving fails, nothing is deleted, and the refusal is logged and shown in `factory status`.
- **G3 No false alarms.** A squash- or rebase-merged PR is never counted as lost work.
- **G4 Every discard has a record.** Every closed PR and every discarded job says where its work went: `ported`, `harvested` or `archived`, with a commit SHA.
- **G5 The operator decides deletion.** Archives are kept until the operator removes them.

## 2. Non-goals

- Archiving operator or other-agent worktrees outside the factory's job area.
- Pushing archives to any remote, or to GitHub.
- Dispositions for PRs closed by hand on GitHub, outside the factory.
- Backfilling dispositions for jobs rejected before slice 3.
- A dashboard control for choosing a disposition.
- Automatic expiry of archives (4.6).

## 3. What exists today

| Piece | Where | What it does |
|---|---|---|
| Archiver | `factory/bin/archive.py` `archive_unmerged(job_dir, repo, worktree, branch, base)` | Counts unmerged commits with `git rev-list --count <base>..<head>`, reads `git status --porcelain` and the untracked files. When any exist, it writes `bundle.bundle` (`git bundle create` of the head), `changes.patch` (`git diff --binary`), `untracked/` and `manifest.json` into a temp folder and moves it to `<job_dir>/archive/`. Manifest fields: `job`, `branch`, `head_sha`, `base`, `unmerged_commits`, `dirty`, `status`, `untracked`, `bundle`, `patch`, `archived_at`. It returns None when clean, and raises on a link (`_link`) on the job folder, the archive folder or an untracked path, or on any git or copy error. A second call overwrites the first archive's files. |
| Reject path | `factory/bin/job` `remove_worktree(job, keep_copy)`, called from `advance()` for `stage in TERMINAL` | With `keep_copy` false (rejected) it calls `archive_unmerged`, then `git worktree remove`, `proc.remove_tree`, `git worktree prune`, `git branch -D`. Its docstring says it "never fails the transition", but an archive error propagates. `advance()` calls it last, after the issue comment, the label removal, `gh pr close` and `git push origin --delete <branch>` have already run. |
| Merged path | same, with `keep_copy` true | Skips the archive and the delete. Only `git worktree prune` and `git branch -D` run (the branch delete fails while the copy still has it checked out). The copy is left for the sweep. |
| Sweep | `factory/bin/cleanup.py` `sweep(jobs, area, repo)`, `_git_cleanup()`, started by `factory run` | For each `merged` job it checks `refusal(path, area)` (inside the worktrees area, no link on the way), then `proc.remove_tree`, then `git worktree prune` and `git branch -D`. Nothing is archived. When the copy is already gone it still deletes the branch. |
| Cleanup rows | `cleanup._event()` | Appends `{"at", "job", "issue", "type": "cleanup", "result", "path", "why", "policy_id", "hsf"}` to `jobs/events.jsonl` under `events.lock`. `result` is `refused` or `failed`. Never raises out of `sweep`. |
| Stage inputs | `proc.ENGINE_RECORDS`, `proc.stage_folders()` | Copies the job folder, minus `ENGINE_RECORDS` at its top level, into each docker stage's `/job` inputs. `archive` is not in the set. |
| Docker git boundary | `proc.git_command()`, launcher `GIT = {"bundle", "sync", "head"}` | In docker mode a job's commits leave its clone only through the fixed `bundle` run in a job container. Slice 1 breaks this: it runs `git status`, `git diff` and `git bundle` on control, inside the agent-written clone. |

## 4. Design

### 4.1 Location

The archive stays at slice 1's `<work>/<project>/jobs/<job>/archive/`, beside `job.json`. Reasons: the job folder is never deleted by cleanup (RM-083), so the archive lives exactly as long as the job's other records. It is in the same lock domain as `events.jsonl`. No migration is needed. A central `$FACTORY_HOME/archive/<project>/<job>/` would split one job's records across two trees for no new protection, since both are on control.

- Slice 2 adds `archive` and `archive.lock` to `proc.ENGINE_RECORDS`, so no stage input ever holds an archive.
- **Owner:** `archive.archive_unmerged` is the only writer of `archive/`. It is called by `job` (`advance`) and by `cleanup.sweep`, both on control. It holds `jobs/<job>/archive.lock` with `proc.lock` for the whole write. In practice the two callers never meet on one job (rejected vs merged), but the lock makes that a rule rather than luck.
- Slice 1 archives already on disk stay where they are and stay valid. A manifest with no `version` key is version 1.

### 4.2 Format

`manifest.json` gets `"version": 2`. A version 2 archive holds:

| File | Content |
|---|---|
| `bundle.bundle` | `git bundle create` of the job branch's head, full history. Checked with `git bundle verify` before the archive is moved into place. |
| `changes.patch` | `git diff --binary` of uncommitted changes, or of `<base>...<head>` when the copy is clean. |
| `untracked/` (local) or `untracked.tar` (docker) | The untracked files. In docker mode the tar is written inside the job container and stored as is; the engine never extracts it. |
| `job.json` | A verbatim byte copy of the job's `job.json` at archive time. |
| `manifest.json` | Slice 1's fields plus `version`, `issue`, `pr`, `stage` (from `job.json`, `null` when unreadable), `verdict` (4.3) and `files`. |

**Decision: `files` records a sha256 for every stored file** (`{"bundle.bundle": "<hex>", ...}`, untracked files by relative path). It costs one read per file and lets anyone check an archive later without trusting its folder.

**Nothing is overwritten.** When `archive/` already holds a manifest, the new archive is compared by `head_sha` and `files`. Identical means it is left alone (a retried sweep). Different means the old archive is first moved to `archive/previous/<archived_at>/`.

**Docker mode** reads the clone only through a new fixed git run, `archive`, in `proc.git_command()` and the launcher's `GIT` set. It writes `bundle.bundle`, `changes.patch`, `status`, `untracked.tar` and `head` to `/out`. The engine takes each file with `proc.read_output()` (no links, size capped), writes the manifest and hashes on control, and never runs git in the clone. Local mode keeps slice 1's direct git calls: a local worktree's `.git` is the engine repo's own.

### 4.3 What "unmerged" means

Three scripted tests, in order. Dirty work is never "landed".

1. **Dirty:** `git status --porcelain` or untracked files are not empty → archive, `verdict: "dirty"`.
2. **Commits on the base:** `git rev-list --count <base>..<head>` is 0 (merge commit, fast-forward), or `git cherry <base> <head>` prints no `+` line (rebase merge, cherry-pick) → commits landed.
3. **Merged with a recorded PR:** the job's stage is `merged` and `job.json` has a `pr`. `advance(…, "merged")` already requires `pr_state == "MERGED"`. A branch that fails test 2 here is a squash merge → archive anyway, `verdict: "superseded"`.

Otherwise the commits are lost work → archive, `verdict: "unmerged"`. Clean with landed commits → nothing archived, return None. `superseded` archives are safety copies: they are kept (fail safe, as #371 accepts) but are never counted or reported as lost work. Only `unmerged` and `dirty` are.

### 4.4 Fail-closed rule

If archiving raises, nothing is deleted: no folder removal, no `git worktree prune` of that copy, no `git branch -D`, no `git push --delete`. One row goes to `events.jsonl`: `{"type": "cleanup", "result": "refused", "why": "archive failed: <error>", ...}`, the same shape as `cleanup._event()`.

- **Reject path.** `advance()` calls the archiver at its start for every move to `rejected`, before any GitHub call. If it raises, `advance` writes the refused row and exits non-zero. The job stays in its waiting stage, its PR open, its remote branch there. `remove_worktree()` no longer archives: it receives an already archived copy. Its contract stays true as written: deleting never fails the transition, because the one step that may fail now runs before the transition starts.
- **Sweep.** Before `proc.remove_tree`, and also before `_git_cleanup` when the copy is already gone but the branch is not (the branch is archived from `repo`). On a raise it writes the refused row and moves on. `sweep` still never raises.
- **Shown in status.** `factory status` (`job summary`) prints one line under its table for each job whose latest `cleanup` row is `refused` and whose copy is still there: `cleanup refused: <job> <why>`. It also prints `archives: <n> jobs, <size> MB` for the project.

### 4.5 Disposition record

- **Where:** one row in `jobs/events.jsonl`, through `append_event` under `events.lock`, before the stage-change row. A copy goes to `job.json` as `"disposition": {"kind", "sha", "by"}`.
- **Row:** `{"type": "disposition", "job", "issue", "pr", "disposition": "ported"|"harvested"|"archived", "sha", "by", "at", "why", "policy_id", "hsf"}`. `sha` is the full commit that carries the work, or the bundle's `head_sha` for `archived`. `why` is the rejection reason's first 500 characters. (#372 drafts the field as `kind`; this note settles it as `disposition` and adds `why`.)
- **Writer:** `job reject <job> --disposition <kind> --sha <sha>` only; no new subcommand. `advance` refuses a waiting job with a PR going to `rejected` when `job.json` has no disposition, so `job advance <job> rejected` cannot skip it. The sha must resolve to a commit in the engine repo; for `archived` it must equal the branch head.
- **Jobs with no PR.** `--disposition` stays optional. When the archive step wrote an archive, `job` writes the row itself with `disposition: "archived"`, `by: "factory"` and the manifest's `head_sha`. With nothing archived, there was no work to record.
- **Branch rule.** A job branch, local or remote, is deleted only when the job is `merged` with a recorded PR, or has a disposition row, or had nothing to archive.

### 4.6 Retention

Archives are kept until the operator removes them with an explicit command. **Automatic expiry is excluded.** The removal command (`factory archive <project> rm <job>`, approval-bound) is a later slice. Until it lands the operator deletes an archive folder by hand, and nothing in the factory does. Disk use is reported by the `archives:` line in `factory status` (4.4).

## 5. Security and trust boundaries

- **Links and junctions.** The archiver keeps slice 1's `_link` checks on the job folder, `archive/`, `previous/` and every untracked path. Before reading a copy, both callers run `cleanup.refusal(path, area)`, so it never reads through a link to outside the worktrees area. A refusal there is a `refused` row and nothing is deleted.
- **Agent-written clones.** In docker mode no git command runs on control inside the clone, since its `.git/config` and `.gitattributes` are agent-written (fsmonitor, filters and diff drivers could run code). The `archive` git run keeps the launcher's rule that commits leave a clone only through a fixed command.
- **Out of reach of agent stages.** The archive is in an engine-only folder. `archive` is in `ENGINE_RECORDS`, so no copy reaches `/job`. No container mounts the jobs folder. The sha256 list makes any later change detectable. In local mode agents run as host processes and could reach it, exactly as they can reach `job.json` today.
- **No secrets.** An archive holds only the job's branch, its working files and `job.json`. Those already exclude tokens and the model login: job containers never hold them (RM-087). `untracked.tar` stays unextracted. The archiver never copies anything from `$FACTORY_HOME`, `.claude` or the engine clone's config.
- No existing check is loosened. `refusal()`, `remove_tree()` and the launcher's command allowlist are reused unchanged, plus one new fixed git role.

## 6. How the operator stays in control

- Nothing is deleted without an archive or a script's proof that there is nothing to save.
- A failed archive stops the delete, writes a row and shows in `factory status`. The operator fixes the cause and the next run retries.
- Closing a PR needs the operator's `--disposition` and `--sha`.
- Only the operator deletes archives.

## 7. Slice plan

| # | Issue | Slice | Files | Test |
|---|---|---|---|---|
| 2 | #371 | Archive at `jobs/<job>/archive/` before every delete, refuse on failure. `advance` archives before any GitHub call. `sweep` archives before `remove_tree` and before a branch-only `_git_cleanup`. Manifest v2 (`issue`, `pr`, `stage`, `verdict`, `files`, `job.json` copy, `previous/`), `archive.lock`, `git cherry` test, `archive` git run for docker mode, `archive`/`archive.lock` in `ENGINE_RECORDS`, status lines. | `factory/bin/archive.py`, `cleanup.py`, `job`, `proc.py`, `launcher`, test | `factory/test_archive_before_cleanup.py`: temp git repos and a recording gh stand-in only. Covers a forced archive failure on reject (no gh calls, job stays waiting) and on sweep (copy kept, `refused` row), an untracked file archived, a squash-merged branch marked `superseded`, and the manifest fields. |
| 3 | #372 | Disposition record: `job reject --disposition --sha`, `advance` refusal, `job.json` field, `disposition` events row, automatic `archived` row for no-PR jobs. | `factory/bin/job`, `factory/test_launcher_docker.py` (one call), test | `factory/test_disposition.py`: temp git repos and a gh stand-in only. No network, no model calls. |

Both slices are `human-merge`. If #371 runs over the size cap, the docker `archive` git run splits out, and until it lands docker-mode sweeps refuse (fail closed) rather than run git on control.

## 8. Open questions for the operator

1. **Squash proof.** Drop `superseded` copies by recording the PR's `headRefOid` at merge (`gh pr view`) and comparing it with the branch head? This saves disk at the cost of one gh call per merge.
2. **Expiry later.** Once the removal command exists, allow auto-expiry for `ported`/`harvested` archives whose SHA is reachable from the base? This note says no for now.
3. **Size cap.** Should a single archive above a size cap (for example 500 MB) be refused, which blocks the delete, or stored with a warning?
4. **Removal approval.** Should `factory archive rm` need a hash-bound approval (RM-103), or is a typed confirmation enough?
