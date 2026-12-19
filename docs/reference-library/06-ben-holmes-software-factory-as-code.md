# 06 Ben Holmes — How to build a software factory you'll actually use

Local reference-library notes only. Not in pull request #47. Not pushed from this review. Reviewed 25 November 2026 (Europe/London).

## Source

- **Title:** How to build a software factory you'll actually use
- **Author:** Ben Holmes ([@BHolmesDev](https://x.com/BHolmesDev)), "The Whiteboard Guy and Factory Foreman" at Warp. Verified account.
- **Posted:** 24 November 2026, 22:11 UTC (22:11 UK time, Europe/London)
- **X post:** https://x.com/BHolmesDev/status/2125351601431089418
- **X Article:** https://x.com/i/article/2125313266192887808
- **Same article on the Warp blog:** https://www.warp.dev/blog/program-software-factory-as-code (24 November 2026). Claims below are taken from the article text (X Article and blog agree).
- **Also linked:** https://www.warp.dev/merge-risk (merge-risk skill; not separately audited here)
- **Added:** 25 November 2026 (Europe/London). Nothing was posted or replied to on X.

**Review date:** 25 November 2026 (Europe/London)

**Tags:** Phase 1 (triage, specs, plan-approval gate, structured workflow as code); Phase 2 (checks, verification); Phase 3 (PR evidence, merge-risk headings, fresh-context review); risk tiers (Impact / Rollback cost alongside existing low/medium/high). Agent roster: foreman vs builder sandboxes (orchestrator script vs builder; do not give the builder the merge token).

**Scores:** Relevance H. Actionability H. Novelty M (reinforces already-planned gates and the PR evidence pack).

**Dedupe:** Overlaps entry 04 (Cursor artefacts, Spec Kit, review bottleneck), the Gemini/deployable plan (triage, specs, plan gate), and later Gumloop (proof on the PR, human merges). Not a duplicate; this is the clearest "factory as code + human gates + verification + merge risk" write-up in the set.

## Summary (our own words, ordered by what matters to HSF)

Holmes's warning is that a bare backlog-to-PR loop produces a stream of PRs nobody trusts or reads. What he says fixes it, grouped by the factory's stages:

- **Before the build: a human decides.** Triage and a written spec come before the implementing agent runs, so product choices are made with a person rather than guessed by the builder. Specs can live in the repo.
- **During the build: the workflow is code.** Stages, their inputs and outputs, and which worker runs each are declared in a file (YAML in his case). The worker at the front door is separate from the one that writes code, each with its own sandbox and context.
- **Before the PR: the author proves it works.** The agent checks its own change in a real environment and attaches screenshots or recordings, so a reviewer never has to pull an untested branch.
- **On the PR: state the merge risk.** A short scored section (fit with the request, impact, how it was verified, cost of rollback, how a failure would be noticed), with the builder asked to reduce the risk before opening the PR.

The article doubles as a pitch for Warp's own product and course. Its YAML format and cost-per-issue figure are the author's examples, not factory requirements.

## What applies (review bar)

| Bar | Mapping (proposals only) |
|---|---|
| **Direct match** | Scripted stages already planned; triage / questionnaire / plan gate (Phase 1); separate reviewer (Phase 3); PR artefact pack already proposed; risk routing already exists. |
| **Incorporate** | Commit specs on a branch before implementation when the request is ambiguous (Phase 1). Attach fail-then-pass tests and, for UI work, screenshots or browser notes (Phase 3; already a market-scan proposal). Put Impact and Rollback cost headings on PRs, especially Tier 2/3. Keep verification instructions as a project skill, not a Warp dependency. |
| **Inspiration** | YAML blueprint visualizer; Warp merge-risk skill download; computer-use in a vendor VM. E6 and project checks already cover isolation and tests. |
| **Do not incorporate** | Replacing `factory run` with Warp Factories. Auto-merge. A TypeScript-only factory toolchain. |

The 39–12s media in the article were not treated as a separate transcript; the full article text was used.
