# Software Factory — Build Plan

**Version:** v6.11 (proposed 2026-12-01) — proposes a Claude Security plugin scan of each job's diff as advisory reviewer evidence. No status promoted, no release reordered. Earlier versions: [Version history](#version-history).

This repo is public. Nothing here names a real project, a private repo or a local path; those live in the factory's private home (see below).

---

## Objective

One factory that takes signals (issues, bugs, requirements, market changes) to deployed, verified, monitored software across the operator's own projects, with the operator setting policy and not reviewing every change.

## Product direction

The rest of this file is the delivery roadmap. This section is the product roadmap: the offering, the vision and who it is for. It changes by a reviewed PR, like the rest of the file.

**Offering.** HSF is a private software factory that plans, builds and tests each of the operator's projects autonomously, inside a control framework the operator sets. It runs on the operator's own machine.

1. **A roadmap per project that maintains itself.** Status comes from facts; new ideas are taken in, ranked and cut into issues.
2. **A factory that builds each issue and proves it.** A fixed gate and independent reviewers leave evidence on every PR.
3. **A controlled environment.** Every job runs in its own container on local Docker Desktop, and code and credentials stay on the operator's machine.
4. **A control framework.** Central limits apply to every project, and a project can tighten them, never loosen them. The operator sets goals and limits, and the factory stops itself when it gets things wrong.

**Lead claim.** Autonomy under control: rigorous planning, execution and testing.

**Qualities, in order.** Secure and accurate are never traded away. Automated is the default way of working. Fast is what improves inside those limits.

**Vision.** One person can run a portfolio of software products the way a company runs engineering teams. Each product has a roadmap that keeps itself current, the work is built and verified without supervision, and the person sets direction and limits.

| Horizon | Releases | What is true |
|---|---|---|
| Now | R1–R2 | Reliable and verified, on local Docker Desktop, with Claude as the only engine. One private project. The roadmap autopilot is piloted on the factory's own repo. |
| Next | R3–R4 | Several projects at once, deploy with rollback, and a manager agent that runs the factory day to day through the operator's own commands. |
| Later | R5–R6 | The factory improves from its own record, other engines join through the provider layer (R5.3), and low-risk work merges and deploys itself. |

The roadmap autopilot and the manager agent are direction. Their backlog rows arrive with the change that records their design.

