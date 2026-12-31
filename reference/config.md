# Project config.json

Each project has a `config.json` in `$FACTORY_HOME/projects/<name>/`. `factory onboard` writes it from the template, `factory/config.json`: it adds `repo` and sets `base_branch` to the clone's default branch. This page lists every key of the template, plus `repo` and `council`, which the template does not have, and the [run profile](#run-profiles) blocks `schedule`, `tests` and `merge`, which it leaves out too.

"Default" is the value in the template. Where `factory/bin/run` has its own fallback for a missing key, the entry says so. `factory/test_config_doc.py` fails when a template key, `repo`, `council` or a run profile setting is not mentioned in backticks here.

## Path patterns

`protected_paths`, `sensitive_paths`, `risk_paths` and `risk_tiers` hold `fnmatch` patterns, matched against the repo-relative path of each changed file. In `fnmatch`, `*` also matches `/`: `docs/*` matches `docs/a/b.md` as well as `docs/a.md`.

## Keys

### `schema_version`

The schema of this `config.json`, a whole number (`RM-108`). The central `$FACTORY_HOME/config.json` takes it too. This engine reads schema `1`: `factory onboard` and every `factory run` refuse a newer or unknown value, or one that is not a whole number, in either file. A missing key is read as `1`, the schema of homes made before the key, and the `factory check` row `schema-version` reports it until the key is added. Default: `1`. Read by `factory/bin/proc.py` (`schema_problem`).

### `concurrency`

How many jobs can be running at once. `factory/bin/job` refuses to start a job past it and holds the rest in the frontier. At 2 or more, `factory run` works two claimed jobs at the same time, but only when both issue bodies declare disjoint paths under a `## Paths` heading (one `- path` bullet each); otherwise one at a time (`RM-049`). Default: `1`. Read by `factory/bin/job` and `factory/bin/run`.

### `max_rounds`

How many build rounds a job gets. A new job's `round_limit` is set from it, and a person's feedback on a job in needs-human gives it this many more rounds. A round started by failed CI on the PR stays within the existing limit. Default: `3`. Read by `factory/bin/job`.

### `base_branch`

The branch jobs start from, diff against and merge into. `onboard` sets it to the clone's default branch (from `origin/HEAD`), keeping the template value when that cannot be read. Default: `"main"`. Read by `factory/bin/job`, `factory/bin/gate`, `factory/bin/run` and `factory/bin/factory` (onboard, and the readiness check of the branch's protection).

### `merge_method`

How the factory merges a PR: passed to `gh pr merge` as `--<method>`, so `merge`, `squash` or `rebase`. Default: `"merge"`. Read by `factory/bin/job`.

### `unattended_merge`

