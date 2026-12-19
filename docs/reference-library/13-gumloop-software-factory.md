# 13 Gumloop Engineering — Software Factory

Local reference-library notes only. Not in pull request #47. Not pushed from this review. Reviewed 25 November 2026 (Europe/London).

## Source

- **Title:** Software Factory. Tagline on the page: "Agents that autonomously find, fix, and prove product improvements."
- **Publisher:** Gumloop Engineering. The origin story names CTO **Rahul Behal**. No separate byline date was printed on the page.
- **URL:** https://www.gumloop.com/engineering/software-factory
- **Fetched:** 25 November 2026 (Europe/London) from the public HTML (`<article>` extract). No account, subscription, or interaction was used. A plain WebFetch of the URL returned only a short stub; the full article was taken from the HTML.
- **Figures:** labelled "as of October 28, 2026." The Factory "started merging its first PRs on September 14." Some chart captions are marked **"conceptual, not production telemetry"** — those are not treated as measurements.
- **Added:** 25 November 2026.

**Review date:** 25 November 2026 (Europe/London)

**Tags:** Phase 2 (E1.6 first real line of work; checks and proof); Phase 3 (engineer reviews and merges; evidence on the PR); Phase 4 (F3 skills and remembered judgment; F4/F6 telemetry-triggered jobs; provider-agnostic worker). Roster: "Gumloop worker" is an orchestrator, not the coding model. **Human merge is mandatory in their design.**

**Scores:** Relevance H (closest operational narrative in this batch). Actionability H for process; L for adopting Gumloop as a product. Novelty M–H (clear published merge rule plus line-owner model and measured skill hygiene).

**Dedupe:** Reinforces Holmes (proof, gates), Chase (write down judgment), Itamar (factory is the product), and entry 04. Distinct because they **explicitly never self-merge**, which contradicts Rafal's automerge path and the 0xcodez/Tan quote.

**Comparison to the current plan:** `deployable-roadmap.md` already has a plan gate, checks, a first real job, fresh-context review, and later telemetry. `agent-roster.md` already keeps the GitHub token on a script, not a model, and makes the operator the only merger. `llm-provider-integration.md` already treats the coding CLI as a swappable harness. Gumloop is a close story of those same choices, not a reason to change the spine.

## Summary

Gumloop's internal factory, in our own words and ordered by what matters to HSF:

- **The factory never merges.** Every PR it opens is reviewed and merged by an engineer; they state this as a rule. It matches HSF's operator-merges rule, and it sets Gumloop apart from entries 09 and 12.
- **Every PR carries proof**, usually a test that fails before the change and passes after.
- **Written-down judgement pays off.** Decisions people make in chat are recorded as skills and reused. They report 94 skills in five weeks, and the share of PRs merged without a human edit rising from 57% to 89% as skills built up. Cutting AGENTS.md by 44% came with a 20% fall in median agent run cost (their association, not a controlled test).
- **Work is split into lines, each owned by a person** (for example latency, slow APIs, platform, QA). A schedule, a telemetry signal or a message opens a ticket; a Gumloop workflow plays manager and hands the ticket to a coding agent (Cursor or Devin now; they plan to add others).
- **Start with one process you already repeat**, write it down, make it a line, then delegate it.

Their other figures are self-reported and not audited: 571 agent PRs in six weeks; 83% of closed agent PRs with no human code change (335 untouched plus 128 fixed by a review bot, out of 556); 90% of finished jobs ending in a merged PR; about 2.5 times more PRs a week per line owner; agent start time at P99 down from 24.9 s to 4.5 s; and fixes to a few expensive queries that they say cut daily database query CPU by about 40%.

## What applies (review bar)

| Bar | Mapping (proposals only) |
|---|---|
| **Direct match** | Operator merges; PR evidence pack; skills / AGENTS.md hygiene; orchestrator is not the model; coding agent should be swappable (LLM spec); telemetry as a later intake source (F4/F6); E1.6 as the first "line." |
| **Incorporate** | Keep "the factory never merges its own work" as a stated rule. Remember judgment calls via a curator PR (with Chase, F3) rather than informal chat. Treat AGENTS.md bloat as a cost issue. Start with one repeated, verifiable process (already E1.6). |
| **Inspiration** | Named human line owners; Linear/Slack as the ticketing/chat layer (only if the operator chooses those tools). Their published percentages as a comparison, not a target. |
| **Do not incorporate** | Rebuilding the factory on Gumloop, Linear, or Devin as required products. Auto-merge. Treating conceptual charts or unaudited vendor metrics as facts. |
