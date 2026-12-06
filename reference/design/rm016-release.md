# Release engineering, staging/canary deploy and post-merge watch — design

**Status:** proposed, not approved. Docs only: nothing in this file is built.
**Build plan:** `RM-016` (R4.1, release engineering: CI/CD adapters, staging/canary health checks, rehearsed rollback), `RM-071` (F6, staging/canary deploy step with post-deploy health check and rehearsed automatic rollback) and `RM-062` (A5, post-merge watch on base-branch CI and deploy health, with automatic revert on failure). All three are Phase 4 and `Planned` in the [Feature register](../build-plan.md#feature-register).
**Phase 4 exit criterion this serves:** "One issue reaches a healthy staging/canary deploy with a rehearsed automatic rollback recorded" ([5-Phase Roadmap](../build-plan.md#5-phase-roadmap--authoritative-sequence)). The L3 autonomy level also needs "1 rehearsed rollback (`RM-071`)".

## 1. Problem and goals

Today a factory job ends at `merged`. Nothing watches what happens after the merge: whether the base branch's CI passes on the merge commit, whether the change deploys, and whether the deployed software is healthy. The reference architecture ([§2.6](../software-factory-reference-architecture.md)) says "every deploy keeps the previous release" and that a failed post-deploy health check rolls back automatically. None of that exists.

Goals, in order:

1. **Post-merge watch (`RM-062`).** After the factory merges a PR, watch the base branch's CI on the merge commit. If it goes red, hold every further merge for the project and open a revert PR for that merge.
2. **Staging deploy with health checks (`RM-071`).** For a project that has a deploy target configured and enabled, deploy each watched merge to staging, check its health against operator-set checks, and record the result against the job.
3. **Automatic rollback to the last known-good release.** When a staging or canary deploy fails its health checks, roll the environment back to the last release that passed, without waiting for a person, and hold further merges.
4. **Rehearsed rollback.** Automatic deploy does nothing until a rollback has been rehearsed on that environment, with the current deploy config, and passed.
5. **CI/CD adapters (`RM-016`).** Deploy through the project's own CI/CD, behind one small contract, so HSF does not own build pipelines and does not hold deploy credentials in its first adapter.
6. **Evidence.** Every release, health result, rollback and rehearsal is recorded on disk, append-only, and in the job's signed evidence bundle (`RM-091`).

## 2. Non-goals

- **Production deploys.** No deploy to production, attended or not, before the Phase 5 evidence gates (`RM-021`). The build plan's decision 5 says so. The config refuses an environment of kind `production`.
- **A webhook server.** CONTEXT.md lists it under "Not building". Everything here polls, from `factory run` and `factory loop`.
- **Owning build pipelines.** HSF triggers and reads the project's CI/CD; it does not build images or hold registry credentials.
- **Unattended merge of revert PRs.** A revert PR is a PR like any other and merges under the existing rules (`unattended_merge`, `merge.mode`, always-stop). In `supervised` mode the operator merges it.
- **Incident handling from monitoring alerts.** That is `RM-095` and `RM-073`. This design only produces the deploy health signal they will consume.
- **Remote rollback from Telegram or the console.** That is `RM-096`. This design defines the command it would call.
- **Metrics-based canary analysis** (error-rate or latency comparison between canary and baseline). Health here is a set of probes with fixed pass rules. See open question 6.
- **Changing job state after `merged`.** `merged` is terminal in `factory/bin/job` (`TERMINAL = {"merged", "rejected"}`) and stays terminal. Release state lives in its own files.

## 3. What exists today

Everything below is on `sprint/weekend` at the time of writing. File and function names are real; behaviour described here is what the code does.

### Merge path

- `factory/bin/job` `cmd_merge` takes `jobs/merge.lock` with `proc.lock` (one merge at a time per project, `RM-009`) and calls `merge_alone`.
- `merge_alone` syncs the branch with `origin/<base>`, runs `gate --merge`, checks that the gated commit is the branch head, pushes, waits for PR CI (`wait_for_ci`), re-checks always-stop rules and the base, then calls `merge_when_allowed`, which runs `gh pr merge --match-head-commit <sha>`. On success the job advances to `merged` and the branch is deleted.
- `held_by_red_base(job)` is called before the merge and again after the CI wait. It calls `base_red()`, which reads the check runs and commit statuses of the base branch's newest commit through `gh api`, writes the failing check names to `jobs/red-base.json` (`RED_BASE`), and returns them. While that file lists anything, no merge starts: the job stays in `merging` and `factory/bin/run` raises `Wait`. A red base stays red until every check on the newest commit has finished. When GitHub cannot be read, the recorded state stands.
- `factory/bin/run` loops over issues; after a job reaches `merged` it calls `waiting(only)` because the base moved. `Halt` ends the run; `Wait` leaves a job where it is.
- `job line` (`cmd_line`) recounts `red-base.json` and `stopped-checks.json`.

### Records and evidence

- `log_event` appends one row per stage change to `jobs/events.jsonl`, under `jobs/events.lock`, with `policy_id` (`current_policy()`, the recorded config snapshot) and `hsf` (`proc.hsf()`, the build identity from `RM-108`).
- `factory/bin/evidence.py` (`RM-091`, first slice) keeps `evidence-bundle.json` per job: a hash chain of entries with a `kind`, signed with HMAC-SHA256 using `$FACTORY_HOME/evidence.key`, which is outside `work/` and so never mounted into a job container.
- `factory/bin/grade` (`RM-063`, first slice) grades factory merges 14 days on and counts a merged PR titled `Revert...` that cites the merge as `reverted`. A revert PR from this design is titled that way on purpose, so grading counts it with no change.
- `factory config history` and `factory config rollback <rev>` roll back *policy config*, not deployments. This design uses the word `release` for deployments to keep the two apart.

### Config and controls

- `factory/config.json` is the project template. It has `unattended_merge: false` and `protected_paths`, which include `.github/workflows/*` and `factory/bin/*`. A branch touching a protected path fails the gate, so no agent can change a project's deploy workflow through a job.
- `proc.profile_problem` validates the run-profile blocks (`schedule`, `tests`, `merge`, `pr`), refuses unknown keys and out-of-range values, and only allows values that tighten. `proc.unattended_merge` is the single answer to "may this job merge without a person".
- [factory-multi-project-architecture.md](../factory-multi-project-architecture.md) lists a `deploy` config key as "planned, added later in the build plan (F6)". Nothing reads one today.

### Containers and credentials

From `deploy/compose.yaml` and [deploy/README.md](../../deploy/README.md):

| Service | Holds | Network |
|---|---|---|
| `control` | `GH_TOKEN`, the factory home, job records, the evidence key | `inside` (no route out) through `egress` (control list: GitHub and the model service) |
| `launcher` | the Docker socket | none; a Unix socket shared only with `control` |
| `egress` / `egress-jobs` | nothing | CONNECT proxies with `deploy/allow` lists |
| `egress-model` | `CLAUDE_CODE_OAUTH_TOKEN` | `model` network, agent stages only |
| job containers | nothing real | `software-factory-jobs`; agent stages also `software-factory-model` |

The launcher accepts exactly the fields `project, job, role, command, env` and a fixed role list. No role deploys anything, and this design adds none.

### What does not exist

No deploy config, no adapter, no release records, no health probe, no known-good record, no rollback, no rehearsal, no post-merge watch of the merge commit (`base_red` reads the base's *newest* commit, which is close but not bound to a merge), and no revert PR.

## 4. Design

### 4.1 Overview

A new engine script, `factory/bin/release`, is the only writer of release state, in the same way `factory/bin/job` is the only writer of job state. It runs inside `control`, is started by `factory run` after a job merges and on every later run while a release is open, and holds `work/<project>/releases/release.lock` (via `proc.lock`) so one release moves at a time per project.

```
job merge ──► merged ──► release open <job>        (factory/bin/run, after a job reaches merged)
                              │
                              ▼
                        watching-ci  ── base CI red on the merge commit ──► ci-red ──► revert PR + hold
                              │ green
                              ▼   (no deploy block, or not enabled: stop here as `watched`)
                        deploying-staging ──► verifying-staging ── unhealthy / deadline ──► rolling-back
                              │ healthy                                                         │
                              ▼   (no canary env: `healthy`)                                    ▼
                        deploying-canary ──► verifying-canary ── unhealthy / deadline ──► rolling-back
                              │ healthy                                                  │          │
                              ▼                                                          ▼          ▼
                           healthy  (becomes known-good)                          rolled-back  rollback-failed
                                                                                  + revert PR   + hold, stop line
```

Three new pieces:

1. **`factory/bin/release`**: the release state machine, the post-merge watch and the rollback logic, in `control`.
2. **A deploy adapter** behind a fixed contract (§4.4). The first adapter, `github-actions`, triggers the project's own deploy workflow and reads GitHub Deployments, so HSF holds no deploy credential.
3. **`prober`**: a new compose service that runs health probes. It holds no credential and returns only pass/fail facts, never response bodies.

### 4.2 Config: the `deploy` block

A project's `config.json` in `$FACTORY_HOME/projects/<project>/` may have a `deploy` block. The template has none. It is validated by a new `proc.deploy_problem`, called wherever `proc.profile_problem` is called today (onboarding, every run, the readiness checklist), with the same behaviour: an unknown key, a wrong type or an out-of-range value refuses the run and names the setting as `deploy.<key>`.

```json
"deploy": {
  "enabled": false,
  "adapter": "github-actions",
  "workflow": "deploy.yml",
  "environments": [
    {"name": "staging", "kind": "staging", "health": ["home", "api"], "deadline_minutes": 15},
    {"name": "canary",  "kind": "canary",  "health": ["home", "api"], "deadline_minutes": 30}
  ],
  "health": {
    "home": {"url": "https://staging.project-alpha.example/", "status": 200, "contains": "build-ok",
             "max_ms": 2000, "passes": 3, "every_seconds": 30},
    "api":  {"url": "https://staging.project-alpha.example/healthz", "status": 200, "max_ms": 1000,
             "passes": 3, "every_seconds": 30}
  },
  "ci_watch_minutes": 60,
  "rehearsal_max_age_days": 30
}
```

| Key | Rule |
|---|---|
| `enabled` | JSON boolean. Default and template: absent, which is `false`. `true` takes effect only when a passing rehearsal exists for every environment (§4.7). A person edits it; it lives in the factory home, which no job container mounts. |
| `adapter` | `"github-actions"` (slice 4). `"script"` is refused as not built (open question 1). |
| `workflow` | For `github-actions`: a workflow file name, matched by `^[A-Za-z0-9._-]+\.ya?ml$`. The file sits under `.github/workflows/`, which is in `protected_paths`, so no job can change it. |
| `environments` | 1 or 2 entries, in deploy order. `kind` is `"staging"` or `"canary"`; `"production"` and anything else are refused. At most one of each kind, and `staging` first. `name` is the GitHub environment name, `^[a-z0-9-]{1,40}$`. |
| `environments[].health` | Non-empty list of keys of `health`. |
| `environments[].deadline_minutes` | 5 to 120. No healthy result by then counts as unhealthy. |
| `health.<key>.url` | `https://` only, host must be on the prober's allow list for the project (§4.5), no userinfo, no query string carrying secrets (the probe sends no credentials, so none is needed). |
| `health.<key>.status` | An integer 200–399. |
| `health.<key>.contains` | Optional string up to 64 characters that the body must contain. The prober reports only whether it matched. |
| `health.<key>.max_ms` | 100 to 30000. |
| `health.<key>.passes` | 1 to 20 consecutive passing probes needed. |
| `health.<key>.every_seconds` | 10 to 300. |
| `ci_watch_minutes` | 10 to 240: how long the watch waits for the merge commit's CI to finish before it counts as red. |
| `rehearsal_max_age_days` | 1 to 90. |

**Tighten-only.** The central `$FACTORY_HOME/config.json` may hold a `deploy_limits` block with floors (`min_passes`, `max_deadline_minutes`, `max_rehearsal_age_days`, `max_ci_watch_minutes`). A project value that is looser than the central one is refused and named, as the container limits and quota thresholds already do. The central block can only be edited by the operator.

### 4.3 State files

All under `$FACTORY_HOME/work/<project>/releases/`, written only by `factory/bin/release`. Each JSON file is written atomically (a temporary file in the same folder, then a rename), as `save_stopped` and `base_red` do today. JSONL files are appended under a lock.

**`releases/<release-id>/release.json`**: one release. `<release-id>` is `<UTC yyyymmddHHMMSS>-<job-id>`.

```json
{
  "schema_version": 1,
  "id": "20261206021500-004-dark-mode",
  "job": "004-dark-mode",
  "pr": 123,
  "merge_sha": "<40 hex>",
  "base": "main",
  "state": "verifying-staging",
  "env": "staging",
  "artifact": {"sha": "<40 hex>", "digest": "sha256:<64 hex> or null", "run_id": 456},
  "previous": {"staging": "<release-id of known-good, or null>"},
  "deadline": "2026-12-06T02:30:00Z",
  "health": {"home": {"passes": 2, "last": {"ok": true, "status": 200, "ms": 340, "matched": true, "at": "..."}}},
  "revert_pr": null,
  "reason": null,
  "policy_id": "<current policy id>",
  "hsf": "0.x.y+abc1234",
  "opened": "...", "updated": "..."
}
```

**States and transitions** (enforced by a `TRANSITIONS` table, as in `job`; anything else is refused):

| From | To |
|---|---|
| `watching-ci` | `watched` (no deploy, or not enabled), `deploying-staging`, `ci-red` |
| `deploying-<env>` | `verifying-<env>`, `rolling-back`, `abandoned` (adapter refused before anything started) |
| `verifying-staging` | `deploying-canary`, `healthy`, `rolling-back` |
| `verifying-canary` | `healthy`, `rolling-back` |
| `rolling-back` | `rolled-back`, `rollback-failed` |
| `ci-red` | `reverted` (the revert PR merged), `abandoned` (operator) |

Terminal: `watched`, `healthy`, `rolled-back`, `rollback-failed`, `reverted`, `abandoned`. `rolled-back` and `rollback-failed` still have a revert PR open against them; the release stays terminal and the hold (below) tracks the revert.

**`releases/known-good.json`**: per environment, the last release that reached `healthy` and its artifact.

```json
{"staging": {"release": "<id>", "sha": "<40 hex>", "digest": "sha256:... or null", "at": "..."},
 "canary":  {"release": "<id>", "sha": "<40 hex>", "digest": null, "at": "..."}}
```

Only a transition to `healthy`, or the operator's `factory release <project> baseline <env>` (§6), writes an entry. A rollback reads it and never writes it.

**`releases/hold.json`**: present while merges are held because of a release. `{"release": "<id>", "why": "ci-red | rolled-back | rollback-failed", "at": "...", "revert_pr": 124}`. `rollback-failed` also sets `"operator_only": true`.

**`releases/releases.jsonl`**: one row per release transition, never rewritten: `at, release, job, pr, from, to, env, merge_sha, artifact, reason, policy_id, hsf`. This is what the dashboard and the weekly report read.

**`releases/rehearsals.jsonl`**: one row per rehearsal (§4.7): `at, env, ok, config_digest, from_release, to_sha, rolled_back_to, checks, reason, hsf`.

**Evidence.** Each release transition also appends an entry of kind `release` to the job's `evidence-bundle.json` through `evidence.py`, so the signed chain covers merge → deploy → health → rollback. Rehearsals are recorded in a project-level bundle, `releases/evidence-bundle.json`, of the same format.

### 4.4 Adapter contract

An adapter is a Python module in `factory/bin/` (standard library only, per AGENTS.md) that `release` imports. It has four functions; each returns a plain dict or raises `AdapterError` with a reason. No adapter call is retried by the adapter itself; `release` decides.

| Function | Meaning | Must be |
|---|---|---|
| `deploy(env, sha, release_id) -> {"run_id"}` | Start deploying commit `sha` to `env`. | Idempotent per `release_id`: a second call for the same id finds the first run instead of starting another. |
| `status(env, release_id) -> {"state": "running" or "success" or "failure", "run_id", "sha", "digest" or None}` | Where that deploy is. | Read-only. |
| `current(env) -> {"sha", "digest" or None, "at"}` | What is deployed in `env` now, from the platform, not from HSF's records. | Read-only. |
| `rollback(env, sha, release_id) -> {"run_id"}` | Deploy the known-good `sha` to `env`. | The same as `deploy`, tagged as a rollback. |

**`github-actions` adapter** (`factory/bin/adapter_github.py`). All calls go through `gh` in `control`, which already does every GitHub call:

- `deploy` and `rollback`: `gh workflow run <workflow> --ref <base> -f sha=<sha> -f environment=<env> -f release_id=<id> -f action=deploy|rollback`. The project's workflow must set `run-name` to include the release id, so `status` can find the run by listing `gh run list --workflow <workflow> --json databaseId,displayTitle,status,conclusion` and matching the exact id. A run whose title carries no id, or two runs with the same id, is an `AdapterError`.
- `status`: the workflow run's `status` and `conclusion`. `success` only when `conclusion == "success"`. `cancelled`, `timed_out`, `failure`, `action_required` and anything unknown are `failure`.
- `current`: the GitHub Deployments API, `gh api repos/{owner}/{repo}/deployments?environment=<env>&per_page=1`, then that deployment's newest status. `sha` is the deployment's `sha` and counts only when its newest status is `success`. Otherwise `current` raises `AdapterError`.
- `digest`: read from the deployment's `payload.digest` when the workflow sets it; `null` otherwise. When a digest is present on the known-good record, a rollback is verified by digest as well as sha.

The workflow and its credentials belong to the project: deploy secrets live in the project's GitHub environment, where GitHub's own environment protection rules (required reviewers, branch rules) also apply. HSF never sees them.

**Untrusted adapter output.** Run titles, deployment payloads and conclusions come from the project's CI, which runs code that agents wrote. `release` parses only the fields named above, each by type and pattern (a 40-hex sha, `sha256:` plus 64 hex, an integer run id), caps any read at 64 KB, and treats anything else as an `AdapterError`. No adapter output is shown to a model.

### 4.5 Health probes: the `prober` service

A new compose service, `prober`, runs `deploy/prober.py` from the same image with the same `x-locked` settings (user 10001, read-only root, no capabilities, `no-new-privileges`).

- **Credentials:** none. No `GH_TOKEN`, no model token, no Docker socket, no factory home.
- **Network:** `outside` only, plus a Unix socket in a new `prober` volume that only `control` shares (the launcher's pattern). It is not on `inside`, `jobs` or `model`.
- **Request** from `control`, one JSON line, exactly these fields: `{"project", "url", "status", "contains", "max_ms"}`. Any other field, a project that is not a plain folder name, or a URL that is not `https://` refuses the request.
- **Allow list:** the URL's host must be on `deploy/allow/health/<project>.txt` (mounted read-only, one host per line, `proxy.py`'s format). The host is resolved once, and private, loopback and link-local addresses are refused, as `proxy.py`'s model mode does. TLS is verified.
- **What it does:** one `GET`, no cookies, no auth headers, no redirects followed (a 3xx is reported as its status), a body read capped at 256 KB, a total timeout of `max_ms`.
- **Response:** `{"ok", "status", "ms", "matched", "error"}`: `ok` is true only when the status equals `status`, the time is within `max_ms` and, when `contains` is set, the capped body contains it. `error` is one of a fixed set of codes (`dns`, `refused-address`, `tls`, `timeout`, `not-allowed`, `io`). The body never leaves the prober.

`release` asks the prober every `every_seconds` while an environment is in `verifying-<env>`, counts consecutive passes per check, and moves on when every check of that environment has reached `passes`. A failed probe resets that check's count; it does not by itself roll back. The deadline does: an environment whose checks have not all passed by `deadline` is unhealthy. A probe the prober refuses for configuration (`not-allowed`) is unhealthy at once, because waiting cannot fix it.

### 4.6 Control flow

**Opening a release.** In `factory/bin/run`, after `process(job_id)` and before `waiting(only)`, when the job's stage is `merged` and the job was merged by the factory in this run (a `merging -> merged` row in `events.jsonl`), `run` calls `release open <job>`. `release` reads the merge commit with `gh pr view <pr> --json mergeCommit,baseRefName`, refuses a PR whose base is not the project's `base_branch`, and writes `release.json` in `watching-ci`. A PR a person merged by hand also opens a release, so the watch covers every merge into base while the factory runs; open question 4 asks whether that is wanted.

**Each run.** Before any job, `run` calls `release step`, which takes `release.lock` and advances every open release by at most one action, then returns. A run never sleeps inside a release step for more than one probe interval; long waits span runs, which the loop starts every few minutes. If `release step` exits non-zero, `run` prints its output and raises `Halt`, so no job runs over a release the engine cannot read.

**Post-merge CI watch (`watching-ci`).** `release` reads the check runs and commit statuses of `merge_sha` itself, with the same `gh api` calls `base_red()` makes, but on the merge commit rather than the base's newest commit. A generalised `base_red(sha)` in `job` is the shared code (slice 3). Outcomes:

- every check finished and none in `RED` (`failure`, `timed_out`, `error`): green;
- any check in `RED`: red;
- not finished by `opened + ci_watch_minutes`: red, with reason `ci-timeout`;
- GitHub cannot be read: stay in `watching-ci`; the hold (below) is already in force for an open watch.

**Holding merges.** `job merge_alone` gets one more check beside `held_by_red_base`: `held_by_release()`, which returns true while `releases/hold.json` exists or any release is in a non-terminal state. A held job stays in `merging` and `run` raises `Wait`, exactly as for a red base. One release in flight at a time means each deploy and each revert is about one merge. This is slower than letting merges stack; open question 3 asks whether the operator wants that trade.

**CI red.** `release` writes `hold.json` (`why: "ci-red"`) and opens a revert PR (below). The release stays in `ci-red` until the revert PR merges (`reverted`, the hold is removed) or the operator abandons it.

**Deploy and verify.** For each environment in order: `adapter.deploy` → `deploying-<env>` → poll `adapter.status` → on `success`, check that `status.sha == merge_sha` (and digest, when the record has one) → `verifying-<env>` → probes as in §4.5 → next environment or `healthy`. On `healthy`, `known-good.json` is updated for every environment of the release, and the release closes. Any `failure`, sha mismatch or deadline sends the release to `rolling-back` for the environment that failed. A deploy that has not finished by the environment's deadline is a failure.

**Rollback (`rolling-back`).** `release` reads `known-good.json` for the failed environment and calls `adapter.rollback(env, known_good.sha, release_id)`, then polls `status`, then `adapter.current(env)` must report the known-good sha (and digest, when recorded), then the environment's health checks must pass again within its deadline. All of that is `rolled-back`; anything else is `rollback-failed`. An earlier environment that was already deployed and healthy in the same release (staging when canary fails) is rolled back too, staging last. A rollback is attempted once per environment per release; there is no automatic retry.

After `rolled-back`, `release` writes `hold.json` (`why: "rolled-back"`) and opens a revert PR for the merge, so the base branch no longer contains what failed. The hold lifts when the revert PR merges.

After `rollback-failed`, `release` writes `hold.json` with `operator_only: true`, appends a stop row to `stopped-checks.json` under a `release:` name (so `job line` and the dashboard show the line stopped), and exits 1 from `release step`, which makes `run` raise `Halt`. Only the operator clears it (§6).

**Revert PR.** Built by the engine with no model: in the main clone, a branch `factory/revert-<release-id>` from `origin/<base>`, `git revert --no-edit -m 1 <merge_sha>` (or without `-m` for a squash or rebase merge, detected from the commit's parent count), pushed, and `gh pr create` titled `Revert "<original PR title>" (#<pr>)` with a body that links the release, the failing checks or health results, and the original PR, and carries the `human-merge` label. The label is an always-stop rule, so the revert merges only by a person, whatever `unattended_merge` says, until open question 5 is decided. A revert that conflicts is not forced: the release records `revert_conflict`, the hold stays, and the operator resolves it.

**Environments without a deploy block.** The watch still runs (goal 1), the release ends at `watched` when CI is green, and `ci-red` works as above. A project gets `RM-062`'s CI watch without configuring any deploy.

### 4.7 Rehearsed rollback

`factory release <project> rehearse <env>` is run by the operator (or by `factory run` when open question 2 says so). It needs a known-good release on `env` and an unchanged base:

1. Record `before = adapter.current(env)`; it must equal `known-good.json[env]`.
2. Deploy `origin/<base>`'s current commit if it differs from known-good, otherwise redeploy known-good under a new release id, and verify health as in §4.6.
3. Roll back to `before.sha` with `adapter.rollback`, then require `adapter.current(env)` to report `before.sha` (and digest) and the health checks to pass again.
4. Append a row to `rehearsals.jsonl` with `ok`, the steps' timings and `config_digest`: the sha256 of the canonical JSON of the project's `deploy` block plus the workflow file's blob sha on `origin/<base>`.

`enabled: true` takes effect for an environment only when `rehearsals.jsonl` has an `ok` row for it whose `config_digest` matches the current one and which is younger than `rehearsal_max_age_days`. Otherwise releases stop at `watched` and `release step` prints `deploy: <env> not rehearsed with this config`. A change to the deploy block, or to the workflow file through a PR the operator merged, therefore turns automatic deploy off until the next rehearsal. A failed rehearsal leaves `known-good.json` unchanged and, when step 3 fails, writes the same operator-only hold as `rollback-failed`.

### 4.8 Failure modes

Every row fails closed: when the engine is unsure, nothing deploys and nothing merges.

| Failure | Behaviour |
|---|---|
| GitHub unreadable during the CI watch | Release stays in `watching-ci`; merges stay held. |
| Merge commit CI never finishes | Red after `ci_watch_minutes` (`ci-timeout`); revert PR and hold. |
| Deploy block invalid | `proc.deploy_problem` refuses the run, naming `deploy.<key>`, as for run profiles. |
| `enabled` but no matching rehearsal | No deploy; release ends at `watched`; message printed each run. |
| No `known-good.json` entry for an environment | No automatic deploy to it: a deploy without a rollback target is refused. The operator records a baseline (§6). |
| Workflow dispatch refused (token scope, missing workflow) | `AdapterError`. When `status` confirms no run exists for the release id, the release goes to `abandoned` with reason `adapter`; when it cannot confirm, the deploy is treated as started and rollback runs. Either way an operator-only hold is written and `run` halts. |
| Run not found by release id, or found twice | `AdapterError`; treated as a failed deploy; rollback runs. |
| Deploy succeeded but deployed a different sha or digest | Failed deploy; rollback runs. |
| Prober down or its socket missing | Probe counted as failed; deadline applies; rollback if the deadline passes. |
| Health endpoint lies (always 200) | Not detectable by probes alone; see §5 and open question 6. |
| Rollback run fails, or `current` disagrees after it, or health fails after it | `rollback-failed`: operator-only hold, line stopped, `run` halts. No retry. |
| Revert conflicts | `revert_conflict` recorded; hold stays; operator resolves. |
| `control` restarts mid-release | State is on disk. On the next `release step`, a release in `deploying-<env>` or `rolling-back` calls `status` for its own release id first (idempotent by id) and never starts a second run. |
| Two runs at once | `run.lock` already prevents it; `release.lock` also serialises `release step` with the operator's `factory release` commands. |
| A person merged a PR while a release was held | Opens its own release in `watching-ci` on the next run; the hold now covers both. Open question 4. |
| Clock skew | Deadlines use `control`'s UTC clock, as the quota gate does. |

## 5. Security and trust boundaries

**Credentials by container (after this design).**

| Container | Holds | Change |
|---|---|---|
| `control` | `GH_TOKEN`, factory home, evidence key | The token also needs **Actions: write** (workflow dispatch) and **Deployments: read** on projects with a deploy block. The operator makes the token; `factory check` gets a row that says which scopes the deploy block needs. Open question 7. |
| `launcher` | Docker socket | None. No deploy role; deploys never run in a job container. |
| job containers | nothing real | None. They never see the deploy block, the release records, the health URLs or the prober. |
| `egress-model` | model token | None. |
| `prober` (new) | nothing | Outbound `GET` to listed health hosts only. |
| Project's GitHub environment | deploy secrets | Owned by the project; HSF never reads them. |

Hard rule 5 ("all secrets stay outside the sandbox") holds: no new secret enters HSF at all with the `github-actions` adapter.

**Untrusted input paths.** The deployed software is built from code agents wrote, so everything it emits is untrusted:

- **Health responses** stay inside `prober`; `control` gets four typed fields.
- **CI results and deployment records** are read as typed fields only (§4.4), size-capped, and never passed to a model.
- **Run titles** are matched for the exact release id and otherwise ignored.
- **Revert PRs** are made by `git revert` in the engine, with no model and no branch content in the commit message beyond the original title, which the engine already published.

**What an agent cannot do.** It cannot edit the deploy block, the allow list, the known-good record or the hold (all in the factory home or `deploy/`, outside every job container). It cannot edit the deploy workflow (`.github/workflows/*` is a protected path, so the gate fails a branch that touches it). It cannot dispatch a workflow (no token). It cannot reach the prober (not on its network).

**What remains.** A branch can change application code so that the health endpoint reports healthy while the feature is broken. Probes with operator-chosen `contains` markers narrow this but do not close it. Staging and canary only, the human-merged revert PR and the 14-day grading (`RM-063`) are the mitigations until real canary analysis exists.

## 6. How the operator stays in control

- **Off by default.** No `deploy` block in the template; `enabled` absent means off; enabling needs a passing rehearsal with the current config. No agent and no factory process writes the deploy block.
- **Controls only tighten.** Project values may only be stricter than central `deploy_limits`. Automatic actions are all tightening: holding merges, rolling back to a known-good release, opening a revert PR that a person merges.
- **Commands** (`factory release <project> ...`, all holding `release.lock`, each a row in `releases.jsonl` with the operator login from `job`'s `operator()`):
  - `status`: open releases, known-good per environment, the hold, the last rehearsal per environment.
  - `rehearse <env>`: §4.7.
  - `baseline <env>`: record what `adapter.current(env)` reports now as known-good, after the operator has checked it. The only way to make the first known-good entry.
  - `rollback <env>`: roll back to known-good now, whatever the release state. Always allowed: it only tightens. This is the command `RM-096` will expose remotely.
  - `hold` / `clear-hold`: set or clear `hold.json`. `clear-hold` is the only way to clear an `operator_only` hold, and it asks for the reason on stdin, as `job reject` does.
  - `abandon <release>`: close a stuck release.
- **Stop file.** `work/<project>/stop` already stops the loop between runs. A release in progress stays where it is on disk.
- **Merging stays the operator's.** Hard rule 7 is unchanged: this design merges nothing. Revert PRs carry `human-merge`.
- **Visible.** The dashboard's planned DEPLOY column reads `releases.jsonl` and `hold.json` (slice 9).

## 7. Slice plan

Stacked PRs, each about 5 files and 150 changed lines or fewer, each a separate issue citing its RM number (`... (RM-062, slice 1)`). Each updates the build plan's status column, `reference/config.md` where config changes, and `CHANGELOG.md` `[Unreleased]`, as AGENTS.md requires. Tests are plain `test_*` functions with stand-ins for `gh`, as in `factory/test_run.py`.

| # | RM | What | Files (about) | Acceptance criteria | Test that proves it |
|---|---|---|---|---|---|
| 1 | RM-062 | `base_red` reads a given commit: `base_red(sha=None)`, unchanged when `sha` is None. | `factory/bin/job`, `factory/test_job_base_red.py` | Existing behaviour unchanged; with a sha it reads that commit's check runs and statuses. | New test: a stand-in `gh` returns red checks for one sha and green for the base tip; the sha call reports red, the default call green. Existing `test_run.py` passes. |
| 2 | RM-062 | `factory/bin/release` skeleton: `open`, `step`, `status`; `release.json`, `releases.jsonl`, `TRANSITIONS`; states `watching-ci`, `watched`, `ci-red`. `run` calls `release open` after a factory merge and `release step` before jobs. | `factory/bin/release`, `factory/bin/run`, `factory/bin/factory`, `factory/test_release.py` | A factory merge opens a release; green CI on the merge commit ends it at `watched`; an illegal transition is refused; a crash between writes leaves a readable file. | `test_release.py`: open → step with green stand-in → `watched`; a forced illegal advance exits 1 and leaves the file unchanged. |
| 3 | RM-062 | Hold and revert: `held_by_release()` in `merge_alone`; `ci-red` writes `hold.json` and opens a `human-merge` revert PR; the hold lifts when the revert merges. | `factory/bin/job`, `factory/bin/release`, `factory/bin/run`, `factory/test_release.py` | With an open watch, `job merge` leaves the job in `merging` and `run` waits; red CI opens exactly one revert PR titled `Revert "..." (#N)`; a timeout counts as red. | Fail-then-pass: a test that a second job cannot merge while a release is open fails before the change and passes after; the stand-in records one `pr create` with the `human-merge` label. |
| 4 | RM-071 | `deploy` block validation, `proc.deploy_problem`, central `deploy_limits`, `factory check` row (including token scopes). Reads only. | `factory/bin/proc.py`, `factory/bin/setup.py`, `reference/config.md`, `factory/test_deploy_config.py` | `production` kind, unknown keys, out-of-range values and values looser than central limits are refused and named; no block is valid; `test_config_doc.py` passes. | `test_deploy_config.py`: one case per refusal; the valid example in §4.2 passes. |
| 5 | RM-016 | `github-actions` adapter: `deploy`, `status`, `current`, `rollback`, strict parsing, `AdapterError`. Not wired. | `factory/bin/adapter_github.py`, `factory/test_adapter_github.py` | Finds its run by exact release id; two matches, none, a malformed sha or an oversized reply raise `AdapterError`; non-`success` conclusions are `failure`. | Stand-in `gh` replies for each case. |
| 6 | RM-071 | `prober` service: `deploy/prober.py`, compose service and volume, allow list folder, a `verify.py` check that it holds no token and cannot reach `inside`. | `deploy/prober.py`, `deploy/compose.yaml`, `deploy/verify.py`, `deploy/allow/health/.gitkeep`, `factory/test_prober.py` | Refuses unlisted hosts, private addresses, non-HTTPS and extra fields; never returns body bytes; follows no redirect. | `test_prober.py` against a local TLS test server with a test CA; the docker check runs where Docker is available, as `test_launcher_docker.py` does. |
| 7 | RM-071 | Deploy and verify: `deploying-<env>`, `verifying-<env>`, `healthy`, `known-good.json`, deadlines, `baseline` command, evidence entries. | `factory/bin/release`, `factory/bin/evidence.py` (entry kind only), `factory/test_release.py` | With enabled + rehearsal stub, a green merge deploys, verifies by consecutive passes and becomes known-good; no known-good refuses the deploy; a sha mismatch fails. | Stand-in adapter and prober; the release ends `healthy` and `known-good.json` names it. |
| 8 | RM-071 | Automatic rollback: `rolling-back`, `rolled-back`, `rollback-failed`, operator-only hold, stop row, `run` halts; `rollback`, `hold`, `clear-hold`, `abandon` commands. | `factory/bin/release`, `factory/bin/run`, `factory/test_release_rollback.py` | Unhealthy staging rolls back to known-good and opens a revert PR; a failed rollback halts the run and only `clear-hold` clears it; no automatic retry. | Fail-then-pass: an unhealthy stand-in deploy must end with `current` reporting the known-good sha; a failing rollback stand-in must end `rollback-failed` and the next `factory run` must exit before any job. |
| 9 | RM-071, RM-016 | Rehearsal and gating: `rehearse <env>`, `rehearsals.jsonl`, `config_digest`, `enabled` gated on a fresh matching rehearsal; canary ordering; dashboard DEPLOY column from `releases.jsonl`. | `factory/bin/release`, `factory/dashboard.html`, `factory/test_release_rehearsal.py` | `enabled` without a rehearsal deploys nothing; a passing rehearsal enables it; editing the block disables it again; canary deploys only after staging is healthy. | `test_release_rehearsal.py` with stand-ins; the Phase 4 exit evidence is one real issue on a real project reaching `healthy` with an `ok` rehearsal row, recorded on the slice 9 PR. |

Slices 1–3 deliver `RM-062`'s CI watch on their own and are useful without any deploy target. Slices 4–9 need open question 8 (a real staging target) answered before slice 9's real-project evidence.

## 8. Open questions for the operator

1. **A `script` adapter.** Projects without GitHub Actions deploys would need an operator script run by a separate `deployer` service holding deploy credentials, on its own network with its own allow list. Build it in Phase 4, or only `github-actions` until a project needs more?
2. **Who runs rehearsals.** Operator-only (`factory release <p> rehearse`), or may `factory run` re-rehearse automatically when the last one is about to expire, inside a schedule window?
3. **One release in flight.** Holding every merge until the previous one is watched (and deployed) is the safest choice and the slowest. Accept it for Phase 4?
4. **Hand merges.** Should a PR the operator merged by hand open a watched release too (current design), or only factory merges?
5. **Revert PR merge.** Always `human-merge` (current design), or may a revert merge unattended under `merge.mode: "unattended"` once a project has earned L3?
6. **Canary analysis.** Is probe-based health enough for the Phase 4 exit, or should a canary compare error rate or latency against the known-good release (which needs a metrics source and a new adapter function)?
7. **Token scope.** The `github-actions` adapter needs Actions: write and Deployments: read on the project's `GH_TOKEN`. Acceptable, or should deploy dispatch use a second, deploy-only token held by `control`?
8. **First real target.** Build plan open question 6: which project has a staging (and optionally canary) target with a scriptable, verifiable rollback, and a deploy workflow that can set `run-name` with the release id and a deployment `payload.digest`?
9. **Staging on the local Docker host.** The prober refuses private addresses. If staging runs on the same machine, should the allow list support an explicit private-address opt-in per host, set centrally by the operator?
