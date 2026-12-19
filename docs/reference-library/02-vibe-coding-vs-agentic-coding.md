# 02 Grace Ableidinger — Vibe Coding vs. Agentic Coding

Local reference-library notes only. Not pushed to GitHub.

## Source

- **Title:** Vibe Coding vs. Agentic Coding: Which Should You Use?
- **Speaker:** Grace Ableidinger, IBM Technology ([@IBMTechnology](https://www.youtube.com/@IBMTechnology))
- **Published:** 23 November 2026; about 8.5 minutes
- **URL:** https://www.youtube.com/watch?v=h4tHDFCPmQE
- **Added to this library:** 25 November 2026 (Europe/London). Summarised in our own words from the video and its captions; see the video for the speaker's wording.

## Summary

Ableidinger contrasts two ways of coding with AI. **Vibe coding** is a fast prompt, generate, iterate loop. It suits prototypes, experiments and demos, but the code often goes unread, so it can reach production with duplicated functions, messy files and roundabout fixes. **Agentic coding** uses the agent as a tool alongside a developer: understand the code, plan, execute, test, validate, with the most human judgement at the first and last steps. Large tasks can be split across subagents that each have narrow permissions (a test runner needs no GitHub access) and hand back short summaries. A model's attention is limited, so focused context beats dumping everything in. The more an agent can do, the more control it needs: tests, human sign-off on irreversible or costly actions, observability, rollback and guardrails. The real question is how much structure and autonomy a task needs, and the developer should stay able to explain the code.

## Key points mapped to HyperSoftwareFactory

Repo state used for the mapping, from the 25 November 2026 read-only review: main tip [`72a982c`](https://github.com/harry738/HyperSoftwareFactory/commit/72a982c7c9103b5f53a85f22db0c5de6000c6c8f), build plan **v6.4**, fail-closed merge default still open as [#26](https://github.com/harry738/HyperSoftwareFactory/issues/26), F4 market research planned and not built.

### 1. Vibe coding is for speed and prototypes, not unreviewed production

**Factory status: partial.** The factory's default path is already the opposite of unreviewed vibe coding: labelled issues go through intake, a spec, a build, a gate and reviewers, then a PR. A vendored `prototype` skill exists for throwaway builds that answer a design question. There is no feature-flag or sandbox rule that keeps rough spikes out of production modules, and the template `factory/checks.sh` still has no project checks. This lines up with the earlier Horthy finding that prototypes are only partly separated from production.

### 2. Agentic work is understand → plan → execute → test → validate, with humans at both ends

**Factory status: partial (design done, not proven on a real project).** This is the factory's intended loop: a script owns orchestration; specialist agents write and review; every supervised job stops for the operator. E1.1–E1.5 and most of E2–E6 are built and stand-in tested. **E1.6** (first real-project job) is still open, so the loop has not yet been proven on a live project. The empty template checks file also weakens the "test" and "validate" steps until a project fills them in.

### 3. Match the workflow to the risk of the task

The talk suggests a light loop for small fixes, renames or design trials, and an agentic loop with a person in charge for new production features, database or payment changes, and large refactors.

**Factory status: partial.** Routing already varies model and reviewers by risk (`low`/`medium`/`high`, `risk_paths`, `protected_paths`, `sensitive_paths`, surface reviewers for UI and security). High-stakes paths can be labelled `human-merge`. What is missing is an explicit written rule that vibe/prototype work stays off schemas, payment and security boundaries, and an AGENTS.md checklist of which files always need the operator's sign-off. That is still a suggested docs PR, not on main.

### 4. Give agents focused context; use scoped subagents

**Factory status: mostly done in the engine, with F4 still to follow the same rule.** Specialist stage agents, read-only reviewers, and a hook that blocks hand merges already exist. Agents are not meant to hold GitHub tokens; `factory run` owns GitHub calls. Planned F4 research stays in Hermes, outside the merge-path container, and Hermes is specified to hold no GitHub token. There is no first-class "context budget" rule in AGENTS.md or the build plan telling jobs what *not* to dump into a prompt. Worth adding when the checklist PR is written.

### 5. As agents gain reach, add testing, human sign-off, observability, rollback and guardrails

**Factory status: partial, with one P0 hole.** Guardrails and observability are largely present: budgets, always-stop paths, an event log (E2.3), worktrees and PRs (rollback is "don't merge" or revert), a no-hand-merge hook, and a container/network allowlist (E6, built but not yet run signed-in). Governance is intended to be supervised-by-default: the template sets `unattended_merge` to false. **[#26](https://github.com/harry738/HyperSoftwareFactory/issues/26) is still open:** `factory/bin/run` still uses `CONFIG.get("unattended_merge", True)`, so a missing key fails open. That contradicts this principle and should stay the first proposed PR. Testing is only as strong as each project's `checks.sh`.

### 6. Stay the person who can explain the code

**Factory status: partial.** Policy already keeps the operator as the only merger, FullAuto unbuilt, and every supervised job stopping for the operator. There is not yet an AGENTS.md / contributing checklist that says which decisions and files he must personally understand before merging, or a learnings file (plan F3) that compounds review lessons. That remains a cheap docs follow-up, after #26.

## Roadmap implications (proposals only; not a principles.md)

Do not add these to the repo until the operator says yes. Suggested order is unchanged: fix [#26](https://github.com/harry738/HyperSoftwareFactory/issues/26) first; then an AGENTS.md checklist (including risk-matched workflows, focused context, and files that need his sign-off); then anti-slop / complexity checks in the template `checks.sh`; then a docs-only F4 drop-folder contract. This video especially supports keeping prototypes out of production paths, scoping subagent permissions (no GitHub token for research or test runners), and treating human sign-off on costly actions as a hard gate.

Collated principles across all library videos will be written later in `principles.md`, once the remaining videos are in.
