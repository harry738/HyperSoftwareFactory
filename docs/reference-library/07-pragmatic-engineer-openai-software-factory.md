# 07 Gergely Orosz — Inside OpenAI’s agentic software factory

Local reference-library notes only. Not in pull request #47. Not pushed from this review. Reviewed 25 November 2026 (Europe/London).

## Source

- **Title:** Inside OpenAI’s agentic software factory
- **Author:** Gergely Orosz, The Pragmatic Engineer, based on interviews with seven OpenAI engineering leaders (named in the article)
- **Published:** 15 September 2026. Marked **Paid**.
- **URL:** https://newsletter.pragmaticengineer.com/p/openai-software-factory
- **Added:** 25 November 2026 (Europe/London). No subscription or account interaction was used.

**Coverage limit:** A public fetch returned the introduction and **sections 1–3 in full**, plus the opening sentence of section 4, then stopped. Sections 4–7 (tooling practices, billion-user infra, API performance, how the job is changing) were **not available** in this pass and are not summarised here.

**Review date:** 25 November 2026 (Europe/London)

**Tags:** Phase 3 (review, PR load); Phase 4 (F6 deploy/rollback, telemetry, on-call); Phase 1–2 (risk classification, harness, long-running jobs). Risk tiers: high-risk gets stricter review; low-risk paths at OpenAI can auto-approve — **do not copy that default**. Roster: Release/Ops and Sevbot-like helpers must not execute mitigations unless the operator says so.

**Scores:** Relevance H. Actionability M (process lessons; not a drop-in architecture). Novelty M (production-feedback loop is the newest piece vs our plan).

**Dedupe:** Overlaps Holmes (merge risk, review bottleneck), Gumloop (telemetry-driven fixes, human merge), Agent Baseline / Sevbot (propose, don't execute). Not a duplicate.

## Summary (public portion only; our own words, ordered by what matters to HSF)

- **Helpers propose, people apply.** OpenAI's incident helper gathers context and lists possible mitigations but applies none until an engineer picks one; a performance helper triages alerts and suggests fixes. Unattended out-of-hours mitigation is described as an aim, not current practice. This is the closest match to the factory's Release/Ops rule.
- **A human approves before production; an agent handles the rollout after that.** Once a change is approved, a deploy agent watches it out and can build a dashboard for that change.
- **Changes are sorted by risk.** Some teams let an agent approve low-risk PRs. That is reported OpenAI practice and is **not** recommended here.
- **Review load is the bottleneck.** PR and CI volume per engineer has climbed steeply (one leader describes about ten times the load on some systems within roughly six months), and the article says review needs rethinking. We read that as a warning to plan for load, not as a reason to drop PRs.
- **Context only:** Codex spread across the company, non-engineers included, from about January 2026 without a mandate, and the internal tool is ahead of the public one.

## What applies (review bar)

| Bar | Mapping (proposals only) |
|---|---|
| **Direct match** | Operator merges; risk routing; event log / budgets; F6 planned after the operator promotes; Sevbot's "never execute unless told" matches Release/Ops and fail-closed reviewers in the LLM spec. |
| **Incorporate** | Keep a human in front of production promote (already the rule). Let a helper **propose** incident or perf fixes, never auto-apply (F6 / F4). Per-change proof and dashboards are Phase 4 telemetry inspiration. Plan for higher CI/review load once E1.6 works. |
| **Inspiration** | Long-running /goal threads; role-specific plugins; "per-change autonomous SRE" as a distant idea. |
| **Do not incorporate** | Auto-approve or auto-merge of "low-risk" PRs. Dropping pull requests. Copying OpenAI's unlimited-token, single-harness setup. Acting on the unread paid sections. |

Figures about adoption percentages and 10x load are OpenAI-via-Orosz, not independently re-measured.
