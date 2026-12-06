# Changelog

All notable changes to HSF are recorded here. The format is [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and HSF uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html). `factory/VERSION` holds the current version; a release is the annotated tag `vX.Y.Z` on `main`. While HSF is 0.x, a minor version brings features or breaking changes and a patch brings fixes. Features are named by their number in the [Feature register](reference/build-plan.md#feature-register).

## [Unreleased]

### Added

- `RM-010` (slice 2): no silent narrowing. A spec that drops, merges or rewords an issue acceptance criterion passes the spec contract only with a line `NARROWED: AC-<n>: <why>`, and then `factory run` stops the job before the build for a person to decide. `job retry` on a job stopped in spec reads the issue again and puts the job back in intake, so the changed issue is triaged, rated and routed again before a spec writer sees it.
- `RM-108`: one SemVer version in `factory/VERSION`, the build identity (`0.1.0+<commit>`, `.dirty` for local changes, `HSF_REVISION` or `unknown` without git), `factory --version`, this changelog and a CI check that `VERSION` is valid and has its section here; the Docker image's OCI version and revision labels, a `software-factory:<version>` tag beside `:local`, and `HSF_REVISION` set in the image. The identity is stamped as `hsf` on every `events.jsonl`, `usage.jsonl`, `roadmap.runs.jsonl` and `policy-revisions.jsonl` row and in `job.json`, and every PR body and comment the engine posts ends with `HSF <identity> · policy <id>`.
- `RM-108`: `schema_version` in central and project `config.json` (newer or unknown refused, missing read as 1 and reported by `factory check`), `agent_sha256` on each stage's usage row and `CHECKS_SHA256` in `checks.md`.
- `RM-087`: zero-credential authenticating model proxy for job containers.
- `RM-005` (container isolation), slices 1 to 10: one run-a-command function, the launcher and agent stages in job containers, a job network with a short allowlist, `setup.sh` and the builder's checks in containers, a clone per job with commits imported as a bundle, the gate in a fresh container, central container limits a project can only tighten, a limited model login, test services from a central list, Docker self-hosting docs and one run per project at a time.
- `RM-023` (roadmap autopilot RA-1): the roadmap file and `factory roadmap check`, `sync`, rank and `ROADMAP.md`, a sync at the start of every run with a run log, and a published snapshot with a stale-snapshot report.
- `RM-084`: a roadmap view in the dashboard.
- `RM-086`: the onboarding wizard, `factory setup` and the dashboard's `FIX` button.
- `RM-101`: subscription quota gate and stage failure class.
- `RM-102`: policy revisions, `factory config history` and `rollback`, and tighten-only run limits.
- `RM-103`: hash-bound operator approvals.
- `RM-104`: `factory test-drive`, and `--demo` with six scenario jobs on the dashboard.
- `RM-105`: per-server MCP tool allowlist with quarantine.
- `RM-107`: a job's evidence trail on the dashboard.
- `RM-094`: hash-bound `RETRY` and `STOP` for a job on localhost.
- `RM-004`: atomic stage budget reservations, and a stopped gate is cancelled.
- `RM-006`: one issue filed when `checks.sh` flakes repeatedly.
- `RM-007`: the author check, and `rerun`, `round` and `stop-line` actions in `pr.rules`.
- `RM-008`: stop the line on a red base branch.
- `RM-009`: one merge at a time per project, with a merge lock.
- `RM-010`: spec contract with stable acceptance-criteria IDs and no dropped criteria.
- `RM-013`: paths mapped to risk tiers; tier 1 fails the gate like a protected path.
- `RM-013`: a tier 2 path is an always-stop, so a person merges the job.
- `RM-015`: validated project run profiles (`schedule`, `tests`, `pr`, `merge`).
- `factory loop`, a read-only dashboard Settings page, a PR policy report at the start of each run, and the main checkout brought up to the base branch at the start of every run.
- Every feature has a permanent `RM-NNN` number; build rules for operator agents and shared review rules for CodeRabbit and Codex.

### Changed

- The factory's command time limits win over project settings.
- CI skips the suite on docs-only pull requests, cancels stale runs and gives the test jobs 90 minutes.

### Fixed

- `job merge` merges the base again when it moves during the CI wait, and ends as merged when the PR was merged by hand.
- Fail closed when `git status` fails in the checkout update, for a bad `FACTORY_PROJECT` or a missing config, and when `factory onboard` names another repo's project.
- Hardened roadmap sync, roadmap check, stage waits and MCP quarantine; read-only tokens are caught.

## [0.1.0]

The baseline before versioning. It has no tag; the first tag comes with the next release PR.

### Added

- Baseline: the central factory (`factory onboard`, `run`, `status`, `check`, `job`), the stage agents, the deterministic gate, independent reviewers and approver, fail-closed merge defaults, and the local dashboard.