Whether an approved job may merge without a person. It allows that only when it is the JSON boolean `true`; a missing key or any other value (including `"true"` or `1`) means a person merges. A [`merge` block](#run-profiles) can only turn it off. Default: `false`. Read by `factory/bin/job` and `factory/bin/run`.

### `flaky_policy`

What the gate does with a flake: a `checks.sh` run that fails, then passes when the gate runs it once more on the same commit. `"pass"` passes the gate; `"fail"` or any other value fails it. Either way `checks.md` says `FLAKY: yes` and the flake is a row in the project's `flakes.jsonl`. A missing key means `"fail"`. Default: `"fail"`. Read by `factory/bin/gate`. When `flakes.jsonl` reaches 3 flakes, `factory/bin/job` files one issue, without the queue label, naming `checks.sh` and its flake history; `flaky-checks-issue` in the jobs folder records it, so it is never filed twice.

### `ci_override_wait_minutes`

How long the gate waits, in minutes, for CI still running on the PR's exact head commit before it decides the CI override (`LOCAL_FAIL_OVERRIDDEN_BY_CI`, a failure and its retry in test files the branch does not change): it reads the checks again about every minute while every check not green is pending and every Actions run not complete is still running on that commit, and stops at once when the head moves, a check fails or is cancelled, or the bound is reached, each refusing the override with its reason in `checks.md`. The stop file ends the wait with no verdict. `0` turns the wait off, and so does any value that is not a finite number from `0` to `240`. Default: `45`. Read by `factory/bin/gate`. The run's claim heartbeat keeps renewing the job's lease while the gate waits, and no stall timer watches the gate.

### `holdouts`

Unseen holdout checks (`RM-070`). When on, the `holdout` stage writes `holdouts.sh` into the job folder from `spec.md` alone, before the first build round, and the gate runs it after `checks.sh` passes, in the same checkout; its output goes to the job's `holdouts/round-N-holdouts.log`, outside the round folder, and `checks.md` gives only its exit code. A failing or missing `holdouts.sh` fails the gate. No builder or reviewer stage is given the file or its output, and in docker mode the holdout stage keeps its own session folder. Any value but a missing key, `null` or `false` turns it on. Default: off, and the template leaves it out. Read by `factory/bin/run` and `factory/bin/gate`. Limit: in local mode `holdouts.sh` is a file on the same machine as the builder, so only docker mode keeps it unseen.

### `property_ledger`

The property ledger gate (`RM-111`). When on, the gate (`gate <job>` and `gate <job> --merge`) fails when a property is `stale`, `unproven`, `failing` or did not run this time, when an `AC-<n>` id in `spec.md` has no property row (`missing`, also when the job has no ledger; the gate alone exempts a rescoped job's criterion marked `Out of scope: <why>`), when `spec.md` has no AC ids, gives one twice, has a list item with no id under `## Acceptance criteria`, has a second such section or starts a line elsewhere with an id that is not in that list, or when the ledger or spec cannot be read. In docker mode each property run gets its own fresh checkout of the commit, so nothing `checks.sh` or another property check wrote reaches it; one that cannot be made is a run that did not happen. That leaves two differences from local mode, where every run shares the gate's one checkout. Local mode refuses a run when tracked or unignored files changed, so a check or `checks.sh` that leaves such files fails the gate there with `not run`; docker mode discards them and judges the committed code. And docker mode does not run `setup.sh` for a property run, so a check that needs what `setup.sh` or `checks.sh` leaves in the checkout (an ignored `node_modules` or build output, which local mode keeps) fails there: put it in the image or have the check make it. `checks.md` then says `PROPERTIES: FAIL <id> <state>, ...`. A fresh ledger never turns another failure into a pass. As a backstop, `always_stop` reads the job's `properties.jsonl` with `factory/bin/ledger.py` at the job's newest commit and adds one always-stop reason naming every property that is `stale`, `unproven` (never failed) or `failing`, and every `AC-<n>` id in the job's `spec.md` with no property row (`missing`), a rescoped job's out-of-scope ones included: such a job passes the gate and then goes to `needs-human`. A ledger or spec that cannot be read is itself the reason. Like any always-stop reason, approve -> merging and `job merge` refuse the job, it goes to `needs-human`, and no review, approver or council verdict clears it. A job whose spec has AC ids and no `## Properties` block fails every gate round, so turn it on only once the project's specs carry one. Off, the property runs are advisory (docker mode's fresh checkouts apply then too). Any value but a missing key, `null` or `false` turns it on. Default: off, and the template leaves it out. Read by `factory/bin/gate` and `factory/bin/job`.

### `plan_gate`

The plan gate (`RM-013`): a person approves the exact spec before the build starts. `"high"` holds the jobs intake rated high, `"medium"` those rated medium or high, and both hold a job with a missing or unknown rating. Any other value (`true`, `"low"`, a typo) holds every job. A held job goes to `needs-human` once its spec passes the spec contract, before any holdout or builder stage runs. `job plan <job>` shows the approval, bound to `spec.md`, `issue.md`, the risk and the branch head; `job plan <job> <approval>` starts the build, and is refused if any of them changed. It approves only the `spec.md` the gate itself stopped on: a job stopped in `spec` for another reason, such as a time limit, or a `spec.md` edited after the stop, needs `job retry`. `job retry <job>` runs intake and the spec writer again instead, and the new spec needs its own approval. `job advance` refuses the build without a matching approval. After the approval, `job start`, which every stage begins with, refuses to run a stage while `spec.md` is not the approved one, whatever the risk is by then, and hands the job to `needs-human` so it holds no slot: copy the job folder's `approved-spec.md` over it and `job retry`, or reject the job. Once intake is done, a lower `RISK` written into `intake.md` does not release a held job; a higher one still counts. A job already past its spec when the key is set is not held. Unknown keys in `config.json` are not reported, so a misspelled `plan_gate` leaves the gate off. A missing key, `null` or `false` turns it off. Default: off, and the template leaves it out. Read by `factory/bin/run` and `factory/bin/job`. Limit: the rating is intake's, since no path has changed yet; a job whose changed paths raise its risk later is not held here, so use `true` to approve every plan.

### `evidence_gate`

The evidence merge stop (`RM-012`). When on, `always_stop` adds one always-stop reason starting `evidence bundle:` unless the job folder's `evidence-bundle.json` is a version 3 (SSH-signed) bundle that verifies, its `commit` entry is the reviewed head for this round and this job, and its `gate` entry is `PASS` for that head. The stop also re-hashes the holdouts log and the mutation-lines file the bundle's proof entries name (`holdouts/round-N-holdouts.log` and `round-N/checks-mutation-lines.json`); a changed, missing or unreadable one is the reason. A missing or unreadable bundle, a version 2 (HMAC) bundle, or no reviewed head is itself the reason. The bundle's one `policy-hash` entry must be the sha256 of the policy in force when the stop runs (`protected_paths`, `merge.mode`, `unattended_merge`, `evidence_gate`, the central `runner`, `holdouts`, `mutation`, `property_ledger`, `separation`, `sensitive_paths`, `risk_tiers`, `labels.human_merge`, `base_branch`, `risk_paths`, `routing`, `sensitive_reviewers`, `surface_reviewers`, `flaky_policy`, `ci_override_wait_minutes`; see the [evidence contract](../docs/contracts/evidence-bundle-v3.md)), so a policy change between approve and merge stops the job; a bundle with no `policy-hash` entry is refused, not grandfathered. Like any always-stop reason, approve -> merging and `job merge` refuse the job and it goes to `needs-human`. review -> approve writes the round's bundle before `always_stop` reads it, so a job approved before this change, whose bundle on disk is the build -> gate one with no gate result, stops once the gate is on. Any value but a missing key, `null` or `false` turns it on. Default: off, and the template leaves it out. Read by `factory/bin/job`. It needs OpenSSH `ssh-keygen` 8.1 or later on `PATH`.

### `job_budget_usd`

The cost cap in USD across all of a job's stages. A new job's `budget_usd` is set from it, and `job retry` on a job a limit stopped tops its budget up by this much over what it has spent; `factory/bin/run` stops the job when it reaches its budget. Default: `15`. Read by `factory/bin/job`.

### `daily_budget_usd`

The project's cost cap in USD per UTC day, across all its jobs. Once today's spend, with what the stages running now have reserved (see `stage_budget_usd`), reaches it, the run ends before the next stage and every job stays where it is. A missing key means no daily cap. Default: `50`. Read by `factory/bin/run`.

### `stage_budget_usd`

The cost cap in USD for one stage. Before each attempt of a stage, `factory/bin/run` reserves this much against the job's and the day's budgets, or what is left of either when that is less, under a lock and in one write of the jobs folder's `reservations.json`, so the reservations of stages running at once (parallel reviewers, or another run) never add up past either budget; the attempt's `--max-budget-usd` is what it reserved. The real spend can still pass a budget, since the CLI can overshoot that cap by its last turn. Every open reservation counts against today's daily budget, whatever day it was made, since its usage row is charged to the day it settles. Its usage row settles the reservation at the real cost, or at the reservation (`"estimated": true`) when the stage reported none; an attempt that never ran releases it. A reservation older than twice `stage_timeout_minutes` plus ten minutes was left by a run that died and no longer counts. Default: `5` (also `run`'s fallback). Read by `factory/bin/run`.

### `stage_max_turns`

