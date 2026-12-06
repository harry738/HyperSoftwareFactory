# Open contracts, assurance packs and thin distribution — design

**Status:** proposed, for the operator's review. Docs only; nothing here is built.
**Build plan:** [`RM-100`](../build-plan.md#feature-register) (Open Standard Contracts & Pluggable Assurance Packs, Phase 5) and [`RM-076`](../build-plan.md#feature-register) (Plugin / thin-client distribution over the container engine, Phase 5). See also the strategic path ("Option C") at the top of the [build plan](../build-plan.md) and the Phase 5 section.
**Scope:** freeze the five internal boundaries the build plan names as versioned contracts, with a conformance test for each; add assurance packs as a sixth kind of gate input; package the existing container deployment so an operator can install it in one step. Nothing else changes.

## Problem

The build plan promises five versioned contracts (CLI Harness, Launcher Socket, Policy Schema, Signed Evidence Bundle Manifest, Pluggable Assurance Packs). Today two of them exist only as behaviour inside scripts, one is versioned but undocumented outside a docstring, one has a version integer but no rule for what changes it, and two do not exist yet:

- The launcher's request format is defined only by the docstring and `FIELDS` in `factory/bin/launcher`. It carries no version. A control container and a launcher from different builds would fail in ways that depend on which field changed.
- The policy schema is `schema_version` 1 (`proc.CONFIG_SCHEMA`, RM-108), spread across `proc.containers`, `proc.run_limits_problem`, `proc.profile_problem`, `proc.pr_rules_problem`, `proc.risk_tiers_problem` and `reference/config.md`. An unknown top-level key is not refused, so a config written for a newer engine with a new tightening key is silently loosened by an older engine.
- The evidence bundle has `"version": 1` (`evidence.VERSION`), but no rule says whether adding an entry kind changes it, or what a verifier does with a kind it does not know.
- The CLI Harness contract depends on `RM-088`, which is proposed and not built.
- Assurance packs do not exist. Project-specific verification lives in each project's private `checks.sh`, so every project rewrites the same kinds of checks (browser smoke, API contract, SQL row-level security), and the evidence bundle cannot say which kinds of assurance ran.
- Installing the factory means cloning this repo and following `deploy/README.md` by hand, including `docker compose ... up -d --build` from source.

## Goals

1. Each of the five contracts has one versioned document, examples of valid and invalid instances, and a conformance test in `scripts/test.sh` that runs the engine's own validator against those examples. A doc that drifts from the code fails CI.
2. Every contract carries a version on the wire or in the file, and every reader refuses a version it does not know (fail closed), as `proc.schema_problem` already does for `config.json`.
3. Assurance packs: project-neutral verification modules, installed and pinned by the operator, selected per project in config, run by the gate in job containers with no credentials, and recorded in the evidence bundle. A required pack that fails, is missing or produces no valid result fails the gate.
4. The central config can require packs for every project; a project can add packs or make one stricter, never remove or weaken a central one (tighten-only).
5. A thin Claude Code plugin installs and drives the existing container deployment from a pinned release, without copying engine code into any project repo and without handling tokens.

## Non-goals

- A hosted service, multi-tenant control plane, pack marketplace or community support (build plan "Not building").
- Running packs that need a model. Packs are deterministic scripts; model-based review stays in the stage agents.
- Changing how agent stages, reviewers or the approver work, or what merges. The gate gets one more kind of input; the merge rules are unchanged.
- Asymmetric evidence signing. It stays the upgrade path named in `factory/bin/evidence.py`; this design only fixes the manifest's versioning rules so that upgrade has a place to land.
- Writing the CLI Harness adapter. That is `RM-088`. This design only reserves its contract slot and its conformance-test shape.
- A JSON Schema dependency in the engine. `factory/` stays standard library only (AGENTS.md). Published JSON Schema files are documentation for outside readers; the engine keeps its hand-written validators, and the conformance tests tie the two together.
- Loading packs from a project's repo. Packs, like `checks.sh`, live where the builder cannot change them (CONTEXT.md, "Project config stays out of the project").

## What exists today

| Contract | Where it lives now | Version today |
|---|---|---|
| Launcher Socket | `factory/bin/launcher`: docstring, `FIELDS`, `ROLES`, `SCRIPTS`, `GIT`, `plan()`, `handle()`, `frame()`; client `proc.launch_request()` and `proc.launch()` | none |
| Policy Schema | `$FACTORY_HOME/config.json` and `projects/<project>/config.json`; `proc.schema_problem`, `proc.containers`, `proc.run_limits_problem`, `proc.profile_problem`, `proc.pr_rules_problem`, `proc.risk_tiers_problem`, `proc.unattended_merge`, `proc.holdouts_on`; revisions in `policy-revisions.jsonl` (`proc.record_policy`); documented in `reference/config.md` (checked by `factory/test_config_doc.py`) | `schema_version` 1 (`proc.CONFIG_SCHEMA`) |
| Signed Evidence Bundle | `factory/bin/evidence.py` (`write`, `verify`, `entry_hash`); entries built by `write_evidence()` in `factory/bin/job` with kinds `commit`, `spec`, `gate`, `review`, `usage`, `policy`; `factory evidence verify` | `"version": 1` |
| CLI Harness | `run_agent()` and `attempts()` in `factory/bin/run`, which build one `claude -p ... --output-format stream-json` command; failure class from `failure_class()` (RM-101) | none; `RM-088` proposed |
| Assurance Packs | none. Nearest pieces: `checks.sh` and the holdout script, both run by `factory/bin/gate` (`run_checks()`, `run_holdouts()`) as launcher role `checks` | — |
| Distribution | `deploy/compose.yaml` builds `software-factory:local` from source; `deploy/README.md` gives the operator's steps; `deploy/verify.py` proves isolation; `factory --version` prints the build identity (`factory/bin/version.py`, RM-108); `.claude/skills/factory/SKILL.md` and `.claude/hooks/no-hand-merge.py` are loaded only from a clone of this repo | image tag `software-factory:${HSF_VERSION}` |

Facts the design depends on:

- The launcher refuses any request whose fields are not exactly `FIELDS` (`plan()` raises `Refused`, reply exit code 2). Adding a field is therefore already fail-closed against an older launcher.
- `proc.schema_problem` refuses any `schema_version` other than `CONFIG_SCHEMA`, and reads a missing one as 1. Onboard, every run and `factory check` call it.
- Script roles (`setup`, `setup-base`, `setup-gate`, `checks`, `bundle`, `sync`, `head`) get no environment values and never join the model network (`plan()`; `proc.launch_request()`). Job containers hold zero real credentials (RM-087; `deploy/verify.py job`, check 7).
- `proc.read_output()` reads one file from a run's output folder without following links, capped at `proc.OUTPUT_LIMIT`.
- The factory home is mounted read-only into the launcher and into no job container (`launcher` docstring). Only `work/` parts are mounted into job containers.

## Design

### 1. The contracts folder

A new top-level folder, `contracts/`, MIT-licensed like the rest of the repo outside `factory/` (see open question 1):

```
contracts/
  README.md                         the five contracts, their current versions, the versioning rules below
  launcher-socket/v1.md             prose spec
  launcher-socket/v1/valid/*.json   requests the launcher must accept
  launcher-socket/v1/invalid/*.json requests it must refuse, each with an "_expect" note of the refusal
  policy/v1.md, policy/v2.md, policy/v{1,2}/{valid,invalid}/*.json
  evidence-bundle/v1.md, evidence-bundle/v1/{valid,invalid}/*.json
  assurance-pack/v1.md, assurance-pack/v1/{valid,invalid}/{manifest,result}-*.json
  cli-harness/v1.md                 written when RM-088 lands
```

One new test, `factory/test_contracts.py`, walks the folder. For each example it calls the engine's validator for that contract (`launcher.plan` with a stand-in `FACTORY_DOCKER`, `proc.schema_problem` and the other `proc` checks, `evidence.verify`, the pack validators below) and asserts that every `valid/` file is accepted and every `invalid/` file is refused. It also asserts that every contract version named in `contracts/README.md` has a folder, and every folder is named in the README. Fixture data uses placeholders only (`your-org/project-alpha`).

**Versioning rules (all five contracts).**

- Each contract has an integer wire version. A reader accepts only the versions it lists, and refuses any other, naming the version it found and the versions it reads.
- A change that a reader of the old version could misread, or could ignore in a way that loosens a control, bumps the integer. "Ignored but tightening" counts as breaking: an old reader that skips a new tightening key is a loosening.
- A purely additive change that old readers can safely ignore (a new optional informational field, a new evidence entry kind with the rule below) keeps the integer and is noted in the contract doc's change list.
- The contract doc's version and the code constant are checked equal by `test_contracts.py`.

### 2. Launcher Socket Protocol v1

Document the protocol exactly as `factory/bin/launcher` implements it: one JSON line per connection with fields `project`, `job`, `role`, `command`, `env`; the role list; per-role rules for `command` and `env`; the reply framing (4-byte big-endian length then bytes, a zero length, then a 4-byte signed exit code); refusal as one frame plus exit code 2; caller hang-up kills the container.

**One change:** a sixth field, `protocol`, an integer. The launcher reads a missing `protocol` as 1 (as `schema_problem` reads a missing `schema_version`) and refuses any value other than 1 with `unsupported protocol <n>; this launcher speaks 1`. `proc.launch_request()` always sends `"protocol": 1`. `FIELDS` becomes `{"protocol", "project", "job", "role", "command", "env"}`, with `protocol` optional.

Why optional on read: `control` and `launcher` run the same image (`x-locked` in `deploy/compose.yaml`), so they upgrade together, but a launcher must not refuse an older control mid-upgrade. Why sent always: from the first build that sends it, a launcher from before this change refuses the request (unknown field), which is the safe direction.

### 3. Policy Schema v1 and v2

`contracts/policy/v1.md` documents schema 1 as built: the central keys (`runner`, `containers` with `images`, `hosts`, `service_images`, `cpus`, `memory_mb`, `pids`, and the `RUN_LIMITS` caps), the project keys listed in `reference/config.md`, which keys are tighten-only and how (`proc.containers`, `proc.run_limits_problem`, `proc.unattended_merge`), and the revision record (`policy-revisions.jsonl`). It links to `reference/config.md` for each key's meaning rather than repeating it; the contract doc owns the structure and the tighten-only rules.

**Schema 2** exists for one reason: the `assurance` block (section 4) tightens, and an engine that reads schema 1 ignores unknown top-level keys. So:

- A config that has an `assurance` key must say `"schema_version": 2`. An engine that reads only 1 refuses it through the existing `schema_problem` path, so an old engine never silently runs without the packs.
- An engine that reads 2 also reads 1. A schema 1 config with an `assurance` key is refused: `assurance: needs "schema_version": 2`.
- `CONFIG_SCHEMA` becomes the set `{1, 2}`; `factory check`'s `schema-version` row reports which one each file uses.

### 4. Assurance packs

#### What a pack is

A pack is a folder with a manifest and scripts, installed by the operator under the factory home:

```
$FACTORY_HOME/packs/<pack-id>/<version>/
  pack.json
  collect.sh        optional: runs with the candidate's code
  judge.sh          required: decides, without running the candidate's code
  ...               any other files the scripts read
```

Reference packs ship in this repo under `factory/packs/<pack-id>/` (GPLv3, as `factory/`), and the operator installs one by copying it into the factory home; the engine never loads a pack from the repo checkout or from a project repo.

`pack.json` (assurance-pack contract v1):

```json
{
  "contract": 1,
  "id": "web-smoke",
  "version": "1.0.0",
  "summary": "Load each listed route and fail on a non-2xx status or a console error",
  "image": "software-factory:local",
  "collect": "collect.sh",
  "judge": "judge.sh",
  "services": false,
  "inputs": {"routes": {"type": "list", "of": "string", "required": true}},
  "timeout_minutes": 10
}
```

- `id`: same rule as a project name (`proc.PROJECT_NAME`). `version`: SemVer.
- `image`: must be on the central `containers.images` list, or the pack is refused (the same check `proc.containers` applies to a project's image).
- `services`: whether `collect` gets the project's test services (`containers.services`). Default false.
- `inputs`: the project-supplied settings the pack accepts, with types from a small closed set (`string`, `number`, `boolean`, `list` of one of those). Unknown input names and wrong types are refused, naming the setting.
- No field can ask for hosts, environment values, mounts, network or a model. Those are not the pack's to choose.

#### Selecting packs (Policy Schema v2)

Central `config.json`:

```json
"schema_version": 2,
"assurance": {
  "installed": {"web-smoke": {"version": "1.0.0", "sha256": "<digest of the pack folder>"}},
  "required": ["web-smoke"]
}
```

Project `config.json`:

```json
"schema_version": 2,
"assurance": {
  "packs": [
    {"id": "web-smoke", "inputs": {"routes": ["/", "/login"]}, "mode": "blocking"},
    {"id": "api-openapi", "inputs": {"spec": "openapi.yaml"}, "mode": "advisory"}
  ]
}
```

Rules, checked by a new `proc.assurance_problem(central, project)` on onboard, every run and `factory check`, naming the setting:

- `installed` is central-only. Its `sha256` is the digest of the pack folder: the sha256 of the sorted list of `<relative path>\0<sha256 of file>` lines over every regular file. A link, a device file or a file outside the folder is refused. The engine recomputes the digest each time it loads a pack, and refuses on mismatch.
- A project may only name installed packs.
- Every centrally `required` pack must be in the project's `packs`, with `mode` `blocking` (the default). A project that leaves one out, or marks it `advisory`, is refused (tighten-only).
- A project may add any other installed pack as `blocking` or `advisory`.
- Inputs are validated against the manifest. A path input is a relative path inside the repo with no `..`, checked the way the gate treats paths.

Each change to either file is already a policy revision (`proc.record_policy`), so adding or removing a pack is on record with its policy id.

#### Running packs

The gate runs packs in `factory/bin/gate`, after `checks.sh` passes and after `run_holdouts()` when holdouts are on, in the same clean checkout (`runs/<job>/gate/work`), for both `gate <job>` and `gate <job> --merge`. Packs run one at a time in the order the project lists them. For each pack:

1. **Load.** Read `pack.json` from `$FACTORY_HOME/packs/<id>/<version>/`, check the digest against `installed`, validate the manifest. Any failure: the pack's result is `FAIL` with the reason; for a `blocking` pack the gate fails.
2. **Collect** (when the manifest has `collect`). A launcher run with role `checks`, as `run_checks()` does today: the checkout writable at `/work`, the trusted cache read-only, the project's test services only when `services` is true, no environment values, no model network. The engine copies the pack folder into the run's `/job` (an extension of `proc.script_run` from one script to one folder) and writes the validated inputs as `/job/inputs.json`. `collect.sh` may write artifacts to `/out`. Its exit code is recorded but does not decide the result.
3. **Judge.** A new launcher role, `assure`: a script role (no environment values, no model network, no services, no cache, no hosts beyond the job network's proxy, which it does not need) with `/work` the same checkout **read-only**, `/job` the pack folder plus `inputs.json`, and `/in` a read-only copy of what collect wrote to `/out`. It runs `judge.sh`, which writes `/out/result.json`. Nothing from the candidate's code runs in this container unless the pack's own judge executes it, which the pack contract forbids.
4. **Read the result.** The engine reads `/out/result.json` with `proc.read_output()` (no links, size cap) and validates it:

```json
{
  "contract": 1,
  "pack": "web-smoke",
  "version": "1.0.0",
  "commit": "<the candidate commit the gate checked out>",
  "result": "PASS",
  "findings": [{"id": "route:/login", "status": "FAIL", "detail": "HTTP 500"}],
  "summary": "1 of 2 routes failed"
}
```

   The result is `PASS` only when the judge exited 0, `result.json` is valid, names this pack, version and commit, says `PASS`, and lists no finding with status `FAIL`. Anything else is `FAIL`.
5. **Record.** `checks.md` gets one line per pack after its existing header lines: `ASSURANCE <id>@<version>: PASS|FAIL (blocking|advisory) <sha256 of result.json>`. The judge's output goes to `assurance-<id>.log` (`merge-assurance-<id>.log` for `--merge`). The gate fails when any `blocking` pack is `FAIL`.

Stop and time limits work as they do for `checks.sh`: the stop file cancels the run and ends the gate with exit 2 and no verdict; a run past the pack's `timeout_minutes` or the project's `stage_timeout_minutes`, whichever is lower, is a `FAIL` with exit 124. Packs are not rerun on failure (the flake rerun is for `checks.sh` only; open question 4).

The local runner (`runner` "local") does not run packs: a project with any `blocking` pack and the local runner is refused at run start, naming `assurance`, because the judge's isolation from the candidate's code is the point of the design and the local runner cannot give it.

#### Evidence

`write_evidence()` in `factory/bin/job` adds one entry per pack that ran in the round:

```json
{"kind": "assurance", "pack": "web-smoke", "version": "1.0.0", "pack_sha256": "<installed digest>",
 "mode": "blocking", "result": "PASS", "result_sha256": "<sha256 of result.json>", "commit": "<candidate sha>"}
```

Evidence Bundle Manifest v1 gets two written rules, neither of which changes `evidence.VERSION`:

- A verifier checks the chain, digest and signature over every entry, whatever its kind (this is what `evidence.verify` already does). An entry of an unknown kind is carried, not dropped.
- A consumer that needs a kind (for example "every required pack has a PASS `assurance` entry for this commit") must find it, and treats its absence as a failure. `factory evidence verify <job> --require-assurance` does this against the central `required` list in force for the job's policy id.

### 5. CLI Harness contract (reserved)

`contracts/cli-harness/v1.md` is written in the slice that lands `RM-088`'s adapter, not before, because documenting an interface that has no implementation would describe nothing. The build plan already fixes its shape (`execute` returns outcome, failure class, `retry_not_before`, usage, cost status and session; `test_environment` returns pass/warn/fail checks). This design adds only the obligations shared with the other four: an integer contract version in every result, refusal of unknown versions, valid and invalid example results under `contracts/cli-harness/v1/`, and a conformance test that feeds them through the adapter's result validator. Until then `contracts/README.md` lists it as "reserved, depends on RM-088".

### 6. Thin distribution (RM-076)

A Claude Code plugin in this repo, under `plugin/` (manifest `plugin/.claude-plugin/plugin.json`), that the operator installs into their own interactive Claude Code session on the host. It contains:

- `bin/hsf`: a standard-library Python script, the thin client. Each subcommand maps to one fixed command line; it builds argument lists, never shell strings, and checks a project name against `proc.PROJECT_NAME`'s pattern before using it.

  | `hsf` subcommand | What it runs |
  |---|---|
  | `hsf install <version>` | clones this repo at tag `v<version>` into a folder the operator names, checks out the tag's commit, and runs `docker compose -f deploy/compose.yaml build` with `HSF_VERSION` and `HSF_REVISION` set; prints the image ID and the commit |
  | `hsf up` / `hsf down` | `docker compose -f <install>/deploy/compose.yaml up -d` / `down` (no `--build`) |
  | `hsf verify` | `deploy/verify.py` in `control`; exit code passed through |
  | `hsf version` | `factory --version` in `control`, compared with the installed tag; a mismatch exits 1 |
  | `hsf onboard`, `hsf check`, `hsf status`, `hsf run`, `hsf evidence` | the matching `factory` command in `control`, as `deploy/README.md` shows |

- A skill that tells the session to use `hsf` for these actions, and the existing `.claude/hooks/no-hand-merge.py` hook, so a session with the plugin cannot merge a factory PR by hand either.

What the plugin does not do: it does not write, read or prompt for `deploy/.env` (it prints the README step that tells the operator to write the two tokens there); it does not merge; it does not change `config.json` (it prints `factory setup` for that); it does not mount the Docker socket into anything; it copies nothing into a project repo. Claude Code itself is still required: the plugin runs inside the operator's Claude Code session, and agent stages still run Claude Code against the operator's subscription through `egress-model`.

"One line" is the plugin install plus `hsf install <version>`. Building from a tagged source checkout keeps the supply chain where it is today (the operator's own build of reviewed source). Pulling a published image by digest is the faster path and is open question 6.

## Control flow

```
factory run  ──>  run.step()  ──>  gate <job>
                                   │ checks.sh            (role checks, existing)
                                   │ holdouts.sh          (role checks, existing, when on)
                                   │ for each pack in project order:
                                   │    load + digest check    (control, factory home read-only)
                                   │    collect.sh             (role checks, writable checkout, optional services)
                                   │    judge.sh               (role assure, read-only checkout, collect output as /in)
                                   │    read /out/result.json  (proc.read_output)
                                   │ checks.md: GATE, ..., ASSURANCE lines
                                   └─> exit 0 PASS / 1 FAIL / 2 no verdict
job ──> write_evidence(): ... gate, assurance*, review*, usage*, policy*
```

## Failure modes

Every row fails closed: the gate fails, or the run or request is refused, naming the cause.

| Failure | What happens |
|---|---|
| Launcher gets `protocol` other than 1 | Refused, exit 2, message names the version; stage fails as any refused launch does today |
| Old launcher gets a request with `protocol` | Refused as an unknown field (existing `plan()` check) |
| Config uses `assurance` with schema 1, or schema 2 on an old engine | Onboard, every run and `factory check` refuse, naming the setting (existing `schema_problem` path) |
| Project omits a required pack, or marks it advisory | Refused at run start by `assurance_problem` |
| Pack not installed, digest mismatch, invalid manifest, image not permitted | That pack is `FAIL`; a blocking pack fails the gate |
| `judge.sh` exits non-zero, times out, writes no result, a link, an oversized or invalid result, or a result naming another pack, version or commit | `FAIL` |
| Stop file during a pack | Run cancelled, gate exit 2, job stays in its stage (as for `checks.sh`) |
| Local runner with a blocking pack | Run refused at start |
| Evidence bundle lacks a required `assurance` PASS for its commit | `factory evidence verify --require-assurance` exits 1 |
| Contract example and engine disagree | `factory/test_contracts.py` fails in CI |
| `hsf version` differs from the installed tag | `hsf` exits 1 and says which |
| `hsf verify` fails | `hsf` exits non-zero; the plugin's skill tells the session not to run jobs |

## Security and trust boundaries

| Container / place | Holds | Runs | New in this design |
|---|---|---|---|
| `control` | GitHub token, factory home (incl. `packs/`, `evidence.key`), job records | the engine | loads and digest-checks packs; validates results; writes `assurance` evidence |
| `launcher` | Docker socket; factory home read-only; no network | starts job containers | role `assure`; optional `protocol` field |
| `egress-model` | the model login | the authenticating proxy | nothing |
| job container, role `checks` (collect) | no credentials, no model network | candidate code and the pack's `collect.sh` | runs `collect.sh` |
| job container, role `assure` (judge) | no credentials, no model network, no services, read-only checkout | the pack's `judge.sh` | new role |
| operator's host session with the plugin | whatever the operator's session has | `hsf` | the thin client; never touches tokens |

Untrusted input paths and how each is contained:

- **Candidate code in collect.** It runs in the same container as `collect.sh` and can rewrite anything collect writes to `/out`. The judge therefore treats `/in` as untrusted data: it parses it, never executes it, and the pack contract requires judges to tolerate malformed artifacts by failing. The design does not claim a pack's verdict is stronger than the evidence it reads; for a pack whose artifacts the candidate can forge, the verdict has the same trust as `checks.sh` today. Packs where the judge can recompute the verdict from the read-only checkout alone (for example a static API-contract diff) need no collect step and avoid this entirely.
- **`result.json`.** Written by pack code, read by the engine with `proc.read_output()` (no links, size cap), validated field by field, and bound to the commit the gate checked out.
- **Pack code.** Trusted only by the operator's pin: the digest in central `installed`. A pack in the factory home is outside `work/`, so no job container can modify it, and the digest is rechecked on every load.
- **Project inputs to packs.** Typed against the manifest; path inputs are relative and confined to the repo.
- **Plugin.** Runs as the operator on the host. Its only inputs are the operator's arguments; it passes them as argument lists after validation.

CONTEXT.md hard rules: rule 5 (secrets outside the sandbox) holds, since no new role gets environment values or the model network; rule 6 (always-stop rules outrank everything) holds, since a pack can only add a failure, never pass a gate that `checks.sh` or protected paths failed; rule 8 (enforce in scripts) holds, since pack selection, the required set and the result check are in `proc` and `gate`, and the plugin's limits are in `bin/hsf`, not its skill text.

## How the operator stays in control

- Only the operator installs a pack (copies it into the factory home) and pins it (writes its digest into central `installed`). No stage or script writes either.
- Only the operator edits central `required`. Projects can only add packs or make them stricter (tighten-only), and every change is a policy revision that `factory config rollback` can undo.
- A failing pack sends the job back to the builder within the existing round limit (hard rule 4), then to the operator, as a gate failure does today.
- Advisory packs record findings without blocking, so the operator can trial a pack on real jobs before making it required.
- The operator still merges, or a session the operator has told to merge green PRs. The plugin ships the no-hand-merge hook and has no merge command.
- The plugin never makes or reads tokens; the operator writes `deploy/.env`, as today.

## Slice plan

Each slice is one PR to the sprint branch, stacked in this order, inside the size cap (about 5 files, about 150 changed lines). Each runs `bash scripts/test.sh` before push and updates `CHANGELOG.md` `[Unreleased]` and, where behaviour changes, `reference/config.md` and the build plan's `RM-100` / `RM-076` rows.

1. **Contracts folder and Launcher Socket v1 doc** (`RM-100`, slice 1). Files: `contracts/README.md`, `contracts/launcher-socket/v1.md`, a few example files, `factory/test_contracts.py`, `CHANGELOG.md`. Acceptance: every documented field, role and refusal in the doc has a valid or invalid example; the test runs `launcher.plan()` with a stand-in Docker on each. Proof: `test_contracts.py` passes; changing one invalid example to be accepted by mistake (or loosening `plan()`) makes it fail.
2. **Launcher `protocol` field** (`RM-100`, slice 2). Files: `factory/bin/launcher`, `factory/bin/proc.py`, `factory/test_launcher.py`, `contracts/launcher-socket/v1.md` plus one example. Acceptance: missing `protocol` is accepted as 1; `2`, `"1"`, `true` and `null` are refused with exit 2 naming the version; `launch_request()` sends 1. Proof: new tests that fail before the change.
3. **Policy Schema v1 doc and examples** (`RM-100`, slice 3). Files: `contracts/policy/v1.md`, examples, `factory/test_contracts.py`. Acceptance: examples cover each tighten-only rule (`containers` limits and image, `RUN_LIMITS`, `merge.mode`, `schema_version`); each invalid example is refused by the named `proc` check with the documented setting name. Proof: the test.
4. **Evidence Bundle v1 doc, unknown-kind rule** (`RM-100`, slice 4). Files: `contracts/evidence-bundle/v1.md`, examples (signed with a fixed test key written by the test into a temporary home), `factory/test_contracts.py`, `factory/test_evidence.py`. Acceptance: a bundle with an unknown entry kind verifies; a changed, removed or reordered entry, a wrong digest and a wrong version are each refused with the message `evidence.verify` gives. Proof: the tests.
5. **Assurance-pack contract v1: manifest, result, digest** (`RM-100`, slice 5). Files: `factory/bin/packs.py` (new: `manifest_problem`, `result_problem`, `folder_sha256`), `factory/test_packs.py`, `contracts/assurance-pack/v1.md`, examples. No execution yet. Acceptance: manifest and result validators accept the valid examples and refuse each invalid one naming the field; `folder_sha256` is stable across file order and refuses links. Proof: the tests.
6. **Policy Schema v2 and `assurance` selection** (`RM-100`, slice 6). Files: `factory/bin/proc.py` (`CONFIG_SCHEMA` set, `assurance_problem`), `factory/bin/factory` (call it beside the existing checks; `factory check` row), `reference/config.md`, `factory/test_assurance_config.py`, `contracts/policy/v2.md`. Acceptance: schema 1 with `assurance` refused; missing required pack, advisory required pack, uninstalled pack, digest mismatch and bad inputs each refused naming the setting; schema 1 configs without `assurance` unchanged. Proof: the tests; `test_config_doc.py` passes with the new key documented.
7. **Launcher role `assure`** (`RM-100`, slice 7). Files: `factory/bin/launcher`, `factory/bin/proc.py` (`script_run` copies a folder; `/in` mount), `factory/test_launcher.py`, `contracts/launcher-socket/v1.md`. Acceptance: role `assure` gets a read-only `/work`, `/in` read-only, no env, no model network, no services, no cache; any env value is refused. Proof: tests on the planned `docker run` arguments, as the existing launcher tests do.
8. **Gate runs packs; evidence entries** (`RM-100`, slice 8). Files: `factory/bin/gate`, `factory/bin/job` (`write_evidence`), `factory/test_assurance_gate.py`, `reference/config.md`, `CHANGELOG.md`. Acceptance: with a stand-in pack, a blocking `FAIL`, a missing result, a result for another commit and a timeout each fail the gate; an advisory `FAIL` does not; `checks.md` has the `ASSURANCE` lines; the bundle has `assurance` entries; a local-runner project with a blocking pack is refused. Proof: the tests, run with the existing gate stand-ins. This slice may need to split at the `job` change to stay under the cap.
9. **First reference pack and `--require-assurance`** (`RM-100`, slice 9). Files: `factory/packs/<id>/pack.json`, its `judge.sh` (and `collect.sh` if needed), `factory/bin/factory` (`evidence verify --require-assurance`), a test. Which pack goes first is open question 3. Acceptance: the pack passes on a fixture repo that meets it and fails on one that does not; `--require-assurance` fails a bundle missing a required PASS. Proof: the tests, using fixture repos and no network.
10. **Thin plugin** (`RM-076`). Files: `plugin/.claude-plugin/plugin.json`, `plugin/bin/hsf`, `plugin/skills/hsf/SKILL.md`, `scripts/test_hsf.py`, `deploy/README.md` (one section). Acceptance: each subcommand builds exactly its documented argument list (tested with a stand-in `docker`); an invalid project name is refused before any command runs; `hsf` never opens `deploy/.env`; `hsf version` exits 1 on a tag mismatch. Proof: `scripts/test_hsf.py`.

The CLI Harness contract doc and its conformance test land with `RM-088`, as a slice of that item; slice 1's README lists it as reserved.

## Open questions for the operator

1. **Licence and location of `contracts/`.** MIT (like the rest outside `factory/`) makes the specs easiest for others to implement. Reference packs under `factory/packs/` would be GPLv3. Is that split what you want, or should packs be MIT so others can reuse them in their own checks?
2. **Collect and judge.** Is the two-container split worth its cost (one more launcher role, one more container per pack)? The alternative is one `checks`-role container per pack, with a verdict no stronger than `checks.sh`.
3. **First reference pack.** The build plan names Web/Playwright, API/OpenAPI and SQL/RLS. API/OpenAPI can be judge-only (static diff of the spec file against the base branch), which makes it the simplest and the strongest; Web/Playwright needs the dev server, which today only page reviewers get (`proc.DEV_SERVER_ROLES`); SQL/RLS needs a database test service. Which first?
4. **Pack flakes.** Should a failing pack get the same one-rerun-and-record treatment as `checks.sh` (`flaky_policy`), or stay a hard fail?
5. **Required-pack exceptions.** Should there be a per-project, operator-signed exception (hash-bound approval, as `proc.approval` does for retries) to skip a central required pack for a project where it cannot apply, or is "do not require it centrally" enough?
6. **Image distribution.** Keep building from a tagged source checkout (today's supply chain), or publish the release image to a registry and have `hsf install` pull it by digest? Publishing needs a signing and provenance decision first.
7. **Plugin home.** Ship the plugin from this repo (one place, versioned with the engine) or from a separate public repo (smaller install, separate release cadence)?
