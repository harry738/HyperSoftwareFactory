# 11 Itamar Friedman — Software Factory Engineer: Job Description

Local reference-library notes only. Not in pull request #47. Not pushed from this review. Reviewed 25 November 2026 (Europe/London).

## Source

- **Author:** Itamar Friedman ([@itamar_mar](https://x.com/itamar_mar)), CEO and co-founder of Qodo.
- **Posted:** 5 November 2026, 14:54 UTC (14:54 UK time, Europe/London)
- **X post:** https://x.com/itamar_mar/status/2118356299612033305
- **X Article used here:** "Software Factory Engineer: Job Description" — https://x.com/i/article/2118356086592971130
- **Also linked, not fully ingested:** a 26 October 2026 LinkedIn article "Path to L4: The Autonomous Software Factory." Claims in this note come from the X Article, not that LinkedIn piece.
- **Added:** 25 November 2026. Nothing was posted or replied to on X.

**Review date:** 25 November 2026 (Europe/London)

**Tags:** Agent roster (who owns architecture, knowledge, verification, policy, production feedback, economics); Phase 3 (independent verification — "The author should not self-approve"); Phase 1 (autonomy as executable policy, plan gate); Phase 4 (F3 knowledge, F6 production feedback, event-log / cost-per-accepted-change). Risk tiers already exist; L4 autonomy is **not** a near-term factory goal.

**Scores:** Relevance H. Actionability H (role framing for the roster and metrics). Novelty M (formalises rules we already have).

**Dedupe:** Overlaps Holmes (gates, verification), Chase / F3 (knowledge with provenance), Agent Baseline (policy as executable constraints), Gumloop (factory is the product). Complements the roster rather than replacing it.

## Summary

Friedman writes a job description for someone whose product is the factory itself: a system trusted to ship certain kinds of change alone, within limits, that hands work back to a person when risk or doubt goes beyond those limits. He calls that end state L4; for HSF it is a direction, not a claim.

What the role means for the factory, in our own words and HSF's order of priority:

- **Whoever wrote a change does not approve it.** Checks, tests, security and review sit apart from the author. This is already the factory's builder/reviewer/merger split.
- **Autonomy limits are policy the scripts enforce**, readable and changeable: what may go ahead alone, what needs a person, what is never allowed. HSF's risk tiers and always-stop paths are this.
- **Measure accepted work, not output.** Cost per merged change, defects that escape, time to fix, and how much human attention it took. A count of PRs is not success.
- **Knowledge has a source and an owner.** Conventions and skills are maintained deliberately, not appended by whichever agent is running (the same point as Chase's curator, entry 05).
- **The job continues after merge.** Incidents, monitoring and user reports come back as new work, and sometimes as knowledge updates (F6).
- **Routing and planning are designed, not ad hoc:** how work is sorted, planned, built, checked and landed.

The article also casts the role as advising leadership on risk appetite, and ends with a joking "bonus" list that is not a requirement. It is a role and a bar, not a toolchain pitch.

## Key learnings (short quotes)

> "The author should not self-approve."

> "output volume is not a success metric."

## What applies (review bar)

| Bar | Mapping (proposals only) |
|---|---|
| **Direct match** | Builder is not the merger; Security and Test/QA and the fresh-context reviewer are separate; risk policy is written (Always / Ask First / Never; low/med/high); F3 and F6 already point past merge; event log and budgets already planned. |
| **Incorporate** | Name cost per **accepted** change, escaped defects, and human burden in later dashboard tiles (output volume is not the goal). Treat knowledge as having an owner and a source, not just a file the builder appends. Keep escalation when uncertainty exceeds the delegated tier. |
| **Inspiration** | The Software Factory Engineer as a named job title for the operator plus the roster. The unread LinkedIn "Path to L4" article. |
| **Do not incorporate** | Treating L4 autonomy as a near-term goal. Letting the authoring agent approve its own work. Using volume of PRs as the success metric. |
