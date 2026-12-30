# Design note: Zero-Lost-Work archival (RM-109)

**Status:** proposed design, docs only. Slice 1 (`factory/bin/archive.py`) is built; nothing else here is. Roadmap row: [RM-109](../build-plan.md#feature-register), Core Principle 1 ([Four Core Operating Principles](../build-plan.md#four-core-operating-principles)).
**Depends on:** RM-083 (background cleanup, built), RM-005 / RM-087 (job containers, built), RM-109 slice 1 (`archive_unmerged`, built).
**Related:** Issue #334 (closed-PR dispositions). Build slices: #371 (slice 2, archive before cleanup, local mode), #372 (slice 3, disposition record), and slices 4 and 5 (not yet filed; section 7).

## 1. Problem and goals

Core Principle 1 says the factory never throws work away. Slice 1 saves a rejected job's unmerged commits and dirty files before its copy is deleted. Five gaps remain. A merged job's copy is deleted by `cleanup.sweep()` without any archive. A failed archive is not yet a clean refusal on every path. Squash- and rebase-merged branches look unmerged to today's test. No closed PR gets a disposition record. The archive sits in the job folder, which `proc.stage_folders()` copies into every later stage's inputs.

- **G1 Archive before every delete.** No job copy, local branch or remote branch is deleted until its work is archived, or a script has fully inspected it and shown there is nothing to archive (4.4).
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
| Merged path | same, with `keep_copy` true | Skips the archive and the delete. Only `git worktree prune` and `git branch -D` run. In local mode the branch delete fails, since the copy still has it checked out. In docker mode it succeeds: the engine's `factory/<job>` branch (made by `import_commits` with `update-ref`) is checked out nowhere, so it is deleted at merge time, before any archive. The copy is left for the sweep. |
| Sweep | `factory/bin/cleanup.py` `sweep(jobs, area, repo)`, `_git_cleanup()`, started by `factory run` | For each `merged` job it checks `refusal(path, area)` (inside the worktrees area, no link on the way), then `proc.remove_tree`, then `git worktree prune` and `git branch -D`. Nothing is archived. When the copy is already gone it still deletes the branch. |
| Cleanup rows | `cleanup._event()` | Appends `{"at", "job", "issue", "type": "cleanup", "result", "path", "why", "policy_id", "hsf"}` to `jobs/events.jsonl` under `events.lock`. `result` is `refused` or `failed`. Never raises out of `sweep`. |
| Stage inputs | `proc.ENGINE_RECORDS`, `proc.stage_folders()` | Copies the job folder, minus `ENGINE_RECORDS` at its top level, into each docker stage's `/job` inputs. `archive` is not in the set. |
| Docker git boundary | `proc.git_command()`, launcher `GIT = {"bundle", "sync", "head"}` | In docker mode a job's commits leave its clone only through the fixed `bundle` run in a job container. Slice 1 breaks this: it runs `git status`, `git diff` and `git bundle` on control, inside the agent-written clone. |

## 4. Design

### 4.1 Location

The archive stays at slice 1's `<work>/<project>/jobs/<job>/archive/`, beside `job.json`. Reasons: the job folder is never deleted by cleanup (RM-083), so the archive lives exactly as long as the job's other records. It is in the same lock domain as `events.jsonl`. No migration is needed. A central `$FACTORY_HOME/archive/<project>/<job>/` would split one job's records across two trees for no new protection, since both are on control.

- Slice 2 adds `archive` and `archive.lock` to `proc.ENGINE_RECORDS` (one line), so no stage input ever holds an archive.
- **Owner:** `archive.archive_unmerged` is the only writer of `archive/`. It is called by `job` (`advance`) and by `cleanup.sweep`, both on control. From slice 5 it holds `jobs/<job>/archive.lock` with `proc.lock` for the whole write. In practice the two callers never meet on one job (rejected vs merged), but the lock makes that a rule rather than luck.
- Slice 1 archives already on disk stay where they are and stay valid. A manifest with no `version` key is version 1.

### 4.2 Format

Slice 2 adds only `issue`, `pr` and `stage` to slice 1's manifest. Slice 5 makes it `"version": 2`. A version 2 archive holds:

| File | Content |
|---|---|
| `bundle.bundle` | `git bundle create` of the job branch's head, full history. Checked with `git bundle verify` before the archive is moved into place. |
| `changes.patch` | `git diff --binary` of uncommitted changes, or of `<base>...<head>` when the copy is clean. Diffs run on the host fix every git setting that changes a patch's form. For uncommitted changes the archive is refused if the patch does not apply to `head_sha`, gives other file contents than its `index` lines record, is empty while a tracked file changed, or shows uncommitted files inside a submodule. Local mode also refuses files in the folder of a submodule that is not checked out. |
| `untracked/` (local) or `untracked.tar` (docker) | The untracked files. In docker mode the tar is written inside the job container and stored as is; the engine never extracts it. |
| `job.json` | A verbatim byte copy of the job's `job.json` at archive time. |
| `manifest.json` | Slice 1's fields plus `version`, `issue`, `pr`, `stage` (from `job.json`, `null` when unreadable), `verdict` (4.3) and `files`. |

**Decision: `files` records a sha256 for every stored file** (`{"bundle.bundle": "<hex>", ...}`, untracked files by relative path). It costs one read per file and lets anyone check an archive later without trusting its folder.

**Nothing is overwritten** (slice 5). When `archive/` already holds a manifest, the new archive is compared by `head_sha` and the hashes of `bundle.bundle`, `changes.patch` and the untracked files. `job.json` is left out of the comparison, since it changes between retries (disposition, ended, round). Identical means it is left alone (a retried sweep). Different means the old archive is first moved to `archive/previous/<stamp>/`, where `<stamp>` is `YYYYMMDDTHHMMSSZ` (no colons, which Windows folder names do not allow), plus `-<n>` when that folder already exists.

**Docker mode** (slice 4) reads the clone only through a new fixed git run, `archive`, in `proc.git_command()` and the launcher's `GIT` set. It writes `bundle.bundle`, `changes.patch`, `status`, `untracked.tar` and `head` to `/out`. The engine takes each file with `proc.read_output()` (no links) and writes the manifest and hashes on control. It never runs git in the clone. Local mode keeps slice 1's direct git calls: a local worktree's `.git` is the engine repo's own.

**Size limits (decided).** `bundle.bundle`, `changes.patch` and `untracked.tar` are read with `BUNDLE_LIMIT` (500 MB, the limit `import_commits` uses). `status` and `head` are read with the default `OUTPUT_LIMIT` (1 MB). `read_output` returns None for a file over its limit. That is an archive failure: a `refused` row, and nothing is deleted. The operator then decides. Local mode writes git's output straight to control and has no cap.

### 4.3 What "unmerged" means

Three scripted tests, in order. Dirty work is never "landed".

1. **Dirty:** `git status --porcelain` or untracked files are not empty → archive, `verdict: "dirty"`.
2. **Commits on the base:** `git rev-list --count <base>..<head>` is 0 (merge commit, fast-forward), or `git cherry <base> <head>` prints no `+` line (rebase merge, cherry-pick) → commits landed. The `git cherry` part comes in slice 5; until then squash- and rebase-merged copies are always archived (#371 AC2 accepts this).
3. **Merged with a recorded PR:** the job's stage is `merged` and `job.json` has a `pr`. `advance(…, "merged")` already requires `pr_state == "MERGED"`. A branch that fails test 2 here is a squash merge → archive anyway, `verdict: "superseded"`.

Otherwise the commits are lost work → archive, `verdict: "unmerged"`. Clean with landed commits → nothing archived, return None. `superseded` archives are safety copies: they are kept (fail safe, as #371 accepts) but are never counted or reported as lost work. Only `unmerged` and `dirty` are.

**Where tests 2 and 3 run in docker mode.** Never in the clone. After the `archive` run, the engine takes `bundle.bundle` into the engine clone with `import_commits`'s checks (v2 header, a single ref, `index-pack --strict`) under a temporary ref `refs/hsf-archive/<job>`. It runs `rev-list` and `cherry` there, on control in its own repo, then deletes the temporary ref. A bundle that fails those checks is an archive failure.

**Branch kept for the sweep.** `remove_worktree(keep_copy=True)` no longer runs `git branch -D`, in either mode. The sweep deletes the branch only after a successful archive (slice 2).

### 4.4 Fail-closed rule

If archiving raises, nothing is deleted: no folder removal, no `git worktree prune` of that copy, no `git branch -D`, no `git push --delete`. One row goes to `events.jsonl`: `{"type": "cleanup", "result": "refused", "why": "archive failed: <error>", ...}`, the same shape as `cleanup._event()`.

**None means fully inspected (slice 2).** Slice 1 returns None in cases it could not inspect: a copy with no `.git` (it falls back to `repo` and the branch, and ignores the folder's files), no `repo` either, or a `rev-parse HEAD` that fails (empty `head_sha`, so a clean status gives None). From slice 2, when the copy folder exists, the archiver raises unless the copy is a git checkout whose `HEAD` resolves and whose `status` and `ls-files` succeed. None is returned only when that inspection fully succeeded and showed nothing. When the copy folder is gone, the branch is archived from `repo`. When the branch is gone too, nothing is left to delete.

**Docker mode until slice 4.** Slice 2 is local mode only. In docker mode it does not run git in the clone: every docker-mode sweep, and every docker-mode reject that has something to lose (the clone folder holds a file, or the engine's `factory/<job>` branch exists), is refused with a `cleanup`/`refused` row (`why: "archive failed: docker archive not built"`), and nothing is deleted. The `job reject` call in `factory/test_launcher_docker.py` is changed to expect that refusal. Slice 4 lifts it. A reject with an empty or missing clone and no engine branch (an intake reject) has nothing to archive and goes ahead, checked with `os.scandir` on control, never git in the clone.

- **Reject path.** `advance()` calls the archiver at its start for every move to `rejected`, before any GitHub call. If it raises, `advance` writes the refused row and exits non-zero. The job stays in its waiting stage, its PR open, its remote branch there. `remove_worktree()` no longer archives: it receives an already archived copy. Its contract stays true as written: deleting never fails the transition, because the one step that may fail now runs before the transition starts.
- **Sweep.** Before `proc.remove_tree`, and also before `_git_cleanup` when the copy is already gone but the branch is not (the branch is archived from `repo`). On a raise it writes the refused row and moves on. `sweep` still never raises.
- **Shown in status** (slice 5). `factory status` (`job summary`) prints one line under its table for each job whose latest `cleanup` row is `refused` and whose copy is still there: `cleanup refused: <job> <why>`. It also prints `archives: <n> jobs, <size> MB` for the project.

### 4.5 Disposition record

- **Where:** one row in `jobs/events.jsonl`, through `append_event` under `events.lock`, before the stage-change row. A copy goes to `job.json` as `"disposition": {"kind", "sha", "by"}`.
- **Row:** `{"type": "disposition", "job", "issue", "pr", "disposition": "ported"|"harvested"|"archived", "sha", "by", "at", "why", "policy_id", "hsf"}`. `sha` is the full commit that carries the work, or the bundle's `head_sha` for `archived`. `why` is the rejection reason's first 500 characters. (#372 drafts the field as `kind`; this note settles it as `disposition` and adds `why`.)
- **Writer:** `job reject <job> --disposition <kind> --sha <sha>` only; no new subcommand. `advance` refuses a waiting job with a PR going to `rejected` when no disposition was given, so `job advance <job> rejected` cannot skip it. The sha must resolve to a commit in the engine repo.
- **Order inside `advance` for a move to `rejected`:**
  1. Archive (4.4). A refused archive stops here: no disposition row, no `job.json` field, no GitHub call.
  2. Check the sha. For `archived` it must equal the new manifest's `head_sha`, and must exist in the engine clone (in docker mode, after the bundle import in 4.3). The manifest does not exist before step 1, so `cmd_reject` only checks the flags' form.
  3. Write the disposition row and the `job.json` field, only if `job.json` has no disposition yet. A retry after a later failure writes no second row.
  4. The GitHub calls: issue comment, label removal, `gh pr close`, `git push origin --delete`.
  5. The stage-change row.
- **Jobs with no PR.** `--disposition` stays optional. When the archive step wrote an archive, `job` writes the row itself with `disposition: "archived"`, `by: "factory"` and the manifest's `head_sha`. With nothing archived, there was no work to record.
- **Branch rule.** A job branch, local or remote, is deleted only when the job is `merged` with a recorded PR and its archive step succeeded, or the job is `rejected` with a disposition row, or a full inspection found nothing to archive.

### 4.6 Retention

Archives are kept until the operator removes them with an explicit command. **Automatic expiry is excluded.** The removal command is `factory archive <project> rm <job> [<approval>] [--lost-work]` (#423): without an approval it previews the archive (each copy's verdict, its size) and prints the RM-103 approval hash over every file's sha256 and every verdict; with it, it removes `archive/` under `archive.lock` if nothing changed, and writes an `archive-rm` row. A copy whose verdict is not `superseded` also needs `--lost-work`. An archive holding a link is refused and removed by hand. Nothing in the factory removes an archive on its own. Disk use is reported by the `archives:` line in `factory status` (4.4).

## 5. Security and trust boundaries

- **Links and junctions.** The archiver keeps slice 1's `_link` checks on the job folder, `archive/`, `previous/` and every untracked path. Before reading a copy, both callers run `cleanup.refusal(path, area)`, so it never reads through a link to outside the worktrees area. A refusal there is a `refused` row and nothing is deleted.
- **Agent-written clones.** In docker mode no git command runs on control inside the clone, since its `.git/config` and `.gitattributes` are agent-written (fsmonitor, filters and diff drivers could run code). The `archive` git run keeps the launcher's rule that commits leave a clone only through a fixed command.
- **Out of reach of agent stages.** The archive is in an engine-only folder. `archive` is in `ENGINE_RECORDS`, so no copy reaches `/job`. No container mounts the jobs folder. The sha256 list makes any later change detectable. In local mode agents run as host processes and could reach it, exactly as they can reach `job.json` today.
- **No secrets.** An archive holds only the job's branch, its working files and `job.json`. In docker mode those exclude tokens and the model login: job containers never hold them (RM-087). `untracked.tar` stays unextracted. The archiver never copies anything from `$FACTORY_HOME`, `.claude` or the engine clone's config.
- **Local-mode limit.** In local mode the agents run as host processes with the operator's login. They can write a credential into the worktree as an untracked file or a diff, and the archive would keep it with no expiry. So slice 5 adds a check: the `SECRET` pattern that `job` already has, plus the `SECRET_ENV` values, run over `changes.patch` and the untracked files. On a hit the archive is refused with a `cleanup`/`refused` row (`why: "archive holds a likely secret"`). Nothing is deleted, and the operator decides. Until slice 5 this gap stands in local mode.
- No existing check is loosened. `refusal()`, `remove_tree()` and the launcher's command allowlist are reused unchanged, plus one new fixed git role.

## 6. How the operator stays in control

- Nothing is deleted without an archive or a script's proof that there is nothing to save.
- A failed archive stops the delete, writes a row and shows in `factory status`. The operator fixes the cause and the next run retries.
- Closing a PR needs the operator's `--disposition` and `--sha`.
- Only the operator deletes archives.

## 7. Slice plan

| # | Issue | Slice | Files | Test |
|---|---|---|---|---|
| 2 | #371 | Local mode only. `advance` archives before any GitHub call for a move to `rejected`. `sweep` archives before `remove_tree` and before a branch-only `_git_cleanup`. Refuse on failure. None only after a full inspection (4.4). `keep_copy` skips `git branch -D`. Docker-mode sweeps and rejects refuse. `archive`/`archive.lock` in `ENGINE_RECORDS`. Manifest gains `issue`, `pr`, `stage`. | `factory/bin/archive.py`, `cleanup.py`, `job`, `proc.py` (one line), `factory/test_launcher_docker.py` (one call), test | `factory/test_archive_before_cleanup.py`: temp git repos and a recording gh stand-in only. Covers a forced archive failure on reject (no gh calls, job stays waiting) and on sweep (copy kept, `refused` row), an untracked file archived, a copy with its `.git` removed and an untracked file refused (not deleted), and the manifest fields. |
| 3 | #372 | Disposition record: `job reject --disposition --sha`, `advance` refusal, the order in 4.5, `job.json` field, `disposition` events row, automatic `archived` row for no-PR jobs. | `factory/bin/job`, `factory/test_launcher_docker.py` (one call), test | `factory/test_disposition.py`: temp git repos and a gh stand-in only. No network, no model calls. |
| 4 | #393 | Docker mode: the `archive` git run, the size limits (4.2), the bundle import under `refs/hsf-archive/<job>` for tests 2 and 3 (4.3). Lifts slice 2's docker refusal. | `factory/bin/proc.py`, `launcher`, `archive.py`, `factory/test_launcher_docker.py` | In `test_launcher_docker.py`: a docker reject archives and deletes; an over-limit output is refused. |
| 5 | #394 | Manifest v2: `version`, `verdict`, `files` sha256 list, `job.json` copy, `previous/<stamp>/`, `archive.lock`, the `git cherry` test, the secret check (5), the two status lines (4.4). | `factory/bin/archive.py`, `job`, test | `factory/test_archive_v2.py`: a squash-merged branch marked `superseded`, a rebase-merged one archives nothing, a retried archive left alone, a changed one moved to `previous/`, a planted token refused. |

All slices are `human-merge` (slice 4 touches the launcher). Each maps to one issue.

**Issue edits** (made 2026-12-08 on the operator's yes):

- #371 AC2: drop "repo None in docker mode, where the clone itself is read". Docker-mode sweeps, and rejects with something to lose, refuse until slice 4. Add an AC for the full-inspection rule and its test case, and for `keep_copy` skipping `git branch -D`.
- #371 Files: add `factory/bin/proc.py` (one line) and `factory/test_launcher_docker.py` (the reject call expects the refusal).
- #372 AC3: for `archived`, the sha must equal the new manifest's `head_sha`, checked inside `advance` after the archive (4.5), not in `cmd_reject`.
- #372 AC6/AC7: the field is `disposition`, not `kind`; the row adds `why`. Add the order in 4.5.
- #372 AC8: the `test_launcher_docker.py` reject call expects slice 2's refusal until slice 4 lands.
- New issues for slices 4 and 5: #393 and #394.

## 8. Open questions for the operator

1. **Squash proof.** Drop `superseded` copies by recording the PR's `headRefOid` at merge (`gh pr view`) and comparing it with the branch head? This saves disk at the cost of one gh call per merge.
2. **Expiry later.** Once the removal command exists, allow auto-expiry for `ported`/`harvested` archives whose SHA is reachable from the base? This note says no for now.
3. **Removal approval.** Decided (#423): a hash-bound approval (RM-103) for every removal, plus `--lost-work` unless every copy is `superseded`.
