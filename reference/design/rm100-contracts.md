# Open contracts, assurance packs and thin distribution — design

**Status:** proposed, for the operator's review. Docs only; nothing here is built. Revision 2: addresses the first critic pass (pristine judge tree, no caller-chosen image, closed schema 2 keys, pinned central inputs, gate-side enforcement, exact digest format, split slices).
**Build plan:** [`RM-100`](../build-plan.md#feature-register) (Open Standard Contracts & Pluggable Assurance Packs, Phase 5) and [`RM-076`](../build-plan.md#feature-register) (Plugin / thin-client distribution over the container engine, Phase 5). See also the strategic path ("Option C") at the top of the [build plan](../build-plan.md) and the Phase 5 section.
**Scope:** freeze the five internal boundaries the build plan names as versioned contracts, with a conformance test for each; add assurance packs as a sixth kind of gate input; package the existing container deployment so an operator can install it in one step. Nothing else changes.

## Problem

The build plan promises five versioned contracts (CLI Harness, Launcher Socket, Policy Schema, Signed Evidence Bundle Manifest, Pluggable Assurance Packs). Today one exists only as behaviour, one is versioned and documented but its readers ignore unknown keys, one has a version integer but no rule for what changes it, and two do not exist yet:

- **Launcher Socket (behaviour only).** The request format is defined only by the docstring and `FIELDS` in `factory/bin/launcher`. It carries no version. A control container and a launcher from different builds would fail in ways that depend on which field changed.
- **Policy Schema (versioned, documented, but open).** `schema_version` 1 (`proc.CONFIG_SCHEMA`, RM-108) is documented key by key in `reference/config.md` (checked against the code by `factory/test_config_doc.py`), and enforced across `proc.containers`, `proc.run_limits_problem`, `proc.profile_problem`, `proc.pr_rules_problem` and `proc.risk_tiers_problem`. But an unknown top-level key is not refused, so a config written for a newer engine with a new tightening key is silently loosened by an older engine.
- **Evidence Bundle (version, no rule).** The bundle has `"version": 1` (`evidence.VERSION`), but no rule says whether adding an entry kind changes it, or what a verifier does with a kind it does not know. `evidence.verify` compares with `!=`, so `true` and `1.0` pass as version 1.
- **CLI Harness (does not exist).** It depends on `RM-088`, which is proposed and not built.
- **Assurance Packs (do not exist).** Project-specific verification lives in each project's private `checks.sh`, so every project rewrites the same kinds of checks (browser smoke, API contract, SQL row-level security), and the evidence bundle cannot say which kinds of assurance ran.

Separately, installing the factory means cloning this repo and following `deploy/README.md` by hand, including `docker compose ... up -d --build` from source.

## Goals

1. Each of the five contracts has one versioned document, a file of valid and invalid example cases, and a conformance test in `scripts/test.sh` that runs the engine's own validator against those cases. A doc that drifts from the code fails CI.
2. Every contract carries a version on the wire or in the file, and every reader refuses a version it does not know, or a version of the wrong JSON type (fail closed), as `proc.schema_problem` already does for `config.json`.
3. Assurance packs: project-neutral verification modules, installed and pinned by the operator, selected per project in config, run by the gate in job containers with no credentials, and recorded in the evidence bundle. A required pack that fails, is missing or produces no valid result fails the gate.
4. The central config can require packs for every project, and pin their inputs; a project can add packs, add to pinned inputs or make a pack stricter, never remove or weaken a central one (tighten-only).
5. A thin Claude Code plugin installs and drives the existing container deployment from a release pinned to a commit, without copying engine code into any project repo and without handling tokens.

## Non-goals

- A hosted service, multi-tenant control plane, pack marketplace or community support (build plan "Not building").
- Running packs that need a model. Packs are deterministic scripts; model-based review stays in the stage agents.
- Changing how agent stages, reviewers or the approver work, or what merges. The gate gets one more kind of input; the merge rules are unchanged.
- Asymmetric evidence signing. It stays the upgrade path named in `factory/bin/evidence.py`; this design only fixes the manifest's versioning rules so that upgrade has a place to land.
- Writing the CLI Harness adapter. That is `RM-088`. This design only reserves its contract slot and its conformance-test shape.
- A JSON Schema dependency in the engine. `factory/` stays standard library only (AGENTS.md). Published JSON Schema files are documentation for outside readers; the engine keeps its hand-written validators, and the conformance tests tie the two together.
- Loading packs from a project's repo. Packs, like `checks.sh`, live where the builder cannot change them (CONTEXT.md, "Project config stays out of the project").
- Per-pack container images. Packs run in the project's own image (section 4); a pack cannot choose one.

## What exists today

| Contract | Where it lives now | Version today |
|---|---|---|
| Launcher Socket | `factory/bin/launcher`: docstring, `FIELDS`, `ROLES`, `SCRIPTS`, `GIT`, `WRITES_WORK`, `plan()`, `handle()`, `frame()`; client `proc.launch_request()` and `proc.launch()`; services per role in `proc.SERVICE_ROLES` / `proc.run_hosts()` | none |
| Policy Schema | `$FACTORY_HOME/config.json` and `projects/<project>/config.json`; `proc.schema_problem`, `proc.containers_problem`, `proc.containers`, `proc.run_limits_problem`, `proc.profile_problem`, `proc.pr_rules_problem`, `proc.risk_tiers_problem`, `proc.unattended_merge`, `proc.holdouts_on`; revisions in `policy-revisions.jsonl` (`proc.record_policy`); documented in `reference/config.md` (checked by `factory/test_config_doc.py`) | `schema_version` 1 (`proc.CONFIG_SCHEMA`) |
| Signed Evidence Bundle | `factory/bin/evidence.py` (`write`, `verify`, `entry_hash`); entries built by `write_evidence()` in `factory/bin/job` from `round-N/checks.md` with kinds `commit`, `spec`, `gate`, `review`, `usage`, `policy`; `factory evidence verify` | `"version": 1` |
| CLI Harness | `run_agent()` and `attempts()` in `factory/bin/run`, which build one `claude -p ... --output-format stream-json` command; failure class from `failure_class()` (RM-101) | none; `RM-088` proposed |
| Assurance Packs | none. Nearest pieces: `checks.sh` and the holdout script, both run by `factory/bin/gate` (`run_checks()`, `run_holdouts()`) as launcher role `checks` | — |
| Distribution | `deploy/compose.yaml` builds `software-factory:local` from source; `deploy/README.md` gives the operator's steps; `deploy/verify.py` proves isolation; `factory --version` prints the build identity (`factory/bin/version.py`, RM-108); `.claude/skills/factory/SKILL.md` and `.claude/hooks/no-hand-merge.py` are loaded only from a clone of this repo | image tag `software-factory:${HSF_VERSION}` |

Facts the design depends on:

- The launcher refuses any request whose fields are not exactly `FIELDS` (`plan()` raises `Refused`, reply exit code 2). Adding a field is therefore already fail-closed against an older launcher.
- The launcher picks the image itself, from `proc.containers()` (the project's `containers.image`). A request has no image field, and the caller decides nothing beyond the fields in `FIELDS`.
- Services follow the role: `proc.run_hosts()` gives the project's test services to every run whose role is in `proc.SERVICE_ROLES`, and `checks` is in that set. A request cannot ask for "no services".
- `proc.schema_problem` refuses any `schema_version` other than `CONFIG_SCHEMA`, and reads a missing one as 1. `proc.containers_problem` calls it, and onboard (`factory/bin/factory`) and every run (`factory/bin/run`, at start) call `containers_problem`; `factory check` calls `schema_problem` for its `schema-version` row.
- Script roles (`setup`, `setup-base`, `setup-gate`, `checks`, `bundle`, `sync`, `head`) get no credentials and never join the model network (`plan()`; `proc.launch_request()`). They are not free of environment values: the gate passes `NO_CACHE` (`FACTORY_GATE`, `TURBO_FORCE`, `NX_SKIP_NX_CACHE` plus the project's `gate_env`) into `checks` runs as `env K=V` in the script command (`proc.script_run`). Job containers hold zero real credentials (RM-087; `deploy/verify.py job`, check 7).
- `checks` is in the launcher's `WRITES_WORK`: `setup.sh`, `checks.sh`, `holdouts.sh` all run candidate code with `runs/<job>/gate/work` mounted writable, and can rewrite any file in it, `.git` included.
- `gate.clean_checkout()` builds that checkout by a fresh fetch from the engine's clone (`REPO`), before any job container has seen it. The gate removes `runs/<job>/gate` in its `finally` block.
- `gate.finish()` uses the global `TIMEOUT` (`stage_timeout_minutes`).
- `proc.read_output()` reads one file from a run's output folder without following links, capped at `proc.OUTPUT_LIMIT`. `proc.script_run` wipes and recreates the run's in/out folders before each run.
- The factory home is mounted read-only into the launcher and into no job container (`launcher` docstring). Only `work/` parts are mounted into job containers.
- `factory/bin/run` already refuses a local-runner run whose project has `containers.services`, right after `containers_problem`.

## Design

### 1. The contracts folder

A new top-level folder, `contracts/`, MIT-licensed like the rest of the repo outside `factory/` (see open question 1):

```
contracts/
  README.md                         the five contracts, their current versions, the versioning rules below
  launcher-socket/v1.md             prose spec
  launcher-socket/v1/cases.json     {"valid": [...], "invalid": [{"case": ..., "expect": "<refusal text>"}, ...]}
  policy/v1.md, policy/v1/cases.json
  policy/v2.md, policy/v2/cases.json
  evidence-bundle/v1.md, evidence-bundle/v1/cases.json
  assurance-pack/v1.md, assurance-pack/v1/cases.json   manifest, result, inputs and digest cases, keyed by "kind"
  cli-harness/v1.md                 written when RM-088 lands
```

Each contract version keeps all its examples in one `cases.json`, so a slice that adds a dozen cases changes one file. One new test, `factory/test_contracts.py`, walks the folder. For each case it calls the engine's validator for that contract (`launcher.plan` with a stand-in `FACTORY_DOCKER`, `proc.schema_problem` and the other `proc` checks, `evidence.verify`, the `packs` validators below) and asserts that every `valid` case is accepted and every `invalid` case is refused with a message containing its `expect` text. It also asserts that every contract version named in `contracts/README.md` has a folder, and every folder is named in the README. Fixture data uses placeholders only (`your-org/project-alpha`).

**Versioning rules (all five contracts).**

- Each contract has an integer wire version. A reader accepts only the versions it lists, as JSON integers (not `true`, not `1.0`, not `"1"`), and refuses any other, naming the version it found and the versions it reads.
- A change that a reader of the old version could misread, or could ignore in a way that loosens a control, bumps the integer. "Ignored but tightening" counts as breaking: an old reader that skips a new tightening key is a loosening.
- A purely additive change that old readers can safely ignore (a new optional informational field, a new evidence entry kind with the rule below) keeps the integer and is noted in the contract doc's change list.
- The contract doc's version and the code constant are checked equal by `test_contracts.py`.

### 2. Launcher Socket Protocol v1

Document the protocol exactly as `factory/bin/launcher` implements it: one JSON line per connection with fields `project`, `job`, `role`, `command`, `env`; the role list; per-role rules for `command`, `env`, which roles write `/work` (`WRITES_WORK`) and which get services (`SERVICE_ROLES`); that the launcher, not the request, chooses the image; the reply framing (4-byte big-endian length then bytes, a zero length, then a 4-byte signed exit code); refusal as one frame plus exit code 2; caller hang-up kills the container.

**One change:** a sixth field, `protocol`, an integer. The launcher reads a missing `protocol` as 1 (as `schema_problem` reads a missing `schema_version`) and refuses any value other than the integer 1 with `unsupported protocol <n>; this launcher speaks 1`. `proc.launch_request()` always sends `"protocol": 1`. `FIELDS` becomes `{"protocol", "project", "job", "role", "command", "env"}`, with `protocol` optional.

Why optional on read: `control` and `launcher` run the same image (`x-locked` in `deploy/compose.yaml`), so they upgrade together, but a launcher must not refuse an older control mid-upgrade. Why sent always: from the first build that sends it, a launcher from before this change refuses the request (unknown field), which is the safe direction.

Section 4 adds three roles (`collect`, `collect-services`, `assure`); each is a launcher change under protocol 1, because an old launcher refuses an unknown role, which is the safe direction.

### 3. Policy Schema v1 and v2

`contracts/policy/v1.md` documents schema 1 as built: the central keys (`runner`, `containers` with `images`, `hosts`, `service_images`, `cpus`, `memory_mb`, `pids`, and the `RUN_LIMITS` caps), the project keys listed in `reference/config.md`, which keys are tighten-only and how (`proc.containers`, `proc.run_limits_problem`, `proc.unattended_merge`), and the revision record (`policy-revisions.jsonl`). It links to `reference/config.md` for each key's meaning rather than repeating it; the contract doc owns the structure and the tighten-only rules. Schema 1 keeps its current behaviour: unknown top-level keys are ignored (changing that would break existing configs).

**Schema 2** exists because the `assurance` block (section 4) tightens, and an engine that reads schema 1 ignores unknown top-level keys. So:

- A config that has an `assurance` key must say `"schema_version": 2`. An engine that reads only 1 refuses it through the existing `schema_problem` path, so an old engine never silently runs without the packs.
- An engine that reads 2 also reads 1. A schema 1 config with an `assurance` key is refused: `assurance: needs "schema_version": 2`.
- **Schema 2 has a closed top-level key set**, one set for the central file and one for a project file, each listed in `contracts/policy/v2.md` and as constants in `proc` (`CENTRAL_KEYS_V2`, `PROJECT_KEYS_V2`). An unknown top-level key in a schema 2 file is refused, naming it (`<key>: not a schema 2 setting`), as `proc.containers` already does inside its own block. So the next tightening key cannot be ignored by accident: under schema 2 an old engine refuses it, whether or not its author bumped the version. `test_config_doc.py` checks the two sets equal the keys `reference/config.md` documents.
- `CONFIG_SCHEMA` becomes the set `{1, 2}`, with a new `SCHEMA_LATEST = 2`. `factory check`'s `schema-version` row reports which version each file uses, and its fix text advises `add "schema_version": {SCHEMA_LATEST}` (today it interpolates `CONFIG_SCHEMA` directly, which would print a Python set). `schema_problem`'s messages name the readable versions as `1 or 2`.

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

Reference packs ship in this repo under `factory/packs/<pack-id>/` (GPLv3, as `factory/`), and the operator installs one by copying it into the factory home (`hsf pack install`, section 6, or by hand as `deploy/README.md` shows) and pinning its digest (`factory packs digest`, below); the engine never loads a pack from the repo checkout or from a project repo.

`pack.json` (assurance-pack contract v1):

```json
{
  "contract": 1,
  "id": "web-smoke",
  "version": "1.0.0",
  "summary": "Load each listed route and fail on a non-2xx status or a console error",
  "collect": "collect.sh",
  "judge": "judge.sh",
  "services": false,
  "base": false,
  "inputs": {"routes": {"type": "list", "of": "string", "min_items": 1}},
  "items": "routes",
  "timeout_minutes": 10
}
```

- `contract`: the JSON integer 1.
- `id`: same pattern as a project name (`proc.PROJECT_NAME`). `version`: strict SemVer core only, `^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$` (no pre-release, no build metadata, so no `+` or `-` reaches a path). Both patterns are checked before either value is joined into a path.
- The manifest's `id` must equal the config's pack id, and its `version` must equal the `installed` version and the `<version>` folder name. A mismatch refuses the pack.
- `collect`, `judge`: file names inside the pack folder, matching `^[A-Za-z0-9_.-]+$`, not starting with `.`.
- `services`: whether `collect` gets the project's test services (`containers.services`). Default false. It selects the launcher role, below; it is never sent as a request field.
- `base`: whether the judge also gets a pristine tree of the base branch at `/base` (for a pack that diffs, such as an API-contract check). Default false.
- `inputs`: the project-supplied settings the pack accepts, with types from a closed set: `string`, `number`, `boolean`, `path`, and `list` of one of `string`, `number` or `path`. Every `list` input must declare `min_items` (an integer, 1 or more for any input a pack cannot run without). Unknown input names, missing inputs, wrong types and lists shorter than `min_items` are refused, naming the setting.
- `path` is the only type checked as a path: a relative POSIX path, no `..` part, no leading `/`, no backslash, no NUL, matching the gate's path rules. A `string` input is never treated as a path. When the gate builds the judge's tree it also checks that each `path` input names a regular file in that tree (not a link, not missing); otherwise the pack is `FAIL`.
- `items`: optional, the name of a `list` input whose entries are the items the result must cover (see "Read the result").
- `timeout_minutes`: a whole number from 1 to 60.
- No field can ask for an image, hosts, environment values, mounts, network or a model. Those are not the pack's to choose. Packs run in the project's own image, which the launcher picks as today; a pack's README says what it needs in that image, and a pack that needs a tool the image lacks fails.

#### Selecting packs (Policy Schema v2)

Central `config.json`:

```json
"schema_version": 2,
"assurance": {
  "installed": {"web-smoke": {"version": "1.0.0", "sha256": "<folder digest>"}},
  "required": [{"id": "web-smoke", "inputs": {"routes": ["/", "/login"]}}]
}
```

Project `config.json`:

```json
"schema_version": 2,
"assurance": {
  "packs": [
    {"id": "web-smoke", "inputs": {"routes": ["/", "/login", "/settings"]}, "mode": "blocking"},
    {"id": "api-openapi", "inputs": {"spec": "openapi.yaml"}, "mode": "advisory"}
  ]
}
```

Rules, checked by a new `proc.assurance_problem(home, central, project)`, naming the setting. It is called from `proc.containers_problem`, so onboard and every run refuse through the existing path; `factory check` gets its own `assurance` row; and the gate calls it again itself (see "Running packs").

- `installed` is central-only. Its `sha256` is the folder digest defined below.
- A project may only name installed packs. Each pack id appears at most once in a project's `packs` (duplicates are refused: `checks.md` lines and evidence entries are keyed by id). A project lists at most 8 packs.
- Every central `required` entry must be in the project's `packs`, with `mode` `blocking` (the default). A project that leaves one out, or marks it `advisory`, is refused.
- A central `required` entry may pin inputs. For a pinned `list` input, the project's list must contain every central entry (it may add more). For a pinned scalar or `path` input, the project must give the same value or leave it out (the central value then applies). So `"routes": []`, or a `spec` pointed at a different, trivial file, is refused for a required pack. A required pack whose central entry pins nothing still gets the manifest's `min_items` floor.
- A project may add any other installed pack as `blocking` or `advisory`.
- Inputs are validated against the manifest of the installed version (types, `min_items`, path rules above).

`factory packs digest <folder>` (new, in `factory/bin/factory`) prints the folder digest of a pack folder, refusing links and special files, so the operator writes `installed` without hashing by hand.

**Folder digest, exact format.** Walk the folder without following links. Any symbolic link, FIFO, socket or device file anywhere in it refuses the folder; so does a file or folder name that is not valid UTF-8 or that contains a newline or NUL. Empty folders do not count. For each regular file, take its path relative to the pack folder with `/` separators, encoded as UTF-8. Sort the files by those path bytes. For each file, the line is `<path bytes> 0x00 <lowercase hex sha256 of the file's bytes> 0x0A`. The digest is the lowercase hex sha256 of the concatenated lines (every line, the last included, ends in `0x0A`). Test vector, in `contracts/assurance-pack/v1/cases.json`: a folder holding `judge.sh` = `#!/bin/sh\nexit 0\n`, `lib/x.txt` = `x\n` and `pack.json` = `{}\n` hashes to `03f5be80d002b2581dde3d0f82e286f530594760df840e24d4bfc63bf40afd83`.

Each change to either config file is already a policy revision (`proc.record_policy`), so adding, removing or re-pinning a pack is on record with its policy id.

#### Running packs

The gate runs packs in `factory/bin/gate`, for both `gate <job>` and `gate <job> --merge`.

**Gate-side enforcement first.** At its start the gate loads the central config (`proc.central_config()`) and the project config once, and calls `proc.assurance_problem` itself. On any problem it ends with exit 2, no verdict, and a message naming `assurance` (the operator's config is wrong, not the candidate). So a change to central `required` or `installed` between run start and the gate, or a gate run directly, can never PASS without a required pack. If `runner` is `local` and any `blocking` pack is configured, the gate's verdict is `FAIL`, naming `assurance`, whatever `checks.sh` did: the local runner cannot isolate the judge from the candidate's code. (`factory/bin/run` also refuses such a run at start, next to its existing `containers.services` local-runner refusal; the gate check is the one that cannot be bypassed.)

**When packs run.** Inside the gate's `try` block, after `checks.sh` and holdouts and before the `finally` that removes `runs/<job>/gate`, exactly when:

```
not protected and not setup_failed
and (code == 0 or (retry and retry[0] == 0 and pass_flake))
and (not holdouts_on or (holdout is not None and holdout[0] == 0))
```

That is the holdouts condition plus "holdouts passed". When the condition is false the gate already fails; each configured pack gets the `checks.md` line `ASSURANCE <id>@<version>: SKIPPED (gate failed before packs)` and no evidence entry. Packs run one at a time in the order the project lists them.

**Time.** Each pack has one deadline covering collect and judge together: `min(timeout_minutes, stage_timeout_minutes)` from the pack's start; the judge gets whatever collect left. All packs of one gate share a second deadline of `stage_timeout_minutes` from the first pack's start; a pack that would start after it is `FAIL` (`timeout`) without running. So a gate's pack time is bounded by one stage timeout, and at most 8 packs. `gate.finish()` takes the deadline as a parameter instead of reading the global `TIMEOUT`.

For each pack:

1. **Load.** Validate the pack id and installed version against their patterns, then copy `$FACTORY_HOME/packs/<id>/<version>/` without following links (a link or special file refuses the copy) into a fresh `runs/<job>/assure/<id>/job/`. Compute `folder_sha256` on the **copy**, compare it with `installed`, and validate the copied manifest (`packs.manifest_problem`, including id and version equality). Only the copy is used from here on, so a pack edited in place between check and use runs nothing unverified. The verified digest is kept for the `checks.md` line. Any failure: the pack's result is `FAIL` with the reason; for a `blocking` pack the gate fails.
2. **Prepare.** Control wipes and recreates `runs/<job>/assure/<id>/` sub-folders `collect-out/`, `out/`, `work/` and `base/` before every pack run (as `proc.script_run` does for its in/out), so nothing from an earlier run on the same commit (after a stop file, or a merge gate on an unchanged commit) can be read back. It writes `job/inputs.json` (the validated inputs) and `job/run.json` (`{"pack", "version", "commit", "base_commit"}`, engine-written; the judge learns the commit only from here, never from a `.git` folder). It builds the judge's tree: `git archive <commit>` from the engine's clone (`REPO`), unpacked into `work/` by the engine with links and special entries refused, with no `.git` and no installed dependencies; and when the manifest has `base`, the same for `origin/<base_branch>` into `base/`. These trees are made by control from the engine's clone, as `clean_checkout()` is, and **no script role ever has them mounted writable**: the judge's `/work` is never a tree `setup.sh`, `checks.sh`, holdouts or collect has written.
3. **Collect** (when the manifest has `collect`). A launcher run with new script role `collect`, or `collect-services` when the manifest's `services` is true. Both mount the gate checkout (`runs/<job>/gate/work`) writable at `/work` as `checks` does, the trusted cache read-only, `/job` the verified pack copy read-only, and `/out` = `collect-out/`. Only `collect-services` is in `SERVICE_ROLES`; `collect` gets no private network and no services. Both get `NO_CACHE`'s fixed switches but not the project's `gate_env` (a pack is project-neutral; project settings reach it only as typed inputs), no credentials, and no model network. Collect's exit code is recorded but does not decide the result. The engine never reads `collect-out/`.
4. **Judge.** New launcher role `assure`: a script role with `--network none` (no job network, no `PROXY_ENV`, no services, no registries), no environment values (any `env` value is refused), no cache, `/work` = the pristine `work/` read-only, `/base` = `base/` read-only when present, `/job` = the verified pack copy read-only, `/in` = `collect-out/` **mounted read-only directly** after collect has exited (no copy in control, so control never walks candidate-written files), and `/out` = `out/`. It runs `judge.sh`, which writes `/out/result.json`. With no network and no candidate dependencies in its tree, the judge cannot fetch or run the candidate's installed code; the pack contract's "the judge does not execute candidate code" becomes a property of the container rather than a promise. `/in` stays untrusted: the contract requires judges to parse it without following links and to fail on malformed or oversized artifacts.
5. **Read the result.** The engine reads `out/result.json` with `proc.read_output()` (no links, size cap) and validates it with `packs.result_problem`:

```json
{
  "contract": 1,
  "pack": "web-smoke",
  "version": "1.0.0",
  "commit": "<run.json commit>",
  "result": "PASS",
  "findings": [{"id": "routes:/", "status": "PASS"}, {"id": "routes:/login", "status": "PASS"}],
  "summary": "2 of 2 routes passed"
}
```

   The result is `PASS` only when the judge exited 0, `result.json` is valid, names this pack, version and the `run.json` commit, says `PASS`, lists no finding with status `FAIL`, and has at least one finding with status `PASS`. When the manifest names `items`, there must be a `PASS` finding with id `<input name>:<value>` (for example `routes:/login`) for **every** entry of that input; a missing one is `FAIL`. An empty `findings` list is `FAIL` (CONTEXT.md hard rule 2: a bare PASS is inconclusive). Anything else is `FAIL`. The commit check only rejects stale or misrouted results; it is not proof that the judge examined that commit.
6. **Record.** `checks.md` gets one line per pack after its existing header lines: `ASSURANCE <id>@<version>: PASS|FAIL|SKIPPED (blocking|advisory) pack=<verified pack sha256> result=<sha256 of result.json or "none">`, plus one new header line `POLICY: <policy id>` naming the policy the gate ran under (`proc.record_policy` on the configs it loaded). The judge's and collect's output go to `assurance-<id>.log` (`merge-assurance-<id>.log` for `--merge`). The gate fails when any `blocking` pack is `FAIL`.

Stop: the stop file cancels the running collect or judge and ends the gate with exit 2 and no verdict, as for `checks.sh`. Packs are not rerun on failure (the flake rerun is for `checks.sh` only; open question 4).

#### Evidence

`write_evidence()` in `factory/bin/job` adds one entry per pack line in the round's `checks.md` with result `PASS` or `FAIL`, taking every value from that line, never from the current `installed` (which the operator may have re-pinned since):

```json
{"kind": "assurance", "pack": "web-smoke", "version": "1.0.0", "pack_sha256": "<verified digest from checks.md>",
 "mode": "blocking", "result": "PASS", "result_sha256": "<sha256 of result.json>", "commit": "<gate commit>",
 "policy": "<POLICY line of checks.md>"}
```

Evidence Bundle Manifest v1 gets three written rules, none of which changes `evidence.VERSION`:

- `version` must be the JSON integer 1: `evidence.verify` refuses `true`, `1.0` and `"1"` (a type check, not `!=`).
- A verifier checks the chain, digest and signature over every entry, whatever its kind (this is what `evidence.verify` already does). An entry of an unknown kind is carried, not dropped.
- A consumer that needs a kind must find it, and treats its absence as a failure. `factory evidence verify <job> --require-assurance` reads the policy id from the bundle's `gate` entry (which now carries the `POLICY` line), looks up the central `required` list of that revision in `policy-revisions.jsonl`, and requires a `PASS` `assurance` entry for each required id whose `commit` equals the `gate` entry's commit. It does not use the other policy ids `write_evidence()` collects from usage rows and events.

The bundle is written from `round-N/checks.md` only. Merge-gate pack results (`merge-checks.md`, a different, merged commit) do not enter the bundle and are ignored by `--require-assurance`; the merge gate still enforces blocking packs live, and a merge gate whose packs fail does not merge.

### 5. CLI Harness contract (reserved)

`contracts/cli-harness/v1.md` is written in the slice that lands `RM-088`'s adapter, not before, because documenting an interface that has no implementation would describe nothing. The build plan already fixes its shape (`execute` returns outcome, failure class, `retry_not_before`, usage, cost status and session; `test_environment` returns pass/warn/fail checks). This design adds only the obligations shared with the other four: an integer contract version in every result, refusal of unknown versions, valid and invalid example results in `contracts/cli-harness/v1/cases.json`, and a conformance test that feeds them through the adapter's result validator. Until then `contracts/README.md` lists it as "reserved, depends on RM-088".

### 6. Thin distribution (RM-076)

A Claude Code plugin in this repo, under `plugin/` (manifest `plugin/.claude-plugin/plugin.json`), that the operator installs into their own interactive Claude Code session on the host. It contains:

- `bin/hsf`: a standard-library Python script, the thin client. Each subcommand maps to one fixed command line; it builds argument lists, never shell strings, and checks a project name against `proc.PROJECT_NAME`'s pattern before using it.

  | `hsf` subcommand | What it runs |
  |---|---|
  | `hsf install <version> <commit-sha> <folder>` | clones the public upstream repo from the one URL compiled into `hsf` (no other source), resolves tag `v<version>`, and refuses unless it resolves to exactly the full 40-hex `<commit-sha>` the operator gave (taken from the release notes); checks out that commit detached; reads the pinned `CLAUDE_VERSION` and `PLAYWRIGHT_VERSION` from `deploy/versions.env` in that tree (refusing if either is missing or unpinned); runs `docker compose -f deploy/compose.yaml build` with those build args and `HSF_VERSION` and `HSF_REVISION` set; prints the image ID and the commit |
  | `hsf up` / `hsf down` | `docker compose -f <install>/deploy/compose.yaml up -d` / `down` (no `--build`) |
  | `hsf verify` | `deploy/verify.py` in `control`; exit code passed through |
  | `hsf version` | `factory --version` in `control`, compared with the installed tag and commit; a mismatch exits 1 |
  | `hsf pack install <folder>` | refuses a folder with links or special files, copies it with `docker compose cp` into `control` at `$FACTORY_HOME/packs/<id>/<version>/` (id and version from its `pack.json`, checked against the patterns above), then runs `factory packs digest` on the copy in `control` and prints it with the `installed` line to add; it does not write `config.json` |
  | `hsf onboard`, `hsf check`, `hsf status`, `hsf run`, `hsf evidence` | the matching `factory` command in `control`, as `deploy/README.md` shows |

- A skill that tells the session to use `hsf` for these actions.

The plugin does **not** ship `.claude/hooks/no-hand-merge.py`. A user-installed plugin's hook applies to every repo the operator's session touches, and would block `gh pr merge` even in a session the operator has told to merge green PRs. The hook stays where it is today, loaded from this repo's own `.claude/` (and from factory project repos that carry it).

What the plugin does not do: it does not write, read or prompt for `deploy/.env` (it prints the README step that tells the operator to write the two tokens there); it has no merge command; it does not change `config.json` (it prints `factory setup` and the `installed` line for that); it does not mount the Docker socket into anything; it copies nothing into a project repo. Claude Code itself is still required: the plugin runs inside the operator's Claude Code session, and agent stages still run Claude Code against the operator's subscription through `egress-model`.

`hsf`'s limits are a convenience, not enforcement: the session it runs in can still run raw `docker` or `gh`. The controls that matter stay in the engine and the containers.

"One line" is the plugin install plus `hsf install <version> <commit-sha> <folder>`. Building from a commit-pinned source checkout, with pinned tool versions, keeps the supply chain where it is today (the operator's own build of reviewed source). Pulling a published image by digest is the faster path and is open question 6.

## Control flow

```
factory run  ──>  run.step()  ──>  gate <job>
                                   │ load central + project config; assurance_problem → exit 2 on a problem
                                   │ runner local + blocking pack → verdict FAIL (assurance)
                                   │ setup.sh / checks.sh  (role setup-gate / checks, existing, writable checkout)
                                   │ holdouts.sh           (role checks, existing, when on)
                                   │ if checks (and holdouts) passed, no protected path, setup ok:
                                   │   for each pack in project order, shared deadline:
                                   │     copy pack, digest the copy, validate   (control)
                                   │     wipe assure/<id>/*, write inputs.json, run.json, git archive → work/ (base/)
                                   │     collect.sh   (role collect | collect-services, gate checkout writable)
                                   │     judge.sh     (role assure, --network none, pristine /work ro, /in = collect out ro)
                                   │     read out/result.json  (proc.read_output, result_problem)
                                   │ finally: remove runs/<job>/gate (and runs/<job>/assure)
                                   │ checks.md: GATE, POLICY, ..., ASSURANCE lines
                                   └─> exit 0 PASS / 1 FAIL / 2 no verdict
job ──> write_evidence(): ... gate (with policy), assurance* (from checks.md), review*, usage*, policy*
```

## Failure modes

Every row fails closed: the gate fails, or the run or request is refused, naming the cause.

| Failure | What happens |
|---|---|
| Launcher gets `protocol` other than the integer 1 | Refused, exit 2, message names the version; stage fails as any refused launch does today |
| Old launcher gets a request with `protocol`, or role `collect`, `collect-services` or `assure` | Refused as an unknown field or role (existing `plan()` checks) |
| Config uses `assurance` with schema 1, schema 2 on an old engine, or an unknown top-level key under schema 2 | Onboard, every run and `factory check` refuse, naming the setting |
| Project omits a required pack, marks it advisory, lists a pack twice, drops a pinned input value or gives a list shorter than `min_items` | Refused at onboard and run start by `assurance_problem` (via `containers_problem`), and by the gate itself (exit 2, no verdict) |
| Central `required` or `installed` changes between run start and the gate, or the gate is run directly | The gate's own `assurance_problem` call: exit 2, no verdict, if the configs disagree; otherwise packs run under the configs the gate loaded |
| Pack not installed, digest mismatch on the copy, invalid manifest, id or version mismatch, bad id or version pattern | That pack is `FAIL`; a blocking pack fails the gate |
| `path` input names a link or a missing file in the pristine tree | That pack is `FAIL` |
| `judge.sh` exits non-zero, times out, writes no result, a link, an oversized or invalid result, an empty `findings` list, a missing item finding, or a result naming another pack, version or commit | `FAIL` |
| Judge exits 0 and writes nothing while an older PASS `result.json` existed for the same commit | `FAIL` (no result): `out/` was wiped before the run |
| Pack time past its own deadline, or the gate's shared pack deadline | `FAIL` (`timeout`) |
| Stop file during collect or judge | Run cancelled, gate exit 2, no verdict, job stays in its stage (as for `checks.sh`) |
| checks.sh fails (and no allowed flake), a protected path changed, setup.sh failed, or holdouts failed | Packs do not run; lines say `SKIPPED`; the gate already fails |
| Local runner with a blocking pack | Run refused at start (`factory/bin/run`); a gate run anyway returns `FAIL` naming `assurance` |
| Evidence bundle lacks a required `assurance` PASS for its gate commit under its gate policy id | `factory evidence verify --require-assurance` exits 1 |
| Evidence `version` is `true`, `1.0` or `"1"` | `factory evidence verify` refuses it |
| Contract case and engine disagree | `factory/test_contracts.py` fails in CI |
| Tag `v<version>` resolves to a commit other than the one given to `hsf install` | `hsf` refuses before building |
| `hsf version` differs from the installed tag or commit | `hsf` exits 1 and says which |
| `hsf verify` fails | `hsf` exits non-zero; the plugin's skill tells the session not to run jobs |

## Security and trust boundaries

| Container / place | Holds | Runs | New in this design |
|---|---|---|---|
| `control` | GitHub token, factory home (incl. `packs/`, `evidence.key`), job records | the engine | copies packs, digests the copy, builds the pristine judge tree by `git archive`, validates results, writes `assurance` evidence |
| `launcher` | Docker socket; factory home read-only; no network | starts job containers | roles `collect`, `collect-services`, `assure`; optional `protocol` field |
| `egress-model` | the model login | the authenticating proxy | nothing |
| job container, role `collect` / `collect-services` | no credentials, no model network; services only for `collect-services` | candidate code and the pack's `collect.sh` | runs `collect.sh` on the gate checkout |
| job container, role `assure` (judge) | no credentials, **no network at all**, no services, no cache, pristine read-only tree with no `.git` and no dependencies | the pack's `judge.sh` | new role |
| operator's host session with the plugin | whatever the operator's session has | `hsf` | the thin client; never touches tokens |

Untrusted input paths and how each is contained:

- **Candidate code before the judge.** `setup.sh`, `checks.sh`, holdouts and collect all run candidate code with the gate checkout writable, so that checkout (and its `.git`) is candidate-controlled by the time packs run. The judge never sees it: its `/work` and `/base` come from `git archive` of the engine's clone, made by control, never mounted writable into any role. This is what makes a judge-only pack (for example a static API-contract diff of `/work/openapi.yaml` against `/base/openapi.yaml`) as strong as the commit itself.
- **Collect output (`/in`).** Written by candidate code in the collect container: it can hold links, FIFOs, device files, deep trees or large files, and can forge any artifact. It is mounted read-only into the judge after collect exits; control never copies or walks it. The judge treats it as untrusted data: parses it without following links, never executes it, and fails on malformed or oversized artifacts. Its size is bounded only by the work volume, as `checks.sh` output is today. For a pack whose verdict rests on collect artifacts, the verdict has the same trust as `checks.sh` today; the design does not claim more.
- **`result.json`.** Written by pack code, read by the engine with `proc.read_output()` (no links, size cap) from an `out/` folder wiped before the run, validated field by field, checked against the engine-written `run.json` commit. The commit check rejects stale or misrouted results only.
- **Pack code.** Trusted only by the operator's pin: the digest in central `installed`, computed on the copy that actually runs. A pack in the factory home is outside `work/`, so no job container can modify it.
- **Project inputs to packs.** Typed against the manifest; `path` inputs are relative, confined to the repo and checked to be regular files in the pristine tree; central pins and `min_items` stop a project from emptying a required pack's inputs.
- **Plugin.** Runs as the operator on the host. Its only inputs are the operator's arguments and the commit-pinned upstream source; it passes arguments as argument lists after validation.

CONTEXT.md hard rules: rule 2 (bare PASS inconclusive) holds, since a result needs a PASS finding per checked item; rule 5 (secrets outside the sandbox) holds, since no new role gets credentials or the model network, and the judge gets no network; rule 6 (always-stop rules outrank everything) holds, since packs run only after `checks.sh`, holdouts and protected paths passed, and can only add a failure; rule 8 (enforce in scripts) holds for packs, since pack selection, the required set, pinned inputs, the judge's isolation and the result check are in `proc`, `packs`, `gate` and the launcher. It is not claimed for the plugin: `hsf` is a convenience, and the session can run raw `docker` or `gh`.

## How the operator stays in control

- Only the operator installs a pack (copies it into the factory home, by hand or with `hsf pack install`) and pins it (writes the `factory packs digest` output into central `installed`). No stage or script writes either.
- Only the operator edits central `required` and its pinned inputs. Projects can only add packs, add to pinned inputs or make packs stricter (tighten-only), and every change is a policy revision that `factory config rollback` can undo.
- A failing pack sends the job back to the builder within the existing round limit (hard rule 4), then to the operator, as a gate failure does today.
- Advisory packs record findings without blocking, so the operator can trial a pack on real jobs before making it required.
- The operator still merges, or a session the operator has told to merge green PRs. The plugin has no merge command and does not install the no-hand-merge hook, so it does not get in the way of that session.
- The plugin never makes or reads tokens; the operator writes `deploy/.env`, as today.

## Slice plan

Each slice is one PR to the sprint branch, stacked in this order, inside the size cap (about 5 files, about 150 changed lines). Each runs `bash scripts/test.sh` before push and updates `CHANGELOG.md` `[Unreleased]` and, where behaviour changes, `reference/config.md` and the build plan's `RM-100` / `RM-076` rows. Examples for a contract version live in its one `cases.json`, so adding many cases is one file.

1. **Contracts folder and Launcher Socket v1 doc** (`RM-100`, slice 1). Files: `contracts/README.md`, `contracts/launcher-socket/v1.md`, `contracts/launcher-socket/v1/cases.json`, `factory/test_contracts.py`, `CHANGELOG.md`. Acceptance: every field, every role (one case per role) and every refusal in the doc has a case; the test runs `launcher.plan()` with a stand-in Docker on each. Proof: `test_contracts.py` passes; changing one invalid case to be accepted by mistake (or loosening `plan()`) makes it fail.
2. **Launcher `protocol` field** (`RM-100`, slice 2). Files: `factory/bin/launcher`, `factory/bin/proc.py`, `factory/test_launcher.py`, `contracts/launcher-socket/v1.md`, `contracts/launcher-socket/v1/cases.json`. Acceptance: missing `protocol` is accepted as 1; `2`, `"1"`, `1.0`, `true` and `null` are refused with exit 2 naming the version; `launch_request()` sends 1. Proof: new tests that fail before the change.
3. **Policy Schema v1 doc and cases** (`RM-100`, slice 3). Files: `contracts/policy/v1.md`, `contracts/policy/v1/cases.json`, `factory/test_contracts.py`, `CHANGELOG.md`. Acceptance: cases cover each tighten-only rule (`containers` limits and image, `RUN_LIMITS`, `merge.mode`, `schema_version`); each invalid case is refused by the named `proc` check with the documented setting name. Proof: the test.
4. **Evidence Bundle v1 doc, unknown-kind and version-type rules** (`RM-100`, slice 4). Files: `contracts/evidence-bundle/v1.md`, `contracts/evidence-bundle/v1/cases.json` (signed with a fixed test key written by the test into a temporary home), `factory/bin/evidence.py` (integer type check on `version`), `factory/test_contracts.py`, `factory/test_evidence.py`. Acceptance: a bundle with an unknown entry kind verifies; a changed, removed or reordered entry, a wrong digest, a wrong version, and `version` `true`, `1.0` and `"1"` are each refused with the message `evidence.verify` gives. Proof: the tests; the three type cases fail before the change.
5. **Assurance-pack contract v1: manifest, result, digest** (`RM-100`, slice 5). Files: `factory/bin/packs.py` (new: `manifest_problem`, `inputs_problem`, `result_problem`, `folder_sha256`, `copy_pack`), `factory/test_packs.py`, `factory/bin/factory` (`factory packs digest <folder>`), `contracts/assurance-pack/v1.md`, `contracts/assurance-pack/v1/cases.json`. No execution yet. Acceptance: manifest and result validators accept the valid cases and refuse each invalid one naming the field, including: id/version mismatch, version with `+` or `-`, a `list` input without `min_items`, an unknown input type, a result with empty `findings`, a result missing a finding for one `items` entry; `folder_sha256` matches the test vector, is stable across file order, and refuses links, FIFOs and non-UTF-8 names; `copy_pack` refuses links and the digest is computed on the copy; `factory packs digest` prints the vector's digest. Proof: the tests.
6. **Policy Schema v2 and `assurance` selection** (`RM-100`, slice 6). Files: `factory/bin/proc.py` (`CONFIG_SCHEMA` set, `SCHEMA_LATEST`, closed v2 key sets, `assurance_problem`, called from `containers_problem`), `factory/bin/factory` (`factory check` `assurance` row; `schema-version` fix text uses `SCHEMA_LATEST`), `reference/config.md`, `factory/test_assurance_config.py`, `contracts/policy/v2.md` with `contracts/policy/v2/cases.json` (counts as the doc's companion; split into 6a/6b if over the cap). The "every run" refusal is wired through `proc.containers_problem`, which `factory/bin/run` and onboard already call; no new call in `run`. Acceptance: schema 1 with `assurance` refused; unknown top-level key under schema 2 refused; missing required pack, advisory required pack, duplicate pack id, more than 8 packs, uninstalled pack, digest mismatch, bad inputs, `routes: []` for a required pack, a project list missing a pinned route, and a pinned `path` changed are each refused naming the setting; schema 1 configs without `assurance` unchanged; `factory check` prints `"schema_version": 2`, not a set. Proof: the tests; `test_config_doc.py` passes with the new key and key sets documented.
7. **Launcher roles `collect`, `collect-services`, `assure`** (`RM-100`, slice 7). Files: `factory/bin/launcher`, `factory/bin/proc.py` (`SERVICE_ROLES` gains `collect-services` only; `script_run` mounts a folder as `/job`; `/in` and `/base` mounts), `factory/test_launcher.py`, `contracts/launcher-socket/v1.md`, `contracts/launcher-socket/v1/cases.json`. No image field is added; packs run in the project's image. Acceptance: `assure` gets `--network none`, no `PROXY_ENV`, read-only `/work`, `/base`, `/job`, `/in`, no env (any env value refused), no services, no cache; `collect` gets the writable gate checkout and no private network or services; `collect-services` gets services; neither collect role gets `gate_env`. Proof: tests on the planned `docker run` arguments, as the existing launcher tests do.
8. **Gate runs packs** (`RM-100`, slice 8a). Files: `factory/bin/gate`, `factory/test_assurance_gate.py`, `CHANGELOG.md`. Acceptance, with a stand-in pack and the existing gate stand-ins: a blocking `FAIL`, a missing result, an empty `findings` list, a result for another commit, a per-pack timeout and the shared deadline each fail the gate; an advisory `FAIL` does not; digest mismatch, uninstalled pack and invalid manifest at gate time fail a blocking pack; a gate whose configs break `assurance_problem` exits 2 with no verdict; the stop file during collect and during judge each give exit 2 and no verdict; packs are `SKIPPED` when `checks.sh` fails, when a protected path changed and when setup fails; the judge's `/work` is the pristine archive and does not see a file `checks.sh` or collect wrote into the gate checkout; a judge that exits 0 and writes nothing while an older PASS `result.json` existed is `FAIL`; a pack with `services` false runs as role `collect`; packs run before the `finally` cleanup; `gate.finish()` takes the deadline; `checks.md` has `POLICY` and `ASSURANCE` lines with the verified pack digest.
9. **Evidence entries and local-runner refusals** (`RM-100`, slice 8b). Files: `factory/bin/job` (`write_evidence` reads `ASSURANCE` and `POLICY` from `checks.md`), `factory/bin/run` (refuse a local-runner run with a blocking pack, beside the `containers.services` refusal), `factory/bin/gate` (local runner plus blocking pack gives `FAIL` naming `assurance`), `factory/test_assurance_gate.py`, `reference/config.md`. Acceptance: the bundle has one `assurance` entry per PASS or FAIL line, with `pack_sha256` from `checks.md` even after `installed` is re-pinned; a local-runner project with a blocking pack is refused at run start, and a gate called directly in local mode returns `FAIL`. Proof: the tests.
10. **`--require-assurance`** (`RM-100`, slice 9a). Files: `factory/bin/factory` (`evidence verify --require-assurance`), `factory/test_evidence.py`, `CHANGELOG.md`. Acceptance: passes a bundle with a PASS entry for every id required under the gate entry's policy id at the gate commit; fails one missing a required PASS, one whose PASS is for another commit, and ignores merge-gate results. Proof: the tests.
11. **First reference pack** (`RM-100`, slice 9b). **Blocked on open question 3** (which pack first); not released to the queue until the operator decides. Files: `factory/packs/<id>/pack.json`, its `judge.sh` (and `collect.sh` if needed), its README, a test with fixture repos, `CHANGELOG.md`. Acceptance: the pack passes on a fixture repo that meets it and fails on one that does not, with no network. If the pack's fixtures push it over the cap, split fixtures into their own slice first.
12. **Thin plugin: client** (`RM-076`, slice 1). Files: `plugin/.claude-plugin/plugin.json`, `plugin/bin/hsf` (all subcommands except `install` and `pack install`), `plugin/skills/hsf/SKILL.md`, `scripts/test_hsf.py`, `deploy/README.md` (one section). The plugin has no `hooks.json` and no hook copy, by design. Acceptance: each subcommand builds exactly its documented argument list (tested with a stand-in `docker`); an invalid project name is refused before any command runs; `hsf` never opens `deploy/.env`; `hsf version` exits 1 on a tag or commit mismatch. Proof: `scripts/test_hsf.py`.
13. **Thin plugin: pinned install and pack install** (`RM-076`, slice 2). Files: `plugin/bin/hsf` (`install`, `pack install`), `deploy/versions.env` (new: pinned `CLAUDE_VERSION`, `PLAYWRIGHT_VERSION`), `scripts/test_hsf.py`, `deploy/README.md` (install and pack-install steps). Acceptance: a tag resolving to an unexpected commit is refused before any build; a short or malformed commit SHA is refused; the build gets the pinned build args from `versions.env` and refuses when either is missing; `pack install` refuses a folder with a link and prints the digest from `control`. Proof: `scripts/test_hsf.py` with a local fixture repo as upstream (test-only override).

The CLI Harness contract doc and its conformance test land with `RM-088`, as a slice of that item; slice 1's README lists it as reserved.

## Open questions for the operator

1. **Licence and location of `contracts/`.** MIT (like the rest outside `factory/`) makes the specs easiest for others to implement. Reference packs under `factory/packs/` would be GPLv3. Is that split what you want, or should packs be MIT so others can reuse them in their own checks?
2. **Collect and judge.** Is the two-container split worth its cost (two more launcher roles for collect, one for the judge, two containers per pack)? The alternative is one `checks`-role container per pack, with a verdict no stronger than `checks.sh`. The pristine-tree judge is what makes judge-only packs strong, so dropping the split would weaken them too.
3. **First reference pack.** The build plan names Web/Playwright, API/OpenAPI and SQL/RLS. API/OpenAPI can be judge-only (static diff of `/work` against `/base`), which makes it the simplest and the strongest; Web/Playwright needs the dev server, which today only page reviewers get (`proc.DEV_SERVER_ROLES`), and its verdict rests on collect artifacts; SQL/RLS needs a database test service (`collect-services`). Which first? Slice 11 waits on this.
4. **Pack flakes.** Should a failing pack get the same one-rerun-and-record treatment as `checks.sh` (`flaky_policy`), or stay a hard fail?
5. **Required-pack exceptions.** Should there be a per-project, operator-signed exception (hash-bound approval, as `proc.approval` does for retries) to skip a central required pack for a project where it cannot apply, or is "do not require it centrally" enough?
6. **Image distribution.** Keep building from a commit-pinned source checkout (today's supply chain), or publish the release image to a registry and have `hsf install` pull it by digest? Publishing needs a signing and provenance decision first. Signed tags (instead of an operator-supplied commit SHA) are the other option for `hsf install`; they need a key the operator trusts.
7. **Plugin home.** Ship the plugin from this repo (one place, versioned with the engine) or from a separate public repo (smaller install, separate release cadence)?
8. **Pack limits.** The design caps a project at 8 packs and a gate's pack time at one `stage_timeout_minutes`. Are those the right numbers, or should they be central settings?
9. **Pack images.** Packs run in the project's image, so a pack needing a tool (for example a browser) depends on that image having it. If that proves limiting, the alternative is for the launcher to resolve a pack image itself from the manifest it reads from the read-only factory home, keyed by a validated pack id and never from the request, checked against central `containers.images`. Not proposed now because it adds a launcher-side config read.
