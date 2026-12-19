# Changelog

All notable changes to HSF are recorded here. The format is [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and HSF uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html). `factory/VERSION` holds the current version; a release is the annotated tag `vX.Y.Z` on `main`. While HSF is 0.x, a minor version brings features or breaking changes and a patch brings fixes. Features are named by their number in the [Feature register](reference/build-plan.md#feature-register).

## [Unreleased]

## [0.2.0] - 2026-12-09

### Added

- `RM-010` (slice 2): no silent narrowing. A spec that drops, merges or rewords an issue acceptance criterion passes the spec contract only with a line `NARROWED: AC-<n>: <why>`, and then `factory run` stops the job before the build for a person to decide. `job retry` on a job stopped in spec reads the issue again and puts the job back in intake, so the changed issue is triaged, rated and routed again before a spec writer sees it.
- `RM-078`: the model prices in `factory/config.json` checked against Anthropic's published pricing page on 2026-12-06 (all matched, none changed; Haiku 5.5 is the up-to-100k-token tier), and `factory/test_prices.py`, which fails when a price entry lacks one of the five keys the cost estimate uses or holds a value that is not a positive number.
- `RM-011`: criteria-to-proof traceability: the evidence bundle (now version 2) carries a `criteria` entry mapping each `AC-n` id to its criterion and each reviewer's verdict and cited proof; `factory evidence verify` rejects a bundle without one, and version 1 bundles no longer verify.
- `RM-091` (slice 2): the evidence bundle carries an `acceptance` entry, the code review's PASS or FAIL for each of the spec's AC IDs (none when missing) and the reasons it cannot pass.
- `RM-068` (slice 1): `factory kaizen <project> [--days N] [--json]`, a read-only report from `events.jsonl` and `usage.jsonl`: jobs started and merged, median lead time to merge, rounds per job, escalation rate, failed-stage rate and cost per merged job.
- `RM-018` (first slice): a project can keep a context pack per stage at `context/<agent>.md` in its factory home config folder; the engine appends it to that stage's instructions and records its sha256 as `context_sha256` on the stage's `usage.jsonl` row (null without a pack). A pack that is not UTF-8 or cannot be read stops the stage.
- `RM-007`: a `pr.rules` `if` of `ci` (`failing`, `pending`, `passing` or `none`) from each open PR's checks; a PR whose checks can't be read stops at the first `ci` rule with no match, never falling through to a later rule.
- `RM-015`: `pr.max_open` is read: `factory run` starts no new job while a project has that many open factory PRs, or when gh cannot count them, and logs a `pr-max-open` event; jobs in flight carry on.
- `RM-060` (slice 1): an optional `policy.md` in a project's factory home folder is copied into each review round for the reviewers to cite, the sha256 of the copy they were handed goes on each reviewer's `usage.jsonl` row as `policy_md_sha256`, and `factory check` reports it (row `policy-md`); a `policy.md` that is a link or a folder stops the review, and so does a reviewer that changes the round's copy. Merging is unchanged.
- `RM-080` (CI parity), first slice: the engine reads the python and node versions a project pins (workflow `python-version`/`node-version`, `.tool-versions`, `.nvmrc`, `.node-version`, `.python-version`, `requires-python`, `engines.node`) and lists them in the spec writer's and builder's prompt, which record where their own versions differ.
- `RM-088` (slice 1): the CLI harness contract v1 in `factory/bin/harness.py`, `execute(...)` returning one typed result (exit class, text, cost, usage, session), and its claude adapter, isolated as `factory run` isolates a stage (prompt on stdin, never argv; project settings only, strict MCP config, no GitHub token, process-tree kill on timeout); `factory run` does not use it yet.
- `RM-077`: commented, opt-in secret scan (gitleaks), dependency audit (osv-scanner) and complexity limit (lizard) examples in the template `factory/checks.sh`, which still fails until a project sets it up.
- `RM-108`: one SemVer version in `factory/VERSION`, the build identity (`0.1.0+<commit>`, `.dirty` for local changes, `HSF_REVISION` or `unknown` without git), `factory --version`, this changelog and a CI check that `VERSION` is valid and has its section here; the Docker image's OCI version and revision labels, a `software-factory:<version>` tag beside `:local`, and `HSF_REVISION` set in the image. The identity is stamped as `hsf` on every `events.jsonl`, `usage.jsonl`, `roadmap.runs.jsonl` and `policy-revisions.jsonl` row and in `job.json`, and every PR body and comment the engine posts ends with `HSF <identity> · policy <id>`.
- `RM-108`: `schema_version` in central and project `config.json` (newer or unknown refused, missing read as 1 and reported by `factory check`), `agent_sha256` on each stage's usage row and `CHECKS_SHA256` in `checks.md`.
- `RM-092` (slice 1): a `STATUS: NEEDS-SPLIT` spec may carry a `## Children` json list with `after` edges and owned paths; `factory/bin/dag.py` refuses cycles and overlapping ownership, and `job split` files the children as unqueued issues, blockers first, with `blocked_by` links, and refuses a list that changed or dropped a child it already filed. The job still stops for the operator.
- `RM-108`: the onboarding PR `factory setup` opens ends with the same `HSF <identity> · policy <id>` footer.
- `RM-100` (slice 1): versioned row contracts for `events.jsonl` and `usage.jsonl` in `docs/contracts/`, and `factory/test_contracts.py`, which checks every row the demo writes against them.
- `RM-070` (unseen holdout checks), slice 1: config.json `holdouts`; a `holdout` stage writes `holdouts.sh` from `spec.md` before the first build, kept out of every stage's inputs and in its own session folder; the gate runs it after `checks.sh`, and a failing or missing one fails the gate.
- `RM-087`: zero-credential authenticating model proxy for job containers.
- `RM-049` (concurrency), slice 1: with `concurrency` 2 in a project's `config.json`, `factory run` works two claimed jobs at once when both issue bodies declare disjoint paths under `## Paths` (`factory/bin/disjoint.py`); overlapping, undeclared or unsafe paths run one at a time, and merges stay one at a time.
- `RM-073`: `factory/bin/intake <drop-folder>` summarises each alert file through a Claude run with no tools, MCP servers, settings or GitHub token, and opens one unlabelled (unqueued) issue per file with its provenance; files are deduplicated by sha256, read without following links and capped at 64 KiB, each run is capped by `--max-budget-usd`, recorded as a usage row and held by the daily budget and the quota gate, and one intake runs per project at a time.
- `RM-087`: the model proxy refuses a request body over `MODEL_MAX_BODY` (default 32 MiB) with 413, a chunked body passing it mid-upload included (counted in wire bytes, so chunk extensions and trailers count), and more than 100 header lines with 431.
- `RM-014`: `factory run` claims each job before it moves it (`factory/bin/claim.py`): an atomic claim file with owner and lease, renewed before each step and released after; a job another run holds is left, and an expired lease is reclaimed with a `claim-reclaimed` row in `events.jsonl`.
- `RM-014`, slice 2: a heartbeat renews the claim while a job's stages run, with a five-minute lease; a run starts by recovering jobs whose run died mid-stage: the expired claim is dropped with a `claim-recovered` row naming the stage, and the job resumes in that stage. A claim the heartbeat loses (another owner, or two failed renewals in a row) stops the running stage, usage class `lost`, and the job.
- `RM-005` (container isolation), slices 1 to 10: one run-a-command function, the launcher and agent stages in job containers, a job network with a short allowlist, `setup.sh` and the builder's checks in containers, a clone per job with commits imported as a bundle, the gate in a fresh container, central container limits a project can only tighten, a limited model login, test services from a central list, Docker self-hosting docs and one run per project at a time.
- `RM-023` (roadmap autopilot RA-1): the roadmap file and `factory roadmap check`, `sync`, rank and `ROADMAP.md`, a sync at the start of every run with a run log, and a published snapshot with a stale-snapshot report.
- `RM-057`: an opt-in read-only dashboard container (`--profile console`), published on the host's `127.0.0.1` only, with no token and every POST refused (`FACTORY_DASHBOARD_READONLY`).
- `RM-023`: `factory roadmap <project> streak` counts the clean `run` syncs in a row in `roadmap.runs.jsonl` toward the 20-run dry-run bar and names the line that broke the count; it only reads.
- `RM-084`: a roadmap view in the dashboard.
- `RM-086`: the onboarding wizard, `factory setup` and the dashboard's `FIX` button.
- `RM-101`: subscription quota gate and stage failure class.
- `RM-102`: policy revisions, `factory config history` and `rollback`, and tighten-only run limits.
- `RM-103`: hash-bound operator approvals.
- `RM-104`: `factory test-drive`, and `--demo` with six scenario jobs on the dashboard.
- `RM-105`: per-server MCP tool allowlist with quarantine.
- `RM-081`: `reference/sql-rls-checklist.md`, a SQL and row-level security checklist for a project's own `AGENTS.md`, and `factory/test_agents_neutral.py`, which keeps database products and RLS terms out of `.claude/agents/`.
- `RM-082`: `pr.route_labels` (default off) copies the listed labels a job's issue carries onto the PR the engine opens; an invalid list refuses the run.
- `RM-062` (slice 1): post-merge watch. `job watch`, run each `factory run`, reads the base's CI on each factory merge commit; red opens a revert PR labelled `human-merge` (never merged by the factory) and logs a `post-merge-red` row in `events.jsonl`.
- `RM-107`: a job's evidence trail on the dashboard.
- `RM-094`: hash-bound `RETRY`, `FEEDBACK` and `STOP` for a job on localhost.
- `RM-094`: hash-bound `pause`, `resume` (the project's stop file) and roadmap `sync` POST actions on the localhost dashboard, one sync per project at a time; no buttons yet.
- `RM-004`: atomic stage budget reservations, and a stopped gate is cancelled.
- `RM-006`: one issue filed when `checks.sh` flakes repeatedly.
- `RM-106` (slice 1): `factory submit <project> <task.json>` files a validated task as a queued issue and prints its number as JSON; `factory status <project> <issue>` prints the job's stage, PR and evidence path as JSON, the evidence only when its signed bundle verifies for the current round.
- `RM-071` (slice 1): `factory/bin/health.py`, a post-deploy health probe that is healthy only after N consecutive good checks (status and optional body text), refuses non-http(s) URLs, credentials and redirects, sends no cookies or auth, and prints one JSON line (exit 0/1/2). Not wired into `run` or `job` yet.
- `RM-063` (slice 1): `factory grade <project>`, a report-only grading of factory merges 14 days on: reverted, hot-fixed or clean, from merged PRs citing them, with the verdict and policy beside each row in `jobs/grading.jsonl`.
- `RM-007`: the author check, and `rerun`, `round` and `stop-line` actions in `pr.rules`.
- `RM-008`: stop the line on a red base branch.
- `RM-009`: one merge at a time per project, with a merge lock.
- `RM-010`: spec contract with stable acceptance-criteria IDs and no dropped criteria.
- `RM-013`: paths mapped to risk tiers; tier 1 fails the gate like a protected path.
- `RM-013`: a tier 2 path is an always-stop, so a person merges the job.
- `RM-013`: an optional `adr` readiness row; its FIX adds an ADR template to the onboarding PR.
- `RM-015`: validated project run profiles (`schedule`, `tests`, `pr`, `merge`).
- `RM-015`: the `schedule` block is applied: a run starts or resumes jobs only inside its windows and stops cleanly before the next job or stage at window end.
- `factory loop`, a read-only dashboard Settings page, a PR policy report at the start of each run, and the main checkout brought up to the base branch at the start of every run.
- Every feature has a permanent `RM-NNN` number; build rules for operator agents and shared review rules for CodeRabbit and Codex.
- `RM-090` (first slice): an optional `mutation` command in a project's `config.json`; the gate runs it after `checks.sh` passes, records `MUTATION:` in `checks.md` and fails below `min_score`. Off by default; an invalid block fails closed.
- `RM-079`: acceptance-verdict enforcement: every spec `AC-n` ID must carry a `PASS` verdict in `review-code.md` before `job` advances past review, and a `FAIL` or missing verdict holds the review as `CHANGES`.
- `RM-083`: background cleanup of merged jobs' working copies (`factory/bin/cleanup.py`), deleting only folders strictly inside the project's worktrees area without following links and pruning git worktree records and branches in local mode.
- `RM-075`: Kanban job view on the dashboard with a column per stage, cost and time-in-stage badges on each card, and a job drawer opening the evidence trail.
- `RM-108`: `changelog.d/` per-PR changelog fragments with fail-closed validation (`python factory/bin/version.py check`) and idempotent folding into `CHANGELOG.md` (`python factory/bin/version.py fold`), plus `.cursor/rules/factory.mdc` pointing Cursor sessions to `AGENTS.md` and `CONTEXT.md`.
- `RM-068` / `RM-110` (`#310`): `factory kaizen <project> --day [YYYY-MM-DD] [--json]` deterministic daily engineering journal view reporting one UTC day (default yesterday) with metrics, **Worked** (merged jobs), **Didn't work** (escalations, rejections, failed stages, flaky check re-runs), and **Lesson candidates** (patterns seen 2+ times over the day and 7 preceding days).
- `RM-109`: add `factory/bin/archive.py` (`archive_unmerged`) and hook it into `remove_worktree()` in `factory/bin/job` so unmerged commits and dirty worktree changes are atomically saved as a git bundle, patch, and `manifest.json` under `<job_dir>/archive/` before removal.

### Changed

- The factory's command time limits win over project settings.
- CI skips the suite on docs-only pull requests, cancels stale runs and gives the test jobs 90 minutes.
- `RM-005` (slice 10): the factory's own repo now runs from the Docker `control` service, and the Windows loop's patches are retired. The old Windows-patch tags are gone: fixes that apply everywhere are plain code, and the Windows code the tests and local mode still need is marked `# Windows:`. `factory/test_factory.py` is now `factory/test_engine_fixes.py` and runs on every system (only its child-process check is Windows only), so `scripts/test.sh` no longer skips it off Windows.

### Fixed

- `RM-013`: the gate and the tier 2 always-stop read git's path list with `-z`, so a file whose name has a space, a quote or a non-ASCII byte is matched against `protected_paths` and the risk tiers; before, a tier 1 file such as `src/billing/café.py` passed the gate.
- `RM-083`: cleanup refuses a merged job's working-copy path that holds `..`, which could fold away a link and delete a folder outside the worktrees area.
- `RM-010`: two verdicts for one AC ID on the same `## Acceptance` line both count, so `AC-1: PASS a; AC-1: FAIL b` is a FAIL.
- `RM-060`: when a reviewer changes the round's `policy.md`, an approved `job retry` drops that round's copy and every review written in it and reviews again under the project's file.
- `RM-014`, `RM-075`: the dashboard no longer counts a `jobs/` folder without a `job.json` as a job. The `claims/` folder from `factory/bin/claim.py` had made the board show an HTTP 404 error and no jobs while jobs ran; a folder whose `job.json` is missing is now skipped and the rest of the board loads.
- `RM-077`, `RM-108`: `factory/test_checks_template.py` and `factory/test_version.py` find bash through `proc.bash()`, so on Windows outside Git Bash they no longer pick WSL's bash, which cannot open Windows paths; `factory/test_bash_lookup.py` fails on any test that looks bash up with `shutil.which`.
- `RM-108`: the build identity reads git with `--no-optional-locks`, so the factory processes that stamp it no longer take `.git/index.lock` in the HSF checkout and break a commit, checkout or pull running there at the same time.
- `RM-060` (slice 1): a review round's `policy.md` copy is checked against the project's file every time the round starts or resumes: a copy is removed when the project has none, and one that differs (a reviewer edited it, or the rules changed mid-round) or is a link stops the review instead of being cited and hashed.
- `RM-079`: the Kanban round chips in both dashboards show the code review as CHANGES when `job sync` turned its `VERDICT: PASS` into CHANGES for an AC FAIL or a missing AC ID: the current round from `job.reviews`, any round from its last `acceptance` row in `events.jsonl`. They showed the file's PASS before.
- `RM-013`: a file renamed out of a risk tier 2 or sensitive path is now an always-stop in `factory/bin/job`; the changed-files list uses `--no-renames`, so both paths of a rename count, as the gate's tier 1 check already did (`factory/test_risk_tiers.py`). The risk floor counts the old path too.
- `RM-070`: `job feedback` refuses a needs-human job that holdouts are on for and that has no `holdouts.sh` (the holdout stage wrote none), pointing to `job retry`; feedback used to start round 2, where run refuses to write `holdouts.sh`, so the job could only be rejected (`factory/test_holdout_feedback.py`).
- `RM-054`: the egress proxy skips an over-broad or malformed allowlist rule (`.com`, `.`, `*.example.com`, an IP, a port, a scheme or a path) with one `SKIPPED` line instead of letting it widen or silently mean nothing; the file's other rules still apply.
- `RM-014`: a claim held by a `factory run` whose process is gone (hard-killed, so it never released) is reclaimed by the next run at once, logged as `claim-reclaimed` with reason `owner process gone`, unless the job holds a reservation younger than the attempt life (its stage may outlive the run), instead of holding the job for the rest of its lease (about 4h20m).
- `RM-070` (test coverage): `factory/test_run.py` runs the holdout stage end to end: it runs after the spec and before the first build, the gate writes its log to the job's `holdouts/round-1-holdouts.log`, and a stage that writes no `holdouts.sh` stops the job before any build.
- `RM-014`, `RM-083`: the `claim-reclaimed` and `cleanup` rows in `events.jsonl` now carry `hsf` and the run's `policy_id` like every other row (`factory/test_event_stamps.py`).
- `RM-023`: `factory roadmap sync` holds `roadmap.lock` beside the status file from after its check of `roadmap.json` to its run-log line, so the dashboard's SYNC and a run's own sync wait for each other instead of both writing, and it writes each file through a temp file of its own, not a fixed `<name>.tmp`.
- `RM-108`: `factory setup` reports a central or project `config.json` that is not a JSON object instead of failing when it opens the onboarding PR with the `HSF <identity> · policy <id>` footer.
- `RM-070`: the README and `docs/operator-guide.md` describe the built holdouts, the optional `policy.md` (`RM-060`), per-job claims (`RM-014`), `factory roadmap <project> streak` and the dashboard's pause/resume/sync POSTs, and the README no longer calls holdout checks planned (`scripts/test_readme_current.py`).
- `RM-001` (test hygiene): `factory/test_issue_numbers.py` fails, naming the tests, when two tests in `factory/test_run.py` label the same fake issue number.
- `RM-001` (test hygiene): issue 20 is no longer exempt in `factory/test_issue_numbers.py`; the invalid-PR-policy test labels its own issue 56 and checks for a job made from that issue, not for job id 020, so it no longer depends on running before the unattended-merge test.
- `job merge` merges the base again when it moves during the CI wait, and ends as merged when the PR was merged by hand.
- Fail closed when `git status` fails in the checkout update, for a bad `FACTORY_PROJECT` or a missing config, and when `factory onboard` names another repo's project.
- Hardened roadmap sync, roadmap check, stage waits and MCP quarantine; read-only tokens are caught.
- `RM-070`: the gate writes the holdouts' output to the job's `holdouts/round-N-holdouts.log`, kept out of every stage's inputs, instead of the round folder later stages are given, and `checks.md` gives only the exit code, so a builder can no longer read a failing holdout check and fit its code to it.
- `RM-094`: the dashboard test's timed-out-check orphan case no longer flakes on a slow runner; it stops the check only once its stand-in `gh` runs, and polls to a deadline instead of a fixed 2-second sleep.
- `RM-100` (`#318`): updated `docs/contracts/events-v1.md` and `factory/test_contracts.py` so `cleanup` documents `policy_id` and `hsf`, and all engine event kinds (`pr-max-open`, `claim-reclaimed`, `claim-recovered`, `post-merge-red`) are documented and contract-checked.
- `RM-073` (#319): reserve and settle alert intake's summariser cap under `jobs/budget.lock` and `jobs/reservations.json` so overlapping `factory run` stages and intake cannot exceed `daily_budget_usd`.
- `RM-062`: serialize each pending watch in `cmd_watch()` under a per-job `watch.lock` and reload job state after acquiring the lock so overlapping runs open at most one revert PR.
- `RM-060`: record `policy-none` when a review round starts with no `policy.md` and drop prior verdicts if a `policy.md` appears on resume, and catch `OSError`/`PermissionError` on unreadable `policy.md` in `review` and `factory check` (#321).
- `RM-070`: require a completed `holdout` stage (`holdouts/ready`) before `holdouts.sh` counts as generated, so failed or quota-halted attempts do not leave a partial script for later builds or the gate (#322).
- `RM-013`: evaluate `always_stop` rules in `merge_alone` before transitioning an approved job to `merging` and pushing its branch, while keeping the post-CI recheck.
- `RM-063` (#324): `factory grade` uses GitHub `mergedAt` for eligibility, search bound, window, and `merged_at`; ignores cross-repo citations; requires `0 <= elapsed <= WINDOW` for fixes; and serializes read/query/append under `jobs/grade.lock`.
- `RM-083`: log a `failed` cleanup event when `git worktree prune` or `git branch -D` fails in `cleanup.sweep()`, and retry remaining worktree/branch cleanup on subsequent sweeps after the working copy is gone.
- `RM-014`: treat a claim with an overflowing integer `expires_at` as unreadable so the job stays held instead of crashing.
- `RM-108` (#327): snapshot `checks.sh` once per gate run, record `CHECKS_SHA256` from those exact bytes, and verify and execute the snapshot across both attempts.
- `RM-108`: record the running build's identity via `job start` before a resumed stage runs, keeping `stage_runs` accurate without adding duplicate transition events.
- `RM-108` (#329): restrict `SEMVER` in `factory/bin/version.py` to ASCII digits, accept prerelease identities in `factory/test_version_stamp.py`, and document keeping a new empty `## [Unreleased]` section in `AGENTS.md` release steps.
- `RM-001` (#330): attribute fixed `label()` calls inside helpers to every caller and refuse reassigned issue variables in `factory/test_issue_numbers.py`.

## [0.1.0]

The baseline before versioning. It has no tag and no release date; the first tag is `v0.2.0`.

### Added

- Baseline: the central factory (`factory onboard`, `run`, `status`, `check`, `job`), the stage agents, the deterministic gate, independent reviewers and approver, fail-closed merge defaults, and the local dashboard.
