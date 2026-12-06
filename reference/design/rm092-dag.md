# Design spec: contract-first parallel DAG workstreams (RM-092)

**Status:** proposed design, docs only. Nothing here is built. Roadmap row: [RM-092](../build-plan.md#feature-register), Phase 3 ([Phase 3 section](../build-plan.md#phase-3--parallel-swarm-multi-project--mission-control)).
**Depends on:** RM-014 (claims, slice 1 built), RM-009 (serial merge lock, built), RM-010 (spec contract, built), RM-103 (hash-bound approvals, built), RM-005 / RM-087 (job containers, built).
**Related:** RM-093 (Cursor overflow pool) consumes the extra concurrency this creates; it is not required by this design.

**Revision 2 (critic pass).** Upstream "done" is now the `merged` stage in each node's `job.json`, never GitHub issue state. Release and merge order are both driven from `dag.json`, and GitHub `blocked_by` links are only a display mirror (this settles open question 1). The approval hash binds the plan bytes and the rendered child issue bodies. The `split` stage is wired end to end. A stopped DAG can be resumed or abandoned. Limits use flat central keys and a mandatory DAG budget. Slices are smaller, and everything that creates issues stays off behind `dag_enabled` until the kill switch has landed.

## 1. Problem and goals

Today a spec that is too big for one PR ends the job. The spec writer writes `STATUS: NEEDS-SPLIT` with a list of the issues it should become (`.claude/agents/spec-writer.md`), `factory/bin/run` `step()` stops the job with that text, and the operator splits the issue by hand, writes the child issues, sets their `blocked_by` links and labels them `ready-for-agent`. `factory/bin/frontier` then releases each child once its blockers close. Nothing checks the split, which node owns which file, or the order the children merge in. It is all done by hand.

RM-092 turns that split into a first-class object that scripts check:

- **G1 Interface first.** A large spec becomes one *contract* node followed by child nodes that build against the merged contract. The contract node ships types, interfaces and stubs (placeholders, or functions that raise "not implemented"), plus tests that check only the interface's shape. Those tests pass on the contract node's own merged state (4.3 "Contract node").
- **G2 Explicit edges.** Every dependency between nodes is declared in a plan file and recorded in `dag.json`. The engine releases a node only when every upstream node's job is `merged` in its `job.json`. GitHub `blocked_by` links are written as a mirror for people to read. No decision reads them.
- **G3 Disjoint file ownership, enforced by a script.** Each node declares the paths it may change. No two nodes may own the same path, compared case-folded. The gate fails a branch that changes a path its node does not own.
- **G4 Topological merge order, on every merge path.** A node's PR cannot merge before every node it depends on has merged. The main guarantee is at job creation: `job create` refuses a node until every upstream job is `merged`, so a downstream PR cannot exist before its upstream merged. That holds whether a person merges it on GitHub (supervised mode, the CONTEXT.md rule 7 default) or `job merge` does. The order check inside `job merge` is a second line of defence, and `advance(…, "merged")` detects any out-of-order merge and stops the DAG.
- **G5 The operator approves the plan.** No child issue is created until the operator approves, with a hash-bound approval (RM-103), the exact plan bytes, the issue body each node will get, and the DAG's spending ceiling.

Success for the Phase 3 exit criterion: one real spec runs as a DAG of at least three nodes, two of them concurrently. Zero ownership violations merge, zero merges happen out of order on either the supervised or the unattended path, and no state is corrupted.

## 2. Non-goals

- Several builders editing one working copy or one branch. Each node is an ordinary factory job with its own clone, branch and PR.
- Stacked branches (a child branch based on a parent's unmerged branch). Every node branches from `origin/<base>` after its upstream nodes merge. This keeps `make_worktree` and `job merge` unchanged.
- A model deciding merge order, ownership or readiness at run time. The model proposes the plan once. Scripts check and enforce it.
- Raising concurrency. A DAG never raises `concurrency` in the project's `config.json`. It only gives the scheduler more independent jobs to fill the slots that already exist.
- Automatic re-planning when a node fails. A failed node stops for the operator. A changed plan is a new plan and needs a new approval.
- Nested DAGs. A node job may not itself become a DAG (4.5 step 3).
- Cross-project DAGs. A DAG lives inside one project.
- A merge queue (excluded by CONTEXT.md "Not building").

## 3. What exists today

| Piece | Where | What it does that this design uses |
|---|---|---|
| Split signal | `.claude/agents/spec-writer.md` ("`STATUS: NEEDS-SPLIT` when the work is too big for one PR") and the spec branch of `factory/bin/run` `step()` | The spec writer can already say "too big". The run stops the job with the reason, and `job retry` re-runs the spec. |
| Docker-mode outputs | `factory/bin/run` `OUTPUTS` (`"spec-writer": "spec.md"`), `proc.stage_folders()`, `proc.collect()` | Each stage may write exactly one named file in `/out`, and the engine copies back only that name. `collect()` never deletes old outputs, so a file left by an earlier attempt survives a later one. |
| Dependency release | `factory/bin/frontier` `main()` | Adds the `factory` label to every open `ready-for-agent` issue whose GitHub `issues/<n>/dependencies/blocked_by` blockers are all closed. Read only: it never writes dependencies. |
| Job creation and state | `factory/bin/job` `cmd_create()`, `TRANSITIONS`, `TERMINAL = {merged, rejected}`, `WAITING`, `save()` | `job` is the only writer of `job.json`. A job has one issue, one branch `factory/<job-id>` from `origin/<base>`, and one PR to `base_branch`. |
| Marking merged | `factory/bin/job` `advance()` (`stage == "merged"` from any non-terminal stage), called by `cmd_queue()` when a PR shows MERGED and by `job advance <id> merged` | Moves the job to `merged` and removes `needs-human`. **It closes no issue.** GitHub honours `Closes #n` only for PRs merged into the default branch, so with a non-default `base_branch` (a sprint branch, for example) the issue stays open. |
| Queue rows | `factory/bin/job` `cmd_queue()` | Special-cases `needs-info`, `needs-human`, `rejected` and `merged`. Any other stage is a running row (`resume`). |
| Run loop | `factory/bin/run` `DONE = {merged, rejected, needs-info, needs-human}`, `process()`, `step()`, `class Wait` | `process()` calls `step()` until the stage is in `DONE`. `step()` raises `Wait` from the merge branch only when the `job merge` output contains `nothing merges until it is green`. Other output with exit 0 counts as "no progress" and a failed run. In the gate branch, `step()` acts only on `res.returncode == 1`. |
| Slots | `factory/bin/job` `running()`, `require_slot()`; `concurrency` in `factory/config.json` (template value 1) | Caps the jobs in running stages. Every stage not in `TERMINAL | WAITING` counts as running. |
| Claims | `factory/bin/claim.py` `claim()`, `renew()`, `release()`; used by `factory/bin/run` `main()` and `process()` | At most one run works a job at a time. An expired lease is reclaimed with a `claim-reclaimed` event. |
| Protected paths in the gate | `factory/bin/gate` `protected_patterns()`, `protected_changes()` | Fails a branch that adds, modifies, deletes or renames a path matching `protected_paths` or `risk_tiers` "1". Matching uses `fnmatch` (`*` crosses `/`; case-insensitive on Windows, case-sensitive on Linux) against both the old and the new path of a rename. In docker mode the patterns are read from the engine's clone. |
| Always-stop | `factory/bin/job` `always_stop()`, `sensitive_changes()`, `risk_floor()` | Label and path rules that send a job to a person whatever the reviews say. Unchanged per node. |
| Serial merge | `factory/bin/job` `cmd_merge()` (RM-009, `merge.lock`, `merge.holder.json`) and `merge_alone()` | One merge at a time per project: sync with the base, gate again, wait for CI, merge. Runs only on the unattended path (`proc.unattended_merge()` true). In supervised mode `run` `step()` sends every approved job to `needs-human`, and a person merges on GitHub. |
| Base moved | `factory/bin/job` `cmd_merge_main()` / `merge_main(j)` | `merge_main(j)` runs inside the build and review stages, so a running job merges the current base at those points. `run` `waiting()` calls `job merge-main` once per run, and only for `needs-human` rows. `merge_alone()` syncs with the base again at merge time. A running sibling picks up a sibling that has just merged through those build/review calls and the merge-time sync. Nothing pushes the merge to it. |
| Spec contract | `factory/bin/acceptance.py` `issue_criteria()`, `problems(issue_md, spec_md, rescoped)` | The issue's acceptance criteria are the `AC-N` list. Only a rescoped job (intake `RESCOPED: yes`) may mark one `Out of scope`. |
| Approvals | `proc.approval()`, `proc.approved()` (RM-103), used by `job retry` and `factory setup --fix` | Hashes the action, the target and the exact state shown, and re-hashes at the moment of acting. Every check is an `events.jsonl` row. |
| Run limits | `proc.RUN_LIMITS` (flat keys), `proc.run_limits_problem(central, project)` | A project must set every run limit the centre sets, at or below it. |
| Event log | `<work>/<project>/jobs/events.jsonl` with `events.lock` (`job` `log_event()`, `claim.claim()`) | Append-only record. DAG events go here too. |

Nothing in `factory/bin/` today reads or writes a plan, a node, an ownership list or a dependency edge.

## 4. Design

### 4.1 Overview

```text
parent issue ──intake──▶ spec writer ──writes──▶ spec.md = "STATUS: DAG"  +  plan.json
                                                        │   (plan.json deleted before every spec-writer run)
                                   factory/bin/dag check (script, no model)
                                                        │ valid
                     job stops: needs-human, summary + plan sha256 + issue bodies + max spend + approval hash
                                                        │ operator: factory dag approve <job> <approval>
                                   factory/bin/dag approve (control, GH token, dag.lock, parent claim)
                                    ├─ one operator-authored issue per node (marker in the body), no labels
                                    ├─ blocked_by links written as a display mirror
                                    └─ dags/<dag-id>/dag.json state running; parent job → split, parent unlabelled
                                                        │
             dag release: label a node `ready-for-agent` + `factory` once every upstream job.json is merged
                                                        │
             ordinary job per node: spec (node brief) → build → gate (+ ownership) → review → approve
                                                        │
             supervised: a person merges   |   unattended: job merge (order re-checked inside merge.lock)
                                                        │
             advance(…, "merged") → dag on-merged (dag.lock): close node issue, release dependents, finish
                                                        │
             last node merged ──▶ dag.json done; parent issue commented and closed
```

### 4.2 Components

| Component | New or changed | Runs in | Responsibility |
|---|---|---|---|
| `factory/bin/dagplan.py` | New module, stdlib | `control` | Pure functions: parse and validate plan bytes, check ownership disjointness, check acyclicity, compute topological order, check AC coverage against the parent `issue.md` through `acceptance.issue_criteria()`, render child issue bodies, build the approval state. No I/O beyond reading the files it is given. |
| `factory/bin/dag` | New script | `control` | The only writer of `dags/<dag-id>/dag.json`. Subcommands: `check <job>`, `approve <job> [<approval>]`, `release [<dag-id>]`, `on-merged <job>`, `on-rejected <job>`, `status [<dag-id>]` (read only), `stop <dag-id>`, `abandon <dag-id> [<approval>]`. Creates node issues and the mirror links, and adds and removes node labels. |
| `factory/bin/factory` | Changed (slice 3) | `control` | `factory dag …` dispatches to `factory/bin/dag`. |
| `.claude/agents/spec-writer.md` | Changed | job container | May answer `STATUS: DAG` and write `plan.json` instead of `STATUS: NEEDS-SPLIT` when the work splits cleanly by file. `NEEDS-SPLIT` stays for work that does not. |
| `factory/bin/run` | Changed | `control` | `OUTPUTS` allows `plan.json` for `spec-writer`. Deletes `plan.json` before each spec-writer run. `step()` routes `STATUS: DAG` to `dag check`. `DONE` gains `split`. Maps the DAG merge-hold marker to `Wait`, and gate exit 2 to a stop for a person. |
| `factory/bin/job` | Changed | `control` | New stage `split` in `TERMINAL` and a `cmd_queue()` skip row. `cmd_create()` records `job["dag"]` from `dag.json` and refuses a node whose upstream has not merged. `advance()` calls `dag on-merged` / `dag on-rejected` for node jobs. `merge_alone()` re-checks the order. `retry`/`feedback` refuse a parent that has a DAG. |
| `factory/bin/frontier` | Changed | `control` | Skips every issue listed in any `dag.json`: DAG nodes are released only by `dag release`. |
| `factory/bin/gate` | Changed | `control` (+ checks container) | Ownership check beside `protected_changes()`. |

### 4.3 Data and state files

All of these live under the private factory home, never in the project repo, and are never mounted into a job container except where stated.

**`<work>/<project>/jobs/<parent-job>/plan.json`** is written by the spec writer, copied from `/out` by name and size-capped like other outputs. `run` deletes any existing `plan.json` in the job folder before every spec-writer run (first run, `job retry`, `job feedback`). A file left over from an earlier attempt therefore can never turn a later normal spec into "`plan.json` with a normal spec → BLOCKED". It is untrusted model output until `dag check` passes. After approval its sha256 is recorded in `dag.json`, and `dag` never reads the file again.

```json
{
  "version": 1,
  "nodes": [
    {
      "id": "contract",
      "kind": "contract",
      "title": "Add the export interface and contract tests",
      "owns": ["src/export/types.ts", "src/export/contract.test.ts", "package.json", "package-lock.json",
               "changelog.d/contract.md"],
      "acceptance": ["AC-1", "AC-2"],
      "brief": "Plain text, at most 4000 characters: what this node builds."
    },
    {
      "id": "csv",
      "kind": "child",
      "title": "CSV exporter",
      "owns": ["src/export/csv/**", "changelog.d/csv.md"],
      "after": ["contract"],
      "acceptance": ["AC-3"],
      "brief": "..."
    },
    {
      "id": "pdf",
      "kind": "child",
      "title": "PDF exporter",
      "owns": ["src/export/pdf/**", "changelog.d/pdf.md"],
      "after": ["contract"],
      "acceptance": ["AC-4"],
      "brief": "..."
    },
    {
      "id": "wire",
      "kind": "integrate",
      "title": "Register exporters and update docs",
      "owns": ["src/export/index.ts", "docs/export.md", "changelog.d/wire.md"],
      "after": ["csv", "pdf"],
      "acceptance": ["AC-5"],
      "brief": "..."
    }
  ]
}
```

Validation (`dagplan.validate`). Every rule fails closed and names the node and the field:

1. `version` is 1. Unknown top-level or node keys are refused.
2. Each node `id` matches `^[a-z][a-z0-9-]{0,31}$` and is unique. 2 ≤ node count ≤ the effective `dag_max_nodes` (see "Limits" below).
3. Exactly one node has `kind: "contract"`, and it has no `after`. Every `child` lists `contract` in its transitive `after`. There is at most one `integrate` node, and it comes after every `child`.
4. `after` names only existing nodes, and the graph is acyclic (Kahn's algorithm; a leftover node is the error).
5. **Path grammar.** Each `owns` entry is a repo-relative literal path, or a directory prefix ending in `/**`. No other glob characters (`*`, `?`, `[`) appear anywhere else. No `..` segment, no empty or `.` segment, no leading `/`, no backslash, no control characters, and the path is valid UTF-8. This restriction makes the disjointness check decidable without listing the tree.
6. **Disjointness, case-folded.** For every pair of nodes, compare entries after `str.casefold()`. No entry of one may equal an entry of the other, or lie under a `/**` prefix of the other. So `Src/x` and `src/x` cannot be owned by two nodes, even on a case-sensitive checkout, because the same tree may be checked out on Windows or macOS.
7. **Protected and sensitive paths.** Patterns are the gate's `protected_patterns()` (`protected_paths`, `risk_tiers` "1") and `sensitive_paths` / `risk_tiers` "2".
   - A literal `owns` entry that matches a protected pattern (by the gate's own `fnmatch` call) is refused.
   - A `/**` entry is checked conservatively by prefix overlap. A pattern overlaps the prefix `p/` when the pattern's literal head (the text before its first `*`, `?` or `[`) is a prefix of `p/`, or `p/` is a prefix of that head, compared case-folded. A pattern whose head is empty (`*.pem`) overlaps every prefix.
   - A `/**` entry that overlaps a protected pattern is allowed, but marked `contains protected paths` in the summary. It is not refused, because `*.pem`-style patterns would otherwise refuse every directory. Ownership never overrides protection: the gate's `protected_changes()` still fails any change to a protected file, inside an owned prefix or not.
   - Any entry, literal or prefix, that overlaps a sensitive pattern by the same test is marked `always-stop` in the summary. That node will stop at `always_stop()` like any job.
8. **AC coverage.**
   - (a) The parent's criteria come from the parent `issue.md` through `acceptance.issue_criteria()`, not from the parent `spec.md`. A `STATUS:` spec has no AC list.
   - (b) Every criterion ID appears in exactly one node's `acceptance`, and no unknown IDs appear. A criterion may be left out only if the parent intake answered `RESCOPED: yes` and the plan lists it under a top-level `out_of_scope` array. That is the same restriction `acceptance.problems()` applies, and those IDs are shown in the summary.
   - (c) A parent issue with zero criteria is refused (`a DAG needs acceptance criteria to split; add an Acceptance section`). Coverage never passes vacuously.
9. `title` is at most 120 characters on a single line. `brief` is at most 4000 characters. Both are treated as quoted data wherever they are shown.
10. **Shared files belong to the contract node.** If any node needs a new dependency, the manifest and lockfile (for example `package.json`, `package-lock.json`, `pyproject.toml`, `uv.lock`) are owned by the contract node, and the contract node adds every dependency the DAG needs. Children then install from the merged base and never touch them. A child that turns out to need another dependency writes `STATUS: BLOCKED`, and a person amends the contract (4.6). The validator cannot know every ecosystem's manifest names. This rule is enforced by the gate (a child changing a lockfile it does not own fails) and stated in the spec-writer prompt.
11. **Per-PR changelog rules.** If the project's checks or reviewers require a CHANGELOG entry in every PR, a single `CHANGELOG.md` cannot work, because only one node may own it. The plan instead gives each node its own fragment path (for example `changelog.d/<node-id>.md`), which that node owns. A project that cannot take fragments cannot run a DAG. Its spec writer answers `NEEDS-SPLIT` as today. Without such a rule, `CHANGELOG.md` goes to the `integrate` node.

**Contract node.** Its tests must pass under the project's `checks.sh` on the contract node's own merged state. So the contract ships stubs (placeholder returns, or functions that raise a not-implemented error), and its tests assert only the interface shape: names, signatures, types, and that the stubs exist. It never ships tests for behaviour a child will implement, because checks run on every node, the contract node included. Children may add their own tests inside paths they own, and those tests may exercise the contract. Children may not change contract files, contract tests included (gate, 4.5 step 4).

**Limits.** These are flat keys, not nested `dag.*`, in the central `<FACTORY_HOME>/config.json`:

| Key | Central default (when absent) | Meaning |
|---|---|---|
| `dag_enabled` | `false` | `dag approve` refuses unless it is `true` in the central config. Stays `false` until slice 11 (stop and abandon) has merged. |
| `dag_max_nodes` | `8` | Upper bound on node count. |
| `dag_budget_factor` | `3` | DAG budget = parent `job_budget_usd` × this factor. |

A project's `config.json` may set `dag_max_nodes` / `dag_budget_factor` lower. If it omits them, it inherits the central value (or the default). A value above the central one is refused at run start by a new `proc.dag_limits_problem(central, project)` beside `run_limits_problem()`, and `proc.dag_limits(central, project)` returns the effective numbers. These keys are deliberately **not** in `RUN_LIMITS`, because `run_limits_problem()` requires a project to set every limit the centre sets, which would fail every existing project at run start. `dag_enabled` is read from the central config only, so a project cannot turn it on. The project template `factory/config.json` is not changed.

**DAG budget (mandatory).** One issue's budget becomes up to `nodes × job_budget_usd` and `nodes × 3` review rounds. So the summary states both numbers: `max spend if every node used its job budget: N × $J = $X`, and `DAG budget cap: $J × factor = $Y`. The DAG budget caps the sum of node spend: before each node stage, `run` refuses to reserve if the DAG's recorded spend plus the reservation would exceed `$Y`, as `daily_budget_usd` does. Both numbers are inside the approved state, so the operator approves the multiplication explicitly, and changing the factor after approval fails the hash. Slice 9 lands this before `dag_enabled` can be turned on.

**`<work>/<project>/dags/<dag-id>/dag.json`** is written only by `factory/bin/dag`, under `dags/<dag-id>/dag.lock`, by atomic replace (write `.part`, then `os.replace`), as `claim.py` `_write()` does. `<dag-id>` is the parent job id.

```json
{
  "version": 1,
  "dag": "014-export-formats",
  "parent": {"job": "014-export-formats", "issue": 41},
  "plan_sha256": "…",
  "approved": {"hash": "…", "at": "2026-12-06T02:00:00Z"},
  "budget_usd": 15.0,
  "nodes": {
    "contract": {"issue": 42, "after": [], "owns": ["src/export/types.ts", "…"], "kind": "contract", "released": true},
    "csv":      {"issue": 43, "after": ["contract"], "owns": ["src/export/csv/**", "…"], "kind": "child", "released": false},
    "pdf":      {"issue": null, "after": ["contract"], "owns": ["src/export/pdf/**", "…"], "kind": "child", "released": false}
  },
  "creating": "pdf",
  "issues": {"42": "contract", "43": "csv"},
  "state": "creating"
}
```

`state` is `creating`, `running`, `done`, `stopped` or `abandoned`. `creating` names the node whose `gh issue create` is in flight. It is written before the call and cleared when the number is recorded. Job state per node is not copied here. It is read from each node's `job.json` (one writer per fact). **Upstream "done" means the node's job is `merged` in its `job.json`. Issue state (open or closed) is never read for a decision.**

**`job.json`** gains one optional key, `"dag": {"id": "<dag-id>", "node": "<node-id>"}`, set by `cmd_create()` only from `dag.json`'s `issues` map, never from the issue body.

**`events.jsonl`** rows: `dag-proposed`, `dag-refused` (with the validator's reasons), `dag-approved`, `dag-issue-created`, `dag-issue-adopted`, `dag-edge-mirrored`, `dag-edge-mirror-failed`, `dag-released`, `dag-ownership-fail`, `dag-merge-held`, `dag-order-violation`, `dag-done`, `dag-stopped`, `dag-abandoned`.

### 4.4 Contracts and interfaces

- **Spec writer → engine.** The first line of `spec.md` is `STATUS: DAG`, with a short reason under `## Why`, and `plan.json` in `/out`. Any other combination (DAG without `plan.json`, or `plan.json` with a normal spec) is treated as `STATUS: BLOCKED` with the reason, so a person decides.
- **Approval state.** `dagplan.shown(plan_bytes, issue_md, intake_md, limits)` returns canonical JSON, keys sorted, of:
  - `plan_sha256`, the sha256 of the exact plan bytes read;
  - the summary table (node, kind, after, owns, ACs, out-of-scope IDs, `always-stop` and `contains protected paths` marks);
  - **the full rendered body of every child issue, title included**;
  - the two spend numbers.

  The approval is `proc.approval("dag-approve", <job>, shown)`. Editing a title or a brief, the plan bytes, or the budget factor after the operator saw the summary changes the hash.
- **`factory dag check <job>`.** Exits 0 and prints the summary table, then each node's title and brief (quoted) and its rendered issue body, then the spend lines and the approval. Exits 1 with reasons when the plan is invalid. Read only.
- **`factory dag approve <job>`** prints the same as `check`. **`factory dag approve <job> <approval>`** acts (4.5 step 2). It reads the plan bytes **once**, and validates, renders, hashes and creates from those bytes only.
- **Child issue body** (rendered by `dagplan`, posted by `dag`): a fixed header naming the DAG and node, then the engine marker `<!-- factory-dag: <dag-id>/<node-id> -->` **in the body**. Then the node's `brief` in a fenced block. Then its acceptance lines, copied from the parent issue's AC text and renumbered from AC-1 in the child, with the parent ID kept in brackets so `acceptance.py` still sees a normal `## Acceptance` list. Then the `owns` list, and the contract files as "read, do not change". The issue gets **no label** at creation. `dag release` adds `ready-for-agent` and `factory` later.
- **Spec writer for a node** receives `Node:` lines in its prompt (owns, after, contract files) taken from `dag.json`, not from the issue body, so an edited issue cannot widen ownership.
- **Merge-hold marker.** When the order check holds a merge, `job merge` prints a line containing the fixed string `held by the DAG order` and exits 0. `run` `step()` raises `Wait` when the output contains either `nothing merges until it is green` or `held by the DAG order` (one tuple, `WAIT_MARKERS`), so `process()` moves on to other jobs and does not count a failed run.
- **Gate infrastructure stop.** When `dag.json` is missing or unreadable, or does not list the job, the gate prints `GATE: STOP <reason>` and exits 2. In the build-round gate, `run` `step()` handles `returncode == 2` by calling `stop()` with the reason (job → `needs-human`) instead of leaving the job in `gate` to fail on every run. The merge gate already sends exit 2 to a person through `merge_alone()`.

### 4.5 Control flow

1. **Propose.** `run` deletes `plan.json`, then runs the spec writer. In the `step()` spec branch, on `STATUS: DAG`, it calls `dag check`. Valid: `stop()` the job with the check output and the `factory dag approve` command (job → `needs-human`, as `NEEDS-SPLIT` does today); event `dag-proposed`. Invalid: `stop()` with the reasons; `dag-refused`; `job retry` re-runs the spec writer. When `dag_enabled` is false, the stop text says DAG creation is off and the operator can split by hand as today.
2. **Approve and create.** `dag approve <job> <approval>`, from `control`:
   1. Refuse unless the central `dag_enabled` is true. Take the RM-014 claim on the parent job (refuse if a live claim is held by anyone else), then take `dags/<dag-id>/dag.lock`. Refuse unless the parent stage is `needs-human`. Refuse if `dag.json` exists with a state other than `creating` or `stopped` (no second DAG per parent; `stopped` is the resume case below).
   2. Read `plan.json` bytes once. Re-validate, re-render and re-build `shown` from those bytes. Check `proc.approved()`. For a resume, `shown` also carries the current `dag.json` state and issue numbers, so the approval for a stopped DAG is a fresh one that covers what exists. A missing or changed plan fails here. For a resume, `plan_sha256` must also equal the one recorded in `dag.json`.
   3. On first approval, write `dag.json` with `state: creating`, no issue numbers, `plan_sha256`, `approved`, `budget_usd`. Event `dag-approved`.
   4. For each node in topological order with no recorded issue:
      - Write `creating: <node>` to `dag.json`.
      - Look for an existing node issue. List issues through the REST issues list (`gh api --paginate "repos/{owner}/{repo}/issues?state=all&creator=<operator>"`, not search, because search lags just-created issues). Accept an issue only if its author is the operator account (`job` `operator()`) and its **body** contains the exact marker `<!-- factory-dag: <dag-id>/<node-id> -->`. Exactly one match: adopt it (`dag-issue-adopted`). More than one: `state: stopped`, exit 1. None: `gh issue create`.
      - Record the number in `nodes` and `issues`, clear `creating`, and save.

      An issue opened by anyone else carrying the marker is ignored. A crash between `creating` and recording is resolved by that same listing on the next run.
   5. For each edge, write the GitHub `blocked_by` mirror link on the child issue (open question 1, resolved below). A failed or mismatched mirror write logs `dag-edge-mirror-failed` and is shown in `dag status`. It does not stop the DAG, because no decision reads the mirror.
   6. Set `state: running` and remove `factory` and `ready-for-agent` from the parent issue, so `frontier` and `cmd_queue()` never pick the parent up again. Advance the parent job `needs-human → split` (new transition; `job` requires `dag.json` with `state: running` and this parent). Comment on the parent issue with the node table. Then run `dag release` (step 3) for the contract node. Release the claim.
3. **Release and run nodes.** `dag release [<dag-id>]` takes `dag.lock`. For each node with `released: false` in a `running` DAG whose upstream nodes' jobs are all `merged` in `job.json`, it labels the node issue `ready-for-agent` and `factory`, sets `released: true`, and logs `dag-released`. Callers: `dag approve` (the contract node), `dag on-merged`, and `run` once per run (idempotent repair after a crash).
   - `frontier` skips every issue listed in any `dag.json`.
   - `cmd_create()` refuses an issue listed in any `dag.json` unless that DAG is `running` and every upstream node's job is `merged`. So a person, or anyone with triage access, who adds `factory` or `ready-for-agent` by hand (or closes a node issue to "release" a dependent) starts nothing early.
   - The node then runs as an ordinary job. `cmd_create()` adds `job["dag"]`. Intake, spec, build, gate, reviews and approver run as today, each node with its own 3-round cap and budget, inside the DAG budget. Concurrency comes from the existing slots and RM-014 claims.
   - For a job with `job["dag"]`: intake `RESCOPED: yes` is refused (the job stops for a person: a node may not drop parent criteria), and a spec answering `STATUS: DAG` is treated as `STATUS: BLOCKED` (no nested DAG).
   - `job retry` and `job feedback` refuse a parent job that has a `dag.json` (a new plan is `dag abandon` followed by a new run).
4. **Gate.** In addition to `protected_changes()`, which still governs every path, the gate checks each job that has `job["dag"]`:
   - Paths come from `git -c core.quotePath=false diff --name-status -z origin/<base>...HEAD`, the diff the protected check reads, read NUL-separated so non-ASCII and quoted names arrive as raw UTF-8. A path that is not valid UTF-8 fails the gate.
   - For each change, the path, **and both the old and the new path of a rename or copy**, must be owned. Ownership is matched case-sensitively, by plain string comparison, never `fnmatch`: a literal entry matches only the identical path, and `a/**` matches any path that starts with `a/`. `a/**` does **not** match the path `a` itself, so a file named `a` must be listed literally.
   - For nodes other than the contract node, no changed path may be owned by the contract node, by the same matching.
   - A violation writes `GATE: FAIL` with the offending paths and a `dag-ownership-fail` event, and the builder gets a normal round to revert them.
   - A job whose `dag.json` is missing, unreadable, or does not list it fails with `GATE: STOP` and exit 2. `run` sends that job to a person (4.4 "Gate infrastructure stop"); it never stays in `gate`.
5. **Merge.**
   - *Supervised path (default).* Order is already guaranteed by step 3: a downstream job, and so its PR, is created only after every upstream job is `merged`, and `merged` is terminal. A person merging the downstream PR on GitHub therefore cannot merge out of order. In `advance(…, "merged")` for a node job, `job` checks again that every upstream job is `merged`. If one is not (a hand-created PR, or a forced state), it still records the merge (the PR *is* merged), logs `dag-order-violation`, and calls `dag stop` so nothing further releases.
   - *Unattended path.* Inside `cmd_merge()`'s lock, before `merge_alone()` syncs, each upstream node's (transitive `after`) job must be `merged` in `job.json`. Otherwise `job merge` prints `held by the DAG order: waiting for <node>`, logs `dag-merge-held`, leaves the job in `merging` and exits 0. `run` maps the marker to `Wait`, and a later run retries.
6. **Finish.** `advance()` calls `dag on-merged <job>` after saving `merged` for a node job. It calls `dag on-rejected <job>` after saving `rejected`. Both take `dag.lock`, re-read `dag.json`, and act only if the state is still `running` (idempotent: a second caller sees `done`/`stopped` and does nothing).
   - `on-merged` closes the node issue explicitly with the GitHub token (`Closes #n` does not fire on a non-default base), then runs `dag release`. If every node is `merged`, it sets `state: done`, comments on the parent issue with the merged PRs, closes the parent issue, and logs `dag-done`. The `done` state is written **before** the comment and the close. A retry after a crash finds `done`, and repeats only the close (closing a closed issue is a no-op). It does not repeat the comment.
   - `on-rejected` sets `state: stopped`, comments on the parent, logs `dag-stopped`, and unlabels unreleased nodes.
   - A crash between `job` saving and `dag` running is repaired by `run`'s per-run `dag release`, which also completes a pending finish.
   - `dag status` is strictly read only.
7. **Stop, resume and abandon.**
   - `factory dag stop <dag-id>` sets `state: stopped`, removes `ready-for-agent`/`factory` from node issues whose job has not started, and leaves running node jobs to finish their current stage and stop at `needs-human` (`run` treats a node of a non-`running` DAG like a held job). A stopped DAG releases nothing.
   - Resume: `factory dag approve <job> <approval>` on a `stopped` DAG, with a fresh approval over the current state (step 2.2), finishes any missing issues and sets `running`.
   - `factory dag abandon <dag-id> <approval>` closes every node issue whose job is not `merged` as "not planned", with a comment, unlabels them, sets `state: abandoned` and logs `dag-abandoned`. If the parent is in `split`, it moves the parent `split → needs-human` (a transition legal only while `dag.json` is `abandoned`). Merged nodes stay merged. A new plan for the same parent then needs `dag.json` moved aside by the operator. This is deliberate: one DAG per parent id.

### 4.6 Failure modes

| Failure | What happens | Fails closed because |
|---|---|---|
| `plan.json` missing, oversized, invalid JSON or fails a rule | Job stops at spec with reasons | No child issue exists until a valid plan is approved. |
| Stale `plan.json` from an earlier attempt | Deleted before every spec-writer run | It can never be read with a later spec. |
| Plan, title, brief or budget factor edited after the summary was shown | `dag approve` refuses: hash mismatch (`proc.approved()` logs `ok: false`) | The approval binds the plan bytes, the rendered issue bodies and the spend numbers. |
| `job retry`/`feedback` or a run touches the parent during approve | Approve holds the parent's RM-014 claim and `dag.lock`, and requires stage `needs-human`. Retry and feedback refuse a parent with `dag.json` | Approve acts only on the bytes it read once. |
| Crash during issue creation | `dag.json` stays `creating` with `creating: <node>`. Re-running `dag approve` with the same approval resumes from the recorded numbers and adopts only operator-authored issues with the body marker, found through the REST list | Nodes are unlabelled until released. `cmd_create()` refuses any node of a non-`running` DAG. |
| Someone opens an issue carrying the marker | Ignored: wrong author | Adoption requires `author == operator()` and the marker in the body. |
| Two operator-authored issues carry the same marker | `state: stopped`, exit 1. The operator closes one, then resumes with a fresh approval | Never guessed. |
| GitHub mirror link write fails or reads back differently | `dag-edge-mirror-failed`, shown in status. Release unaffected | Release reads `dag.json` and `job.json`, never GitHub links. |
| Someone adds `factory`/`ready-for-agent` to a node issue by hand, closes a node issue, or removes a mirror link | `frontier` skips DAG issues. `cmd_create()` refuses until every upstream job is `merged` | Issue state and labels are never "upstream done". |
| Someone edits a node issue body to claim more paths | No effect: ownership is read from `dag.json` | The issue body is never the source of ownership. |
| Builder changes a file it does not own, or the contract | Gate FAIL, builder round. After 3 rounds the job goes to a person | Same strength as `protected_paths`. Rename sources and targets are both checked. |
| Owned `/**` prefix contains a protected file | Summary marks it. A change to that file still fails `protected_changes()` | Ownership never overrides protection. |
| A child needs a contract change or a new dependency | The child cannot make it (gate). Its builder writes `STATUS: BLOCKED` and the job goes to a person, who amends the contract by a new issue or abandons the DAG | No silent contract or lockfile drift. |
| Node intake answers `RESCOPED: yes`, or node spec answers `STATUS: DAG` | Refused / treated as BLOCKED, job to a person | Coverage of parent ACs and the single-level DAG hold after approval. |
| Node rejected | `dag on-rejected`: `state: stopped`, parent comment, nothing more released | `dag release` acts only in `running`. |
| Node stuck in needs-human | Dependents stay unreleased. `dag status` shows waiting | Release needs `merged` upstream. |
| Out-of-order merge detected at `advance(…, "merged")` | Merge recorded, `dag-order-violation`, `dag stop` | Defence in depth behind the creation-time guarantee. |
| Two runs finish sibling nodes at once | Both call `dag on-merged`. `dag.lock` plus the `running` state check make the second a no-op for finish | Lock plus idempotent state check. Tested with two processes. |
| Two runs work two nodes at once | Each holds its own RM-014 claim. Unattended merges serialise on `merge.lock`. Siblings pick up a merged sibling through build/review `merge_main` and the merge-time sync | Existing locks. |
| `dag.json` unreadable | Gate `GATE: STOP` (exit 2, to a person). Merge refused. `cmd_create()` refuses. `dag status` prints the error | Treated like `claim.py`'s unreadable claim: held, never guessed. |
| Shared hot-spot file needed by two children (registry, index) | The validator refuses the plan (overlap). The spec writer must give it to the `integrate` node | Rule 6 of 4.3. |
| Dependency manifest or lockfile | Owned by the contract node, which adds all dependencies up front | Rule 10 of 4.3. |
| Per-PR CHANGELOG requirement | One fragment file per node | Rule 11 of 4.3. |
| DAG spend reaches `budget_usd` | The next node stage is refused, job to a person | Mandatory DAG budget, approved in the hash. |
| Stopped DAG | Resume with a fresh approval, or abandon (closes unmerged node issues, parent back to needs-human) | No orphan state without a way out. |

## 5. Security and trust boundaries

| Container | Holds | DAG role |
|---|---|---|
| `control` | GitHub token, `$FACTORY_HOME`, engine clone, `evidence.key` | Runs `dagplan.py`, `dag`, `job`, `gate`, `frontier`. The only place issues, labels and dependency links are written. |
| `launcher` | Docker socket, no network | Unchanged. No new role; the spec writer is an existing agent stage. |
| job container (spec writer, builder, reviewers) | No GitHub token, no real model credential (RM-087 placeholder only), no `$FACTORY_HOME` | The spec writer writes `plan.json` to `/out`. Node builders see their node brief in `/job`, read-only. Nothing in a job container can read or write `dag.json`. |
| `egress-model`, `egress-jobs` | Model login / allowlist | Unchanged. |

Untrusted inputs and how each is contained:

- **`plan.json`** is model output derived from an issue that anyone with issue access can write. It is copied by name and size cap, parsed with `json` only, validated by script, shown to the operator **in full, briefs and rendered issue bodies included**, and acted on only after a hash-bound approval of those exact bytes. Paths follow a grammar that cannot escape the repo.
- **Node `title` and `brief`** go into GitHub issue bodies written with the operator's token, so they appear as operator-authored. That is why the operator approves the rendered bodies, not a summary. They are length-capped and rendered inside a fenced block or quoted, and the engine adds no `@` mentions or labels from them (the same handling as `job` `publishable()` / `fenced()` for other model text posted to GitHub).
- **The DAG marker** is trusted only in the body of an issue authored by the operator account. A marker in any other issue, or in a comment, is ignored.
- **Issue bodies after creation** are read for the node's intake and spec as today, but ownership, edges and the AC mapping come from `dag.json` only.
- **GitHub issue state, labels and `blocked_by` links** are display. Release and merge order read `dag.json` and `job.json` only.
- **No new credential anywhere.** No secret enters a job container, and the GitHub token never leaves `control`.

## 6. How the operator stays in control

- Nothing creates issues until the central `dag_enabled` is true, and it stays false until the stop and abandon slice has merged.
- The plan runs only after `factory dag approve <job> <approval>`. The approval is hash-bound to the plan bytes, the rendered child issue bodies and the spend numbers, and it is logged.
- Every node is an ordinary job. Supervised mode stops each one for the operator. Always-stop rules, `sensitive_paths`, `human-merge`, `protected_paths`, the 3-round cap and per-job budgets apply per node unchanged (CONTEXT.md rules 4, 6, 7).
- **Feature-level limits are explicit, not silently multiplied.** A DAG turns one issue's single job budget and 3-round cap into up to N of each. The summary states that multiplication (`N × job_budget_usd`) and the mandatory DAG budget cap (`job_budget_usd × dag_budget_factor`), and the operator approves both numbers. `dag_max_nodes` and `dag_budget_factor` can only be lowered by a project, and a project that omits them inherits the central value. The plan cannot raise `concurrency`, budgets or the merge mode.
- Merge order is enforced on both paths: by creation order for supervised merges, and by the `job merge` check for unattended ones, with `dag-order-violation` detection behind both.
- The operator can stop the DAG (`factory dag stop`), resume it with a fresh approval, or abandon it (`factory dag abandon`, approval-bound).
- `factory dag status`, and later a dashboard card, show each node's stage, upstream nodes, PR and mirror-link health. Read only.
- No feature here merges anything on its own. Merge power stays where `merge.mode` and the operator already put it.

## 7. Slice plan

Each slice is one stacked PR, about 5 files and 150 changed lines, with `bash scripts/test.sh` run before push and the build plan row and CHANGELOG updated in the same PR. Slices 4a–10 can merge while the central `dag_enabled` stays false. The operator turns it on only after slice 11 has merged.

| # | Slice | Files (approx.) | Acceptance criteria | Proving test |
|---|---|---|---|---|
| 1 | Plan validator | `factory/bin/dagplan.py`, `factory/test_dagplan.py`, CHANGELOG | Rules 1–6 and 9 of 4.3 enforced (rule 6 case-folded), topological order returned, each refusal names the node and field. | One valid plan passes. One fixture per rule fails with the expected message: overlap `a/**` vs `a/b.ts`, case overlap `Src/x` vs `src/x`, cycle, missing contract, `..` path, glob in the middle, backslash. |
| 2 | Limits and coverage | `dagplan.py`, `test_dagplan.py`, `factory/bin/proc.py` (`dag_limits()`, `dag_limits_problem()`), CHANGELOG | Rule 7 (literal protected refused, `/**` overlap marked, sensitive marked by prefix overlap). Rule 8 from `issue.md` via `issue_criteria()`, out-of-scope only when `RESCOPED: yes`, zero criteria refused. Flat keys `dag_max_nodes`/`dag_budget_factor`: inherited when omitted, refused when above central. | A literal protected owner is refused. `src/**` with protected `src/keys/*.pem` is marked, not refused. A missing AC is refused. Out-of-scope without RESCOPED is refused. An issue with no Acceptance heading is refused. A project omitting `dag_max_nodes` inherits 8 and still passes `run_limits_problem()`. A project value above central is refused. |
| 3 | Spec writer proposes | `.claude/agents/spec-writer.md`, `factory/bin/run` (`OUTPUTS`, delete `plan.json`, `step()`), `factory/bin/dag` (`check`), `factory/bin/factory` (`dag` dispatch), `factory/test_run.py` | `STATUS: DAG` + valid plan stops the job with the summary, briefs, rendered bodies, spend lines and the approval. Invalid plan stops with reasons. DAG without plan, or plan with a normal spec, stops as BLOCKED. A stale `plan.json` is deleted before the spec writer runs. | The claude stand-in writes each case. Assert job stage `needs-human`, `dag-proposed`/`dag-refused` events, and no `gh issue create`. A leftover `plan.json` plus a normal spec runs normally. |
| 4a | Approve: create and resume | `factory/bin/dag` (`approve`: `dag_enabled`, claim, lock, stage check, read-once, `creating` intent, REST-list adoption), `factory/test_dag.py`, CHANGELOG | Refused when `dag_enabled` is false, when the parent is not `needs-human`, or when a live claim is held. A stale hash is refused (plan bytes, a brief, or the factor changed). Issues created in topological order, unlabelled. Resume adopts only operator-authored body-marker issues. | gh stand-in: crash injected after issue 2, then resume creates no duplicates. An attacker-authored issue with the marker is ignored. Two matching operator issues → `stopped`. A brief edited after check → hash refused. |
| 4b | Mirror edges, `split` stage and parent unlabelling | `factory/bin/dag` (mirror links, `running`, parent labels), `factory/bin/job` (`split` in `TERMINAL`, `needs-human → split`, `cmd_queue()` skip row, retry/feedback refusal), `factory/bin/run` (`DONE` gains `split`), `factory/test_dag.py` | Mirror links written to the endpoint shape in 8 Q1. A mirror failure logs and does not stop. The parent moves to `split`, loses `factory`/`ready-for-agent`, is skipped by `cmd_queue()`, is not counted by `running()`, and is not processed by `run`. Retry and feedback refuse it. | A parent in `split` with `factory` still on the stand-in issue produces a `skip` row and no failed run. `running()` excludes it. The gh stand-in records the POST payload with the blocker's `id`. |
| 5 | Release and node jobs | `factory/bin/dag` (`release`), `factory/bin/job` (`cmd_create` `job["dag"]` and upstream check, RESCOPED refusal), `factory/bin/frontier` (skip DAG issues), `factory/bin/run` (`Node:` prompt lines, `STATUS: DAG` → BLOCKED for nodes, per-run `dag release`), `factory/test_run.py` | `job["dag"]` set only from `dag.json`. `cmd_create()` refuses a node of a non-`running` DAG, or one with an unmerged upstream. `frontier` skips DAG issues. A node intake with `RESCOPED: yes` stops for a person. A node spec with `STATUS: DAG` is BLOCKED. Prompt lines come from `dag.json`. | A hand-added `factory` label on a node whose upstream is in `needs-human` creates no job. Same for a node of a `creating` and of a `stopped` DAG. A RESCOPED node stops. A nested `STATUS: DAG` is BLOCKED. Editing the stand-in issue body leaves the prompt unchanged. |
| 6 | Ownership in the gate | `factory/bin/gate`, `factory/bin/run` (gate exit 2 → `stop()`), `factory/test_run.py`, CHANGELOG | Case-sensitive prefix matching, not fnmatch. `a/**` does not match `a`. Both rename paths checked. `-z` / `core.quotePath=false` paths. Contract paths refused for children. Missing `dag.json` → `GATE: STOP`, exit 2, job to `needs-human` in the build round. | Fail-then-pass: the builder stand-in touches a sibling's file → `GATE: FAIL` and `dag-ownership-fail`; the next round reverts → PASS. A rename out of an owned prefix fails. A non-ASCII owned path passes. Remove `dag.json` → job in `needs-human`, not left in `gate`. |
| 7 | Merge order, unattended | `factory/bin/job` (`cmd_merge` order check, `held by the DAG order`), `factory/bin/run` (`WAIT_MARKERS`), `factory/test_run.py`, CHANGELOG | A node whose upstream job is not `merged` is held in `merging` with `dag-merge-held`. `run` raises `Wait` and continues with other jobs. It merges once upstream has merged. | Two approved nodes, downstream asked to merge first → held, no `gh pr merge`, no failed run counted, and a third unrelated job in the same run still progresses. Upstream merges, then downstream merges. |
| 8 | Merge order, supervised, and node issue close | `factory/bin/job` (`advance` merged/rejected → `dag on-merged`/`on-rejected`, order re-check, `dag-order-violation`), `factory/bin/dag` (`on-merged` close node issue + release), `factory/test_dag.py`, CHANGELOG | With `unattended_merge` false: a downstream job cannot be created while upstream is in `needs-human` with an approved PR. A hand merge recorded by `cmd_queue()` releases dependents and closes the node issue explicitly, on a non-default `base_branch`. A forced out-of-order merge logs `dag-order-violation` and stops the DAG. | Supervised fixture on a sprint base: upstream hand-merged → node issue closed by a stand-in call, dependents labelled. Downstream forced to `merged` first → violation event, `stopped`. |
| 9 | DAG budget | `factory/bin/run` (`reserve`/`budget_room`), `factory/bin/proc.py`, `factory/test_run.py`, build plan row, CHANGELOG | `budget_usd` from `dag.json` caps the sum of node spend. The lowest limit wins. Per-job budget unchanged. | A stand-in spend that crosses the DAG budget stops the next node stage. A node under its own budget but over the DAG's is refused. |
| 10 | Finish and status | `factory/bin/dag` (`on-merged` finish, `status` read only), `factory/test_dag.py`, README, CHANGELOG | Finish runs under `dag.lock` with the `running` state check. `done` is written before the comment and close. `status` writes nothing. | Two processes call `on-merged` for the last two siblings at once → exactly one parent comment and a closed parent. `status` leaves `dag.json` unchanged (mtime and bytes). |
| 11 | Stop, resume and abandon | `factory/bin/dag` (`stop`, resume in `approve`, `abandon`), `factory/bin/job` (`split → needs-human` when abandoned), `factory/test_dag.py`, README, CHANGELOG | `stop` unlabels unstarted nodes only. Resume needs a fresh approval over the current state. `abandon` closes unmerged node issues as not planned and returns the parent to `needs-human`. After this slice the operator may set `dag_enabled`. | An edge-stage crash or duplicate-marker stop resumes with a fresh approval and an old approval is refused. Abandon leaves merged nodes alone and the parent in `needs-human`. |

Slices 1–2 are pure and can land before RM-014's later slices. Slices 3–11 assume `concurrency` may stay 1. The DAG then runs nodes one at a time, which is a valid first live proof of ordering and ownership before parallelism is switched on. If slice 4b or 8 exceeds the cap in practice, it splits again along the lines in its acceptance criteria.

## 8. Open questions for the operator

1. **GitHub dependency writes. Resolved for this design.** Release and merge order no longer depend on GitHub links: they read `dag.json` and `job.json` (4.5 step 3), and `frontier` skips DAG issues. The links are a display mirror. The REST shape the gh stand-in must mirror:
   - Write: `POST /repos/{owner}/{repo}/issues/{issue_number}/dependencies/blocked_by` with body `{"issue_id": <blocker id>}`. The id is the blocker's numeric `id` from `GET /repos/{owner}/{repo}/issues/{number}`, not its issue number.
   - Read: `GET /repos/{owner}/{repo}/issues/{issue_number}/dependencies/blocked_by`, as `frontier` reads today.

   Which token permission the write needs (Issues: write on fine-grained tokens is expected) is still unverified per project. The operator checks it with one live call before slice 4b, and a failure only disables the mirror.
2. **One approval or two.** Should approving the plan be one command, or should the operator also approve the contract node's merged PR before any child is released (a "contract freeze" checkpoint)? In supervised mode the operator already merges the contract PR by hand, which acts as that checkpoint.
3. **Integrate node.** Is a single optional `integrate` node enough for shared hot-spot files (index files, registries), or should several be allowed? Lockfiles and manifests now go to the contract node, and changelogs to per-node fragments.
4. **Where the plan is written.** Reuse the spec writer (this design), or a separate read-only `planner` agent so the spec writer's prompt stays small?
5. **Child PR evidence.** Should each child's evidence bundle (RM-091) carry the `dag.json` hash and node id, so a deploy gate can see a feature is only complete when all nodes have merged?
6. **Parent issue closing.** Close the parent automatically when the last node merges (this design, in `on-merged`), or leave that to the operator in supervised mode?
7. **`dag_max_nodes` default.** Is 8 the right ceiling for the first live proof, or should it start at 4? Likewise, is a `dag_budget_factor` of 3 right?
8. **Dependencies discovered late.** Rule 10 makes the contract node add every dependency up front, so a child that finds it needs another one blocks for a person. Is that acceptable, or should a "dependency amendment" node kind be allowed after the contract?
