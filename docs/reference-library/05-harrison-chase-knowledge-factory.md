# 05 Harrison Chase — How to build a knowledge factory

Local reference-library notes only. Not in pull request #47. Not pushed from this review. Reviewed 25 November 2026 (Europe/London).

## Source

- **Title:** How to build a knowledge factory
- **Author:** Harrison Chase ([@hwchase17](https://x.com/hwchase17)), LangChain. Verified account.
- **Posted:** 21 November 2026, 16:40 UTC (16:40 UK time, Europe/London)
- **X post:** https://x.com/hwchase17/status/2124181216719151585
- **Linked X Article (full text used below):** https://x.com/i/article/2124180107669766144
- **Added to this library:** 25 November 2026 (Europe/London)
- **Ingestion:** tags, scores, dedupe, review date below. Nothing was posted, liked, or replied to on X.

**Review date:** 25 November 2026 (Europe/London)

**Tags:** Phase 4 (F3 learnings); Phase 1 (skills / AGENTS.md); agent roster (Research / F4 watcher vs a separate curator, not the builder); untrusted intake (F4/F8). Risk tiers: not a merge-policy change.

**Scores:** Relevance H. Actionability H (sharpens F3 without new official IDs). Novelty M (overlaps Horthy compound lessons / planned F3).

**Dedupe:** Complements entry 01 (Horthy learnings in-repo) and planned F3. Not a duplicate of 01. Later overlap with Gumloop "remember the judgment call" and Itamar's organizational knowledge (entries 13 and 11).

## Summary (our own words, ordered by what matters to HSF)

Chase's point is that agents at work fail less for lack of a better model than for lack of written-down know-how about how the organisation works. For the factory that turns into three rules:

- **The builder must not keep the knowledge store.** Agents doing tasks should only report a gap or an error they hit. A separate curator, run on a schedule, reads those reports and the run traces and updates the store; when every working agent edits it, it ends up contradicting itself. In HSF terms the curator opens a PR and the operator merges it.
- **Start from one repeated job, not a documentation drive.** Running the work shows what is missing; each fix makes the next run better.
- **Point at live data instead of copying it.** Write down how to reach a system of record, not a snapshot of fast-changing data. Slow-changing facts and step-by-step procedures (skills) are what belongs in the store.

He separates context (what one task is given) from knowledge (what can be reused across tasks), and leaves the storage format open: skills in a repo, a wiki or a graph all work. The LangChain examples describe the author's own internal setup, not a product we need.

## What applies to HyperSoftwareFactory (review bar)

| Bar | Mapping (proposals only; no new E/F numbers) |
|---|---|
| **Direct match** | Planned **F3** weekly learnings; skills already live in the repo; the event log is a trace source; the builder is already separated from reviewers; the operator merges. E1.6 (first real job) is the "one recurring workflow." |
| **Incorporate** | Give agents a structured way to **flag** missing or wrong knowledge. A **separate curator** (not the builder) periodically reads flags and the event log and opens a learnings or skills PR for the **operator** to merge. Do not let implementers write the knowledge store. Prefer access guidance over copying live data (relevant to Context7 / F4). |
| **Inspiration only** | LangSmith Context Hub, OKF, Slack/Notion as raw sources. Not a proposal to buy those products. |
| **Do not incorporate** | A curator that merges its own updates. |

`principles.md` is still deferred until the operator says the reference set is complete.
