# Design spec: contract-first parallel DAG workstreams (RM-092)

**Status:** proposed design, docs only. Nothing here is built. Roadmap row: [RM-092](../build-plan.md#feature-register), Phase 3 ([Phase 3 section](../build-plan.md#phase-3--parallel-swarm-multi-project--mission-control)).
**Depends on:** RM-014 (claims, slice 1 built), RM-009 (serial merge lock, built), RM-010 (spec contract, built), RM-103 (hash-bound approvals, built), RM-005 / RM-087 (job containers, built).
**Related:** RM-093 (Cursor overflow pool) consumes the extra concurrency this creates; it is not required by this design.

## 1. Problem and goals

Today a spec that is too big for one PR ends the job. The spec writer writes `STATUS: NEEDS-SPLIT` with a list of the issues it should become (`.claude/agents/spec-writer.md`), `factory/bin/run` `step()` stops the job with that text, and the operator splits the issue by hand, writes the child issues, sets their `blocked_by` links and labels them `ready-for-agent`. `factory/bin/frontier` then releases each child once its blockers close. The split itself, the choice of who owns which file, and the order the children merge in are all manual and unchecked.

RM-092 makes that split a first-class, script-checked object:

- **G1 Interface first.** A large spec becomes one *contract* node (types, interfaces, stubs, contract tests) followed by child nodes that build against the merged contract.
- **G2 Explicit edges.** Every dependency between nodes is declared in a plan file and mirrored as GitHub `blocked_by` links, so the existing `frontier` releases children in dependency order.
- **G3 Disjoint file ownership, enforced by a script.** Each node declares the paths it may change. No two nodes may own the same path. The gate fails a branch that changes a path its node does not own.
- **G4 Topological merge order.** A node's PR cannot merge before every node it depends on has merged, checked by `job merge`, not by a prompt.
- **G5 The operator approves the plan.** No child issue is created until the operator approves the exact plan with a hash-bound approval (RM-103).

Success for the Phase 3 exit criterion: one real spec runs as a DAG of at least three nodes, two of them concurrently, with zero ownership violations merged, zero out-of-order merges and no state corruption.

## 2. Non-goals

- Several builders editing one working copy or one branch. Each node is an ordinary factory job with its own clone, branch and PR.
- Stacked branches (child branch based on a parent's unmerged branch). Every node branches from `origin/<base>` after its blockers merge; this keeps `make_worktree` and `job merge` unchanged.
- A model deciding merge order, ownership or readiness at run time. The model proposes the plan once; scripts check and enforce it.
- Raising concurrency. A DAG never raises `concurrency` in the project's `config.json`; it only gives the scheduler more independent jobs to fill the slots that already exist.
- Automatic re-planning when a node fails. A failed node stops for the operator; a plan change is a new plan and a new approval.
- Cross-project DAGs. A DAG lives inside one project.
- A merge queue (excluded by CONTEXT.md "Not building").

## 3. What exists today

| Piece | Where | What it does that this design uses |
|---|---|---|
| Split signal | `.claude/agents/spec-writer.md` ("`STATUS: NEEDS-SPLIT` when the work is too big for one PR") and `factory/bin/run` `step()` spec branch | The spec writer can already say "too big"; the run stops the job with the reason and `job retry` re-runs the spec. |
| Docker-mode outputs | `factory/bin/run` `OUTPUTS` (`"spec-writer": "spec.md"`) and `proc.stage_folders()` | Each stage may write exactly one named file in `/out`; the engine copies only that name back. A plan file needs a second allowed name for the spec writer. |
| Dependency release | `factory/bin/frontier` `main()` | Labels `factory` on every open `ready-for-agent` issue whose GitHub `issues/<n>/dependencies/blocked_by` blockers are all closed. Read only; it never writes dependencies. |
| Job creation and state | `factory/bin/job` `cmd_create()`, `TRANSITIONS`, `TERMINAL`, `save()` | `job` is the only writer of `job.json`. A job has one issue, one branch `factory/<job-id>` from `origin/<base>`, one PR to `base_branch`. |
| Slots | `factory/bin/job` `running()`, `require_slot()`, `cmd_queue()`; `concurrency` in `factory/config.json` (template value 1) | Caps jobs in running stages; extra rows show as `hold`. |
| Claims | `factory/bin/claim.py` `claim()`, `renew()`, `release()`; used by `factory/bin/run` `main()` and `process()` | At most one run works a job at a time; expired leases are reclaimed with a `claim-reclaimed` event. |
| Protected paths in the gate | `factory/bin/gate` `protected_patterns()`, `protected_changes()` | Fails a branch that adds, modifies, deletes or renames a path matching `protected_paths` or `risk_tiers` "1" (fnmatch, `*` crosses `/`), read from the engine's clone in docker mode. The ownership check follows the same shape. |
| Always-stop | `factory/bin/job` `always_stop()`, `sensitive_changes()`, `risk_floor()` | Label and path rules that send a job to a person regardless of reviews. Unchanged per node. |
| Serial merge | `factory/bin/job` `cmd_merge()` (RM-009, `merge.lock`, `merge.holder.json`) and `merge_alone()` | One merge at a time per project; sync with base, gate again, wait for CI, merge. The order check is added inside the lock. |
| Base moved | `factory/bin/job` `cmd_merge_main()`, called from `factory/bin/run` `waiting()` after each merge | A PR that conflicts with the base gets a round that merges the base. Disjoint ownership makes conflicts between siblings rare; this covers the rest. |
| Spec contract | `factory/bin/acceptance.py` `problems()` | Every issue acceptance criterion keeps its `AC-N` ID in the spec. Used to check that the plan covers every parent AC. |
| Approvals | `proc.approval()`, `proc.approved()` (RM-103), used by `job retry` and `factory setup --fix` | Hash of action, target and the exact state shown; re-hashed at the moment of acting; every check is an `events.jsonl` row. |
| Event log | `<work>/<project>/jobs/events.jsonl` with `events.lock` (`job` `log_event()`, `claim.claim()`) | Append-only record. DAG events go here too. |

Nothing in `factory/bin/` today reads or writes a plan, a node, an ownership list or a dependency edge.

## 4. Design

### 4.1 Overview

```text
parent issue ──intake──▶ spec writer ──writes──▶ spec.md = "STATUS: DAG"  +  plan.json
                                                        │
                                   factory/bin/dag check (script, no model)
                                                        │ valid
                                    job stops: needs-human, plan summary + approval hash
                                                        │ operator: factory dag approve <job> <hash>
                                   factory/bin/dag create (control, GH token)
                                    ├─ one child issue per node, `ready-for-agent`
                                    ├─ blocked_by links = plan edges
                                    └─ dags/<dag-id>/dag.json; parent job → split
                                                        │
             frontier releases nodes whose blockers are closed ──▶ ordinary jobs, each:
             spec (node brief) → build → gate (+ ownership check) → review → approve
                                                        │
             job merge: inside merge.lock, refuse unless every upstream node is merged
                                                        │
             last node merged ──▶ dag.json done; parent issue commented and closed
```

### 4.2 Components

| Component | New or changed | Runs in | Responsibility |
|---|---|---|---|
| `factory/bin/dagplan.py` | New module, stdlib | `control` | Pure functions: parse and validate `plan.json`, check ownership disjointness, check acyclicity, compute topological order, check AC coverage against the parent `spec.md`/`issue.md` via `acceptance.py`. No I/O beyond reading the files it is given. |
| `factory/bin/dag` | New script | `control` | The only writer of `dags/<dag-id>/dag.json`. Subcommands `check <job>`, `approve <job> [<approval>]`, `status [<dag-id>]`. Creates child issues and `blocked_by` links. |
| `.claude/agents/spec-writer.md` | Changed | job container | May answer `STATUS: DAG` and write `plan.json` instead of `STATUS: NEEDS-SPLIT` when the work splits cleanly by file. `NEEDS-SPLIT` stays for work that does not. |
| `factory/bin/run` | Changed | `control` | `OUTPUTS` allows `plan.json` for `spec-writer`; `step()` routes `STATUS: DAG` to `dag check` and stops the job with the result. |
| `factory/bin/job` | Changed | `control` | New terminal stage `split`; `cmd_create()` records `job["dag"]` from `dag.json`; `merge_alone()` refuses out-of-order merges. |
| `factory/bin/gate` | Changed | `control` (+ checks container) | Ownership check beside `protected_changes()`. |

### 4.3 Data and state files

All under the private factory home, never in the project repo and never mounted into a job container except where stated.

**`<work>/<project>/jobs/<parent-job>/plan.json`** — written by the spec writer (copied from `/out` by name, size-capped like other outputs). Untrusted model output until `dag check` passes; immutable after approval (its sha256 goes into `dag.json`).

```json
{
  "version": 1,
  "nodes": [
    {
      "id": "contract",
      "kind": "contract",
      "title": "Add the export interface and contract tests",
      "owns": ["src/export/types.ts", "src/export/contract.test.ts"],
      "acceptance": ["AC-1", "AC-2"],
      "brief": "Plain text, at most 4000 characters: what this node builds."
    },
    {
      "id": "csv",
      "kind": "child",
      "title": "CSV exporter",
      "owns": ["src/export/csv/**"],
      "after": ["contract"],
      "acceptance": ["AC-3"],
      "brief": "..."
    },
    {
      "id": "pdf",
      "kind": "child",
      "title": "PDF exporter",
      "owns": ["src/export/pdf/**"],
      "after": ["contract"],
      "acceptance": ["AC-4"],
      "brief": "..."
    },
    {
      "id": "wire",
      "kind": "integrate",
      "title": "Register exporters and update docs",
      "owns": ["src/export/index.ts", "docs/export.md", "CHANGELOG.md"],
      "after": ["csv", "pdf"],
      "acceptance": ["AC-5"],
      "brief": "..."
    }
  ]
}
```

Validation (`dagplan.validate`, every rule fails closed and names the node and field):

1. `version` is 1; unknown top-level or node keys are refused.
2. Node `id` matches `^[a-z][a-z0-9-]{0,31}$` and is unique. 2 ≤ node count ≤ `dag.max_nodes` (central config, default 8).
3. Exactly one node has `kind: "contract"` and it has no `after`. Every `child` lists `contract` in its transitive `after`. At most one `integrate` node, and it comes after every `child`.
4. `after` names only existing nodes; the graph is acyclic (Kahn's algorithm; a leftover node is the error).
5. `owns` entries are repo-relative literal paths or directory prefixes ending in `/**`. No other glob characters (`*`, `?`, `[`) anywhere else, no `..`, no leading `/`, no backslash. This restriction is what makes the disjointness check decidable without listing the tree.
6. Disjointness: for every pair of nodes, no entry of one equals, or lies under a `/**` prefix of, an entry of the other.
7. No `owns` entry matches `protected_paths`, `risk_tiers` "1" (the same patterns as `gate` `protected_patterns()`). An entry matching `sensitive_paths` or `risk_tiers` "2" is allowed but marked in the summary: that node will stop at `always_stop()` like any job.
8. Every parent acceptance criterion ID (`AC-N` from the parent `spec.md`, as `acceptance.py` extracts them) appears in exactly one node's `acceptance`; no unknown IDs. A criterion marked `Out of scope:` in the parent spec need not appear.
9. `title` ≤ 120 characters, single line; `brief` ≤ 4000 characters. Both are treated as quoted data wherever they are shown.

**`<work>/<project>/dags/<dag-id>/dag.json`** — written only by `factory/bin/dag`, under `dags/<dag-id>/dag.lock`, by atomic replace (write `.part`, `os.replace`), as `claim.py` `_write()` does. `<dag-id>` is the parent job id.

```json
{
  "version": 1,
  "dag": "014-export-formats",
  "parent": {"job": "014-export-formats", "issue": 41},
  "plan_sha256": "…",
  "approved": {"hash": "…", "at": "2026-12-06T02:00:00Z"},
  "nodes": {
    "contract": {"issue": 42, "after": [], "owns": ["src/export/types.ts", "src/export/contract.test.ts"], "kind": "contract"},
    "csv":      {"issue": 43, "after": ["contract"], "owns": ["src/export/csv/**"], "kind": "child"}
  },
  "issues": {"42": "contract", "43": "csv"},
  "state": "running"
}
```

`state` is `creating` (issues being made), `running`, `done` or `stopped`. Job state per node is not copied here; it is read from each node's `job.json` (one writer per fact).

**`job.json`** gains one optional key, `"dag": {"id": "<dag-id>", "node": "<node-id>"}`, set by `cmd_create()` only from `dag.json`'s `issues` map, never from the issue body.

**`events.jsonl`** rows: `dag-proposed`, `dag-refused` (with the validator's reasons), `dag-approved`, `dag-issue-created`, `dag-edge-created`, `dag-ownership-fail`, `dag-merge-held`, `dag-done`, `dag-stopped`.

### 4.4 Contracts and interfaces

- **Spec writer → engine.** First line of `spec.md` is `STATUS: DAG`; under `## Why` a short reason; `plan.json` in `/out`. Any other combination (DAG without `plan.json`, `plan.json` with a normal spec) is treated as `STATUS: BLOCKED` with the reason, so a person decides.
- **`factory dag check <job>`.** Exit 0 and print the summary table (node, kind, after, owns, ACs, always-stop marks) and the approval hash `proc.approval("dag-approve", <job>, <summary>)`; exit 1 with reasons when invalid. Read only.
- **`factory dag approve <job>`** prints what it would do and the approval; **`factory dag approve <job> <approval>`** re-reads `plan.json`, re-validates, re-builds the summary, checks `proc.approved()` and only then creates issues. A plan file that changed after the summary was shown fails the hash.
- **Child issue body** (written by the engine): a fixed header naming the DAG and node, the node's `brief` and `acceptance` lines (copied from the parent spec's AC text, renumbered from AC-1 in the child with the parent ID kept in brackets so `acceptance.py` still sees a normal `## Acceptance` list), the `owns` list, and the contract files as "read, do not change". The issue is labelled `ready-for-agent` only; `frontier` adds `factory`.
- **Spec writer for a node** receives `Node:` lines in its prompt (owns, after, contract files) taken from `dag.json`, not from the issue body, so an edited issue cannot widen ownership.

### 4.5 Control flow

1. **Propose.** `run` `step()` spec branch: on `STATUS: DAG`, call `dag check`. Valid: `stop()` the job with the summary and the `factory dag approve` command (job → `needs-human`, as `NEEDS-SPLIT` does today). Invalid: `stop()` with the reasons; `job retry` re-runs the spec writer.
2. **Approve and create.** `dag approve <job> <approval>`, from `control`:
   1. Take `dags/<dag-id>/dag.lock`. Refuse if `dag.json` exists with `state` other than `creating` (no second DAG per parent).
   2. Write `dag.json` with `state: creating` and empty issue numbers.
   3. For each node in topological order: if the node has no issue yet, search for an open issue carrying the engine's DAG marker comment for this dag and node (resume after a crash), else `gh issue create`; record the number in `dag.json` after each one.
   4. For each edge, create the `blocked_by` link on the child issue, then read the link list back and compare to the plan; any mismatch → `state: stopped`, event, exit 1.
   5. Label each node issue `ready-for-agent` only after all its edges are confirmed, so `frontier` can never release a node before its blockers are linked.
   6. `state: running`; advance the parent job `needs-human → split` (new transition; requires `dag.json` with `state: running`). Comment on the parent issue with the node table.
3. **Run nodes.** `frontier` labels a node `factory` once its blockers are closed. A blocker issue closes only when its PR merges (`Closes #n` in the PR body, `job advance … merged`). The node becomes an ordinary job: `cmd_create()` adds `job["dag"]`; intake, spec, build, gate, reviews, approver as today, each node with its own 3-round cap and budget. Concurrency comes from the existing slots and RM-014 claims.
4. **Gate.** In addition to `protected_changes()`, for a job with `job["dag"]`:
   - every changed path (same diff the protected check reads, against `origin/<base>`) must match one of the node's `owns` entries;
   - for nodes other than the contract node, no changed path may match the contract node's `owns`.
   A violation writes `GATE: FAIL` with the offending paths and a `dag-ownership-fail` event; the builder gets a normal round to revert them. A job whose `dag.json` is missing, unreadable or does not list it fails the gate with exit 2 (infrastructure stop, to a person).
5. **Merge.** Inside `cmd_merge()`'s lock, before `merge_alone()` syncs: for each upstream node (transitive `after`), its job must be `merged` and its issue closed on GitHub. Otherwise print `waiting for <node>`, log `dag-merge-held` and leave the job in `merging` (the same `Wait` path the red-base hold uses), so a later run retries.
6. **Finish.** After a node merges, `dag status` recomputes: all nodes merged → `state: done`, comment on the parent issue with the merged PRs, close it, `dag-done` event. Any node `rejected` → `state: stopped`, parent comment, the remaining dependents stay blocked.

### 4.6 Failure modes

| Failure | What happens | Fails closed because |
|---|---|---|
| `plan.json` missing, oversized, invalid JSON or fails a rule | Job stops at spec with reasons | No child issue exists until a valid plan is approved. |
| Plan edited after the summary was shown | `dag approve` refuses: hash mismatch (`proc.approved()` logs `ok: false`) | Approval is bound to the exact summary. |
| Crash during issue creation | `dag.json` stays `creating`; re-running `dag approve` with the same approval resumes from the recorded numbers and finds issues by marker | Nodes get `ready-for-agent` only after their edges are confirmed; an unlabeled issue never runs. |
| GitHub dependency write fails or reads back differently | `state: stopped`, event, exit 1; no node labelled | Same as above. |
| Someone edits a node issue body to claim more paths | No effect: ownership is read from `dag.json` | The issue body is never the source of ownership. |
| Someone removes a `blocked_by` link by hand | `frontier` may release the node early; the merge order check still refuses to merge it before its upstream nodes | Order is enforced at merge, from `dag.json`, not only at release. |
| Builder changes a file it does not own, or the contract | Gate FAIL, builder round; after 3 rounds the job goes to a person | Same strength as `protected_paths`. |
| A child needs a contract change | The child cannot make it (gate). Its builder writes `STATUS: BLOCKED`; the job goes to a person, who amends the contract by a new issue or rejects the DAG | No silent contract drift. |
| Node rejected or stuck in needs-human | Dependents stay blocked (their blocker issue stays open); `dag status` shows `stopped` or waiting | `frontier` only releases on closed blockers. |
| Two runs work two nodes at once | Each holds its own RM-014 claim; merges serialise on `merge.lock`; sibling conflicts after a merge go through `merge-main` | Existing locks. |
| `dag.json` unreadable | Gate exit 2, merge refused, `dag status` prints the error | Treated like `claim.py`'s unreadable claim: held, never guessed. |
| Shared hot-spot file needed by two children (lockfile, registry, CHANGELOG) | The validator refuses the plan (overlap); the spec writer must give it to the `integrate` node | Rule 6 of 4.3. |
| Lockfile changed by a child's dependency install | Gate FAIL unless that node owns it; plan must assign it | Explicit, not silent. |

## 5. Security and trust boundaries

| Container | Holds | DAG role |
|---|---|---|
| `control` | GitHub token, `$FACTORY_HOME`, engine clone, `evidence.key` | Runs `dagplan.py`, `dag`, `job`, `gate`, `frontier`. The only place issues, labels and dependency links are written. |
| `launcher` | Docker socket, no network | Unchanged. No new role; the spec writer is an existing agent stage. |
| job container (spec writer, builder, reviewers) | No GitHub token, no real model credential (RM-087 placeholder only), no `$FACTORY_HOME` | Spec writer writes `plan.json` to `/out`. Node builders see their node brief in `/job` read-only. Nothing in a job container can read or write `dag.json`. |
| `egress-model`, `egress-jobs` | Model login / allowlist | Unchanged. |

Untrusted inputs and how each is contained:

- **`plan.json`** is model output derived from an issue anyone with issue access can write. It is copied by name and size cap, parsed with `json` only, validated by script, shown to the operator, and acted on only after approval. Paths are restricted to a grammar that cannot escape the repo.
- **Node `title` and `brief`** go into GitHub issue bodies written with the operator's token. They are length-capped, rendered inside a fenced block or quoted, and the engine adds no `@` mentions or labels from them (same handling as `job` `publishable()` / `fenced()` for other model text posted to GitHub).
- **Issue bodies after creation** are read for the node's intake and spec as today, but ownership, edges and AC mapping come from `dag.json` only.
- **No new credential anywhere.** No secret enters a job container; the GitHub token never leaves `control`.

## 6. How the operator stays in control

- The plan runs only after `factory dag approve <job> <approval>`; the approval is hash-bound to the summary shown and logged.
- Every node is an ordinary job: supervised mode stops each one for the operator; always-stop rules, `sensitive_paths`, `human-merge`, `protected_paths`, the 3-round cap and budgets apply per node unchanged (CONTEXT.md rules 4, 6, 7).
- Controls only tighten: the plan cannot raise `concurrency`, budgets or merge mode; central `dag.max_nodes` and an optional `dag_budget_usd` (sum of node spend, checked before each stage like `daily_budget_usd`) can only lower limits; the project value may not exceed the central one, checked the way `proc.run_limits_problem()` checks run limits today.
- The operator can stop the DAG: `factory dag stop <dag-id>` (later slice) sets `state: stopped`, removes `ready-for-agent`/`factory` from unstarted node issues, and leaves running jobs to finish their current stage and stop at needs-human.
- `factory dag status` and a later dashboard card show each node's stage, blockers and PR, read only.
- No feature here merges anything on its own; merge power stays where `merge.mode` and the operator already put it.

## 7. Slice plan

Each slice is one stacked PR, about 5 files and 150 changed lines, with `bash scripts/test.sh` run before push and the build plan row and CHANGELOG updated in the same PR.

| # | Slice | Files (approx.) | Acceptance criteria | Proving test |
|---|---|---|---|---|
| 1 | Plan validator | `factory/bin/dagplan.py`, `factory/test_dagplan.py`, CHANGELOG | Rules 1–6 and 9 of 4.3 enforced; topological order returned; each refusal names node and field. | `test_dagplan.py`: one valid plan passes; one fixture per rule fails with the expected message (overlap `a/**` vs `a/b.ts`, cycle, missing contract, `..` path, glob in middle). |
| 2 | Config-aware checks | `dagplan.py`, `test_dagplan.py`, `factory/config.json` (`dag.max_nodes`), `factory/bin/proc.py` (a `dag_problem()` beside `run_limits_problem()`), CHANGELOG | Rules 7–8: protected-path refusal, sensitive marking, AC coverage via `acceptance.py`; `dag.max_nodes` validated tighten-only. | Fixtures: a node owning a `protected_paths` file is refused; a missing AC is refused; a project `max_nodes` above the central one is refused at run start. |
| 3 | Spec writer proposes | `.claude/agents/spec-writer.md`, `factory/bin/run` (`OUTPUTS`, `step()`), `factory/bin/dag` (`check`), `factory/test_run.py`, CHANGELOG | `STATUS: DAG` + valid plan stops the job with summary and approval hash; invalid plan stops with reasons; `DAG` without plan stops as BLOCKED. | `test_run.py` with the claude stand-in writing each case; asserts job stage `needs-human`, `dag-proposed`/`dag-refused` events, no `gh issue create` call. |
| 4 | Approve and create | `factory/bin/dag` (`approve`), `factory/bin/job` (`split` stage), `factory/test_dag.py`, CHANGELOG | Hash-bound approval; issues created in order; edges written and read back; `ready-for-agent` only after edges confirmed; resume after crash; parent → `split`. | `test_dag.py` with the gh stand-in: stale hash refused; crash injected after issue 2 then resume creates no duplicates; edge read-back mismatch leaves `state: stopped` and no labels. |
| 5 | Node jobs know their node | `factory/bin/job` (`cmd_create`), `factory/bin/run` (spec prompt `Node:` lines), `factory/test_run.py`, CHANGELOG | `job["dag"]` set only from `dag.json`; spec writer prompt carries owns/after/contract from `dag.json`; an issue body claiming other paths changes nothing. | `test_run.py`: create a node job; assert `job.json` `dag` key and prompt lines; edit the stand-in issue body and assert the prompt is unchanged. |
| 6 | Ownership in the gate | `factory/bin/gate`, `factory/test_run.py` (or `test_gate`), CHANGELOG | Changed path outside `owns`, or inside the contract for a child, fails the gate with the paths listed; missing `dag.json` exits 2. | Fail-then-pass: builder stand-in touches a sibling's file → `GATE: FAIL` and `dag-ownership-fail`; next round reverts → PASS. Remove `dag.json` → exit 2. |
| 7 | Merge order | `factory/bin/job` (`cmd_merge`/`merge_alone`), `factory/bin/run` (Wait), `factory/test_run.py`, CHANGELOG | A node whose upstream node is not merged is held in `merging` with `dag-merge-held`; merges once upstream merged. | Two approved nodes, downstream asked to merge first → held, no `gh pr merge`; upstream merges; downstream then merges. |
| 8 | Status, finish and stop | `factory/bin/dag` (`status`, `stop`, finish), `factory/bin/factory` (subcommand), `factory/test_dag.py`, README, CHANGELOG | `status` prints nodes, stages, blockers; last merge closes the parent with a comment; a rejected node marks `stopped`; `stop` unlabels unstarted nodes. | `test_dag.py`: drive node states in fixtures; assert parent close call only when all merged; `stop` removes labels from unstarted nodes only. |
| 9 | DAG budget (optional) | `factory/bin/run` (`reserve`/`budget_room`), `factory/bin/proc.py`, `factory/test_run.py`, build plan row, CHANGELOG | `dag_budget_usd` caps the sum of node spend; lowest limit wins; validated tighten-only. | A stand-in spend that crosses the DAG budget stops the next node stage; per-job budget unchanged. |

Slices 1–2 are pure and can land before RM-014's later slices. Slices 3–8 assume `concurrency` may stay 1: the DAG then runs nodes one at a time, which is a valid first live proof of ordering and ownership before parallelism is switched on.

## 8. Open questions for the operator

1. **GitHub dependency writes.** `frontier` only reads `issues/<n>/dependencies/blocked_by`. Is writing that endpoint available on every project repo and with the project token's scopes? If not, the fallback is to keep edges only in `dag.json` and have `frontier` (or `dag`) release nodes from it, which moves release logic off GitHub.
2. **One approval or two.** Should approving the plan be one command, or should the operator also approve the contract node's merged PR before any child is released (a "contract freeze" checkpoint)?
3. **Integrate node.** Is a single optional `integrate` node enough for shared hot-spot files (index files, lockfiles, CHANGELOG), or should several be allowed?
4. **Where the plan is written.** Reuse the spec writer (this design), or a separate read-only `planner` agent so the spec writer's prompt stays small?
5. **Child PR evidence.** Should each child's evidence bundle (RM-091) carry the `dag.json` hash and node id, so a deploy gate can see a feature is only complete when all nodes are merged?
6. **Parent issue closing.** Close the parent automatically when the last node merges, or leave that to the operator in supervised mode?
7. **`max_nodes` default.** Is 8 the right ceiling for the first live proof, or should it start at 4?
