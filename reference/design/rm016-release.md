# Release engineering, staging/canary deploy and post-merge watch — design

**Status:** proposed, not approved. Docs only: nothing in this file is built.
**Build plan:** `RM-016` (R4.1, release engineering: CI/CD adapters, staging/canary health checks, rehearsed rollback), `RM-071` (F6, staging/canary deploy step with post-deploy health check and rehearsed automatic rollback) and `RM-062` (A5, post-merge watch on base-branch CI and deploy health, with automatic revert on failure). All three are Phase 4 and `Planned` in the [Feature register](../build-plan.md#feature-register).
**Phase 4 exit criterion this serves:** "One issue reaches a healthy staging/canary deploy with a rehearsed automatic rollback recorded" ([5-Phase Roadmap](../build-plan.md#5-phase-roadmap--authoritative-sequence)). The L3 autonomy level also needs "1 rehearsed rollback (`RM-071`)".

## 1. Problem and goals

Today a factory job ends at `merged`. Nothing watches what happens after the merge: whether the base branch's CI passes on the merge commit, whether the change deploys, and whether the deployed software is healthy. The reference architecture ([§2.6](../software-factory-reference-architecture.md)) says "every deploy keeps the previous release" and that a failed post-deploy health check rolls back automatically. None of that exists.

Goals, in order:

1. **Post-merge watch (`RM-062`).** Watch the base branch's CI on every new commit that lands on base, whoever merged it. If it goes red, hold every further **factory** merge for the project and open a revert PR for that commit. The hold does not stop a person merging in GitHub; open question 4 asks whether to add a failing commit status on base so it does.
2. **Staging deploy with health checks (`RM-071`).** For a project that has a deploy target configured and enabled, deploy each watched commit to staging, check its health against operator-set checks, and record the result.
3. **Automatic rollback to the last known-good release.** When a staging or canary deploy fails its health checks, roll the environment back to the last release that passed, without waiting for a person, and hold further factory merges.
4. **Rehearsed rollback.** Automatic deploy does nothing until a rollback has been rehearsed on that environment, with the current deploy config, and passed. No intermediate build state deploys without it (§7).
5. **CI/CD adapters (`RM-016`).** Deploy through the project's own CI/CD, behind one small contract, so HSF does not own build pipelines and does not hold deploy credentials in its first adapter.
6. **Evidence.** Every release, health result, rollback and rehearsal is recorded on disk, append-only, and in a signed evidence bundle (`RM-091`).

## 2. Non-goals

- **Production deploys.** No deploy to production, attended or not, before the Phase 5 evidence gates (`RM-021`). The build plan's decision 5 says so. The config refuses an environment of kind `production`, refuses an environment *name* that looks like production, and accepts only names on a central operator allow list (§4.2).
- **A webhook server.** CONTEXT.md lists it under "Not building". Everything here polls, from `factory run` and `factory loop`.
- **Owning build pipelines.** HSF triggers and reads the project's CI/CD; it does not build images or hold registry credentials.
- **Merging revert PRs.** A revert PR is outside the job pipeline: it has no job, no issue and no review stage, so the factory never merges it. Only a person merges it. See §4.6 "Revert PR" and open question 5.
- **Incident handling from monitoring alerts.** That is `RM-095` and `RM-073`. This design only produces the deploy health signal they will consume.
- **Remote rollback from Telegram or the console.** That is `RM-096`. This design defines the command it would call.
- **Metrics-based canary analysis** (error-rate or latency comparison between canary and baseline). Health here is a set of probes with fixed pass rules. See open question 6.
- **Changing job state after `merged`.** `merged` is terminal in `factory/bin/job` (`TERMINAL = {"merged", "rejected"}`) and stays terminal. Release state lives in its own files.

## 3. What exists today

Everything below is on `sprint/weekend` at the time of writing. File and function names are real; behaviour described here is what the code does.

### Merge path

- `factory/bin/job` `cmd_merge` takes `jobs/merge.lock` with `proc.lock` (one merge at a time per project, `RM-009`) and calls `merge_alone`.
- `merge_alone` syncs the branch with `origin/<base>`, runs `gate --merge`, checks that the gated commit is the branch head, pushes, waits for PR CI (`wait_for_ci`), re-checks always-stop rules and the base, then calls `merge_when_allowed`, which runs `gh pr merge --match-head-commit <sha>` and retries for about 5 minutes (`tries=10, pause=30`). Nothing is re-checked between those retries; a `# ponytail:` comment says so. On success the job advances to `merged` and the branch is deleted.
- `held_by_red_base(job)` is called before the merge and again after the CI wait. It calls `base_red()`, which reads the check runs and commit statuses of the base branch's newest commit through `gh api`. `base_red()` is **not a pure read**: it writes the failing check names to the global `jobs/red-base.json` (`RED_BASE`), deletes that file when the tip is green, and prints `line stopped` / `line still stopped` / `line cleared`. Its only rule is "a recorded red stays red until every check has passed": with nothing recorded it returns `[]` (green) even while checks are pending and even when the commit has no checks at all. When GitHub cannot be read, the recorded state stands.
- When `held_by_red_base` holds, it prints `<job>: <base> is red (...), so nothing merges until it is green` (`NO_MERGE`). `factory/bin/run` raises `Wait` only by matching that text in the job's output, so any new hold must print it too.
- `factory/bin/run` loops over issues inside `main()`'s `try/except Halt`; after a job reaches `merged` it calls `waiting(only)` because the base moved. `Halt` ends the run; `Wait` leaves a job where it is.
- In the default supervised mode (template `unattended_merge: false`, CONTEXT hard rule 7), an approved job goes to `needs-human`; the operator merges in GitHub, and `cmd_queue`/`sync` then move the job `needs-human -> merged`. So most merges are not `merging -> merged` rows, and some commits on base (hand-merged PRs, direct pushes) have no job at all.
- `job line` (`cmd_line`) recounts `red-base.json` and `stopped-checks.json`. Every `stopped-checks.json` key not prefixed `proc.POLICY_STOP` is recounted through `failing_prs()` and cleared when it matches no failing PR. `save_stopped` is an atomic but unlocked read-modify-write.

### Records and evidence

- `log_event` appends one row per stage change to `jobs/events.jsonl`, under `jobs/events.lock`, with `policy_id` (`current_policy()`, the recorded config snapshot) and `hsf` (`proc.hsf()`, the build identity from `RM-108`).
- `factory/bin/evidence.py` (`RM-091`, first slice) has `write(home, folder, entries)` and `verify(home, bundle)`. `write` re-chains and re-signs a whole bundle from a full entry list, signed with HMAC-SHA256 using `$FACTORY_HOME/evidence.key`, which is outside `work/` and so never mounted into a job container. There is no append and no kind whitelist. `job.write_evidence` rebuilds the job bundle from scratch each time. Its docstring notes that under `runner=local` agent stages are host processes that could read the key.
- `factory/bin/grade` (`RM-063`, first slice) grades factory merges 14 days on and counts a merged PR titled `Revert...` that cites the merge as `reverted`. A revert PR from this design is titled that way on purpose, so grading counts it with no change.
- `factory config history` and `factory config rollback <rev>` roll back *policy config*, not deployments. This design uses the word `release` for deployments to keep the two apart.

### Config and controls

- `factory/config.json` is the project template. It has `unattended_merge: false`, `merge_method: merge`, and `protected_paths`, which include `.github/workflows/*` and `factory/bin/*` but not `.github/actions/*`. A branch touching a protected path fails the gate.
- `proc.profile_problem` validates the run-profile blocks (`schedule`, `tests`, `merge`, `pr`), refuses unknown keys and out-of-range values, and only allows values that tighten. `proc.unattended_merge` is the single answer to "may this job merge without a person".
- `proc.runner()` returns `local` when the central `runner` key is missing. Under `local`, agent stages are host processes with the operator's file access: they could write `projects/<p>/config.json` and anything in `work/<p>/`.
- [factory-multi-project-architecture.md](../factory-multi-project-architecture.md) lists a `deploy` config key as "planned, added later in the build plan (F6)". Nothing reads one today.

### Containers and credentials

From `deploy/compose.yaml` and [deploy/README.md](../../deploy/README.md):

| Service | Holds | Network |
|---|---|---|
| `control` | `GH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` (passed in for `runner=local` inside `control`), the factory home, job records, the evidence key | `inside` (no route out) through `egress` (control list: GitHub and the model service) |
| `launcher` | the Docker socket | none; a Unix socket shared only with `control` |
| `egress` / `egress-jobs` | nothing | CONNECT proxies with `deploy/allow` lists; only these mount `./allow` |
| `egress-model` | `CLAUDE_CODE_OAUTH_TOKEN` | `model` network, agent stages only |
| job containers | nothing real | `software-factory-jobs`; agent stages also `software-factory-model` |

The launcher accepts exactly the fields `project, job, role, command, env` and a fixed role list. No role deploys anything, and this design adds none.

### What does not exist

No deploy config, no adapter, no release records, no health probe, no known-good record, no rollback, no rehearsal, no post-merge watch of a given commit, no read-only check reader, and no revert PR.

## 4. Design

### 4.1 Overview

A new engine script, `factory/bin/release`, is the only writer of release state, in the same way `factory/bin/job` is the only writer of job state. It runs inside `control`, is started by `factory run` on every run before any job, and holds `work/<project>/releases/release.lock` (via `proc.lock`) for each command so one release moves at a time per project. (`run` already has a budget helper named `release`; the script is called through `script("release", ...)`, so the names do not clash.)

```
new first-parent commit on origin/<base> ──► release step reconciles ──► release open <sha>
                              │
                              ▼
                        watching-ci  ── required checks red / not-green / timeout ──► ci-red ──► revert PR + hold
                              │ green
                              ▼   (no deploy block, or not enabled+rehearsed: stop here as `watched`)
                        deploying-staging ──► verifying-staging ── unhealthy / deadline ──► rolling-back
                              │ healthy                                                         │
                              ▼   (no canary env: `healthy`)                                    ▼
                        deploying-canary ──► verifying-canary ── unhealthy / deadline ──► rolling-back
                              │ healthy                                                  │          │
                              ▼                                                          ▼          ▼
                           healthy  (becomes known-good)                          rolled-back  rollback-failed
                                                                                  + revert PR   + operator-only hold
```

Three new pieces:

1. **`factory/bin/release`**: the release state machine, the post-merge watch and the rollback logic, in `control`.
2. **A deploy adapter** behind a fixed contract (§4.4). The first adapter, `github-actions`, triggers the project's own deploy workflow and reads GitHub Deployments, so HSF holds no deploy credential.
3. **`prober`**: a new compose service that runs health probes. It holds no credential and returns only pass/fail facts, never response bodies.

### 4.2 Config: the `watch` and `deploy` blocks

A project's `config.json` in `$FACTORY_HOME/projects/<project>/` may have a `watch` block and a `deploy` block. The template has neither. They are validated by a new `proc.deploy_problem`, called wherever `proc.profile_problem` is called today (onboarding, every run, the readiness checklist), with the same behaviour: an unknown key, a wrong type or an out-of-range value refuses the run and names the setting as `watch.<key>` or `deploy.<key>`.

```json
"watch": {
  "required_checks": ["test (ubuntu-latest)", "test (windows-latest)"],
  "ci_minutes": 60
},
"deploy": {
  "enabled": false,
  "adapter": "github-actions",
  "workflow": "deploy.yml",
  "protected_scripts": ["scripts/deploy.sh"],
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
  "rehearsal_max_age_days": 30
}
```

**`watch`.** The post-merge watch needs the base branch's CI to run on push. Many projects run CI only on `pull_request`, so a merge commit would never get checks. The watch therefore names the checks it waits for, and is off without them.

| Key | Rule |
|---|---|
| `required_checks` | Non-empty list of 1 to 20 check names (check-run names or commit-status contexts), each 1–100 characters. Without a `watch` block the watch is off: no release opens, and `factory check` shows `post-merge watch off: name the base branch's push-triggered checks in watch.required_checks`. |
| `ci_minutes` | 10 to 240: how long the watch waits for every required check to complete before it counts as red (`ci-timeout`). |

`factory check` also warns when the newest commit on `origin/<base>` has none of the `required_checks` (likely CI that does not run on push).

**`deploy`.** A `deploy` block needs a valid `watch` block; deploy without the watch is refused.

| Key | Rule |
|---|---|
| `enabled` | JSON boolean. Default and template: absent, which is `false`. Refused as `true` unless the central `runner` is `docker` (under `local`, agent stages are host processes that could rewrite this file, `known-good.json` and `hold.json`). Refused as `true` with reason `not built` until the rehearsal gate (§7 slice 19) lands. Once built, `true` takes effect only when a passing rehearsal exists for every environment (§4.7). A person edits it; it lives in the factory home, which no job container mounts. |
| `adapter` | `"github-actions"`. `"script"` is refused as not built (open question 1). |
| `workflow` | For `github-actions`: a workflow file name, matched by `^[A-Za-z0-9._-]+\.ya?ml$`. The file sits under `.github/workflows/`, which is in `protected_paths`. |
| `protected_scripts` | Optional list of up to 20 repo paths (no `..`, no leading `/`) that the deploy workflow runs. Each must be listed in the project's `protected_paths`, or the block is refused. Their blob shas join `config_digest` (§4.7). |
| `environments` | 1 or 2 entries, in deploy order. `kind` is `"staging"` or `"canary"`; `"production"` and anything else are refused. At most one of each kind, and `staging` first. `name` is the GitHub environment name, `^[a-z0-9-]{1,40}$`, and is refused when it contains `prod`, `production` or `live` as a `-`-separated word or prefix (`prod`, `production-eu`, `live`, `prod2`). It must also appear in the central `deploy_environments` allow list for the project (below). |
| `environments[].health` | 1 to 5 keys of `health`. |
| `environments[].deadline_minutes` | 5 to 120. No healthy result by then counts as unhealthy. |
| `health.<key>.url` | `https://` only, port 443 only (explicit `:443` or none), no userinfo, no query string, no fragment. The host must be on `deploy/allow/health/<project>.txt`; that folder is mounted read-only into `control` as well as `prober` so validation fails at config time, and the prober checks again at probe time (§4.5). |
| `health.<key>.status` | An integer 200–399. |
| `health.<key>.contains` | Optional string up to 64 characters that the body must contain. The prober reports only whether it matched. |
| `health.<key>.max_ms` | 100 to 30000. |
| `health.<key>.passes` | 1 to 20 consecutive passing probes needed. |
| `health.<key>.every_seconds` | 10 to 300. |
| `rehearsal_max_age_days` | 1 to 90. |

**Central controls.** The central `$FACTORY_HOME/config.json`, edited only by the operator, may hold:

- `deploy_environments`: `{"<project>": ["staging", "canary"]}`. An environment name not listed for the project is refused. No entry means no project may deploy.
- `deploy_limits`, tighten-only. Each limit has a stated direction; a project value on the loose side is refused and named, as the container limits and quota thresholds already do:

| Limit | Direction: the project value must be | Default when absent |
|---|---|---|
| `min_passes` | `passes` ≥ it | 3 |
| `min_observation_seconds` | `passes × every_seconds` ≥ it, per check | 60 |
| `max_every_seconds` | `every_seconds` ≤ it | 60 |
| `max_max_ms` | `max_ms` ≤ it | 5000 |
| `max_deadline_minutes` | `deadline_minutes` ≤ it | 60 |
| `max_rehearsal_age_days` | `rehearsal_max_age_days` ≤ it | 30 |
| `max_ci_minutes` | `watch.ci_minutes` ≤ it | 120 |

So `every_seconds: 300` with `passes: 1` is refused twice (above `max_every_seconds`, below `min_passes`).

**GitHub-side checks in `factory check`** for a project with a `deploy` block: the token scopes the adapter needs (§5); that the repository has a GitHub environment named `production` (or any environment not in `deploy_environments`) only with **required reviewers** set, so a dispatch from HSF, or anyone holding the token, cannot reach it without a person; and that every name in `deploy_environments` exists. A failing row refuses `enabled: true`.

### 4.3 State files

All under `$FACTORY_HOME/work/<project>/releases/`, written only by `factory/bin/release`. Each JSON file is written atomically (a temporary file in the same folder, then a rename), as `save_stopped` and `base_red` do today. JSONL files are appended under a lock.

**`releases/<release-id>/release.json`**: one release. `<release-id>` is `<UTC yyyymmddHHMMSS>-<merge_sha[:12]>`. A release is keyed by its merge sha: `release open <sha>` for a sha that already has a release returns that release and writes nothing, so opening is idempotent.

```json
{
  "schema_version": 1,
  "id": "20261206021500-0123456789ab",
  "kind": "release",
  "merge_sha": "<40 hex>",
  "pr": 123,
  "job": "004-dark-mode",
  "base": "main",
  "state": "verifying-staging",
  "env": "staging",
  "dispatched_at": "2026-12-06T02:16:02Z",
  "artifact": {"sha": "<40 hex>", "digest": "sha256:<64 hex> or null", "run_id": 456},
  "previous": {"staging": "<release-id of known-good, or null>"},
  "deadline": "2026-12-06T02:30:00Z",
  "health": {"home": {"passes": 2, "last": {"ok": true, "status": 200, "ms": 340, "matched": true, "at": "..."}}},
  "infra_since": null,
  "revert_pr": null,
  "reason": null,
  "policy_id": "<current policy id>",
  "hsf": "0.x.y+abc1234",
  "opened": "...", "updated": "..."
}
```

`pr` and `job` are looked up from the sha (`gh api repos/{owner}/{repo}/commits/<sha>/pulls`, then the job whose `pr` matches) and may be `null` for a direct push or a PR with no job. `kind` is `release` or `rehearsal` (§4.7).

**`releases/cursor.json`**: `{"sha": "<40 hex>", "at": "..."}`, the newest first-parent commit on `origin/<base>` that has a release. Written only after the release for that sha is on disk. When the watch is first turned on, the operator's `factory release <project> start` sets it to the current tip; nothing older is watched.

**States and transitions** (enforced by a `TRANSITIONS` table, as in `job`; anything else is refused):

| From | To |
|---|---|
| `watching-ci` | `watched` (green, and no deploy or deploy not enabled and rehearsed), `deploying-staging`, `ci-red`, `superseded` (a newer commit's watch went green first; §4.6) |
| `deploying-<env>` | `verifying-<env>`, `rolling-back`, `abandoned` (adapter refused before anything started) |
| `verifying-staging` | `deploying-canary`, `healthy`, `rolling-back` |
| `verifying-canary` | `healthy`, `rolling-back` |
| `rolling-back` | `rolled-back`, `rollback-failed` |
| `ci-red` | `reverted` (the revert PR merged), `abandoned` (operator) |

Terminal: `watched`, `superseded`, `healthy`, `rolled-back`, `rollback-failed`, `reverted`, `abandoned`. `rolled-back` and `rollback-failed` still have a revert PR open against them; the release stays terminal and the hold (below) tracks the revert.

**`releases/known-good.json`**: per environment, the last release that reached `healthy` and its artifact.

```json
{"staging": {"release": "<id>", "sha": "<40 hex>", "digest": "sha256:... or null", "at": "..."},
 "canary":  {"release": "<id>", "sha": "<40 hex>", "digest": null, "at": "..."}}
```

Only a transition to `healthy`, or the operator's `factory release <project> baseline <env>` (§6), writes an entry. A rollback reads it and never writes it.

**`releases/hold.json`**: present while factory merges are held because of a release. `{"release": "<id>", "why": "ci-red | rolled-back | rollback-failed | open-failed | infra", "at": "...", "revert_pr": 124}`. `rollback-failed`, `open-failed` and an infra hold past its deadline also set `"operator_only": true`. This file is the only record of a release stop; `release` never writes `stopped-checks.json`, so `job line`'s recount cannot clear it (§4.6).

**`releases/releases.jsonl`**: one row per release transition, never rewritten: `at, release, kind, job, pr, from, to, env, merge_sha, artifact, reason, policy_id, hsf`. This is what the dashboard and the weekly report read.

**`releases/rehearsals.jsonl`**: one row per finished rehearsal (§4.7): `at, env, ok, config_digest, release, from_sha, to_sha, rolled_back_to, checks, reason, hsf`.

**Evidence.** `evidence.py` today has only a whole-bundle `write`. This design adds `evidence.append(home, folder, entry)`, which takes a per-bundle lock (`<folder>/evidence.lock`), loads the bundle, verifies it (refusing to extend a bundle that fails verification), appends one entry, re-chains and re-signs. `job.write_evidence` changes to keep every existing entry whose kind is not one it produces, and to refuse a rewrite after `merged` except through `append`. Each release transition with a job appends an entry of kind `release` to that job's bundle. Every release transition and every rehearsal also appends to a project-level bundle, `releases/evidence-bundle.json`, so a commit with no job is still covered. `factory release <project> evidence verify` verifies the project bundle, since `factory evidence verify <job>` cannot reach it.

### 4.4 Adapter contract

An adapter is a Python module in `factory/bin/` (standard library only, per AGENTS.md) that `release` imports. It has four functions; each returns a plain dict or raises `AdapterError` with a reason. No adapter call is retried by the adapter itself; `release` decides. Every `gh` call the adapter makes has a subprocess timeout (60 seconds); a timeout is an `AdapterError("timeout")`, which `release` treats as "cannot read" (stay put, merges held), never as a result.

| Function | Meaning | Must be |
|---|---|---|
| `deploy(env, sha, release_id, dispatched_at) -> {"run_id" or None}` | Start deploying commit `sha` to `env`. | Called only after `release` has written `dispatched_at` to `release.json`. |
| `status(env, release_id, dispatched_at) -> {"state": "pending" or "running" or "success" or "failure", "run_id", "sha", "digest" or None}` | Where that deploy is. `pending` means no run is listed yet. | Read-only. |
| `current(env) -> {"sha", "digest" or None, "at"}` | What is deployed in `env` now, from the platform, not from HSF's records. | Read-only. |
| `rollback(env, sha, release_id, dispatched_at) -> {"run_id" or None}` | Deploy the known-good `sha` to `env`. | The same as `deploy`, tagged as a rollback. |

**Finding the run.** A dispatched run takes seconds to appear and `gh run list` returns 20 runs by default. So:

- `release` writes `dispatched_at` (UTC, rounded down to the second, minus 60 seconds for clock skew) into `release.json` **before** calling `deploy`.
- `status` lists `gh run list --workflow <workflow> --event workflow_dispatch --created ">=<dispatched_at>" --limit 200 --json databaseId,displayTitle,status,conclusion,headSha,createdAt` and matches the exact release id in the title.
- No match is `pending`. `release` keeps a `pending` deploy where it is until a grace period of 5 minutes after `dispatched_at`. Only after the grace period with still no match may `release` dispatch once more, with a new `dispatched_at`; a second grace period with no run is a failed deploy.
- Two matches for one release id are an `AdapterError("duplicate")`: the release goes to an operator-only hold without a rollback, because HSF cannot tell which run did what.
- After a `control` restart, a release in `deploying-<env>` or `rolling-back` calls `status` first and dispatches only under the grace-period rule above, so a crash cannot produce a second run.

**`github-actions` adapter** (`factory/bin/adapter_github.py`). All calls go through `gh` in `control`, which already does every GitHub call:

- `deploy` and `rollback`: `gh workflow run <workflow> --ref <base> -f sha=<sha> -f environment=<env> -f release_id=<id> -f action=deploy|rollback`. The project's workflow must set `run-name` to include the release id.
- `status`: the matched run's `status` and `conclusion`. `success` only when `conclusion == "success"`. `cancelled`, `timed_out`, `failure`, `action_required`, `startup_failure`, `stale` and anything unknown are `failure`.
- `current`: the GitHub Deployments API, `gh api repos/{owner}/{repo}/deployments?environment=<env>&per_page=1`, then that deployment's newest status. `sha` is the deployment's `sha` and counts only when its newest status is `success`. Otherwise `current` raises `AdapterError`.
- `digest`: read from the deployment's `payload.digest` when the workflow sets it; `null` otherwise. When a digest is present on the known-good record, a rollback is verified by digest as well as sha.

**Workflow shape (a precondition, checked by the operator; open question 8).** The workflow checks out `sha`, which is agent-written code. A job that holds the GitHub environment's deploy secrets must not run any of that code, or the code can read the secrets. The workflow must:

1. build in a job with **no** environment and no deploy secrets, producing an artifact (image digest or uploaded artifact);
2. deploy that artifact in a job bound to the GitHub environment that runs no repo code: no checkout of `sha`, no repo scripts, no `Makefile`, no `Dockerfile` build, no local composite actions (`uses: ./...`); only pinned third-party actions or inline steps in the workflow file itself.

`.github/actions/*` and every `deploy.protected_scripts` path must be in `protected_paths`, and their blob shas are part of `config_digest` (§4.7), so a change to any of them turns automatic deploy off until the next rehearsal.

The workflow and its credentials belong to the project: deploy secrets live in the project's GitHub environment, where GitHub's own environment protection rules (required reviewers, branch rules) also apply. HSF never sees them.

**Untrusted adapter output.** Run titles, deployment payloads and conclusions come from the project's CI, which runs code that agents wrote. `release` parses only the fields named above, each by type and pattern (a 40-hex sha, `sha256:` plus 64 hex, an integer run id), caps any read at 64 KB, and treats anything else as an `AdapterError`. No adapter output is shown to a model.

### 4.5 Health probes: the `prober` service

A new compose service, `prober`, runs `deploy/prober.py` from the same image with the same `x-locked` settings (user 10001, read-only root, no capabilities, `no-new-privileges`).

- **Credentials:** none. No `GH_TOKEN`, no model token, no Docker socket, no factory home.
- **Network:** `outside` only, plus a Unix socket in a new `prober` volume that only `control` shares (the launcher's pattern). It is not on `inside`, `jobs` or `model`.
- **Request** from `control`, one JSON line, exactly these fields: `{"project", "url", "status", "contains", "max_ms"}`. Any other field, a project that is not a plain folder name, or a URL that is not `https://` on port 443 refuses the request.
- **Allow list:** the URL's host must be on `deploy/allow/health/<project>.txt` (mounted read-only into `prober` and `control`, one host per line, `proxy.py`'s format). The host is resolved once, and private, loopback and link-local addresses are refused, as `proxy.py`'s model mode does. TLS is verified.
- **What it does:** one `GET`, no cookies, no auth headers, no redirects followed (a 3xx is reported as its status), a body read capped at 256 KB, a total timeout of `max_ms`.
- **Response:** `{"ok", "status", "ms", "matched", "error"}`: `ok` is true only when the status equals `status`, the time is within `max_ms` and, when `contains` is set, the capped body contains it. `error` is one of a fixed set of codes. Target errors: `dns`, `refused-address`, `tls`, `connect`, `timeout`, `not-allowed`. Prober errors: `internal` (the prober itself failed). The body never leaves the prober.

**Attribution.** Only target results count toward health: an HTTP status, a time, a `contains` match, or a target error. Prober transport failures are HSF's own infrastructure, not the app:

- `control` cannot reach the socket, the socket is missing, the call times out (`max_ms` + 5 seconds), the reply is not one JSON line of the fixed shape, or `error == "internal"`: an **infra** result.
- An infra result does not reset or advance any pass count, does not count toward the deadline, and never starts a rollback. The release stays where it is, `release.json` records `infra_since`, and merges stay held (the release is non-terminal). If infra results persist for 30 minutes, `release` writes an operator-only hold with `why: "infra"` and every run halts until the operator clears it.

`release` asks the prober every `every_seconds` while an environment is in `verifying-<env>`, counts consecutive passes per check, and moves on when every check of that environment has reached `passes`. A failed target probe resets that check's count; it does not by itself roll back. The deadline does: an environment whose checks have not all passed by `deadline` (extended by any time spent in infra results) is unhealthy. A probe refused for configuration (`not-allowed`) is unhealthy at once, because waiting cannot fix it.

### 4.6 Control flow

**Each run: `release step`.** Inside `run`'s `main()`, before the job loop and inside the same `try`, `run` calls `release step`. If it exits non-zero, `run` prints its output and exits 1 (`sys.exit(1)`) before any job: no job runs over a release the engine cannot read. `release step` takes `release.lock` and, in order:

1. **Halts on an operator hold.** If `hold.json` has `operator_only`, it prints the hold and exits 1. Every run halts while that is true, not only the run that wrote it.
2. **Reconciles.** With a `watch` block present, it lists the first-parent commits of `origin/<base>` after `cursor.json`'s sha (`git rev-list --first-parent --reverse <cursor>..origin/<base>`, after the fetch `run` already does). For each, oldest first, it calls `release open <sha>` (idempotent by sha) and only then moves the cursor. A commit that is not a descendant of the cursor (a force-push on base) is an `open-failed` operator-only hold.
3. **Advances** every non-terminal release by at most one action each, oldest first, then returns. It never sleeps inside a step for more than one probe interval; long waits span runs, which the loop starts every few minutes.

Every `gh`, `git`, adapter and prober call in `release` has a timeout (60 seconds for `gh` and `git`, the adapter's own, `max_ms` + 5 seconds for the prober). A timeout counts as "cannot read".

**Opening a release.** The trigger is a new first-parent commit on base, whatever produced it: a factory merge (`merging -> merged`), an operator merge of a `needs-human` job (`needs-human -> merged` by `sync`), a hand-merged PR with no job, or a direct push. `release open <sha>` takes a 40-hex sha on `origin/<base>`, looks up its PR and job (either may be `null`), and writes `release.json` in `watching-ci`. `run` also calls `release step` once more right after a job reaches `merged`, before `waiting(only)`, so a factory merge is opened in the same run; that call is an optimisation, not the guarantee.

If an open fails (GitHub unreadable for the PR lookup is not a failure: `pr` is left `null` and filled in later; a write error or a sha not on base is), `release` writes an `open-failed` operator-only hold if it can and exits 1, so `run` exits 1. If it cannot even write the hold, the cursor has not moved, and the merge gate below still holds every factory merge, because a commit on base with no release is itself a hold.

If the run dies, is killed, hits the stop file or `Halt` between a merge and its open, nothing is lost: the next run's `release step` reconciles before any job.

**Post-merge CI watch (`watching-ci`).** Slice 1 adds a read-only function to `job`, `commit_checks(sha) -> (red, pending, missing)`, that reads the check runs and commit statuses of one commit with the same `gh api` calls `base_red()` makes, paginated, and **never reads or writes `RED_BASE` and prints nothing**. `base_red()` is rewritten as `commit_checks(tip)` plus its existing recording rule; only the base-tip path writes `RED_BASE`. Outcomes for a release, judged on `watch.required_checks`:

- every required check present and completed with conclusion `success`: green;
- any required check completed with a not-green conclusion: red. Not green is everything except `success`, `neutral` and `skipped`, and for a required check also `neutral` and `skipped`. `failure`, `timed_out`, `error`, `cancelled`, `startup_failure`, `action_required` and `stale` are all not green;
- a required check missing or still pending: not green yet; keep watching;
- not green by `opened + ci_minutes`: red, with reason `ci-timeout`;
- GitHub cannot be read: stay in `watching-ci`; the hold (below) is in force for an open watch.

A commit with no checks at all is therefore never green; it times out to red. `cancelled` (common under `cancel-in-progress` concurrency when a newer base commit lands) is red; open question 3 covers re-runs.

**Several commits at once.** When the operator merges several PRs between runs, each commit gets its own release and watch. Watches are judged independently. Deploy starts only for the newest commit whose watch is green and whose older releases are all terminal; an older commit still in `watching-ci` when a newer one goes green and deploys ends `superseded` with no deploy. Any red commit still opens its own revert PR and hold.

**Holding merges.** `job` gets `held_by_release(job)` beside `held_by_red_base`. It returns true while `releases/hold.json` exists, any release is non-terminal, or `origin/<base>`'s tip is not the cursor (a commit on base with no release yet). When it holds it prints `<job>: release <id> is <state>, so nothing merges until it is green`, using `NO_MERGE`, because `run` raises `Wait` only by matching that text. It is called at the same two points as `held_by_red_base` and, new, inside `merge_when_allowed` right before **each** `gh pr merge` attempt, together with `held_by_red_base`; a hold that appears during the retries stops the next attempt. A held job stays in `merging` and `run` raises `Wait`.

This holds **factory** merges only. A person can still merge in GitHub; such a commit is reconciled and watched on the next run, and the hold then covers it too. Open question 4 asks whether `release` should also post a failing commit status on base (needs `Statuses: write`) so branch protection blocks human merges while held.

One release in flight at a time means each deploy and each revert is about one commit. This is slower than letting merges stack; open question 3 asks whether the operator wants that trade.

**CI red.** `release` writes `hold.json` (`why: "ci-red"`) and opens a revert PR (below). The release stays in `ci-red` until the revert PR merges (`reverted`, the hold is removed) or the operator abandons it.

**Deploy and verify.** For each environment in order, staging then canary (canary only after staging is `healthy` in the same release): write `dispatched_at` → `adapter.deploy` → `deploying-<env>` → poll `adapter.status` under the grace-period rule (§4.4) → on `success`, check that `status.sha == merge_sha` (and digest, when the record has one) → `verifying-<env>` → probes as in §4.5 → next environment or `healthy`. On `healthy`, `known-good.json` is updated for every environment of the release, and the release closes. Any `failure`, sha mismatch or deadline sends the release to `rolling-back` for the environment that failed. A deploy that has not finished by the environment's deadline is a failure.

**Rollback (`rolling-back`).** `release` reads `known-good.json` for the failed environment and calls `adapter.rollback(env, known_good.sha, release_id, dispatched_at)`, then polls `status`, then `adapter.current(env)` must report the known-good sha (and digest, when recorded), then the environment's health checks must pass again within its deadline. All of that is `rolled-back`; anything else is `rollback-failed`. Infra results during the rollback's health check follow §4.5 (they hold, they do not fail the rollback). An earlier environment that was already deployed and healthy in the same release (staging when canary fails) is rolled back too, staging last. A rollback is attempted once per environment per release; there is no automatic retry.

After `rolled-back`, `release` writes `hold.json` (`why: "rolled-back"`) and opens a revert PR for the commit, so the base branch no longer contains what failed. The hold lifts when the revert PR merges.

After `rollback-failed`, `release` writes `hold.json` with `operator_only: true` and exits 1 from `release step`. Every later run exits 1 at step 1 until the operator runs `clear-hold` (§6). The stop lives only in `hold.json`; `job line` reads it and shows it (read-only) beside `red-base.json` and `stopped-checks.json`, and its recount never touches it.

**Revert PR.** Revert PRs are outside the job pipeline: they have no job and no issue, go through no review stage, and **only a person merges them**. The factory never merges them because it merges only jobs; the `human-merge` label on them is for display, since `always_stop()` reads labels from a job's issue, not a PR. The revert is built by the engine with no model:

- **Where.** In a temporary worktree (`git worktree add --detach <tmp> origin/<base>` under a fresh temporary folder), never the main checkout, so `run.update_checkout()` never sees a foreign branch or a half-done revert. The worktree is removed in a `finally` (`git worktree remove --force`, then `git worktree prune`), on success, conflict or error.
- **What.** By the commit's shape:
  - two parents (merge commit): `git revert --no-edit -m 1 <sha>`;
  - one parent and the PR had one commit (squash, or a one-commit rebase): `git revert --no-edit <sha>`;
  - one parent and the PR had N > 1 commits: if each of the N first-parent commits ending at `<sha>` has one parent and maps to the same PR (`gh api .../commits/<c>/pulls`), it was a rebase merge: `git revert --no-edit <sha>~N..<sha>` (newest first). Otherwise it was a squash: `git revert --no-edit <sha>`. N above 50, or any check that cannot be read, is refused: the release records `revert_manual`, the hold stays, and the operator reverts by hand;
  - no PR (direct push): `git revert --no-edit <sha>` for one parent, `-m 1` for two.
- **Then** a branch `factory/revert-<release-id>` is pushed from the worktree, and `gh pr create` titled `Revert "<original PR title>" (#<pr>)` (or `Revert <short sha>` with no PR), with a body that links the release, the failing checks or health results, and the original PR.
- **Conflict.** `git revert --abort`, the worktree is removed, the release records `revert_conflict`, the hold stays, and the operator resolves it.

**Projects without a deploy block.** The watch still runs (goal 1) when `watch` is set, the release ends at `watched` when CI is green, and `ci-red` works as above. A project gets `RM-062`'s CI watch without configuring any deploy.

### 4.7 Rehearsed rollback

`factory release <project> rehearse <env>` is run by the operator (or by `factory run` when open question 2 says so). It is refused while any release is non-terminal or `hold.json` exists. It opens a record of `kind: rehearsal` (same file layout, states `deploying-<env>`, `verifying-<env>`, `rolling-back`, then `rehearsed` or `rehearsal-failed`), driven by `release step` like any release. While it is non-terminal it is the one release in flight: other releases stay in `watching-ci` and factory merges are held, so a rehearsal and a release can never touch the same environment at once.

It needs a known-good release on `env`:

1. Record `before = adapter.current(env)`; it must equal `known-good.json[env]`.
2. **Unchanged base** means: `origin/<base>`'s tip equals the cursor, and the newest release (by merge order) is in `watched` or `healthy` with that tip as its `merge_sha`. When the base is unchanged and its tip differs from known-good, deploy the tip; otherwise redeploy known-good under the rehearsal's id. Verify health as in §4.6.
3. Roll back to `before.sha` with `adapter.rollback`, then require `adapter.current(env)` to report `before.sha` (and digest) and the health checks to pass again.
4. Append a row to `rehearsals.jsonl` with `ok`, the steps' timings and `config_digest`.

**`config_digest`** is the sha256 of the canonical JSON (sorted keys, no spaces, UTF-8) of:

- the project's `deploy` block **without** `enabled` (so turning `enabled` on after a rehearsal does not invalidate it), and the project's `watch` block;
- the central `deploy_limits` and the project's `deploy_environments` entry;
- the sha256 of `deploy/allow/health/<project>.txt`;
- the git blob shas, on `origin/<base>` at the rehearsed commit, of the workflow file, of every file under `.github/actions/`, and of every `deploy.protected_scripts` path.

`enabled: true` takes effect for an environment only when `rehearsals.jsonl` has an `ok` row for it whose `config_digest` matches the current one and which is younger than `rehearsal_max_age_days`. Otherwise releases stop at `watched` and `release step` prints `deploy: <env> not rehearsed with this config`. A change to any input above therefore turns automatic deploy off until the next rehearsal. A failed rehearsal leaves `known-good.json` unchanged and, when step 3 fails, writes the same operator-only hold as `rollback-failed`.

### 4.8 Failure modes

Every row fails closed: when the engine is unsure, nothing deploys and no factory merge happens.

| Failure | Behaviour |
|---|---|
| GitHub unreadable during the CI watch | Release stays in `watching-ci`; merges stay held. |
| Required checks pending or missing on the merge commit | Not green; keep watching; red after `ci_minutes` (`ci-timeout`), revert PR and hold. |
| Base CI does not run on push | No `watch.required_checks` means the watch is off and `factory check` says so; a named check that never appears times out to red. |
| A required check `cancelled`, `stale`, `startup_failure` or `action_required` | Red. |
| Run killed between a merge and `release open` | The commit is on base past the cursor, so `held_by_release` holds; the next run's `release step` opens it before any job. |
| `release open` fails | `open-failed` operator-only hold; `run` exits 1. |
| `release step` exits non-zero, or a `gh`/adapter/prober call hangs | Every call has a timeout; a non-zero step makes `run` exit 1 before any job. |
| Deploy block invalid | `proc.deploy_problem` refuses the run, naming `deploy.<key>`, as for run profiles. |
| `enabled: true` under `runner=local` | Refused by `proc.deploy_problem`. |
| Production-like environment name, or a name not on `deploy_environments` | Refused by `proc.deploy_problem`. |
| `enabled` but no matching rehearsal | No deploy; release ends at `watched`; message printed each run. |
| No `known-good.json` entry for an environment | No automatic deploy to it: a deploy without a rollback target is refused. The operator records a baseline (§6). |
| Workflow dispatch refused (token scope, missing workflow) | `AdapterError`. When `status` confirms no run after the grace period, the release goes to `abandoned` with reason `adapter`; when it cannot confirm, the deploy is treated as started and rollback runs. Either way an operator-only hold is written and `run` halts. |
| Run not listed yet | `pending` until 5 minutes after `dispatched_at`; one re-dispatch after that; a second empty grace period is a failed deploy and rollback runs. |
| Run found twice for one release id | Operator-only hold, no rollback. |
| Deploy succeeded but deployed a different sha or digest | Failed deploy; rollback runs. |
| Prober down, socket missing, prober `internal` error | Infra: no count, no deadline, no rollback; merges held; operator-only hold after 30 minutes. |
| Health endpoint lies (always 200) | Not detectable by probes alone; see §5 and open question 6. |
| Rollback run fails, or `current` disagrees after it, or target health fails after it | `rollback-failed`: operator-only hold; every run halts until `clear-hold`. No retry. |
| Revert conflicts | `git revert --abort`, temporary worktree removed, `revert_conflict` recorded; hold stays; operator resolves. |
| Rebase merge that cannot be confirmed | `revert_manual`; hold stays; operator reverts. |
| `control` restarts mid-release | State is on disk. A release in `deploying-<env>` or `rolling-back` calls `status` first and dispatches again only under the grace-period rule. |
| Two runs at once | `run.lock` already prevents it; `release.lock` also serialises `release step` with the operator's `factory release` commands. |
| A hold appears during `merge_when_allowed`'s retries | Re-checked before each attempt; the next attempt does not run. |
| A person merges in GitHub while held | Not prevented (open question 4); reconciled and watched next run. |
| Clock skew | Deadlines use `control`'s UTC clock, as the quota gate does; `dispatched_at` carries a 60-second margin. |

## 5. Security and trust boundaries

**Credentials by container (after this design).**

| Container | Holds | Change |
|---|---|---|
| `control` | `GH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` (compose passes it for `runner=local` in `control`), factory home, evidence key; new: read-only `deploy/allow/health` | The token also needs **Actions: write** (workflow dispatch), **Actions: read** (run list) and **Deployments: read** on projects with a deploy block. The operator makes the token; `factory check` gets a row that says which scopes the deploy block needs. Open question 7. |
| `launcher` | Docker socket | None. No deploy role; deploys never run in a job container. |
| job containers | nothing real | None. They never see the watch or deploy blocks, the release records, the health URLs or the prober. |
| `egress-model` | model token | None. |
| `prober` (new) | nothing | Outbound `GET` to listed health hosts on 443 only. |
| Project's GitHub environment | deploy secrets | Owned by the project; HSF never reads them. |

Hard rule 5 ("all secrets stay outside the sandbox") holds: no new secret enters HSF at all with the `github-actions` adapter. The `Actions: write` scope lets anyone holding `GH_TOKEN` dispatch any workflow with any inputs by hand, which is why the production GitHub environment must have required reviewers (§4.2) rather than relying on HSF's own refusal.

**Untrusted input paths.** The deployed software is built from code agents wrote, so everything it emits is untrusted:

- **Health responses** stay inside `prober`; `control` gets five typed fields.
- **CI results and deployment records** are read as typed fields only (§4.4), size-capped, and never passed to a model.
- **Run titles** are matched for the exact release id and otherwise ignored.
- **Revert PRs** are made by `git revert` in a temporary worktree by the engine, with no model and no branch content in the commit message beyond the original title, which the engine already published.

**What an agent cannot do, under `runner=docker`.** It cannot edit the watch or deploy blocks, the allow lists, the known-good record or the hold (all in the factory home or `deploy/`, outside every job container). It cannot edit the deploy workflow, `.github/actions/*` or the declared deploy scripts (all protected paths, so the gate fails a branch that touches them). It cannot dispatch a workflow (no token). It cannot reach the prober (not on its network).

**Under `runner=local` none of that holds:** agent stages are host processes with the operator's file access and could rewrite the deploy block, `known-good.json`, `hold.json` and read the evidence key. So `proc.deploy_problem` refuses `enabled: true` unless the central `runner` is `docker`. The watch (which only holds merges and opens revert PRs) is allowed under `local`, with that caveat recorded in `factory check`.

**What remains.**

- A branch can change application code so that the health endpoint reports healthy while the feature is broken. Probes with operator-chosen `contains` markers narrow this but do not close it. Staging and canary only, the human-merged revert PR and the 14-day grading (`RM-063`) are the mitigations until real canary analysis exists.
- **Deploy-secret reach.** The deploy workflow checks out agent-written code. If any job holding the GitHub environment's secrets runs repo code (build scripts, `Makefile`, `Dockerfile`, `npm` scripts, local composite actions under `.github/actions/`), that code can read the secrets. HSF cannot see the secrets or enforce the workflow's internal shape; it relies on the workflow shape in §4.4 (secret-less build job, deploy job that runs no repo code), on `.github/actions/*` and the declared deploy scripts being protected paths, and on those files being in `config_digest`. "Deploy job runs no repo code" is a precondition the operator confirms before enabling a project (open question 8).
- A person can merge in GitHub while factory merges are held (open question 4).

## 6. How the operator stays in control

- **Off by default.** No `watch` or `deploy` block in the template; `enabled` absent means off; enabling needs `runner=docker`, a central `deploy_environments` entry, the GitHub-side checks in `factory check`, and a passing rehearsal with the current config. No agent and no factory process writes the blocks.
- **Never loosened in an intermediate build.** Until the rehearsal gate lands (§7 slice 19), `proc.deploy_problem` refuses `enabled: true` as `not built`, so no stacked PR merged into sprint deploys without rollback and rehearsal.
- **Controls only tighten.** Project values may only be stricter than central `deploy_limits`. Automatic actions are all tightening: holding factory merges, rolling back to a known-good release, opening a revert PR that a person merges.
- **Commands** (`factory release <project> ...`, all holding `release.lock`, each a row in `releases.jsonl` with the operator login from `job`'s `operator()`):
  - `start`: set the cursor to the current base tip when the watch is first turned on.
  - `status`: open releases, known-good per environment, the hold, the last rehearsal per environment.
  - `rehearse <env>`: §4.7.
  - `baseline <env>`: record what `adapter.current(env)` reports now as known-good, after the operator has checked it. The only way to make the first known-good entry.
  - `rollback <env>`: roll back to known-good now, whatever the release state. Always allowed: it only tightens. This is the command `RM-096` will expose remotely.
  - `hold` / `clear-hold`: set or clear `hold.json`. `clear-hold` is the only way to clear an `operator_only` hold, and it asks for the reason on stdin, as `job reject` does.
  - `abandon <release>`: close a stuck release.
  - `evidence verify`: verify the project-level release bundle.
- **Stop file.** `work/<project>/stop` already stops the loop between runs. A release in progress stays where it is on disk.
- **Merging stays the operator's.** Hard rule 7 is unchanged: this design merges nothing. Revert PRs are merged only by a person.
- **Visible.** The dashboard's planned DEPLOY column reads `releases.jsonl` and `hold.json` (slice 20). `job line` shows a release hold.

## 7. Slice plan

Stacked PRs, each about 5 files and 150 changed lines or fewer, each a separate issue citing its RM number (`... (RM-062, slice 1)`). Each updates the build plan's status column, `reference/config.md` where config changes, and `CHANGELOG.md` `[Unreleased]`, as AGENTS.md requires. Tests are plain `test_*` functions with stand-ins for `gh`, as in `factory/test_run.py`. Until slice 19, `enabled: true` is refused as `not built`; slices 15–18 test deploy and rollback by calling `release`'s step functions with a stand-in adapter and prober and a test config, while the command-line path still refuses.

| # | RM | What | Files (about) | Acceptance criteria | Test that proves it |
|---|---|---|---|---|---|
| 1 | RM-062 | Read-only `commit_checks(sha) -> (red, pending, missing)`, paginated, not-green conclusions as in §4.6; `base_red()` rewritten on top of it, keeping its recording rule for the tip only. | `factory/bin/job`, `factory/test_job_checks.py` | `base_red()` behaviour unchanged; `commit_checks` never touches `RED_BASE` and prints nothing; no checks is not green; pending is not green; `cancelled`/`stale`/`startup_failure`/`action_required` are red. | Stand-in `gh`: no check runs → not green; one pending → not green; tip red and a given sha green → after `commit_checks(sha)`, `RED_BASE` is byte-identical. Existing `test_run.py` passes. |
| 2 | RM-062 | `release` skeleton: `release.json`, `releases.jsonl`, `TRANSITIONS`, atomic writes, `open <sha>` idempotent by sha, `status`. Not wired. | `factory/bin/release`, `factory/test_release.py` | `open` twice for one sha writes one release; an illegal transition exits 1 and leaves the file unchanged; a crash between writes leaves a readable file. | `test_release.py`: double open; forced illegal advance; interrupted write. |
| 3 | RM-062 | `watch` block validation in `proc.deploy_problem` (deploy block still refused as not built), central `max_ci_minutes`, `factory check` row for push-triggered checks. | `factory/bin/proc.py`, `factory/bin/setup.py`, `reference/config.md`, `factory/test_watch_config.py` | Unknown keys, empty or oversized `required_checks`, out-of-range or looser-than-central `ci_minutes` are refused and named; no block is valid and the check row says the watch is off. | One case per refusal; `test_config_doc.py` passes. |
| 4 | RM-062 | `release step`: operator-hold halt, reconcile via cursor, `start`, `watching-ci` → `watched` / `ci-red` / `superseded`, timeouts; `run` calls it in `main()` and exits 1 on failure. | `factory/bin/release`, `factory/bin/run`, `factory/bin/factory`, `factory/test_release_step.py` | Every new first-parent commit opens a release, whoever merged it; green required checks end at `watched`; a timeout is red; an open failure exits 1 and writes an `open-failed` hold. | Stand-ins: kill after a merge and before the open, then the next `factory run` opens the release before any job runs; an `operator_only` hold makes two successive runs exit 1 before any job. |
| 5 | RM-062 | `held_by_release(job)` printing `NO_MERGE`, at both existing points and before each `gh pr merge` retry in `merge_when_allowed`. | `factory/bin/job`, `factory/test_job_hold.py` | With a non-terminal release, an existing `hold.json`, or a base tip past the cursor, `job merge` leaves the job in `merging` and `run` raises `Wait`. | Fail-then-pass: a second job merges while a release is open before the change and waits after; a hold written between two retry attempts stops the second attempt. |
| 6 | RM-062 | Revert PR builder in a temporary worktree, by commit shape. | `factory/bin/release`, `factory/test_release_revert.py` | Merge, squash and rebase merges each revert the right commits; an unconfirmable rebase is `revert_manual`; a conflict aborts, removes the worktree and records `revert_conflict`; the main checkout's branch and status never change. | Real git repos in a temp folder for each merge method and for a conflict; after each, `git worktree list` shows only the main checkout and the main checkout is on its branch with no changes. |
| 7 | RM-062 | Wire `ci-red`: `hold.json`, one revert PR, hold lifts on revert merge (`reverted`); `hold`, `clear-hold` (reason on stdin), `abandon`. | `factory/bin/release`, `factory/bin/factory`, `factory/test_release.py` | Red CI opens exactly one revert PR titled `Revert "..." (#N)` and holds; the merged revert lifts the hold; `clear-hold` without a reason is refused. | Stand-in `gh` records one `pr create`; a second step creates none. |
| 8 | RM-071 | `deploy` block validation, part 1: keys, types, ranges, `kind`, production-like `name`, central `deploy_environments`, `protected_scripts` in `protected_paths`, `enabled: true` refused under `runner=local` and as `not built`. Template `protected_paths` gains `.github/actions/*`. | `factory/bin/proc.py`, `factory/config.json`, `reference/config.md`, `factory/test_deploy_config.py` | `{"name": "production", "kind": "staging"}`, `prod-eu`, `live`, an unlisted name, `enabled: true` with `runner` local, and `enabled: true` at all are refused and named; the §4.2 example with `enabled: false` passes. | One case per refusal. |
| 9 | RM-071 | `deploy` validation, part 2: `deploy_limits` with the directions in §4.2, health URL rules (443 only, allow list read from the `control` mount); `factory check` rows for token scopes, required reviewers on non-allowed GitHub environments, and environment existence. | `factory/bin/proc.py`, `factory/bin/setup.py`, `reference/config.md`, `factory/test_deploy_limits.py` | `every_seconds: 300, passes: 1` refused; `:8443` refused; a host not on the allow list refused; a production environment without required reviewers fails the check row. | One case per limit and per check row with stand-in `gh`. |
| 10 | RM-016 | `github-actions` adapter, part 1: `deploy`, `status` with `dispatched_at`, `--created`, `--limit 200`, `pending`, timeouts. Not wired. | `factory/bin/adapter_github.py`, `factory/test_adapter_github.py` | No run yet is `pending`, not `failure`; two runs with one id raise `AdapterError("duplicate")`; a run created before `dispatched_at` is ignored; non-`success` conclusions are `failure`; a hung `gh` raises `timeout`. | Stand-in `gh` replies for each case, including a reply that lists the run only on the second call. |
| 11 | RM-016 | Adapter, part 2: `current`, `rollback`, strict parsing and the 64 KB cap. | `factory/bin/adapter_github.py`, `factory/test_adapter_github.py` | A malformed sha, digest or oversized reply raises `AdapterError`; `current` counts only a `success` newest status. | Stand-in `gh` replies. |
| 12 | RM-071 | `deploy/prober.py` and its unit tests. | `deploy/prober.py`, `factory/test_prober.py`, `factory/fixtures/tls/` (test CA and leaf for `localhost`, committed, with a README) | Refuses unlisted hosts, private addresses, non-HTTPS, ports other than 443, extra fields; never returns body bytes; follows no redirect; reports `internal` for its own failures. | `test_prober.py` against a local TLS server using the committed fixtures. The fixtures are long-lived, test-only, generated once with `openssl` by the slice author, used nowhere else, and their README says so; tests need no `openssl` binary. The 443 rule is tested with the port check injected. |
| 13 | RM-071 | Compose: `prober` service and socket volume, read-only `deploy/allow/health` in `prober` and `control`, `verify.py` check that `prober` holds no token and is not on `inside`. | `deploy/compose.yaml`, `deploy/verify.py`, `deploy/allow/health/.gitkeep`, `deploy/README.md` | `verify.py` fails on a compose file giving `prober` a token or the `inside` network. | The docker check runs where Docker is available, as `test_launcher_docker.py` does; a static compose check runs everywhere. |
| 14 | RM-091 | `evidence.append` under a per-bundle lock; `write_evidence` keeps non-job kinds and refuses after `merged`; project bundle verify command. | `factory/bin/evidence.py`, `factory/bin/job`, `factory/bin/factory`, `factory/test_evidence_append.py` | An appended `release` entry survives a later `write_evidence`; a tampered bundle refuses append; two appenders in parallel both land. | Parallel append test; tamper test; rewrite-after-merged test. |
| 15 | RM-071 | Deploy and verify: `deploying-<env>`, `verifying-<env>` in staging-then-canary order, `healthy`, `known-good.json`, deadlines, grace-period re-dispatch, `baseline`, evidence entries. | `factory/bin/release`, `factory/test_release_deploy.py` | A green commit deploys, verifies by consecutive passes and becomes known-good; canary only after staging is healthy; no known-good refuses the deploy; a sha mismatch fails; a run that appears late is not re-dispatched. | Stand-in adapter and prober called through `release`'s step functions. |
| 16 | RM-071 | Prober attribution: infra results hold without counting, extend the deadline, operator hold after 30 minutes. | `factory/bin/release`, `factory/test_release_infra.py` | A missing socket during verify neither resets passes nor rolls back; 30 minutes of infra writes an operator-only `infra` hold. | Stand-in prober that drops its socket mid-verify. |
| 17 | RM-071 | Automatic rollback: `rolling-back`, `rolled-back` (revert PR + hold), `rollback-failed` (operator-only hold), `rollback <env>` command. | `factory/bin/release`, `factory/test_release_rollback.py` | Unhealthy staging rolls back to known-good and opens a revert PR; a failed rollback halts every later run until `clear-hold`; no automatic retry. | Fail-then-pass: an unhealthy stand-in deploy ends with `current` reporting the known-good sha; a failing rollback ends `rollback-failed` and the next two `factory run`s exit 1 before any job. |
| 18 | RM-071 | `job line` shows the release hold read-only; `save_stopped` writes under `jobs/stopped.lock`. | `factory/bin/job`, `factory/test_job_line.py` | `job line` leaves `hold.json` byte-identical and prints it; two writers to `stopped-checks.json` in parallel both land. | Run `job line` with an operator-only hold and a `stopped-checks.json` key matching no failing PR; `hold.json` is unchanged afterwards. |
| 19 | RM-071, RM-016 | Rehearsal and gating: `rehearse <env>` as a `rehearsal` record, refusals, `config_digest` as in §4.7, `rehearsals.jsonl`; `enabled: true` no longer refused as `not built` but gated on a fresh matching rehearsal. | `factory/bin/release`, `factory/bin/proc.py`, `factory/test_release_rehearsal.py` | Rehearse is refused while a release is non-terminal or a hold exists; `enabled` without a rehearsal deploys nothing; a passing rehearsal enables it; flipping `enabled` keeps the digest; editing the block, the allow list or a composite action disables it again. | `test_release_rehearsal.py` with stand-ins. |
| 20 | RM-071 | Dashboard DEPLOY column from `releases.jsonl` and `hold.json`. | `factory/dashboard.html`, `factory/test_dashboard.py` | Shows each project's newest release state and any hold. | Static fixture check, as the dashboard's existing tests do. |

Slices 1–7 deliver `RM-062`'s CI watch on their own and are useful without any deploy target. Slices 8–20 need open question 8 (a real staging target) answered before the Phase 4 exit evidence, which is one real issue on a real project reaching `healthy` with an `ok` rehearsal row, recorded on the PR that enables it after slice 19.

## 8. Open questions for the operator

1. **A `script` adapter.** Projects without GitHub Actions deploys would need an operator script run by a separate `deployer` service holding deploy credentials, on its own network with its own allow list. Build it in Phase 4, or only `github-actions` until a project needs more?
2. **Who runs rehearsals.** Operator-only (`factory release <p> rehearse`), or may `factory run` re-rehearse automatically when the last one is about to expire, inside a schedule window?
3. **One release in flight, and re-runs.** Holding every factory merge until the previous commit is watched (and deployed) is the safest choice and the slowest. Accept it for Phase 4? And should a required check that was `cancelled` by a newer push count as red (current design), or be waited on for a re-run until `ci_minutes`?
4. **Holding human merges.** The hold binds factory merges only. Should `release` also post a failing commit status (`hsf/release-hold`) on base while held, made a required check by the operator, so GitHub blocks human merges too? It needs `Statuses: write` on the token.
5. **Revert PRs.** In this design revert PRs are outside the job pipeline and only a person merges them. Is that final for Phase 4, or should a later design add a job-backed revert path (a revert job that goes through the review stage and then the normal merge rules)? Merging an unreviewed engine-made revert unattended is not offered, because it would conflict with hard rule 1.
6. **Canary analysis.** Is probe-based health enough for the Phase 4 exit, or should a canary compare error rate or latency against the known-good release (which needs a metrics source and a new adapter function)?
7. **Token scope.** The `github-actions` adapter needs Actions: write, Actions: read and Deployments: read on the project's `GH_TOKEN`. Acceptable, or should deploy dispatch use a second, deploy-only token held by `control`?
8. **First real target.** Build plan open question 6: which project has a staging (and optionally canary) target with a scriptable, verifiable rollback? Precondition checklist before enabling it: (a) the deploy workflow sets `run-name` with the release id and a deployment `payload.digest`; (b) it builds in a job with no environment and no secrets; (c) the job bound to the GitHub environment **runs no repo code** (no checkout of `sha`, no repo scripts, `Makefile`, `Dockerfile` or local composite actions); (d) `.github/actions/*` and the deploy scripts are protected paths; (e) the production GitHub environment has required reviewers; (f) base CI runs on push and its checks are named in `watch.required_checks`; (g) `runner` is `docker`.
9. **Staging on the local Docker host.** The prober refuses private addresses. If staging runs on the same machine, should the allow list support an explicit private-address opt-in per host, set centrally by the operator?
10. **Several commits between runs.** Deploying only the newest green commit and marking older ones `superseded` keeps one deploy in flight but skips health-checking intermediate commits. Accept, or deploy each commit in turn?
