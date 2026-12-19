# 03 Layered LLM guardrails on Apigee (Wely Lau)

Local reference-library notes only. Not pushed to GitHub.

## Source

- **Title:** Layered LLM guardrails on Apigee: Static rules, Model Armor and NeMo Guardrails
- **Author:** Wely Lau ([@welylau](https://discuss.google.dev/u/welylau)), with peer reviewers Christophe Lalevée and Tyler Ayers
- **Published:** 10 November 2026, 07:28 UTC (07:28 UK time, Europe/London). The Discourse post was later updated on 17 November 2026, 18:40 UTC (18:40 UK time).
- **URL:** https://discuss.google.dev/t/layered-llm-guardrails-on-apigee-static-rules-model-armor-and-nemo-guardrails/412532
- **Forum metadata:** Google Developer forums, Knowledge Hub; tags `apigee`, `googler-article`. Official markdown alternate: the same URL with `.md`.
- **Shared with the operator via:** [Google Cloud India on X](https://x.com/GoogleCloud_IN/status/2125431785269981256), posted 25 November 2026, 03:30 UTC (03:30 UK time). The post links the article and summarises it; the claims below are taken from the article itself, not from the post's shorter wording.
- **Also listed** (without replacing the article) on Google Cloud's "What's new" blog for 9–13 November, dated 19 November 2026: https://cloud.google.com/blog/topics/inside-google-cloud/whats-new-google-cloud
- **Demo repo** (the article calls it a reference implementation, not a drop-in production config): https://github.com/welylau/apigee-guardrails-demo
- **Walkthrough video** linked from the article: https://www.youtube.com/watch?v=qhOE0h_D9lM (not transcribed for these notes)
- **Added to this library:** 25 November 2026 (Europe/London)

**Important caveat:** the author says this is not an official Google product and not a one-size-fits-all blueprint. Treat the post as a **reference example** of a layered design, not a product recommendation to install Apigee, Model Armor or NeMo in the factory. Everything below is our own summary; see the article for the author's wording.

## Summary (our own words, ordered by what matters to HSF)

A Google Cloud demo of an LLM gateway with three stacked filters in front of a model: a static rule pass, a semantic safety service, and an LLM-judged business-rule pass. What we take from it for the factory:

- **Order checks by cost.** Run the cheap deterministic pass (regex, word lists: leaked keys, card numbers, known injection strings) before anything that calls a model. Blocked text then costs no tokens, and the slow judge only sees what survives. In the demo most attacks never reached the expensive layer.
- **Decide what happens when a check cannot run.** The demo lets its slowest layer pass traffic on a timeout and logs it; the author says a stricter setup can block instead. For HSF the answer is block (see the table below).
- **One filter is not enough.** Each of the three layers stopped at least one attack the others missed, for example a request for investment advice that only a business rule caught.
- **Look at the whole conversation, and at output as well as input.** Injections can be planted in earlier turns, and streamed output that has already gone cannot be taken back.
- **Guardrails are one part of the gateway.** Identity, rate and token limits, and logging matter as much. In the demo, a runaway-cost test got through every filter until an output-token cap was set.
- **Treat the published catch rates as an example, not a benchmark.** They come from the author's own small suite (88 attacks, 14 safe prompts, mapped to the [OWASP Top 10 for LLM Applications (2025)](https://genai.owasp.org/llm-top-10/) and the [OWASP API Security Top 10 (2023)](https://api-security.owasp.org/editions/2023/en/0x11-t10/)) against one configuration on 9 November 2026. A stricter setting began blocking some safe prompts. The suite has to be rerun on your own setup.

The products in the demo (Apigee, Model Armor, NeMo Guardrails) are the author's choices; the article says the last slot could call any HTTP guardrail.

## What applies to HyperSoftwareFactory

Do **not** read this as a proposal to put Apigee, Model Armor or NeMo into the factory engine. The article is a Google Cloud demo, not an official product, and the factory already has its own gateway: a scripted `factory run` loop, a network allowlist, and agents without GitHub tokens.

The **principles** map cleanly:

| Article principle | Factory state on main (`72a982c`, plan v6.4) | Proposal |
|---|---|---|
| Cheap static checks before an LLM sees untrusted text | F4/F8 already require a **tool-less summariser** before any acting agent sees external text. There is no documented static pre-filter (secrets, injection, PII) on the drop folder or on issue bodies | Add cheapest-first layers to the **F4 drop-folder contract** (and F8): static checks first, then the existing tool-less summariser, then a business rule that proposals are never auto-queued and that untrusted text is not treated as instructions |
| Semantic / prompt-injection checks | Not built. Planned research is official APIs plus a summariser | Optional later filter; not a reason to widen the E6 allowlist. Do not send drop-folder text to an acting builder |
| App-specific business rules | Always-stop paths, `human-merge`, and "a proposal is never queued automatically" already express policy | Keep those in scripts, not only in an LLM judge |
| Fail closed when a check cannot run | Issue **#26** still fails **open** on a missing `unattended_merge` key. The article's demo lets its last layer pass on a timeout, but allows blocking instead | Prefer fail-closed for merge and for untrusted intake: if a guardrail errors or times out, do not pass the text to an agent that can open issues or write code |
| OWASP LLM / API Top 10 as a test lens | Gemini plan mentioned OWASP packs; not in v6.4 as a factory suite | A small, factory-owned test list for untrusted intake (prompt injection, secrets, unbounded cost) is worth adding with the F4 contract. Do not cite the demo's 88/88 as the factory's target |
| Token budgets and observability | E2 budgets, event log, and a later `max` output/turn cap already exist | Keep these as first-class, alongside any new intake filters |
| Inspect every turn, not only the latest message | Relevant if F8 or a feedback loop concatenates comments | When building F8 or PR-comment feedback, scan the accumulated untrusted text |

This belongs in **Phase 4** of the local deployable plan, with the F4 drop-folder contract, and it also sharpens Phase 0 (#26 fail-closed). It is a proposal only.

`principles.md` is still deferred until the operator says the reference set is complete.