The turn cap for one stage. Default: `300` (also `run`'s fallback). Read by `factory/bin/run`.

### `stage_timeout_minutes`

The wall-clock limit for one stage, in minutes, and for each `checks.sh` and `setup.sh` run of the gate: one that runs past it is killed with its whole process tree and fails the gate with exit 124, without the flake retry. When the gate stopped the first `checks.sh` run and nothing else failed (no protected path changed, `setup.sh` passed), `checks.md` gets a `TIMEOUT:` header line and the job stops at needs-human, stopped in `gate`, with no build round and no round used; `job retry` runs the gate again ([operator guide](../docs/operator-guide.md#when-the-gate-times-out)). Default: `60` (also `run`'s fallback). Read by `factory/bin/run` and `factory/bin/gate`.

### `stage_command_timeout_minutes`

The longest one shell command in a stage may run, in minutes, so a long test suite can run as one command. `factory/bin/run` passes it to the CLI as `BASH_MAX_TIMEOUT_MS` and `BASH_DEFAULT_TIMEOUT_MS`, both in the stage's environment, over any inherited value, and through `--settings`, so a project's own settings cannot override it (checked once with the real CLI: a value in `--settings` beat the same key in a project's `.claude/settings.json` `env` block, both in the command's environment and in the time limit it ran under); capped at `stage_timeout_minutes` and `stage_stall_minutes`. Default: `30` (also `run`'s fallback). Read by `factory/bin/run`.

### `stage_stall_minutes`

How long a stage may produce no output before it is stopped, in minutes. The stall clock sees only the CLI's own events, and the CLI sends none while a shell command runs, so keep it above `stage_command_timeout_minutes`. Default: `35` (also `run`'s fallback). Read by `factory/bin/run`.

### `retry_waits_seconds`

The waits, in seconds, before each retry of a stage that failed for a passing reason such as a rate limit. Its length is the number of retries. Default: `[30, 120, 480]` (also `run`'s fallback). Read by `factory/bin/run`.

### `model_ladder`

An ordered list of model names, best first. When the CLI reports that a stage's model is unavailable (usage limit, no access, or a CLI too old for it), the stage runs again on the next model down. It never moves to one above, and later stages in the same run skip a model already found unavailable. A rate limit is retried as before and never moves down the ladder. A project config without the key has no fallback. Default: `["fable", "opus", "sonnet", "haiku"]`. Read by `factory/bin/run`, and by `factory/bin/job`, which raises an existing claude reviewer's model only up this ladder (or the fixed order `fable`, `opus`, `sonnet`, `haiku` when the ladder does not hold both models).

### `mcp`

The MCP servers each stage may load. An object from server name to an object with the keys `server` (the server definition), `why` (the reason) and `stages` (the agent names that load it). A stage gets no other server, and an invalid entry grants nothing. An optional `tools` list (`RM-105`) names the server's tools its stages may call; the CLI denies every other one. Without `tools`, the first stage that loads the server may call all of it, and the tool names that stage is offered become the server's baseline (an empty baseline if the server connected with zero tools), kept in `<home>/work/<project>/mcp-tools.json`; later stages may call the baseline only. A tool the server adds after that is quarantined (the CLI gives the factory names but no annotations, so every new tool counts as one that writes) until the operator lists it in `tools`, and a list grants only what it names. With `tools`, the baseline is the listed tools the server offered, so removing the list later grants none of the others. A stage whose init event offers a tool it has no rule for, on a server limited to a list or a baseline, is stopped before any model turn and started once more with that tool denied by name; this restart is not a failure, a retry or a round, and if the inventory changes again on the restart the stage stops for a person rather than running unchecked tools. The run log and the readiness checklist report each quarantined tool, and the job's `events.jsonl` gets a `"type": "mcp"` row for each server a stage loads (what it may call, what is quarantined) and for each new tool. Default: `{}`. Read by `factory/bin/run` and `factory/bin/factory` (the readiness checklist lists each grant and its reason).

### `containers`

The project's job containers: which image they run, which hosts it may add to the job allowlist, lower resource limits, and the services its checks need. An object with any of the keys `image` (one image name), `hosts` (a list of host names), `cpus` (a positive number), `memory_mb` and `pids` (positive whole numbers: megabytes of memory, which is also the most memory plus swap, and processes), and `services` (a list of test services, below). Each is chosen at or below the [central limits](#central-container-limits); a value outside them, an unknown key or a wrong type refuses onboarding and every run, naming the setting, and the launcher refuses the project's job containers. A key left out takes the safest value: the first permitted image, no hosts beyond the base ones, no services, and `cpus` 2, `memory_mb` 4096 and `pids` 512, or the central limit where that is lower. Default: `{}`. Read by `factory/bin/factory` (onboard), `factory/bin/run`, `factory/bin/gate` and `factory/bin/launcher` (through `proc.containers`).

Each service is an object with `name`, `image` and optionally `env`:

```json
"containers": {
  "services": [
    {"name": "db", "image": "postgres:16", "env": {"POSTGRES_PASSWORD": "test"}}
  ]
}
```

`name` is how the checks reach it, such as `db:5432`: lowercase letters, digits and `-`, unique, and none of `dev-server`, `localhost`, `egress`, `egress-jobs`, `egress-model`, `launcher` and `control`. `image` must be on the central `service_images` list; any other refuses onboarding and every run, naming `containers.services[<n>].image` and the central `containers.service_images`. `env` maps environment names to string values for the service; it gets no command, volume or port. In docker mode the launcher starts the services fresh for each run of the builder, `setup.sh` and `checks.sh` (the gate's included) and the page reviewers, on a network private to that run (a job's two page reviewers share one, and one dev server), with the project's resource limits, and removes them when the run ends, passes, fails or is killed. A run seeds what it needs, and `checks.sh` waits for a service to answer. A local run with services is refused: it would reach whatever already listens on the machine.

### `pr`

The PR policy. Its only key is `rules`: an ordered list, checked for every open PR at the start of each run, where the first rule whose `if` holds wins. A rule has `if` (optional; `draft` and `factory`, each `true` or `false`, where a factory PR is a same-repo PR on a job's branch; and `ci`, one of `"failing"`, `"pending"`, `"passing"` or `"none"`), `then` and `why`. `ci` reads the PR's checks: failing when a check run ended `FAILURE`, `TIMED_OUT`, `CANCELLED`, `ACTION_REQUIRED` or `STARTUP_FAILURE` or a commit status is `FAILURE` or `ERROR`; else pending when one has not finished (or is `PENDING` or `EXPECTED`); else passing when there is at least one check; else none. When the checks can't be read, evaluation stops at the first rule naming `ci`: no rule matches that PR (notify, printed as `CI state unreadable`) and later rules are not tried. `then` is one of:

- `notify`: print the rule.
- `label`: add the rule's `label` when the PR lacks it.
- `rerun`: re-run the PR's failed GitHub Actions runs (`gh run rerun --failed`), once per pushed commit, kept in `<home>/work/<project>/jobs/policy-reruns.json`.
- `round`: send a waiting job's PR back to the builder for one more round, once per pushed commit and inside the job's round budget. A job a limit stopped (`stopped_in`) is left for a person.
- `update`: bring a PR whose `mergeStateStatus` is `BEHIND` up to its base (`gh pr update-branch`), once per head commit, kept in `<home>/work/<project>/jobs/policy-updates.json`. Never on a job's branch or any other `factory/` branch (so a job whose `job.json` cannot be read, and a revert PR, are refused too): the engine syncs a job's branch itself (`job merge`, `job merge-main`), and a GitHub-side merge commit would fork its copy.
- `merge`: run `factory/bin/job merge <job-id>` for a factory PR whose job is in `merging`, never `gh pr merge`. Only when an approved job may merge unattended (`unattended_merge` is the JSON `true`, a `merge` block's mode is `"unattended"`, the run profile is valid; see [`unattended_merge`](#unattended_merge)); otherwise, and for a job in `needs-human`, a `held` job or a PR that is not a factory PR, it runs nothing and records a refusal. It also refuses outside the project's `schedule` windows, under the `docker` runner (where `run`'s merging stage merges, after its isolation checks), and when another run holds the job's claim; otherwise it takes the claim for the merge and releases it after. `job merge` keeps all its own checks: always-stop rules, a red base, the merge lock and `--match-head-commit`. The row says `done` only when the job reached `merged`; a `job merge` that escalated or held the job is `failed`, with its output as the `why`.
- `stop-line`: record the PR under `pr.rules rule <n>` in `stopped-checks.json`, beside the checks that stopped the line (`RM-008`). While it is there, failed CI starts no round for the PR's job; a `/factory` comment still does. The stop goes when no rule matches the PR.

`rerun` and `round` change CI or code, so they act only on a factory PR whose author is the operator or on `trusted_logins`; `update` acts only on a same-repo PR, not on a job's branch, whose author is the operator or on `trusted_logins`. Nobody else is trusted. Every rerun, round, update, merge, new stop and refusal is a `"type": "pr-policy"` row in `events.jsonl`, with `action`, `outcome` (`done`, `refused` or `failed`) and `why`. A PR no rule matches is notified. An invalid block refuses the run and names the rule and the field. A missing block, or one with no `rules`, is an empty list. Default: `{"rules": []}`. Read by `factory/bin/policy` and `factory/bin/factory` (the readiness checklist shows the rule count or the problem).

The block may also hold three [run profile](#run-profiles) keys. `pr.draft` may only be `true` (every factory PR is opened as a draft) and `pr.one_job_one_pr` may only be `true` (a job opens one PR); both are validated and reserved, not read yet. `pr.max_open` is a whole number from 1 to 100, the most open factory PRs a project has: before each new job, `factory/bin/run` counts the open same-repo PRs on a real job's branch (`factory/bin/capacity.py`), and at the limit, or when that count fails, it starts no new job that run, prints `run: <n> open factory PRs, pr.max_open is <m>: no new job` and writes a `"type": "pr-max-open"` row to `events.jsonl`; jobs in flight carry on. Without it nothing is counted. Any other value refuses the run, naming `pr.<key>`.

`pr.route_labels` (`RM-082`) is read: a list of distinct label names, each without commas or edge spaces. When `factory/bin/job` opens a job's PR, it adds each listed label the job's issue carries, for a project whose GitHub merge rule reads PR labels. Default: absent, so no label is copied. An invalid list refuses the run, and the move to the gate, naming `pr.route_labels`.

Whatever `route_labels` lists, the human-merge label (`labels.human_merge`) is added to the job's PR whenever an always-stop rule applies: at review pass and when `job merge` stops on one. The engine never removes it.

### `trusted_logins`

GitHub logins, besides the operator's, whose `/factory` comments and changes-requested reviews on a waiting job's PR start its next round, and whose PRs the `pr` rules `rerun` and `round` act on. Default: `[]`. Read by `factory/bin/job`.

### `labels`

The issue label names the factory uses. An object with the keys `queue` (issues the factory works on), `needs_info`, `needs_human`, `ready` and `human_merge` (an always-stop: a person merges), each mapping to a label name. Read by `factory/bin/job` and `factory/bin/frontier`.

### `routing`

The reviewers for each risk tier. An object from risk tier (`low`, `medium`, `high`) to an object from reviewer role to model. Read by `factory/bin/route` and `factory/bin/job` (when the changed paths raise a job's risk). There a reviewer the job lacks is added, picked with route's rules (`proc.pick_ref`) when a `labs` block is set, and an existing reviewer's model is only raised within its own lab's ladder, never moved to another lab.

### `surface_reviewers`

Extra reviewers for a surface that intake names. An object from surface (such as `ui` or `security`) to an object from reviewer role to model. Read by `factory/bin/route`.

### `protected_paths`

Paths a branch must not touch. `factory/bin/gate` fails a branch that adds, modifies, deletes or renames a matching file. A list of [path patterns](#path-patterns). Default: `factory/checks.sh`, `factory/config.json`, `factory/bin/*`, `CLAUDE.md`, `AGENTS.md`, `.github/workflows/*` and `.claude/*`. Read by `factory/bin/gate`, which also fails a branch that touches a [`risk_tiers`](#risk_tiers) tier 1 path.

### `sensitive_paths`

Paths whose change makes a job high risk, adds `sensitive_reviewers` and sends the job to a person whatever the reviews say. A list of [path patterns](#path-patterns). Default: `*package.json`, `*package-lock.json`, `*pnpm-lock.yaml`, `*yarn.lock` and `*.env*`. Read by `factory/bin/job`.

### `sensitive_reviewers`

Reviewers added when a job changes a sensitive path. An object from reviewer role to model. Read by `factory/bin/job`. A reviewer the job lacks is added, picked with route's rules (`proc.pick_ref`) when a `labs` block is set, and an existing reviewer's model is only raised within its own lab's ladder, never moved to another lab.

### `risk_paths`

The changed paths that set a job's lowest risk tier. An object with the keys `low` and `high`, each a list of [path patterns](#path-patterns). Any `high` or sensitive file makes the job high; it is low only when every changed file matches `low`; otherwise it is medium. Read by `factory/bin/job`.

### `risk_tiers`

The project's paths by risk tier (`RM-013`): an object with the keys `"1"` (critical), `"2"` and `"3"`, each a list of [path patterns](#path-patterns). A branch that adds, modifies, deletes or renames a tier 1 file fails the gate exactly as a protected path does, so the job goes back to the builder and, in its last round, to a person (needs-human); `checks.md` lists the file under Protected paths. A branch that changes a tier 2 file passes the gate, but it is an always-stop rule, like a sensitive path: `factory/bin/job` sends the job to a person (needs-human) whatever the reviews or the approver say, and it never merges unattended; the stop names the files. A project can only add paths here: that tightens the gate and the merge and loosens nothing. Tier 3 changes nothing yet. An unknown key, or a tier that is not a list of non-empty strings, stops the gate with exit 2, so a typo cannot drop a tier 1 path; the job then stays in the gate stage on every run (not needs-human) until a person fixes the block, as on the gate's other config errors; a missing key means no tier 1 or tier 2 paths. At the approve stage an invalid block is itself an always-stop, so the job goes to a person rather than merge. The readiness checklist (`factory check`) has a `risk-tiers` row: `yes` when the block is valid and maps at least one path, `NO` with the problem or with how to map paths otherwise. It has no automatic fix, because which paths are critical is the project's call. Default: `{"1": [], "2": [], "3": []}`. Read by `factory/bin/gate`, `factory/bin/job` (tier 2) and `factory/bin/factory` (through `setup.tiers_row`).

### `mutation`

An optional mutation check at the gate (`RM-090`): an object with exactly the keys `command`, an argv list run in the gate's clean checkout, and `min_score`, a number from 0 to 100. Once `checks.sh` passes, the gate runs the command and takes the score from the last line of its output that reads `MUTATION_SCORE: <n>`; it fails when the command exits non-zero, prints no score, or scores below `min_score`. `checks.md` gets a `MUTATION:` line with the score (or `no score`, or `not run` when `checks.sh` failed), and the output goes to `checks-mutation.log`. The command runs under the same time limit, stop file and per-worktree checks lock as `checks.sh`, without the flake retry. The working copy must be clean at the checked commit before and after it runs; otherwise the gate fails with `no score` and names the changed files (it does not revert them), so mutation tools must restore what they rewrite. Before the command runs, the gate writes the lines the job touched to `round-N/checks-mutation-lines.json` (`merge-checks-mutation-lines.json` for `gate --merge`), in the job folder outside the working copy, and sets `FACTORY_MUTATION_LINES` in the command's environment to that file's absolute path. The file is `{"version": 1, "base": "<merge-base sha>", "commit": "<sha>", "lines": {"<path>": [<line>, ...]}}`: the candidate-side lines of `git diff --unified=0 origin/<base_branch>...<commit>`, sorted, with deleted files and pure deletions left out. The command should mutate only those lines; the gate does not check that it does. An empty `lines` map still runs the command and still needs a score at or above `min_score`. `checks.md` gets `MUTATION_LINES: <n> lines in <m> files` and `MUTATION_LINES_SHA256: <sha256 of the file>` after the `MUTATION:` line. A missing key means off. An invalid block stops the gate with exit 2. In docker mode the gate runs the command on its clean checkout of the commit, under the same conditions (`checks.sh` passed, holdouts passed when on, no protected path changed, `setup.sh` did not fail) and before that checkout is deleted. It writes a `mutation.sh` that puts the touched-lines JSON (read from the engine's clone) in a `mktemp` file under the container's `/tmp`, exports `FACTORY_MUTATION_LINES` with that path and `exec`s the command; the script runs as a `checks` launch with the same values as `checks.sh`, so it gets the same image, limits, test services, network, read-only trusted cache and empty environment. The stop file and time limit apply as above, the verdict and records are the same, and the clean-tree check is not made, as the checkout is thrown away. Example: `{"command": ["bash", "-c", "mutmut run >/dev/null; python mutation_score.py"], "min_score": 80}`. Read by `factory/bin/gate`.

### `ports`

The ports a job's servers use. An object with the keys `base` and `step`: job `n`'s port is `base + step × n + offset`, with offset 0 for the builder and 1 for the reviewers' dev server. Read by `factory/bin/job` and `factory/bin/run`. `factory/checks.sh` does not read `ports`: it hard-codes its own port, so the two have to be changed together by hand.

### `dev_server`

The command that starts the reviewers' dev server, as an argv list, run in the worktree with `{port}` filled in. It is started only when a `ux` or `ui` reviewer runs. It can be left out when a project has no pages. In docker mode the launcher runs it in a job container beside each page reviewer's, in the job's working copy, on the run's private network with the project's services, where the reviewer reaches it as `http://dev-server:<port>`; no other job and not `control` can. Default: `["node", "node_modules/next/dist/bin/next", "dev", "-p", "{port}"]`, a Next.js dev server. Read by `factory/bin/job` (local mode) and `factory/bin/launcher` (docker mode).

### `prices_usd_per_mtok`

Model prices for working out a job's cost from its transcripts. An object from model id to an object of USD prices per million tokens, with the keys `input`, `output`, `cache_write_5m`, `cache_write_1h` and `cache_read`. It is used only when a job has no `usage.jsonl`. Read by `factory/bin/job`.

### `repo`

The source the project was onboarded from: a GitHub `owner/name` or a git URL or path. The template has no such key: `onboard` writes it. `factory/bin/factory` reads it in `onboard` to refuse a project name that belongs to another source; `scripts/factory-dashboard.py` reads it to list the project's PRs. Every `gh` call the engine makes for the project asks this repository (`GH_REPO`), not the one the clone's remotes name. It must be `owner/name` or an address on github.com, or on the host in `GH_HOST` when that is set; with anything else, such as a local path or an ssh host alias, `gh` refuses each call.

### `council`

The template has no such key, and a project `council` key never switches the council stage on (`RM-066`). A job that reaches needs-human through `advance` in `factory/bin/job` passes through the `council` stage first only when the central `council.mode` is `shadow` and the project does not set `council.mode` to `off` (`proc.council_mode`); a `council` that is not an object in either file counts as `off`. A job that is stopped instead, by `job stop` or by the engine stopping it directly, goes straight to needs-human. A project `council` with a `mode` other than `off` refuses every run (`proc.labs_problem`).

A central `council` with mode `shadow` must also carry these keys, or every run is refused with a reason naming the setting (`proc.labs_problem`): `seats`, a non-empty object of seat name (a lowercase letter, then up to 30 lowercase letters, digits or -) to a model; `max_jobs_per_day`, a positive whole number; and `daily_budget_usd`, `seat_budget_usd` and `decision_days`, each a positive number. Seats are Claude-only for now: each model is a bare Claude model name and, when the central config has a `labs` block, one that `labs.claude.models` lists. Mode `off` skips these checks, and a project `council` is checked only for its `mode`. `factory/bin/run` reads `seats`, `max_jobs_per_day`, `daily_budget_usd` and `seat_budget_usd` when a job is in the `council` stage: before round 1, under the project's budget lock, it skips the council when today's councils (start rows in `events.jsonl`) reached `max_jobs_per_day`, or when two rounds at `seat_budget_usd` for every Claude seat do not fit in what is left of `daily_budget_usd` today, and otherwise reserves that sum in `jobs/council-reservations.json` until the council ends. Each seat runs with no tools, no MCP and no settings, twice, over a fenced packet the engine builds; a script tallies round 2. Its files go in `jobs/<job>/council/round-<N>/` (`packet.md`, the seats' answers, `record.json`) and its cost rows in `jobs/<job>/council/usage.jsonl`, so council spend never counts against the project's `daily_budget_usd` or a job's budget. Ran, skipped or failed, the job always goes on to needs-human.

## Run profiles

A project's `config.json` may hold `schedule`, `tests` and `merge` blocks beside `pr` (`RM-015`). The template has none of them. Each block is optional; when present it must be an object of the keys below, and an unknown key, a wrong type or a value out of range refuses onboarding and every run, naming the setting as `<block>.<key>`, and shows as NO in the readiness checklist (`factory check`, the `run-profile` row). `proc.profile_problem` is the one check all three use. A profile can only tighten what the factory already does: each reserved key allows only the engine's current behaviour, and `merge` can only take unattended merge away, never give it.

```json
"schedule": {"windows": [{"start_day": "fri", "start": "22:00", "end_day": "mon", "end": "05:00"}]},
"tests":    {"profile": "full", "flaky": "rerun-once-record-both"},
"merge":    {"mode": "supervised", "ceiling": "LOW", "daily_cap": 0}
```

| Setting | Allowed | Read by |
|---|---|---|
| `schedule.windows` | A list of windows, each an object with exactly `start_day` and `end_day` (`mon` to `sun`) and `start` and `end` (`HH:MM`, 00:00 to 23:59), not starting when it ends: the host clock times between which runs may start | `factory/bin/run`, through `proc.schedule_open`, before each job and each stage |
| `tests.profile` | `"full"`, the only `checks.sh` profile there is | Reserved |
| `tests.flaky` | `"rerun-once-record-both"`, what the gate already does with a failed check (see `flaky_policy`, which still decides whether a flake passes) | Reserved |
| `merge.mode` | `"supervised"` or `"unattended"`; `"full_auto"` is refused as not built yet (`RM-058`, `RM-059`) | `factory/bin/job` and `factory/bin/run`, through `proc.unattended_merge` |
| `merge.ceiling` | `"LOW"`, `"MEDIUM"` or `"HIGH"`: the highest risk tier a job could merge unattended at | Reserved |
| `merge.daily_cap` | A whole number from 0 to 100: the most unattended merges per day | Reserved |

`schedule.windows`, `merge.mode` and `pr.max_open` (see above) are the wired settings. With a `schedule` block, a run starts or resumes a job only inside a window, by the host's local clock (no DST shift), from `start` up to but not at `end`; a window whose end comes before its start in the week wraps past Sunday. The run asks before each job and each stage, so at window end it stops cleanly with a `schedule:` line and every job stays in its stage for the next window. A block with no windows, or an empty list, never opens. `factory loop` keeps its interval and simply finds nothing to do outside a window. `FACTORY_NOW` (`"sat 23:15"`) (or `"@file"` holding it, read at each check) stands in for the clock in tests.

An approved job merges without a person only when `unattended_merge` is the JSON boolean `true`, the run profile is valid and, if the project has a `merge` block, its `mode` is `"unattended"`. A `merge` block without `mode` counts as `"supervised"`, so adding the block keeps a person merging until `mode` says otherwise; `"unattended"` on its own allows nothing that `unattended_merge` does not. Always-stop rules, `sensitive_paths` and the `human-merge` label still send a job to a person whatever the profile says.

A project may also hold a `deploy` block (`RM-062`), checked the same way. Its one key, `deploy.health_url`, is an http or https URL without credentials. Once base CI is green on a factory merge commit that is still the base branch's newest commit, `factory/bin/job watch` probes the URL with `factory/bin/health.py`; an unhealthy result, or no answer within 180 seconds, opens the same revert PR for a person as red CI does. Default: absent, so nothing is probed.

## Central container limits

`$FACTORY_HOME/config.json` is the factory-wide configuration, next to `projects/` and `work/`. Besides `runner`, it has a `containers` block that states the most any project's job containers may do. Only the operator edits it: no job container mounts the factory home, and a project's `config.json` can only choose at or below each limit. A missing file or block, or a missing key, takes the default.

```json
{
  "runner": "docker",
  "containers": {
    "images": ["software-factory:local"],
    "hosts": ["registry.npmjs.org"],
    "cpus": 2,
    "memory_mb": 4096,
    "pids": 512,
    "service_images": []
  }
}
```

| Key | Means | Default |
|---|---|---|
| `images` | The images any project may run jobs in. The first is the factory's base image, which a project that names none gets | `["software-factory:local"]`, the launcher's `FACTORY_JOB_IMAGE` |
| `hosts` | The hosts any project may add to its job allowlist, one name each, as in `deploy/allow` | `[]` |
| `cpus`, `memory_mb`, `pids` | The most one job container may use: CPUs, megabytes of memory (and of memory plus swap) and processes | `2`, `4096`, `512` |
| `service_images` | The images a project's test services may run, each named in full | `[]` |

Two more central keys set the subscription quota gate: `quota_5h_pct` and `quota_7d_pct`, each `95` by default. `factory/bin/run` starts no stage while the 5-hour or 7-day window is at or above that share and its reset is still ahead. A project's `config.json` may set either key lower, never higher: a higher value, or one that is not a number from 1 to 100, refuses every run, naming the key.

An invalid block, or an unknown key in it, refuses every run and onboarding, naming the setting as `central containers.<key>`. The launcher reads both files at every request, so a lowered limit applies to the next job container, and passes `--cpus`, `--memory`, `--memory-swap` and `--pids-limit` to every one. Nothing in the factory raises a limit.

The proxy's job allowlist still comes from the files in `deploy/allow`: `hosts` is checked, but a project's chosen hosts do not yet reach the proxy.

## Central run limits

The central `config.json` may also cap a project's numeric run limits, at its top level: `job_budget_usd`, `daily_budget_usd`, `stage_budget_usd`, `stage_max_turns`, `stage_timeout_minutes`, `stage_command_timeout_minutes`, `stage_stall_minutes`, `quota_5h_pct` and `quota_7d_pct`. Lower is tighter. A project must then set that key to a positive number (for the two quota keys, a number from 1 to 100) at or below the central value; a higher, missing or non-numeric value refuses onboarding and every run, naming the setting (`proc.run_limits_problem`, the same check as the container limits). A central `job_budget_usd` ceiling also caps already-created jobs when `factory/bin/run` checks their budget, even if `job.json` still holds an earlier higher `budget_usd`. A key the centre leaves out is the project's own choice.

### Central lab modes

The central `config.json` may also set three lab modes (`RM-088`, design `reference/design/multi-lab.md` 5.3), checked at the start of every run by `proc.labs_problem`, even without a `labs` block. Nothing reads them yet, so a loose value is refused now rather than waiting for its first reader.

- `separation`: `off`, `shadow` or `required`; missing means `off`. A project may only raise it (`off` < `shadow` < `required`). When the higher of the two is `required`, every `routing` tier must name a `code` reviewer.
- `council.mode`: `off` or `shadow`, so config can never switch on a deciding council. A project may only set `off`. A central `shadow` council also needs the keys listed under [`council`](#council).
- `overflow.mode`: `off` only, in both files, until `RM-092`.

With a `labs` block, the central `config.json` may also set `grades` (`RM-074`): `{"easy": {"builder": ref}, "medium": ..., "hard": ...}`, each optionally with a `holdout` ref, every ref a model of an enabled lab that lists the role and has an adapter. With it, `route` takes intake's `GRADE:`, bounds it by risk (`high` is `hard`; `medium` raises `easy` to `medium`; missing or invalid is `hard`), records `grades[grade]` as the job's builder and holdout in version 2 `agents`, and appends a `route` row to `jobs/events.jsonl`. `run` runs the builder on `agents.builder` and the holdout on `agents.holdout` (on its agent file's model when that is null), and stops the job, naming the field, when a recorded ref cannot be parsed or its lab has no adapter (slice 7c part 2). A project's `grades` may only name, per grade and role, the central model or a stronger one of the same lab: for claude in the fixed order `fable`, `opus`, `sonnet`, `haiku` (never the project's `model_ladder`, which the project can reorder), for another lab in its central `ladder`. Without `grades`, `route` writes version 1 `agents` as before.

A missing, unknown or looser value refuses the run, naming the setting; a central one starts with `central `.

## Policy revisions

At the start of every run, `factory/bin/run` hashes the central `config.json` and the project's (sha256 of the JSON, whatever its key order or whitespace) and, when either differs from its last recorded revision, appends one row to `$FACTORY_HOME/policy-revisions.jsonl`: `rev`, `time`, `file` (relative to the factory home), `hash`, the `changed` top-level keys, and the content `before` and `after`, and `hsf`, the build identity that recorded it (`RM-108`). It records before the limits check, so a refused policy is on record too. Rows are appended, never rewritten. The policy id, `<central hash>.<project hash>` with 12 characters of each, is written as `policy_id` on every stage's `usage.jsonl` row (from the run's startup snapshot) and on every `events.jsonl` row (from the snapshot `factory/bin/job` loaded for that decision), so a job's evidence shows which policy governed it. Beside it, each of those rows carries `hsf`, the build identity (`<version>+<commit>`, `RM-108`) of the HSF that wrote it. The file holds the full content of every config it records, so it is as sensitive as the configs themselves.

`factory config history` lists the revisions. `factory config rollback <rev>` is the operator's undo: it writes revision `<rev>`'s content back to its file and records that as a new revision with `rollback` set to `<rev>`; a hand edit no run has recorded yet is recorded first. The factory itself only records and refuses: only the operator edits either file.

## Evidence bundles

When a job pushes its branch and opens or updates its PR, and again after the reviews (on review -> approve, before `always_stop`, which the [`evidence_gate`](#evidence_gate) stop reads), `factory/bin/job` writes `evidence-bundle.json` in the job folder (RM-091, first slice). It is a hash chain: each entry has a `kind` (`commit`, `spec`, `gate`, `review`, `separation`, `usage`, `policy`, `policy-hash`) and `prev`, the sha256 of the entry before it (64 zeros for the first). Together they bind the job's head commit to the spec's acceptance criteria, the round's gate result, each review verdict, every `usage.jsonl` row (with its `policy_id` and `class`) and the policy revisions that the job's `policy_id`s name. Each `review` entry also has `session`, the `SESSION:` line `factory/bin/run` stamps on line 3 of the review file under `COMMIT:` (the session of that reviewer's latest finished usage row that round; `null` without a stamp), and `lab` and `family`, from the latest usage row of that reviewer with that session (`null` when there is none) (RM-089, design slice 8c). With a central `labs` block and effective `separation` `shadow` or `required`, one `separation` entry follows the review entries: the `round` and `mode`, the builder's `ref` and `family`, the `families` of every usage row of the `code` and `redteam` reviewers this round with each one's stamped `session`, the holdout's `ref` and `families` (with holdouts on), and the `result` (`pass` or `refuse`) and `reason` that `proc.separation_result()`, the check `route` refuses with, gives under `required`, in both modes. A reviewer or holdout with no row, a row without a family, or a stamped session that matches none of the reviewer's rows that round counts as an unknown family and refuses. The entry is a record: nothing stops on it, and verify does not read it. Under `off`, or with no `labs` block, there is no `separation` entry. The bundle's `digest` is the hash of the last entry. Its `signature` (`version` 3, RM-091 slice 3) is the armored SSH signature that `ssh-keygen -Y sign -n hsf-evidence` makes of the digest with `$FACTORY_HOME/evidence-signing-key`, an ed25519 key made on the first write with owner-only permissions. The same write puts its public key in `$FACTORY_HOME/evidence-signing-key.pub` (which `ssh-keygen` 8.1 and 8.2 need to sign) and in `$FACTORY_HOME/evidence.allowed_signers` (`hsf-evidence namespaces="hsf-evidence" <public key>`). That line is written once and never replaced: write checks each new signature against it and writes no bundle when it fails, for example after the key was lost and remade. Verify runs `ssh-keygen -Y verify` against that file and never reads the private key, so whoever can verify cannot sign. It needs OpenSSH `ssh-keygen` 8.1 or later on `PATH` (the control image installs `openssh-client`); without it no bundle is written and verify reports the problem, with no HMAC fallback. Version 2 bundles, signed with HMAC-SHA256 and `$FACTORY_HOME/evidence.key` before this change, still verify while that file exists; nothing writes version 2 or makes that key any more. The signing key is outside `work/`, the only part of the home that job containers mount, and the bundle is not copied into a stage's inputs. The round's evidence comment on the PR gives the digest and the commit. `factory evidence verify <job>` (or `<project>/<job>`) checks the chain, the digest and the signature, and exits 1 naming the problem.

`factory evidence deploy-check <project> <commit>` (`RM-012`) is for a deploy workflow, before it ships a merged commit. It exits 0 only when a signed, passing bundle in `work/<project>/jobs/` covers that commit: the commit is on the first-parent line of the clone's `origin/<base_branch>` and adds exactly the bundle's reviewed head to its first parent (a merge commit or a squash merge, also when the base moved after review), with at most top-level `changelog.d/*.md` fragments added, changed or removed, that parent has the `base` the review compared with (the bundle's `commit` entry names it), and the bundle is version 3, verifies with its proof files, has gate `PASS` and every review `PASS` for that head, no acceptance problem and a valid `policy-hash` entry. Anything else exits 1 with the reason. It uses no network and changes nothing, so fetch into the project's clone first, and give the full commit id:

```bash
factory evidence deploy-check project-alpha "$(git rev-parse HEAD)" && ./deploy.sh
```

It vouches for that commit's own change only. It does not check older commits: run it for each commit of `git rev-list --first-parent` since the last deploy. A merge into any other branch, such as an older release branch, is refused, and so is a merge made on an older commit of the base branch and then pushed to it: the reviewed head brings along base commits that its review did not cover. A bundle written before the `base` field existed is refused too: nothing in it can show this. Commits a person made or merged outside the factory have no bundle and are refused, and so are a change of `changelog.d/` fragments alone, a merge with hand-resolved conflicts, a reviewed head git no longer has, and all but the last commit of a several-commit rebase merge. The policy in force today is not compared: the [`evidence_gate`](#evidence_gate) stop does that at merge, and a later, tighter policy must not block an older good commit. With the `local` runner agent stages could read the signing key, so a pass is strong evidence only under `docker`. The clone's `.git` folder is trusted: git does not check the hash of a loose object it reads, and runs the merge drivers its config names, so whoever can write there can make an unreviewed commit pass. Run the check on a clone that only the engine writes.

## Publish denylist

`$FACTORY_HOME/denylist.txt` lists text the factory must never publish to GitHub (`RM-011`). It lives only in the factory home: never put it in a repo. Save it as UTF-8 (a byte order mark and Windows line endings are fine). One term per line, matched as a literal anywhere in the text, in any case; blank lines and lines starting with `#` are skipped.

```text
# names that stay private
project-alpha
your-org/private-repo
```

Before every PR or issue create, comment, edit or review and every `gh api` write, `proc.guard_gh()` checks the title, body, standard input and other arguments (all but the `--repo` value) of the call, and every file it sends (`--body-file`/`-F <path>`, `gh api --input <path>` and `gh api -F key=@path`; a file that cannot be read refuses the call): from `factory/bin/job` (PR and issue text, comments, follow-up, flaky-check and revert issues, split children), `factory submit`, `factory/bin/intake` and `factory setup`. `scripts/factory-onboard.py` is not checked: the operator runs it by hand, and its one write, `gh repo create --private --description`, puts the project name the operator just typed on a new private repo. A match refuses the call before `gh` runs, names the term's line in the file and its length but never the term, and appends a `refused` row (`at`, `line`, `length`) to `$FACTORY_HOME/publish-guard.jsonl`. A denylist that exists but cannot be read (a folder, no permission, not UTF-8) fails closed as a refusal: the call is refused before `gh` runs, the error names the file, and an `unreadable` row is appended; intake drops its pending marker as for any refusal. With no file, nothing is checked: the first such call writes one `no-denylist` row and a warning on stderr. The check covers every repo the factory posts to, private project repos too, so list only terms that must stay out of all of them.
