# CONTEXT.md

What this product is and the rules it must keep. The short form of [README.md](README.md) and the [build plan](reference/build-plan.md); the build plan has the detail and the current status.

## What it is

A software factory. It takes a GitHub issue labelled `factory` through intake, spec, build, a deterministic gate, independent reviewers and an approver. Each issue becomes one PR, which is merged, sent back for changes, or handed to the operator.

The objective is one factory that takes signals (issues, bugs, requirements, market changes) to deployed, verified, monitored software across the operator's own projects, with the operator setting policy and not reviewing every change.

The user is the operator: the one person who sets policy and decides every job that stops.

## How it runs

- **Central, not per repo.** One factory serves every project. Nothing from the engine is copied into a project repo.
- **Claude Code is the current development engine; multi-lab CLI harnesses join in Phase 2.** Today every stage is one headless Claude Code run with its own agent definition. Phase 2 adds a thin CLI Harness Adapter (`claude`, `codex`, `gemini`) for cross-lab verification and a 3-lab shadow council on flat-rate subscriptions, Phase 3 adds `cursor-agent` overflow workers, and Phase 5 adds the paid multi-provider API layer.
- **The loop is a script.** `factory run` owns the control flow and starts one stage at a time.
- **Project config stays out of the project.** A project's `checks.sh`, `setup.sh` and path rules live in a private factory home, so the builder cannot change the checks or rules it is judged by.
- **The engine does every push and every GitHub call.** Agent stages run without the GitHub token.
- **Linux, then a container.** The engine is built on plain Linux and deployed as isolated containers on local Docker Desktop.
- **Own projects first, open-standard boundaries.** Built ruthlessly for one solo founder's own portfolio first (no multi-tenant SaaS), while keeping internal boundaries as clean, versioned contracts so HSF can become an open standard later.

## Hard rules

1. No unreviewed output: every PR is reviewed by at least one independent verifier.
2. Evidence over "PASS": a bare "PASS" counts as inconclusive.
3. A complexity increase above 50% on touched files blocks the PR for architecture review.
4. At most three review-fix rounds per job.
5. All secrets stay outside the sandbox.
6. Always-stop rules by label and path outrank everything, including the Dev council. A branch that fails the gate or touches a protected path does not merge in any mode.
7. Autonomy is earned per project, on measured jobs on a real project. In the default mode, `supervised`, every job stops for the operator until the Dev council has earned merge power. Only a person can select FullAuto mode or switch a project's roadmap autopilot on; no agent, and not the factory itself, can turn either on.
8. Enforce in scripts and platform settings, not in prompts.
9. Backpressure before forward pressure: checks, budgets and isolation land before anything that creates more work.
10. This repo is public. Nothing in it names a real project, a private repo or a local path.

The five-phase `RM-NNN` roadmap in the build plan governs delivery priority. Until a separately reviewed policy decision, rules 4 and 6 also bind FullAuto and council recommendations. The scripts enforce rules 1, 2 and 4 today. Rule 3 is a target and is not built.

## Core operating principles

First-class, script-enforced rules in the [v7.1 build plan](reference/build-plan.md#four-core-operating-principles) (targets, enforced in scripts and gates as each `RM-NNN` lands):

- **Zero Lost Work (`RM-109`):** Never discard code, research, branches or unmerged PRs; archive unmerged diffs/bundles before worktree cleanup and record every closed PR's disposition (ported, harvested or archived) with its commit SHA.
- **Structured Engineering Journal (`RM-110`, linked to `RM-068` / `#310`):** Record every run and daily summary deterministically under *What Worked / What Didn't Work / What To Do Better Next Time* to feed Kaizen and trace replay.
- **Mistake-to-Guardrail Ratchet (`RM-111`):** Every escaped bug, stuck run, CI surprise or review miss closes with a journal root cause, a mechanical/scripted guardrail and a permanent fail-then-pass regression test — backed by a per-job property/invariant ledger (coverage hash, stale-on-change, must-fail-once), a stale/missing-check gate and a prove-it step.
- **Continuous Plan-Aligned Self-Optimization (`RM-019`, `RM-063`, `RM-068`, `RM-099`):** Closed loop from Engineering Journal → Kaizen → isolated trace replay eval → operator-reviewed improvement PR → 14-day post-merge grading and roadmap alignment.

## Not building

- Steering a run while it is in progress. Feedback goes in between rounds.
- Unmanned production deploys from alerts — a production alert may only open a verified PR for operator review or invoke a rehearsed rollback (`RM-095`).
- A paid API / multi-provider gateway before Phase 5 (`RM-020`). Claude Code is the only engine in Phase 1; Phase 2 adds a thin CLI Harness Adapter (`RM-088`) for cross-lab verification across flat-rate subscriptions (`claude`, `codex`, `gemini`), and Phase 3 adds `cursor-agent` overflow (`RM-093`).
- Multi-tenant SaaS hosting, a merge queue, a webhook server, a mobile app.
- Unstructured parallel builders editing overlapping files inside one spec (Phase 3 uses contract-first parallel DAG workstreams with disjoint file ownership, `RM-092`), Prometheus metrics, microVM isolation. Each waits for evidence that it is needed.