- **Who it is for.** The operator first: one person with several products (decision 8). Packaging it for other people is decided after R2. The repo is public, with the engine under GPLv3 and the rest under MIT, so that others can read it, fork it and host it themselves. No community support, hosted service or multi-tenant use is promised.
- **Project-neutral.** The engine and this roadmap never contain a project's specifics. Each project's rules, weights and imports live in its own policy.
- **Target architecture.** One control container runs the scripts and holds the GitHub token. Each job runs in its own container with no token. An egress proxy lets traffic through to listed hosts only. All of it runs on local Docker Desktop, and a job must not be able to reach a project's running systems (R1.5). Detail in [Operating model](#operating-model).
- **How success is measured.** The North Star in [Measurement and policy decisions](#measurement-and-policy-decisions).
- **What is not pursued.** The [non-goals](#non-goals) and the items not adopted in decision 8.
- **Comparable systems.** [competitors.md](competitors.md) and [feature-comparison.md](feature-comparison.md), reviewed each quarter. A feature seen elsewhere enters the roadmap only as a backlog row with an R ID.

| Release | What the operator gets |
|---|---|
| R1 | A real issue becomes a PR under supervision, and a change that fails a gate cannot merge itself. |
| R2 | A PR can be accepted on its evidence: every criterion is traced to a test or a stated reason. |
| R3 | Several jobs run at once across two projects, each project on its own schedule and policy. |
| R4 | An issue reaches a healthy staging deploy, and the rollback has been rehearsed. |
| R5 | The factory improves from its own record, measured against a baseline. |
| R6 | Low-risk changes merge and deploy without a person, inside a policy the operator wrote and evidence gates the project has met. |

## Release roadmap — authoritative sequence

This sequence supersedes the previous feature order and three-week estimate. E1–E6, F1–F8 and A1–A8 remain the detailed backlog and historical implementation record. No status has been promoted by this documentation change.

| Release | Capability focus | Exit criterion |
|---|---|---|
| R1 — Reliable factory | E1.6, CI failure classification, fail-closed merge, bounded checks, reproducible runtime, isolated workers (E2/E3/E6) | Ten supervised real jobs including seeded gate failure, CHANGES, escalation, runaway-stage kill and restart recovery; demonstrate credential/workspace isolation. |
| R2 — Verified factory | E4, structured specifications, independent holdout tests (F5), security and architecture gates, commit-bound evidence | Every accepted criterion has evidence; independently measure reviewer effectiveness; no missing required CI or stale review accepted. |
| R3 — Scalable factory | E5, durable scheduler, project run profiles (R3.2), host-aware workers, conflict resolution, reserved budgets, second project (F7) | Three concurrent jobs across two projects without state corruption or budget-reservation violations; demonstrate worker-loss recovery. |
| R4 — End-to-end delivery factory | Hermes (F2), Operations Centre (E6.4), existing CI/CD, staging health checks and rollback (F6) | One issue reaches healthy staging; rehearse rollback and record outcome. |
| R5 — Learning factory | Project knowledge packs, Kaizen (F3/A8), controlled evaluations, shadow Dev council (F1) | Measurable improvement against baseline; independently recorded operator/council verdicts. |
| R6 — Evidence-gated autonomous factory | FullAuto (A1–A7), LOW-risk unattended merge and controlled deploy, market watch (F4), external intake (F8) | Per-project evidence gates met, sustained LOW-tier performance, proven recovery and explicit operator policy. |

## Feature register

Every feature has a permanent RM-NNN number. A number is never reused or renumbered, and a feature that is dropped keeps its number. A new feature takes the next free number, in the PR that adds it. The old IDs (R1.5, E3.2, F11 and the rest) stay as aliases for people reading this file. The roadmap sync has no aliases: it links an issue to an item only when the ID in the issue title matches the item's `id` exactly. So the switch to RM-NNN in the roadmap file is one change: move the pilot `roadmap.json` to RM-NNN ids and retitle the open issues that cite an old ID, in the same PR. Until then, issues keep citing the old IDs.

| RM | Old ID | Feature | Status |
|---|---|---|---|
| RM-001 | R1.1 | First real run (E1.6), readiness doctor, CI parity | In progress |
| RM-002 | R1.2 | Fail-closed merge defaults and config validation | Implemented |
| RM-003 | R1.3 | CI classification and merge integrity (E2.6/E5.4/E5.5) | In progress |
| RM-004 | R1.4 | Bounded gate and budgets (E2/E3/E5.2) | In progress |
| RM-005 | R1.5 | Runtime security (E6): container isolation | In progress; slices 1 to 6 done, 7 to 10 open |
| RM-006 | R1.6 | Flaky checks (E3.5) | In progress |
| RM-007 | R1.7 | PR policy | In progress |
| RM-008 | R1.8 | Stop the line | In progress |
| RM-009 | R1.9 | One PR at a time (serial merging) | In progress |
| RM-010 | R2.1 | Specification contract | Planned |
| RM-011 | R2.2 | Independent assurance (E3/E4/F5) | Planned |
| RM-012 | R2.3 | Commit-bound PR evidence (E4.3/E4.4) | Planned |
| RM-013 | R2.4 | Project standards (deployable Phase 1; Gemini 1.1, 1.3) | Planned |
| RM-014 | R3.1 | Durable scheduler (E5/F7) | Planned |
| RM-015 | R3.2 | Project run profiles | Planned |
| RM-016 | R4.1 | Release engineering (F6) | Planned |
| RM-017 | R4.2 | Operations Centre and Hermes (E6.4/F2) | Planned |
| RM-018 | R5.1 | Project knowledge engine (F3) | Planned |
| RM-019 | R5.2 | Kaizen and evaluations (F3/A8/F1) | Planned |
| RM-020 | R5.3 | Model-provider layer | Planned |
| RM-021 | R6.1 | Governed autonomy (A1–A7) | Planned |
| RM-022 | R6.2 | External intake (F4/F8) | Planned |
| RM-023 | RA-1 | Roadmap autopilot: format, validator and status sync | In progress; being built from its design, read-only, in dry-run |
| RM-024 | RA-2 | Roadmap autopilot: slice and queue | Planned, after RA-1 |
| RM-025 | RA-3 | Roadmap autopilot: intake | Planned, after RA-2 |
| RM-026 | RA-4 | Roadmap autopilot: ranking inputs and self-grading | Planned, after RA-3 |
| RM-027 | E1.1 | Factory home layout | Done |
| RM-028 | E1.2 | `factory onboard <repo>` with readiness checklist | Done |
| RM-029 | E1.3 | `factory run <project>`: the script loop | Done in code; not yet run with a real model |
| RM-030 | E1.4 | The engine does every push and GitHub call; agents run without the token | Done |
| RM-031 | E1.5 | The project's `setup.sh` once per worktree, with a shared package cache | Done |
| RM-032 | E1.6 | First job on the first real project | Open |
| RM-033 | E2.1 | Per-stage timeout, turn cap, USD budget and stall kill | Done |
| RM-034 | E2.2 | Retry with backoff, and model ladder fallback | Done |
| RM-035 | E2.3 | Event log: append-only typed rows per stage transition | Done |
| RM-036 | E2.4 | Feedback loop from PR reviews and failed CI | Done, with one change |
| RM-037 | E2.5 | The spec stage can hand a job to a person (NEEDS-SPLIT, BLOCKED) | Done |
| RM-038 | E2.6 | Infrastructure stop when CI jobs never start (billing or quota) | Done; not yet tried with a real fine-grained token |
| RM-039 | E3.1 | Always-stop rules by label and path, in a script | Done |
| RM-040 | E3.2 | Path-based risk floor | Done |
| RM-041 | E3.3 | A council stage in the state machine | Done |
| RM-042 | E3.4 | The gate runs `checks.sh` with the build cache bypassed | Done |
| RM-043 | E3.5 | Flaky checks: rerun once, record both, quarantine policy | Partial |
| RM-044 | E4.1 | Reviewer stages get read-only tools | Done in code |
| RM-045 | E4.2 | Branch and tree unchanged check after review | Done |
| RM-046 | E4.3 | The engine posts reviewer summaries, evidence and the check log on the PR | Done |
| RM-047 | E4.4 | Non-blocking reviewer notes become follow-up issues | Done |
| RM-048 | E4.5 | A reviewer without its review file is sent back once | Done |
| RM-049 | E5.1 | Concurrency 2, then 3, on disjoint packages | Open |
| RM-050 | E5.2 | Daily USD budget per project | Done |
| RM-051 | E5.3 | A scheduled run (`factory loop`) | A first slice exists; still open |
| RM-052 | E5.4 | Merge-main round for conflicting open PRs after a merge | Done |
| RM-053 | E5.5 | Abandon a review round when the base moves | Done |
| RM-054 | E6.1 | Network allowlist through an egress proxy | Done |
| RM-055 | E6.2 | Dockerfile, and the container deployed on Docker Desktop | Done; not yet run signed in, with a real model or project |
| RM-056 | E6.3 | Delete the old path (LLM loop, install-by-copy, Windows patches) | In progress |
| RM-057 | E6.4 | Web console: the dashboard served from the container through a private tunnel | Open; done locally |
| RM-058 | A1 | Selecting FullAuto mode at job, run and project level | Open |
| RM-059 | A2 | The `merge` block of the run profile, replacing `unattended_merge` | Open |
| RM-060 | A3 | A `policy.md` per project in the factory home | Open |
| RM-061 | A4 | A judge as a second look in place of a person | Open |
| RM-062 | A5 | A watch after the merge, with automatic revert | Open |
| RM-063 | A6 | Grading of merges after 14 days | Open |
| RM-064 | A7 | The factory adjusts its own merge allowance | Open |
| RM-065 | A8 | Learnings written by the engine | Open |
| RM-066 | F1 | Dev council, in shadow | Not stated; scheduled for R5 |
| RM-067 | F2 | Hermes: scheduled runs and notifications | Not stated; scheduled for R4 |
| RM-068 | F3 | Weekly Kaizen, inside view | Not stated; scheduled for R5, measurement from R1 |
| RM-069 | F4 | Weekly Kaizen, outside view (market watch) | Not stated; scheduled for R6 |
| RM-070 | F5 | Holdout checks | Not stated; scheduled for R2 |
| RM-071 | F6 | Deploy and rollback | Not stated; scheduled for R4 |
| RM-072 | F7 | A second project | Not stated; scheduled for R3 |
| RM-073 | F8 | Other external intake | Not stated; scheduled for R6 |
| RM-074 | F9 | Model router (grade-based model selection) | Not stated; unscheduled, 2 days after E5 |
| RM-075 | F10 | Kanban job view (dashboard) | Not stated; unscheduled, 3 days after E6.4 |
| RM-076 | F11 | Plugin distribution | Not stated; unscheduled, after the engine track is stable |
| RM-077 | — | Complexity check, secret scan and dependency audit as examples in the template `checks.sh` | Not scheduled |
| RM-078 | — | Verify the prices in `factory/config.json` against the published price list | Not scheduled |
| RM-079 | — | A script-checkable rule for narrowed acceptance criteria | Not scheduled |
| RM-080 | — | CI parity: the spec-writer checks the environment, the builder is told where CI differs | Not scheduled |
| RM-081 | — | SQL checklist for the security reviewer, in the project's own rules | Not scheduled |
| RM-082 | — | Copy the route label from the issue to the PR | Not scheduled |
| RM-083 | — | Remove a merged job's worktree in the background | Not scheduled |
| RM-085 | — | Claude Security plugin scan of each job's diff, recorded as advisory reviewer evidence | Proposed; not started |
| RM-086 | — | Onboarding wizard: factory setup and the dashboard's FIX button | Implemented |

## Roadmap decisions

Taken in v6.6 unless marked. Each can be reversed by a reviewed change to this file, not by a proposal doc.

| # | Question | Decision |
|---|---|---|
| 1 | Which sequence is the spine? | The R1–R6 release table above. E/F/A identifiers stay as backlog IDs. |
| 2 | One phase vocabulary? | R1–R6 only. The deployable Phases 0–4 and the README tracks are retired; their items are mapped below. |
| 3 | Where do the deployable Phase 1 standards go? | R2.4: `AGENTS.md` checklist, Tier 1–3 mapped to low/medium/high, plan gate, ADR templates. |
| 4 | Is the model-provider layer in scope? | Spec at [reference/llm-provider-integration.md](llm-provider-integration.md). Scheduled as R5.3, after the durable scheduler (R3.1). Not before R3. |
| 5 | What may merge and deploy without a person? | Merging follows the R1.7 policy and the autonomy level, and always-stop rules come first. Deploy only in R4, with a rehearsed rollback. No unattended deploy before R6. |
| 6 | Fail-closed merge (issue #26)? | R1.2, first in order. The rule: an unattended merge needs the boolean `true` in `config.json`, and a missing or other value means a person merges. The code does this now (R1.2). |
| 7 | Can a council REWRITE exceed the round cap? | No. It stays inside the three-round cap, as [CONTEXT.md](../CONTEXT.md) requires. A sensitive path may be `stop` only (A2). |
| 8 | What happens to the Gemini plans? | 1.1 and 1.3 go to R2.4; 2.3 to R2.1; 3.2 to R2.3; 4.1 to R5.1; 4.2 to R5.2. Not adopted: the pnpm/Vitest/`tsc` stack rule, a global 90% coverage gate, multi-tenant scope, and the "autonomous" wording. Own projects only. |
| 9 | Where do the contested features go? | F5 holdout checks in R2. F7 second project and E5 concurrency in R3. F2 Hermes and F6 deploy in R4. F4 market watch and F8 intake in R6. |
| 10 | Which headline metric and thresholds? | The North Star in the measurement section. The L1–L4 thresholds in the evidence track of this file, not the README. Serial merging (R1.9) is not a merge queue. |
| 11 | How is a roadmap kept? (v6.9) | By the [roadmap autopilot](#roadmap-management--the-roadmap-autopilot) below. Each project has its own roadmap, kept in the private factory home and maintained by the factory. It is automatic for a project once the operator switches it on, inside central limits, a written policy and a self-stop. This replaces the manual model proposed in v6.8. |
| 12 | Where does the factory run? (v6.9) | On local Docker Desktop: a control container, a launcher that holds the Docker socket, and a new job container for each stage run. Design in `docs/specs/2026-11-29-container-isolation-design.md`; built as R1.5. No private project runs before its first eight slices. |
| 13 | Who can change a control? (v6.9) | The central configuration states the most any project may do. A project chooses at or below that and can tighten a control, never loosen it. A project that says nothing gets the safest setting. Six hard controls have no setting at all: agents hold no GitHub token or project secret (the model login is the one credential a job container carries, limited as the container isolation design describes); every job is isolated; a failed gate or a protected path never merges; every PR gets an independent review with evidence; only a person switches a mode or edits a policy; every automatic decision is logged. |
| 14 | Which engine? (v6.9) | Claude, on the operator's subscription, is the only engine for now. Other engines come through the provider layer (R5.3). A manager agent that runs the factory day to day arrives with R4, working through the operator's own commands. |

### Mapping of retired items

| Retired item | Where it lives now |
|---|---|
| Deployable Phase 0, standing gates (the fail-closed default, and the rule that the operator merges) | R1.2 and R6.1 |
| Deployable Phase 1, plan gate and Tier 1–3 | R2.4 |
| Deployable Phase 2, concurrency and flaky checks | E5.1 and R1.6 |
| Deployable Phase 3, artefact pack and the curator role | R5.1 |
| Deployable Phase 4, holdout checks, deploy and second project | R2 (F5), R4 (F6) and R3 (F7) |
| Agent roster, role cards and the model binding table | R2.4 and R5.2 |
| Feature list, its legend and delivery order | Replaced by the release table; the legend is kept in the decisions above |
| Gemini plans | Decision 8 |

### Priority engineering backlog

<!-- roadmap snapshot: start -->
| ID | Priority | Status | Evidence | Work item | Acceptance / dependency |
|---|---|---|---|---|---|
| RM-001 (R1.1) | P0 | in progress | stand-in tested (readiness checklist) | First real run (E1.6), readiness doctor, CI parity | Confirm target required checks and scoped credentials; capture complete issue-to-PR evidence. Done in part: the readiness checklist (E1.2), printed by `factory onboard` and `factory check`, including the Claude CLI's sign-in and version (#62). Tested in `factory/test_run.py`. Not yet: the first real run (E1.6) and CI parity. |
| RM-002 (R1.2) | P0 | implemented | stand-in tested | Fail-closed merge defaults and config validation | Missing/invalid unattended setting denies automation; unknown policy or missing required CI never grants approval. Done: `job` and `run` allow an unattended merge only for the JSON boolean `true` in `config.json`. A missing key or any other value means a person merges, so existing projects that relied on the old default (on) must set `unattended_merge` explicitly. Tested in `factory/test_run.py`. |
| RM-003 (R1.3) | P0 | in progress | stand-in tested (head SHA slice) | CI classification and merge integrity (E2.6/E5.4/E5.5) | Separate code, infrastructure, quota, pending/missing checks; pause infra failures; pin expected head SHA; re-review material changes. Done: the head SHA. `job merge` passes `--match-head-commit` with the commit the merge gate passed, so GitHub merges that commit or nothing; when the head has moved, the job goes to a person with the expected commit named. Tested in `factory/test_run.py`. |
| RM-004 (R1.4) | P0 | in progress | stand-in tested (unknown-usage slice) | Bounded gate and budgets (E2/E3/E5.2) | Gate/lock timeout and cancellation; atomic aggregate budget reservations; treat unknown usage conservatively. Done for unknown usage: a stage that ends with no reported cost (timeout, stall, crash) is charged `stage_budget_usd` in `usage.jsonl`, marked `"estimated": true`, and the job and daily budgets and `factory status` count it. Tested in `factory/test_run.py`. |
| RM-005 (R1.5) | P0 | in progress | stand-in tested (test services slice) | Runtime security (E6) | Trusted control plane; OS-enforced per-job/stage isolation, scoped mounts, explicit environment allowlists, independent reviewer/gate outputs, egress limits, no host credentials or Docker socket. Central container alone is packaging, not isolation. Done for slice 1, the run-a-command seam: `run`, `gate` and `job` start agent stages, `checks.sh` and `setup.sh` through `proc.run_command`, and `runner` in `$FACTORY_HOME/config.json` picks the mode, `local` only; any other value refuses the run. Tested in `factory/test_runner.py`. Done for slice 2, the launcher: `deploy/compose.yaml` has `control` (no Docker socket), `launcher` (the socket, no network) and `egress`; `runner` `docker` sends agent stages to `factory/bin/launcher`, which fixes the image, user, flags and mounts of each job container, and copies back only the file each stage writes; `deploy/verify.py job` runs isolation checks 1 to 4 before a job's first stage and stops the run if one fails. Tested in `factory/test_launcher.py`, `scripts/test_compose.py` and, against Docker Desktop for Windows, `factory/test_launcher_docker.py`. Done for slice 3, the job network: job containers join `software-factory-jobs`, an internal network whose only other member is `egress-jobs`, a second proxy with the job list (`deploy/allow/base.txt`, the model service, and each project's file; no GitHub), while `control`'s `egress` has the control list (`base.txt` and `control.txt`, GitHub); `deploy/verify.py job` adds isolation checks 5 and 6. Tested in `scripts/test_egress_proxy.py`, `scripts/test_compose.py`, `factory/test_launcher.py` and, against Docker Desktop for Windows, `factory/test_launcher_docker.py`. Done for slice 4, setup and checks: in docker mode `setup.sh` runs in a job container (launcher role `setup`) with a private package cache that starts as a copy of the project's trusted cache and is deleted when the job ends; the trusted cache is written only by `setup.sh` on a clean copy of origin/<base>'s commit (role `setup-base`), and the gate's `checks.sh` (role `checks`) reads it read-only, with the cache-off values set; the builder runs `bash /checks/checks.sh`, the project's `checks.sh` mounted alone, without `config.json` or the path rules. Tested in `factory/test_launcher.py`, `factory/test_runner.py` and, against Docker Desktop for Windows, `factory/test_launcher_docker.py`. Done for slice 5, a clone per job: in docker mode a job's working copy is its own clone of the engine's clone (`local` mode keeps its worktrees), and the engine runs no git in it. After the builder, a job container writes the job's branch to a bundle (launcher role `bundle`, one fixed command); `job` takes it into the engine's clone under the job's branch only when it carries that branch alone and passes `git index-pack --strict`, and otherwise hands the job to a person with the reason. Diffs, the protected-path check, the review's branch check and every push read the engine's clone. Before a merge, and for a merge-main round, origin/<base> goes to the clone as a bundle (role `sync`), merged there before a merge, and the result comes back the same way; the engine keeps it only when it is that merge, with exactly the reviewed commit and origin/<base> as parents and the tree `git merge-tree` makes from them, and otherwise hands the job to a person. Deleting a clone never changes permissions through a link in it. Tested in `factory/test_clone_bundle.py` (a hostile hook, `core.fsmonitor` and credential helper in the clone run nothing in control; refused bundles; a stop between the bundle step and the import; a merge a post-merge hook rewrites; a link to an engine record in a clone nothing can be deleted from), `factory/test_launcher.py` and, against Docker Desktop for Windows, `factory/test_launcher_docker.py`. Done for slice 6, the gate in fresh containers: in docker mode the gate, `gate --merge` included, fetches the job's branch and origin/<base> from the engine's clone into a new working copy, checks out the commit it checks, and runs `setup.sh` (launcher role `setup-gate`, with a fresh copy of the trusted cache) and then `checks.sh` (role `checks`, the trusted cache read-only) on it, each in a new job container; the builder's clone is never checked. The flaky re-run uses the same clean checkout, a protected path still skips it, `checks.md` names the commit checked out, and the working copy and its cache are deleted pass or fail. Tested in `factory/test_clone_bundle.py` (a builder that edits an installed dependency fails the gate; the flaky tests; a protected path with failing checks; the merge gate on the merged commit), `factory/test_launcher.py` and, against Docker Desktop for Windows, `factory/test_launcher_docker.py` (the tampered dependency passes the builder's own checks and fails the gate). Done for slice 7, central container limits: the `containers` block of `$FACTORY_HOME/config.json` lists the permitted images, hosts and service images and the most CPU, memory and processes one job container may use; a project's `containers` block picks at or below them, and one that sets nothing gets the base image, no hosts beyond the base ones and the default limits. Onboarding and every run refuse a project outside a limit, naming the setting, and the launcher reads the image and limits from the factory home (mounted read-only in `launcher`, in no job container) at every request, refuses such a project, and passes `--cpus`, `--memory`, `--memory-swap` and `--pids-limit` to every job container. A project's hosts are checked but do not yet reach the proxy, which still reads `deploy/allow`. Tested in `factory/test_container_limits.py` and `scripts/test_compose.py`. Done for slice 8, the model login: the login reaches an agent stage's container in the environment only, and the launcher sets `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` there. With the scrub on, Claude Code runs every shell command in its bubblewrap sandbox and will not run one without it, so the image has `bubblewrap` and `socat`, and agent stages run with `deploy/job-seccomp.json`, Docker's default seccomp profile plus the five calls the sandbox needs to make user namespaces. A root-owned `/etc/claude-code/managed-settings.json` pins the scrub, so a project's settings cannot turn it off (`run` also pins it in `--settings`, together with where Claude Code sends the login: the model endpoint, the other providers' switches, the proxy and the TLS check, `proc.LOGIN_ROUTE`), denies reading the credentials file and keeps every command in the sandbox. Each job's session folder is mounted only into that job's agent stages. `deploy/verify.py job` adds isolation check 7: it runs `claude` against a stand-in for the model service with a stand-in login and fails if the shell command it starts has the login, by name or value, if the session folder holds a credentials file or a readable file holds the login; it reports, without failing, whether the login can be read from the Claude Code process, and `run` keeps that in the job folder's `isolation.md`. The gap is stated in `SECURITY.md`. Tested in `factory/test_launcher.py`, `factory/test_runner.py` and, against Docker Desktop for Windows with real Claude Code and a stand-in model, `factory/test_launcher_docker.py` (a real stage's shell command without the login, under project settings that set the scrub to "0", no credentials file after it, a resume in a new container, another job's container seeing no session, and a retried stage resuming in a new container). Done for slice 9, test services: a project's `containers.services` declares the services its checks need, each a name, an image from the central `service_images` list and environment values; any other image refuses onboarding, every run and the launcher, naming the setting, and a local run with services is refused. For the builder, the setup runs, `checks.sh` and the page reviewers, the launcher makes a network private to that run (internal, no address on the Docker host), starts each service on it under its name with no volume, and for a page reviewer the project's `dev_server` as `dev-server` in the job's working copy (a job's two page reviewers share one network and one dev server), then the job container on the job network and that one, with the names in `NO_PROXY` (`run` pins the same); it removes them when the run ends, passes, fails or is killed, and at start removes any a previous launcher on the same work volume left. `checks.md` lists the services. Tested in `factory/test_services.py`, `factory/test_container_limits.py` and, against Docker Desktop for Windows, `factory/test_services_docker.py` (the gate passes on a stand-in project whose `checks.sh` reaches its service by name; another job's container and control cannot reach it, and it cannot reach a service already running or one another job started; a failing gate and a killed run leave nothing; each of two jobs' page reviewers reaches its own job's dev server and not the other's; a job's two page reviewers at once share one dev server that writes in the working copy). Slice 10 is open. |
| RM-006 (R1.6) | P0 | in progress | stand-in tested (rerun and flake record) | Flaky checks (E3.5) | Record both attempts and instability; no unconditional PASS after a rerun; explicit quarantine policy and follow-up ticket. Done in part: when `checks.sh` fails, the gate runs it once more with the same environment; `checks.md` gives both attempts and `FLAKY: yes` for a fail then a pass, `checks-retry.log` holds the second run, and each flake is a row in `flakes.jsonl`. `flaky_policy` in `config.json` decides a flake, failing it unless set to `"pass"`. Tested in `factory/test_run.py`. The follow-up issue for a test that flakes twice in a week is open. |
| RM-007 (R1.7) | P0 | in progress | stand-in tested (first slice) | PR policy | An ordered rule list per project in `config.json`; the first match wins. A rule is a condition and one action from a fixed set: `notify`, `label`, `rerun`, `update`, `round`, `merge`, `stop-line`. A script evaluates it at the start of every `factory run`, for every open PR in the project, not only factory jobs. No match means `notify`. `merge` applies only where the policy and the autonomy level both allow it. `rerun` applies only to failures R1.3 classifies as transient (a lost runner, a container that did not start); quota and billing failures pause. First slice done: `pr.rules` with `notify` and `label`, on the conditions `draft` and `factory`, run by `factory/bin/policy`. Left: `rerun`, `update`, `round`, `merge`, `stop-line` and conditions on CI, which still depend on R1.3. Any action that changes code or merges keeps the first slice's check (same repo, a real job branch) and adds an author check: the PR's author must be the operator or on `trusted_logins`, never trusted by default. |
| RM-008 (R1.8) | P0 | in progress | stand-in tested (cross-PR slice) | Stop the line | When the same check fails on three or more open PRs, or the base branch is red, no build round starts for that check and the operator is told once. Done: the cross-PR slice, which does not depend on R1.7. `job pr-feedback` counts the open PRs that fail each failed check; a check failing on three or more starts no CI round, is recorded in `stopped-checks.json` in the jobs folder and is named once in the run output with its PRs. `job line` recounts at the start of each run's waiting pass and clears the checks that recovered. When `gh` cannot list the PRs, the round starts as before, with a warning. Tested in `factory/test_run.py`. Remaining: the base-branch slice and the link to R1.7's `stop-line` action; only those depend on R1.7. |
| RM-009 (R1.9) | P0 | in progress | stand-in tested (base re-check before merge) | One PR at a time | Merging is serial: bring the PR up to date with the base branch, wait for green, merge, then re-check the next PR. Always-stop rules and the R1.7 policy outrank it. Depends on R1.2 and R1.3. Done in part: after CI passes and before it merges, `job merge` checks that the branch is up to date with the base and re-checks the always-stop rules fresh. A base that moved starts another sync, gate and CI cycle, at most 3 cycles before the job goes to a person; a new always-stop reason sends it to a person. Tested in `factory/test_run.py`. Not yet: checks inside the `merge_when_allowed` retries, a project-wide merge lock, ordering under the R1.7 policy, and re-checking waiting PRs that do not conflict. |
| RM-010 (R2.1) | P0 | planned | — | Specification contract | Stable requirement/acceptance IDs, dependency and architecture/security constraints, out-of-scope and approved scope changes; no silently dropped criteria. Selectively adopt Spec Kit patterns. |
| RM-011 (R2.2) | P0 | planned | — | Independent assurance (E3/E4/F5) | Holdout tests from spec without diff, inaccessible to builder; regression, SAST, secrets/dependency scanning, architecture/complexity, UI/accessibility as relevant. Trace criteria to tests or justified evidence. |
| RM-012 (R2.3) | P0 | planned | — | Commit-bound PR evidence (E4.3/E4.4) | Candidate SHA, spec/check/reviewer evidence, independent reviewer evaluation; nonblocking findings become nonqueued issues. |
| RM-013 (R2.4) | P0 | planned | — | Project standards (deployable Phase 1; Gemini 1.1, 1.3) | `AGENTS.md` and `CONTEXT.md` checklist with the readiness doctor; Tier 1–3 mapped to low, medium and high risk; a plan gate before any `src/` edit (the spec must exist first); ADR templates. The acceptance test is a spec before any source change on a sample of issues. |
| RM-014 (R3.1) | P1 | planned | — | Durable scheduler (E5/F7) | Atomic claims, worker leases/heartbeat, recovery, priority/dependencies, physical-host capacity, project limits, reserved budgets; start with two then three disjoint jobs. |
| RM-015 (R3.2) | P1 | planned | — | Project run profiles | Per project, in `config.json`: when work runs (`schedule`), how it is tested (`tests`), how PRs are opened (`pr`) and how they merge (`merge`). Each block is validated on onboarding and every run. Detail below the table. Depends on R3.1, R1.6 and R1.7. |
| RM-016 (R4.1) | P1 | planned | — | Release engineering (F6) | Existing CI/CD adapters, environment contracts, artifact identity, staging health checks, approved production boundary and rehearsed rollback. |
| RM-017 (R4.2) | P1 | planned | — | Operations Centre and Hermes (E6.4/F2) | Read-only queue, worker health, costs, quality, evidence and release state; schedules and notifications without handing Hermes GitHub credentials; authenticated audited actions later. |
| RM-018 (R5.1) | P1 | planned | — | Project knowledge engine (F3) | Versioned role-specific context packs: requirements, ADRs, API contracts, dependencies, security, tests and learnings. Markdown/YAML/code index first. |
| RM-019 (R5.2) | P1 | planned | — | Kaizen and evaluations (F3/A8/F1) | Metrics from R1; regression corpus, controlled prompt/model/skill experiments, root cause, reviewed improvement PRs, shadow-only council. |
| RM-020 (R5.3) | P1 | planned | — | Model-provider layer | Schema first, then adapters, per [reference/llm-provider-integration.md](llm-provider-integration.md). Retry the same model on 429 and 5xx; never fall back on 400, auth, policy or budget errors; data leaving the LAN denied by default. Not before R3.1. Moving a stage down to a cheaper Claude model when its own model is unavailable is already done (E2.2). |
| RM-021 (R6.1) | P2 | planned | — | Governed autonomy (A1–A7) | Separate implementation and activation; LOW tier initially; isolation, required CI, assurance, rollback and per-project evidence before operator opt-in. |
| RM-022 (R6.2) | P2 | planned | — | External intake (F4/F8) | Tool-less summarisation of untrusted inputs, provenance, deduplication, approved proposals; no automatic queueing before policy permits. |
<!-- roadmap snapshot: end -->

Status is one of planned, in progress, blocked, implemented, verified, released. Evidence is one of documented, stand-in tested, real-project verified, release gate met; a dash means none yet. The v6.9 values were copied from the "Done" notes in the last column and promote nothing: a row with no note is `planned` until the operator corrects it. `documented` on a planned row means its design is merged. Change both columns in the PR that changes the facts.

### Measurement and policy decisions

**North Star:** verified business outcomes delivered per unit of cost. Measure accepted requirements, cost per verified outcome, escaped defects and requirement coverage, operator minutes per accepted change, issue-to-deployment lead time, and change failure/recovery rates. Report sample sizes and definitions; missing metrics are unknown, not zero. Existing L1–L4 criteria remain additional autonomy gates.

Two v6.4 conflicts require an explicit policy decision: council rewrites beyond the three-round cap, and FullAuto judgement of sensitive/always-stop paths. Until a separately reviewed policy change, the stricter CONTEXT.md rules govern: no extra autonomous round and no override of always-stop paths. No council or model can override mechanical controls. Decline or operator handoff is preferable to an unsafe merge.

Source-level review: [aa8fe5e](https://github.com/harry738/HyperSoftwareFactory/commit/aa8fe5e0b83778bab4fead22e51b8619d4e43d6b). Not a live execution or penetration test; recheck the latest code before closing findings.

## Roadmap management — the roadmap autopilot

Each project has its own roadmap, and the factory maintains it. For this repo the R1–R6 sequence, the exit criteria and the R/E/F/A identifiers stay authoritative. The autopilot manages backlog items; it never touches a release gate. RA-1 is being built from its design (`docs/specs/2026-11-29-roadmap-sync-design.md`); nothing else in this section is built yet.

### What is automatic, and what bounds it

- **A mode per project, off by default.** The operator switches it on by writing the project's policy in the private factory home: its goals, its limits and what must never be queued. No agent can switch it on or edit the policy.
- **Automatic up to the queue.** With the mode on, the factory changes the roadmap and queues work with no approval. Merging stays under the merge rules (R1.7 and the autonomy level).
- **What it may change.** It may add items, re-rank them and rewrite any item the operator has not pinned. It never deletes an item: a dropped one is marked superseded, with the reason. It never edits goals, a policy, an exit criterion or a safety rule.
- **The operator can always steer.** Pin an item to the top, block one for good, or add one by hand, and the autopilot obeys.
- **Central limits.** The control model of decision 13 applies: queue size, new items per day and the risk tier of automatic work have central limits, and a project chooses at or below them. The pilot limits are three issues queued at once, ten new items a day, and the project's existing daily budget.
- **It stops itself.** After three failures in its last ten queued jobs it stops queueing and tells the operator. A failure is a job rejected at intake, a PR closed unmerged, or a merge reverted within 14 days.
- **Trusted sources first.** Ideas come from the operator's notes and issues, the reviewers' follow-up notes, and failed jobs and CI. Text from outside waits for R1.5 isolation and still passes through a summariser with no tools (F4, F8).

### Source-of-truth contract

| Information | Authoritative source |
|---|---|
| Product direction, release gates, decisions, safety rules | This build plan, via operator-reviewed PR |
| A project's roadmap items, their rank, status and evidence | The roadmap file in the private factory home, written only by the engine. Status and evidence are computed from GitHub and the job records, never typed |
| Work packages, acceptance criteria, issue and PR state | GitHub issues and PRs |
| Execution, budgets, stage state, candidate SHA and assurance | The job records and event log in the private factory home; GitHub CI and PR evidence |
| The README, the backlog table in this file, the dashboard's roadmap page | Generated summaries and dated snapshots. Until status sync exists, the Status and Evidence columns are changed by hand in the PR that changes the facts |

The engine and this roadmap never contain a project's specifics. A project's goals, weights, never-rules and any roadmap it brings with it live in that project's policy. Never sync private names, URLs, paths, logs, credentials or raw telemetry into public artefacts.

### The loop

| Step | Done by | What it does |
|---|---|---|
| Sync | Script | Computes each item's status and evidence from issues, PRs, CI and job records, and regenerates the readable roadmap |
| Intake | Model | Turns new signals into proposed items, each citing its source |
| Rank | Script | Applies one scoring formula (value × confidence ÷ effort, with the project's own meaning of value and its weights) and the dependency order |
| Slice | Model | Cuts the top ready items into issues with acceptance criteria |
| Queue | Script | Labels issues for the factory in rank order, up to the limits |
| Check | Script | Validates everything, counts mismatches, and stops queueing if a check fails |

The control flow is a script. A model fills in content at two steps and decides nothing about what happens next. Every model output is checked by a script before it is applied, and a second, independent read-only stage reviews new items and issues. Sync runs on every run. The model steps run at most once a day per project, on that project's budget.

### Accuracy

Four numbers, counted on every run: zero mismatches between roadmap status and GitHub; at least eight of every ten queued jobs merged; merges reverted within 14 days; zero duplicate issues created.

### Switching a project on

The autopilot runs in dry-run for a project, logging what it would do, until it has completed twenty runs with no check failure, twenty spot-checked statuses are all right, and the operator would have accepted at least eight of its first ten proposed issues. Then the operator switches the mode on once. That is a test of the autopilot, not an approval of each change.

### Delivery

| Slice | When | Acceptance |
|---|---|---|
| RM-023 (RA-1) — format, validator and status sync | Now. Read-only, on the factory's own repo, in dry-run | A roadmap file with unique IDs, valid dependencies and one scoring formula; status and evidence for every item computed; the backlog table of this file generated as a dated snapshot; zero mismatches |
| RM-024 (RA-2) — slice and queue | After RA-1. On a private project only after the first eight R1.5 slices | The top ready items become issues with acceptance criteria and are queued up to the limits; the self-stop works |
| RM-025 (RA-3) — intake | After RA-2 | Trusted signals become proposed items that cite their source; a duplicate is refused |
| RM-026 (RA-4) — ranking inputs and self-grading | After RA-3 | Each automatic decision is graded later by what happened to the job; the grades feed the self-stop and the reports |

The RA identifiers name adoption slices only. Each gets its own design before any issue is written. The dashboard's roadmap page arrives with R4.2, and recommendations drawn from the knowledge packs and Kaizen with R5.

## RM-015 (R3.2) — Project run profiles

A project decides how and when the factory develops it. Four blocks in its `config.json`
hold that decision. The engine reads them, never a model. Each block is validated when the
project is onboarded and again on every run, and an invalid block refuses the run and
names the field.

```json
"schedule": {"windows": [{"start_day": "fri", "start": "22:00", "end_day": "mon", "end": "05:00"}]},
"tests":    {"profile": "full", "flaky": "rerun-once-record-both"},
"pr":       {"rules": [], "draft": true, "one_job_one_pr": true, "max_open": 3},
"merge":    {"mode": "supervised", "ceiling": "LOW", "daily_cap": 0}
```

- **Schedule.** Windows are in the host's local system time, with no daylight-saving
  adjustment: a window keeps its clock time all year. The engine evaluates the windows
  itself, so no scheduler carries its own time zone. Each window names its start and end
  as a day and a time. The end day is explicit, so a window can end on a later day, and an
  end that is not after its start is a validation error. A run starts only inside a window.
  It stops at the end of the window it is in, unless the next window starts at that same
  moment, in which case it continues. Jobs stay where they are, as the daily budget already
  does (E5.2).
- **Tests.** The project names its `checks.sh` profile. A red baseline never starts a
  window. There is no opt-out, and the schema has no baseline key. The flaky-test rule is R1.6.
- **PRs.** The rule list is R1.7's `pr.rules`, which is already in place. `max_open` caps the open factory PRs. Every job opens one PR.
- **Merge.** `mode` is one of three values. `supervised` (the default) means a person
  merges. `unattended` means the approver's APPROVE merges after the gate and CI, as R1.2
  already allows. `unattended_merge: true` maps to this, and `unattended_merge` is removed
  once every project is migrated. `full_auto` is the FullAuto mode of A1 and A2, and only a
  person can select it. No existing setting selects it. The sensitive-path rule and the
  human-merge label stop a job in every mode. Only a person sets the mode.
- **Budgets.** Per-job time and spend (E2.1), the daily budget (E5.2) and any per-window
  cap. The lowest limit wins.
- **Goals are inputs, not config.** The schedule says when work runs. What gets built comes
  from the labelled issues, so one project can run a weekend window and a weekday window
  without editing its schedule.
- **Precedence.** Always-stop rules, the ceiling and the sensitive-path rule outrank every
  profile. A profile can tighten them, never loosen them.

**Acceptance.** A project with a window from Friday 22:00 to Monday 05:00, in `supervised`
mode, runs unattended through the whole window and stops at its end. Every job is left in a
recorded stage. A red baseline starts nothing. An invalid block refuses the run with its
field named.

**First consumer:** a private project's weekend window, Friday 22:00 to Monday 05:00 local, PRs only.

## Operating model

```
                    ┌──────────────── factory container (local Docker Desktop) ───────────────┐
 GitHub issues ───▶ │  factory run ──▶ intake ▶ spec ▶ build ▶ gate ▶ reviewers ▶ approver    │ ──▶ PR
 schedule / Hermes  │      │            (each stage is one headless Claude Code run)          │
                    │      ├─ per-project config  (private factory home, not the project repo) │
                    │      ├─ clones, worktrees, job state, event log                          │
                    │      └─ council slot ──▶ Dev council ──▶ MERGE / REWRITE / ESCALATE      │
                    └─────────────────────────────────────────────────────────────────────────┘
```

| Decision | What it means |
|---|---|
| Central, not per repo | One factory serves every project. Nothing from the engine is copied into a project repo. |
| Claude Code is the development engine | Every stage (intake, spec, build, review, approve) is a headless Claude Code run with its own agent definition. |
| The loop is a script | `factory run` owns the control flow and starts one stage at a time. No model decides what happens next. |
| Deployed as a container | Central control plane on local Docker Desktop with per-job or per-stage isolated workers before expanding trust. Linux/WSL first; central packaging alone is not an isolation boundary. |
| A private factory home | A small private repo holds the real project registry and each project's `checks.sh`, `setup.sh` and path rules. This public repo holds the engine and examples only. Secrets are in neither. |
| Project config stays out of the project | The builder cannot change the checks or rules it is judged by, because they are not in its worktree. |
| What a project repo does hold | Its own `AGENTS.md`, a `CONTEXT.md` (what the product is, its hard rules), a learnings file and a competitor list. All four are protected paths: agents read them, and they change only through a reviewed PR. |
| Interface | A command line (`factory onboard`, `factory run`, `factory loop`, `factory status`, `factory check`, `factory job`, `factory roadmap`) and the dashboard page. The dashboard is also the web console: served from the container and reachable from the operator's other devices through a private tunnel (E6.4). A web app for onboarding is a later feature. |
| Own projects only | Generality is added when a second project forces it. |
| Our own engine | Kept under GPLv3 in `factory/`. Designs are borrowed from other projects; whole tools are adopted only for components such as the sandbox. |

**Hermes.** Hermes runs a council and a Kaizen loop in the operator's current setup, by hand. The plan splits the two by what is at stake:

- **The Dev council runs in the engine, as a script.** It is meant to earn merge power, so it gets the same guarantees as the rest of the merge path: fixed control flow, enforced limits, and grading in the event log.
- **The market watch stays in Hermes.** It is not in the merge path, and Hermes already does the research. It drops its digest, competitor-list changes and proposals in a folder; the engine opens the PR and the issues, so Hermes holds no GitHub token.
- **Hermes also starts scheduled runs and sends notifications.**

All state stays in the factory and GitHub, so a Hermes outage loses nothing.

## What Binley validated

Binley Building Society is a fictional demonstrator. The factory ran 11 jobs on it by 22 Nov 2026 (about $2.50 a job in agent cost): ten merged, one rejected at intake. The factory merged one PR itself; a person merged the other nine, eight of them because the approver escalated under the project's always-stop rules. One job went through a CHANGES round, five ran the security reviewer, and none failed the gate. Only the first job has a written report ([pilot report](binley/pilot-report-2026-11-21.md)).

A second overnight run on 23 Nov put 18 more jobs through for $90.15, at `concurrency` 1. A job took between 15 minutes and 1.5 hours, mostly waiting on agents. Learnings 8 to 13 come from it.

Binley has no production, no users and no deploy. Its numbers show the mechanism works, not that it can be trusted, and its jobs do not count toward any autonomy level.

| # | Learning | What we do |
|---|---|---|
| 1 | Every escalation came from an always-stop rule, not from doubt about quality | Check label and path rules in a script before any model is asked (E3.1) |
| 2 | Enforcing in a script worked each time it replaced a prompt | Keep doing it: caps, rules, reviewer limits and merge all move into the engine |
| 3 | The approver was the only defence against a new CI workflow | Fixed: the gate rejects new files under protected paths |
| 4 | The gate will not fail by chance, because the builder runs the same checks first | Test it with a seeded failure (evidence track) |
| 5 | Acceptance criteria get narrowed or skipped on the way through (three of 11 jobs) | The approver escalates it today; the Dev council sees the original issue in its packet |
| 6 | Windows cost most of the debugging | The engine moves to Linux; the Windows patches are deleted once the container works |
| 7 | The judgment agents cost more than the build | Measure cost per agent in the event log, then try cheaper models where a script now does the checking |
| 8 | A cached PASS is not evidence: one PR passed the gate on a cache replay of tests that failed on a fresh run | The gate runs the checks with the build cache off (E3.4) |
| 9 | Reviewers replied without writing their review file in four of 18 jobs | The engine already goes by the file, not the reply. It sends that reviewer back in the same run (E4.5) |
| 10 | One shared line in a hot-spot file cost three rounds of merge conflicts | A merge-main round for open PRs after every merge (E5.4), and one entry per package in shared files |
| 11 | Two of 18 jobs blocked before writing code, because the environment lacked what the spec pinned (wheels, database extensions, runtime versions) | The container is built to match the project's CI (carried over) |
| 12 | The security reviewer's first round missed a temp-table bypass of ledger rules; the second round caught it | A SQL checklist in the project's own rules (carried over) |
| 13 | Every label-routed PR needed its label added by hand, and merge rules had to read the approver's prose | Gone with E3.1: the engine reads the label on the issue and records which rule fired |

## How others do it

The [feature comparison](feature-comparison.md) covers six open-source and seven commercial systems.

- **Every system that runs unattended is central or hosted in CI.** Everything installed per repo is driven by a person. That is why the operating model changed.
- **The control loop belongs in code.** The published orchestrator designs, and the largest public deployment, all keep the model inside a stage.
- **Taken from them:** stall detection and retry with backoff, a checkpoint after every stage, a feedback loop from the PR, a setup script per project, a network allowlist, a readiness check at onboarding, and evidence on the PR.
- **Where this plan is ahead:** risk tiers and path-based routing, specialist reviewers that cannot write, per-stage cost caps, and gate config kept outside the repo. None of the systems documents these.
- **Where this plan is alone:** no system lets agents approve and merge their own work without heavy mechanical checks. The Dev council's merge power is the least-precedented part, which is why it starts in shadow.

## Approach

1. **Engine first, then features.** The engine is everything deterministic: the loop, the state machine, the gate, routing, isolation, caps, the event log, merge, and the file formats agents write.
2. **Engine code does not wait for evidence; autonomy does.** Release exit criteria govern progression. What the factory may do without the operator is earned on measured jobs, or in FullAuto mode set by the operator's policy and adjusted by the factory from its own results.
3. **Backpressure before forward pressure.** Checks, budgets and isolation land before anything that creates more work.
4. **Enforce in scripts and platform settings, not in prompts.**
5. **One real project through R1/R2; the second in R3.**

---

## Engine track — retained work items

The original three-week estimate is historical. R1/R2 govern priority. R1.2 comes first, then E1.6, the first real job.

Already done in this repo: the per-worktree checks lock, a re-runnable `job advance`, the gate rejecting new and renamed-in protected files, reviewers with a browser on one shared dev server, the evidence rule for reviews, reviewers added by sensitive path, a waiting job lock, `job merge` waiting for required CI, and project-neutral agents.

| ID | Task | Status |
|---|---|---|
| **E1** | **Factory home, and one job end to end** | |
| RM-027 (E1.1) | Factory home layout: registry, and per project a config folder with `checks.sh`, `setup.sh` and path rules. Every path the engine uses is relative to that home | Done. The registry is the `projects/` folder listing; each project records its repo in its `config.json` |
| RM-028 (E1.2) | `factory onboard <repo>`: clone the repo, create its config folder, check its credentials, and print a readiness checklist (fast checks, tests, CI, branch protection, `AGENTS.md`, `CONTEXT.md`). Replaces the old registry wizard | Done: `factory/bin/factory onboard`. It also creates the labels named in `labels` in `config.json` that the repo lacks, leaving existing ones unchanged, and the checklist reports any still missing. The checklist also shows whether the `claude` CLI is signed in (`claude auth status`) and its version, and its tests row also counts a `test_*.py` or `*_test.py` file that git tracks, at any depth. It refuses a project name already registered from a different source. `factory setup <project>` is the onboarding wizard (RM-086; spec: `docs/specs/2026-11-29-onboarding-wizard-design.md`): for each row it can fix it explains the gap, shows the exact change and asks first. It covers auto-delete of head branches, the merge method, tighten-only branch protection, labels, `checks.sh` and `setup.sh` from a detected command, and a CI workflow, `AGENTS.md` and `CONTEXT.md` through one `factory/onboarding` PR. The token row warns on a classic token. `--fix <id>` makes one change without asking; the dashboard's FIX button uses it |
| RM-029 (E1.3) | `factory run <project>`: the script loop. One headless Claude Code run per stage, agents loaded from the factory and not from the project, all state on disk, safe to stop and restart | Done in code and tested end to end with stand-ins for GitHub and the model (`factory/test_run.py`). Each run first fast-forwards the main checkout to `origin/<base>` and stops on a checkout it cannot fast-forward, also tested in `factory/test_run.py`. Not yet run with a real model |
| RM-030 (E1.4) | The engine does every push and every GitHub call. Agent stages run without the GitHub token, in a clone with no production credentials | Done. Agent stages run with the token removed from their environment; as the same OS user, hard separation waits for the container (E6) |
| RM-031 (E1.5) | The project's `setup.sh` runs once per worktree, with the package manager's cache shared across jobs | Done. The shared cache is the package manager's own store |
| RM-032 (E1.6) | First job on the first real project, from labelled issue to a PR waiting for the operator | Open. Needs the factory home, the project's token, a signed-in Claude Code CLI on the factory machine, and labelled issues |
| **E2** | **Limits, the log, and feedback** | |
| RM-033 (E2.1) | Per stage: wall-clock timeout, turn cap and USD budget, plus a stall kill when a stage has produced no output for some minutes. A breach sends the job to a person | Done: limits in `config.json`, enforced by `factory/bin/run`. A stage's single shell command may run for `stage_command_timeout_minutes` (default 30, never more than the stage or stall limit, since the CLI sends no event while a command runs), passed to the CLI as `BASH_MAX_TIMEOUT_MS` and `BASH_DEFAULT_TIMEOUT_MS` both in the stage's environment and through `--settings`, so a project's own settings cannot override it; `job stop` hands the job over and `job retry` puts it back. The CLI cost cap is passed too, but whether it applies on a subscription login is unverified, so the per-job budget is computed by the engine |
| RM-034 (E2.2) | Retry with backoff when a stage fails for a passing reason, such as a rate limit | Done: up to three more tries, resuming the failed session. When the CLI reports that a stage's model is unavailable (its usage limit is spent, the login has no access, or the CLI is too old for it), the stage runs again at once on the next model down `model_ladder` in `config.json` (fable, opus, sonnet, haiku), never a model above the one it asked for, and later stages in the run skip that model. `usage.jsonl` records the model each try used. Any other failure stops the stage as before. No agent stage loads an MCP server it was not granted: not the operator's own, nor the claude.ai connectors a signed-in CLI adds (`--strict-mcp-config`). `mcp` in `config.json` grants a server to named stages, each with a `why`; the stage gets it through its own `--mcp-config` file and its tools are allowed, `usage.jsonl` records which servers each try had, and the readiness checklist lists each grant |
| RM-035 (E2.3) | Event log: one append-only typed row per stage transition, per project, with cost, time and outcome | Done: `events.jsonl` in the project job folder, written by `job` on every stage change. Per-stage cost and time are in each job folder `usage.jsonl` |
| RM-036 (E2.4) | Feedback loop: at the start of each run, a "changes requested" review or a failed CI check on a job's PR starts the next build round with that feedback, inside the three-round cap | Done, with one change: see the note under this table |
| RM-037 (E2.5) | The spec stage can hand a job to a person: the spec writer may answer "needs a split" (or "blocked"), and the job moves to `needs-human` with the reason. Today `spec` can only go to `build`, so a ticket over its own size limit sits in `spec` and holds a slot; on 24 Nov it took a stand-in spec and a blocked build to release it | Done: a `spec.md` whose first line is `STATUS: NEEDS-SPLIT` or `STATUS: BLOCKED` stops the job through `job stop`, with the reason on the issue; `job retry` writes the spec again |
| RM-038 (E2.6) | When CI jobs never start (a billing or quota annotation such as "The job was not started because recent account payments have failed"), the engine reports an infrastructure stop to the operator instead of a failed check, and stops merging or starting merge-dependent work. On 24 Nov every PR showed red checks for this reason | Done: when every failed check is a GitHub Actions job with no steps and no runner, no build round starts. During a merge the job stops in `merging` and the run ends; `job retry` re-runs those jobs and merges. The token needs Actions read and write. Not yet tried with a real fine-grained token |
| **E3** | **Rules in scripts** | |
| RM-039 (E3.1) | Always-stop rules: a `human-merge` label or a change under an always-stop path sends the job to the operator before any model is asked | Done: `job` checks the `human-merge` label and `sensitive_paths` when the reviews pass. A hit skips the approver and goes to the operator, and `job` refuses to merge it. `sensitive_paths` is the always-stop path list; there is no second list |
| RM-040 (E3.2) | Path-based risk floor: the tier is computed from changed paths; intake may raise it, never lower it; no match is MEDIUM | Done: `risk_paths` in `config.json`. Sensitive paths count as high. When the paths raise the tier, the reviewers are re-routed for it |
| RM-041 (E3.3) | A `council` stage in the state machine, in front of the hand-off to the operator. It passes straight through until the Dev council exists | Done: the stage exists and is switched on by a `council` key in `config.json`. Nothing sits in it yet, so `run` passes it through |
| RM-042 (E3.4) | The gate's run of `checks.sh` bypasses the project's build cache (for example `TURBO_FORCE=true`), or the cache is keyed per job | Done: the gate's run sets `FACTORY_GATE=1`, `TURBO_FORCE` and `NX_SKIP_NX_CACHE`, plus any switch in `gate_env` in `config.json`, and lists them in `checks.md`. The builder's own runs keep the cache |
| RM-043 (E3.5) | Flaky checks: the gate re-runs a failed end-to-end step once, records both results, and records instability rather than unconditional PASS; progression requires an approved quarantine policy. A test that flakes twice in a week becomes a follow-up issue. On 24 Nov four gate failures were flakes (a duplicate demo label during loading, axe `document-title` before the title is set, a 5 s test timeout under load from parallel builders), each passing on re-run | Partial: the gate re-runs a failed `checks.sh` once and records flakes (R1.6); follow-up issues open |
| **E4** | **Reviewers, and what the operator sees** | |
| RM-044 (E4.1) | Reviewer stages get read-only tools, set per stage by the engine | Done in code: `run` gives a reviewer the read tools and writes to its one review file, with no shell; the engine writes the commits and diff to `changes.diff` for it. The UI and UX reviewers keep `node` to drive the browser; `node` can write anywhere, and E4.2 only catches writes to the branch and worktree. Reviewers load no project settings, and no MCP server except one `mcp` in the project's `config.json` grants them, so a branch cannot widen these limits. A server granted to a reviewer brings its own tools, so grant reviewers read-only servers only. Also open: the CLI lets any reviewer write its memory folder. Tested with stand-ins; the rules have not yet met a real model |
| RM-045 (E4.2) | After review the engine checks the branch and tree are unchanged, and fails the round if not | Done: `run` compares the branch and tree with the commit the gate passed and hands the job to a person if they differ. It also writes `COMMIT:` in each review, and `job` refuses a review written for another commit |
| RM-046 (E4.3) | The engine posts the reviewers' summaries, their evidence and the check log on the PR | Done: after each review round `job` posts each reviewer's summary and evidence, and the last 60 lines of the check log, in one comment on the PR. Tokens and local paths are removed and nobody is @mentioned |
| RM-047 (E4.4) | Non-blocking reviewer notes become follow-up issues. They are not queued automatically | Done: the reviewers' `## Notes` become one issue per job, filed when the job leaves review for good, without the queue label |
| RM-048 (E4.5) | A reviewer that ends without writing its review file is sent back once in the same run, as a review without evidence already is | Done: `run` resumes that reviewer's session once and asks for the file, in the same retry as a review without evidence |
| RM-085 (E4 follow-on) | **Advisory security scan of each job's diff.** Proposed. The engine runs the Claude Security plugin ([documentation](https://code.claude.com/docs/en/claude-security)) on the job's diff after the gate passes and before the reviewers start, and writes its report into the round folder, the way it writes `changes.diff`. The security reviewer reads that report as one more input and answers it in `review-security.md`; the reviewer keeps its read-only tools and its verdict. **Advisory only.** The engine records each finding's severity and confidence, and the plugin's own run record, in the event log and in the summary it posts on the PR (E4.3). Nothing about a scan can fail the gate, change a verdict, stop a merge or move a job between autonomy levels, and it is not a required status check. Claude Security's own finding IDs are recorded so a finding can be followed from round to round. **Where it runs.** On the operator's machine, in the job's container with the job's other stages (R1.5), with no GitHub token and only the model host allowed through the egress proxy. The official GitHub Action is not added to any repository, this one included: it needs a GitHub-hosted runner and a model API credential, its review and report can disclose a live vulnerability on a public repository, and the factory's project token has no workflow scope. **Cost and trust.** The plugin is in beta, scans can use a lot of tokens, and its model calls would count against the project's daily budget (E5.2) and the engine's own usage cap. The documentation treats the scanned code as trusted, so the scan runs only on the operator's own projects. Findings and severities are non-deterministic between runs, and a clean scan is not proof that nothing is wrong. **Boundaries.** Suggested patches are never applied or committed by the scan; a fix still goes through a builder round, the gate and the reviewers, inside the rework limit. The deterministic checks (secret scan, dependency audit, complexity) stay in `checks.sh` and in RM-077; the scan does not replace them. SQL review rules stay in RM-081. **Order.** First an operator-run trial on one merged diff to measure time, tokens and false positives; then the engine step, advisory; then a later slice that feeds a scanner's SARIF file through the plugin's triage job, reading what triage rejects. Whether any severity may ever count towards a verdict or a merge rule (R1.7) is a separate decision for the operator, after the advisory record exists. It does not reopen the autonomy levels or FullAuto | Proposed. Not started. Blocked on the trial and on the operator's decision on spend |
| **E5** | **Throughput** | |
| RM-049 (E5.1) | `concurrency` 2, then 3, starting with jobs on disjoint packages | Open |
| RM-050 (E5.2) | Daily USD budget per project | Done: `daily_budget_usd` in `config.json` (UTC days, 50 in the template). When today's spend across the project's jobs reaches it, `run` ends before the next stage and every job stays where it is for the next run |
| RM-051 (E5.3) | A scheduled run | A first slice exists: `factory loop <project> --every <seconds>` runs the queue on an interval, one run at a time in one process on one host, until `work/<project>/stop` exists. Still open: schedule windows (R3.2), Hermes starting the loop (F2) and running it as a service (E6). R3.1's durable scheduler may replace the loop. |
| RM-052 (E5.4) | After a merge, the engine re-checks the project's open factory PRs for conflicts and starts a merge-main round for each | Done: at the start of a run and after each merge, a waiting job whose PR conflicts gets a round that merges the base, once per commit and inside the round budget (`job merge-main`). A person's pending PR comment goes first, a job a limit or safety check stopped is left alone, and a job that was waiting for a person is never then merged unattended |
| RM-053 (E5.5) | A review round can be abandoned when the base moves: if the PR becomes conflicting during review, the job goes straight back to `build` for a merge-main round. Today `job` refuses to leave `review` until every reviewer has reported, so stale reviews must finish first. Also note for E5.1: on one machine, parallel builders and gates slow each other enough to time tests out | Done: `run` checks before the reviewers start and again before using their verdicts; a conflicting PR goes back to `build` for the merge-main round |
| **E6** | **The container** | |
| RM-054 (E6.1) | Network allowlist: package registries, GitHub and the model API only | Done in `deploy/`: the factory container has no route out, and a proxy forwards HTTPS to listed hosts only. Verified with the built image on local Docker: `verify.py` passes, git and npm work through it |
| RM-055 (E6.2) | Dockerfile, and the factory deployed as a container on local Docker Desktop. Start from Anthropic's reference dev container and its firewall script | Done: the image builds and `factory/test_run.py` passes inside the container. Not yet run signed in, with a real model or project. The reference firewall script was dropped (it leaves DNS and SSH open) for an internal network and a proxy. Engine and agents are still one user, so E1.4's hard separation is still open |
| RM-056 (E6.3) | Delete the old path: the LLM-driven loop, install-by-copy, and the Windows patches | In progress: the legacy layout fallback is gone, and the scripts stop without both `FACTORY_HOME` and `FACTORY_PROJECT` (#96). Still open: the `/factory` skill and the LLM-driven loop, the install-by-copy leftovers (the legacy dashboard, the registry and the `.gitignore` lines), agent prompts that name the old paths, and the Windows patches |
| RM-057 (E6.4) | The web console: the container serves the dashboard for every project in the factory home (it reads them since #37), bound to localhost inside a private tunnel such as Tailscale, so the operator can watch runs from another device without opening a port to the internet. Read-only for runs (run control stays on the command line and in PR comments), with confirmed onboarding fixes on the local Settings page (RM-086) | Open. Done locally: `scripts/factory-dashboard.py` serves the boards and a Settings page per factory-home project (`/<slug>/settings.json`): `config.json` with secrets and MCP headers and env hidden, the `factory check --json` readiness rows (cached for a minute, with a time limit), and today's spend against `daily_budget_usd`. Its one write is the FIX button (RM-086): after the operator confirms the exact change, `POST /<slug>/fix` runs `factory setup <project> --fix <id>`. Not yet served from the container or through a tunnel |

**How the feedback loop is triggered (E2.4).** GitHub does not let an account request changes on its own PR, and the factory opens PRs as the operator. So a person asks for another round with a PR comment or review that starts with `/factory`; a changes-requested review works too when the factory runs under a separate account. Only the operator and the logins in `trusted_logins` count. Feedback from a person gets a fresh round budget, as `job feedback` always has. A failed CI check starts a round on its own, but only inside the existing round budget and once per pushed commit. A failed check that also fails on three or more open PRs stops the line and starts no round (R1.8).

**Exit:** one command starts the container. A labelled issue on the first real project becomes a PR waiting for the operator with no manual step. A deliberately runaway stage is killed by its cap. Stopping and restarting `factory run` mid-job loses nothing.

---

## Evidence track — earning autonomy

Levels are per project and are earned on real jobs. This is the default mode, `supervised`: until the Dev council has earned merge power, every job stops for the operator. The operator can instead switch a project to FullAuto mode, described in the next section.

| Level | What runs without the operator | Earned by |
|---|---|---|
| **L1** | Issue to approved PR; the operator merges | Ten real jobs, including one seeded gate failure, one CHANGES round and one escalation. For each: cycle time, cost, whether the operator edited the PR, whether it was reverted or hot-fixed within 14 days, and whether it was escalated by a rule or by judgment |
| **L2** | As L1, with reviewers that have been measured | On twenty jobs the operator reviews each PR before reading the reviewers' verdicts. At least ten issues found in total, and the reviewers missed fewer than one in ten |
| **L3** | Merge for the LOW tier, defined by path | Twenty jobs where the Dev council's verdict matched the operator's own decision, then twenty LOW-tier merges with no escape, and one rehearsed rollback |
| **L4** | Signal to deploy for the LOW tier; the operator sets policy | L3 sustained for four weeks, with the Kaizen loop feeding the queue |

Rules that hold at every level:

- Always-stop rules by label and path outrank everything, including the Dev council. This remains true in FullAuto pending explicit reviewed policy change.
- A project may mark paths that never merge without the operator, whatever the level.
- Any escape on an unattended merge drops that project one level until the cause is fixed and recorded.

---

## FullAuto mode

A mode the operator selects, in which no job waits for a person to verify it. The engine decides by rule where a rule exists and asks a model where it does not, inside a policy the operator writes. It then checks its own results and changes what it allows itself.

`supervised` stays the default. FullAuto is an option a person opts into, the way a Claude Code session opts into a mode such as Ultracode: nothing runs in it unless someone selected it. It replaces the operator-agreement evidence of L2 and L3 with the factory's own record (A6, A7). Most of the merge path exists already: with `unattended_merge` on, an APPROVE from the approver merges after the merge gate and CI. What is missing:

| ID | Task | Status |
|---|---|---|
| RM-058 (A1) | Selecting the mode, at three levels. For one job: a `full-auto` label on the issue. For one run: `factory run <project> --full-auto`. As a project's default: `mode` in its `config.json`. The most specific choice wins, and a `supervised` label or `--supervised` turns it off the same way. The label counts only when the operator or a login in `trusted_logins` added it. `factory status`, the dashboard and each event-log row show the mode a job ran in | Open |
| RM-059 (A2) | The `merge` block of the project run profile (R3.2), replacing `unattended_merge`: the default `mode` (`supervised`, `unattended` or `full_auto`), the highest risk tier that may merge without a person (`ceiling`), what a sensitive path does (`stop` only until explicitly changed by reviewed policy), and a daily cap on merges. A project starts at the LOW tier | Open |
| RM-060 (A3) | A `policy.md` per project in the factory home: the operator's rules in plain language. The approver and the judge read it and name the rule they applied. It is not in the project repo, so a builder cannot change it | Open |
| RM-061 (A4) | A second look in place of a person. Where a job would go to the operator (the approver escalates, a review is blocked, the round limit or a cap is hit), the council slot (E3.3) runs a judge that returns MERGE, REWRITE or DECLINE. REWRITE uses only the remaining authorised round budget; otherwise decline or hand off. DECLINE closes the PR and writes the reason on the issue; nothing waits. One seat to start with, on a different model from the builder. The Dev council (F1) takes the seat when it is built | Open |
| RM-062 (A5) | A watch after the merge. The engine waits for the base branch's CI, and for the deploy health check once F6 exists. A failure merges a revert, logs an escape and sends the job back for one round with the failure as feedback | Open |
| RM-063 (A6) | Grading. Fourteen days after each merge the engine records whether it was reverted or hot-fixed, next to the verdict and the rule that allowed it | Open |
| RM-064 (A7) | The factory changes its own allowance, kept in a state file in the factory home. An escape takes that tier out of unattended merge at once. A run of clean graded merges (`promote_after`, twenty to start with) adds the next tier, never past the `ceiling` | Open |
| RM-065 (A8) | Learnings written by the engine. Each CHANGES round, DECLINE and escape adds a dated entry to the project's learnings file from a fixed template, and a weekly run condenses the file. Both go through the factory as ordinary jobs | Open |

Rules that hold in FullAuto mode:

- Only a person selects the mode. No agent, and not the factory itself, can turn it on.
- Selecting the mode does not lift the policy: the tier ceiling, the sensitive-path rule and the caps still apply.
- The gate, required CI and protected paths are never judged. A branch that fails the checks or touches a protected path does not merge in any mode.
- A `human-merge` label on an issue still sends that job to a person. That is a person asking, not the factory needing one.
- The factory may tighten its own allowance freely and loosen it only up to the `ceiling`. It never edits `config.json` or `policy.md`.
- Every unattended decision is in the event log, with the rule or the verdict that made it.

What the mode cannot do:

- It learns only from failures it can see: a failed check, a failed health check, a revert. A change that passes every check and is still wrong is not caught, so the mode is only as good as the project's checks. Holdout checks (F5), the deploy health check (F6) and monitoring alerts (F8) are what raise that.
- It does not answer an unclear issue. Intake still asks on the issue (NEEDS-INFO) and the job continues when someone answers.

**Order.** R1/R2 assurance precedes activation. A1–A3 may be implemented after E4, A5 recovery rehearsed in R4, A4 shadow-only in R5, A6/A8 measurement begins early; A7 and activation await R6 and existing evidence gates.

---

## Features — retained identifiers

R2: F5; R3: F7; R4: F2/F6; R5: F3/F1 (measurement from R1); R6: F4/F8. Release roadmap governs sequencing.

### RM-066 (F1) — Dev council, in shadow

A council of models that debates a contested job and decides what happens to it.

- **When it is called.** Wherever a job would otherwise come to the operator: the approver escalates, a stage is blocked, the round limit is hit, or a review is needed. It does not replace the gate, the reviewers or the approver.
- **What it returns.** MERGE, REWRITE or ESCALATE. REWRITE is a recommendation within the existing three-round cap; an extra round requires a reviewed policy change. A split escalates.
- **Who sits on it.** Three seats from three different labs (Architect, Risk, Product) and a Chair from a fourth. The seat-to-model mapping is configuration, and a project can override it.
- **How it debates.** Two rounds: independent positions, then one rebuttal where seats see each other. Every answer ends in a structured close: position, confidence, weakest premise, cheapest test.
- **What it sees.** An evidence packet built by the engine: the issue, the spec, the diff, the gate result, the reviews, the project's `CONTEXT.md` and its learnings file. Seats have no tools. They cannot run code, read the repo or push; the engine carries out the verdict.
- **Shadow first.** The council records its verdict, the operator decides independently, and the engine logs whether they agreed. Merge power is granted per risk tier once agreement holds (L3).
- **Grading.** Every verdict is graded later, first against the operator's decision and then against whether the change was reverted or hot-fixed. Accuracy is tracked per seat, so a weak seat or model can be swapped.
- **Limits.** Each session has a hard cost ceiling, starting at $5 and reset after the first five sessions are measured. A malformed answer gets one retry. The run aborts if a configured model does not exist.
- **Runner.** A script in the engine that calls the models directly through one API gateway. Its key lives in the factory's secrets, where no agent can read it. Hermes can later call the same script for product decisions, so there is one set of council rules.

Sending diffs and project context to several model vendors is a data decision for each project, set in its config.

### RM-067 (F2) — Hermes: scheduled runs and notifications

Hermes starts `factory run` on a schedule and tells the operator when a job needs them, a PR is ready, or a cap was hit.

### RM-068 (F3) — Weekly Kaizen, inside view

- A report from the event log: the five DORA measures, plus escalation rate, operator-edit rate, cost per job and council agreement.
- The learnings file: a tracked file in the project's repo, fed by the operator's rejections and by CHANGES rounds, read by the spec-writer and the builder, and curated by the operator each week through a PR.

### RM-069 (F4) — Weekly Kaizen, outside view

- A market watch per project, run by Hermes: competitor changelogs, release notes and blogs, GitHub, Hacker News and Reddit to begin with. Sources that need a login or paid access come later.
- Hermes writes its output to a drop folder in a fixed format. The engine reads it and makes every GitHub call.
- An active competitor list, kept as a tracked file in the project's repo. The factory is registered as one of its own projects; its list is [competitors.md](competitors.md).
- Each week the engine opens one PR with the dated digest and any changes to the list, and files the ideas as proposal issues. A proposal is never queued automatically, except in a project where the operator has switched the roadmap autopilot on. Elsewhere the operator decides, and the Dev council may take over triage for a project once it has merge power there.
- External text passes through a summariser with no tools before any agent that can act sees it.

### RM-070 (F5) — Holdout checks

A tester writes tests from the spec's acceptance criteria and public interface, without the diff, and the builder never sees them.

### RM-071 (F6) — Deploy and rollback

A deploy step with a health check afterwards and an automatic rollback to the previous release.

### RM-072 (F7) — A second project

Onboarded with `factory onboard`. Whatever the second project needs that the first did not is where generality gets added.

### RM-073 (F8) — Other external intake

Monitoring alerts and other sources, through the same tool-less summariser as F4.

### RM-074 (F9) — Model router (grade-based model selection)

A cheap classifier grades each card or job as easy, medium, or hard before it enters the build loop. The job runs on a model matched to its grade instead of always using the session model.

| Grade | Router | Easy card | Medium card | Hard card |
|---|---|---|---|---|
| `factory run` | Haiku / gpt-mini | Sonnet | Opus / gpt-sol | session model / gpt-astra |
| `factory run --low` | Haiku | Haiku | Sonnet | Opus |

- The router is a one-shot call with a short prompt and a hard token cap. It returns only the grade and a one-line reason.
- Cost saving: easy cards (the majority) run on a cheap model. Only hard cards use the expensive one.
- The `--high` flag bypasses the router and runs everything on the top-tier model.
- The `--low` flag runs everything on the cheap tier.
- Router accuracy is tracked in the event log: was the grade right? If not, the card cost more or less than it should have.
- Project config sets the model per grade per stage (build, review, security). Overrides are per-job flags.

**Dependency.** The model-agnostic stage runner (E5) must exist first: each stage already starts a headless agent, and the grade just picks which model that agent uses. Estimate: 2 days after E5.

### RM-075 (F10) — Kanban job view (dashboard)

A kanban-style card view on the factory dashboard. Every job is a card that moves through columns (Intake → Spec → Build → Review → Gate → Merge). Each column shows the jobs at that stage, with a cost badge and a duration indicator.

- The operator sees what is waiting, what is running, and what is done on one screen.
- Cards in Ready / Needs Info columns show what needs human attention.
- Clicking a card opens its event log detail.
- The kanban is a view on top of the existing linear pipeline — no change to the engine itself.
- Built on the same dashboard server as E6.4.
- Estimate: 3 days after E6.4.

### RM-076 (F11) — Plugin distribution

Package the factory as a Claude Code plugin for one-line install:

```
/plugin marketplace add harry738/HyperSoftwareFactory
/plugin install HyperSoftwareFactory
```

- The plugin ships the CLI and the dashboard setup.
- After install, `factory onboard` sets up the project config.
- Keeps the full engine as the container deployment; the plugin is just a thinner distribution path.
- Estimate: 2 days after the engine track is stable.

### Carried over, not yet scheduled

| Task | Where it goes |
|---|---|
| RM-077 — Complexity check, secret scan and dependency audit as examples in the template `checks.sh` | With the first project that lacks them; the readiness checklist reports the gap |
| RM-078 — Verify the prices in `factory/config.json` against the published price list | Before the first cost figures are relied on |
| RM-079 — A rule for narrowed acceptance criteria that a script can check | When the event log shows how often it happens |
| RM-080 — CI parity: the spec-writer checks the environment has what the spec pins, and the builder is told where CI differs (slower, another OS or runtime) | With the container (E6.2), built to match the project's CI; sooner if a real job blocks on it |
| RM-081 — SQL checklist for the security reviewer: schema-qualify every name in triggers and definer functions, pin `search_path` with `pg_temp` last, and test as the app role with shadowing temp tables | With the first project that has them, in that project's own rules; the agents stay project-neutral |
| RM-082 — Copy the route label from the issue to the PR | Only if a project's GitHub merge rule reads PR labels. The engine's own rule reads the issue (E3.1) |
| RM-083 — Remove a merged job's worktree in the background | If it still holds up `factory run` on Linux; it took minutes on Windows |

Three items from the 23 Nov run need no work:

- **Hand merges are detected.** `factory run` asks `job queue` at the start of every run and between jobs, and that moves a job whose PR was merged by hand to `merged`.
- **A machine-readable "label only" line from the approver.** The always-stop rule is now checked by a script, and each event-log row records the rule that fired (E3.1).
- **Porting Binley's later factory changes back.** Checked on 24 Nov: since the harvest, Binley's factory files changed once, for a rule that belongs to that project.

---

## Sources consolidated

- `reference/build-plan.md` v6.4 on main: the engine table and the evidence track. Kept.
- Build plan v6.5 (PR #42): the release sequence and the backlog. Kept, with its status column refreshed to main and R1.7 to R1.9 added.
- `docs/roadmap/deployable-roadmap.md`, `feature-list-by-phase.md` and `agent-roster.md`, and the two Gemini plans: archived under `docs/archive/roadmap-proposals-2026-11-25/`. Their unique content is in the mapping above.
- `docs/roadmap/llm-provider-integration.md`: moved to `reference/` as a spec.
- The two review documents on main: archived with the proposals.

## Non-goals

- Steering a run while it is in progress. Feedback goes in between rounds.
- Other models for the builder or the reviewers, for now. Claude is the only engine until the provider layer (R5.3). Before then only council seats use other vendors.
- A merge queue, a webhook server, a mobile app.
- The Claude Security GitHub Action in any repository, or any security scan as a required GitHub status check. The advisory scan (RM-085) runs inside the factory.
- Parallel builders inside one spec, Prometheus metrics, microVM isolation. Each waits for evidence that it is needed.

## Open questions

1. What exactly does Hermes write to the drop folder, and how does it start `factory run` on a schedule? Both need a look at the Hermes setup, which this plan was written without.
2. Does the first real project have a deploy that can be rolled back (F6)?
3. Do the model subscription's terms allow unattended runs? The documentation read for this plan does not say. FullAuto mode depends on the answer.
4. Does the CLI's cost cap apply on a subscription login? Until that is known, the engine keeps its own cap computed from the run's usage.
5. Can the Claude Security plugin run headless in a job container on the operator's subscription login, and what does one scan of a typical diff cost in time and tokens? The documentation says the plugin's scans in a session use the plan, and that the GitHub Action cannot sign in with a plan. Neither has been measured here. The trial answers it.

## What only the operator can do

- Create the private factory home repo.
- Create a fine-grained GitHub token per project (contents, pull requests, issues, and actions read and write to see and re-run CI that never started; no workflow scope, no admin), the model login token for the container, and the key for the council's models.
- Label the first few low-risk issues on the first real project.

## Version history

- v6.11 (proposed 2026-12-01) — adds RM-085, an advisory Claude Security plugin scan of each job's diff, as an E4 follow-on, with a non-goal against the GitHub Action and open question 5. No status promoted, no release reordered, no change to the merge rules or autonomy levels.
- v6.10 (2026-12-01) — adds the [Feature register](#feature-register): every feature has a permanent RM-NNN number, RM-001 to RM-083, with the old R, RA, E, A and F IDs kept as aliases for readers (the roadmap sync does not map them; the roadmap file and issue titles move to RM-NNN together, later). The backlog, engine and FullAuto tables, the RA slices, the F headings and the carried-over items now lead with their number. No status promoted, no release reordered.
- v6.9 (proposed 2026-11-29) — adds the product direction section and the Status and Evidence columns of the backlog; replaces the v6.8 roadmap management proposal with the roadmap autopilot (decision 11); records Docker Desktop as the runtime (decision 12), the tighten-only control model (decision 13) and Claude as the only engine for now (decision 14); moves this history out of the header. No status promoted, no release reordered.
- v6.8 (proposed 2026-11-29) — roadmap management, GitHub Projects and release-aligned adoption; no status promotion or release reordering.
- v6.7 (2026-11-28) — adds R3.2, project run profiles: per-project schedule, test, PR and merge policy.
- v6.6 (2026-11-25) — the one roadmap. F9 to F11 (model router, kanban job view, plugin distribution) are added from the model-router branch. It consolidates the v6.5 release sequence, the deployable-roadmap phases, the agent roster, the feature list, the provider spec and the two Gemini plans; their decisions are in [Roadmap decisions](#roadmap-decisions) and the old files are archived under `docs/archive/roadmap-proposals-2026-11-25/`.
- v6.5 (2026-11-25) — six evidence-gated releases; assurance, isolation, scale and delivery engineering prioritised.
- v6.4 (2026-11-24) — adds four engine tasks from Binley's 24 Nov run (E2.5, E2.6, E3.5, E5.5).
- v6.3 (2026-11-24) adds FullAuto mode: an option the operator selects for a job, a run or a project, under which no job waits for a person, inside a policy the operator writes.
- v6.2 (2026-11-24) adds the lessons from Binley's second overnight run (23 Nov) to the engine track.
- v6.1 (2026-11-23) sets the operating model (a central factory, deployed as a container), puts the core engine first on a three-week timebox, and orders the features that follow. It was checked against thirteen comparable systems ([feature comparison](feature-comparison.md)).
- v5 closed Binley as the idea validation.
