# Software Factory — Build Plan

**Version:** v7.1 (2026-12-07) — embeds the **Four Core Operating Principles** (Zero Lost Work `RM-109`, Structured Engineering Journal `RM-110`, Mistake-to-Guardrail Ratchet & Property Ledger `RM-111`, and Continuous Plan-Aligned Self-Optimization via `RM-019`/`RM-063`/`RM-068`/`RM-099`) as first-class, script-enforced rules; harvests PR `#179` (per-job property ledger with coverage hash, stale-on-change and must-fail-once, stale/missing-check gate, and prove-it step from [DeadInternetStudios/100x-engineer-skill](https://github.com/DeadInternetStudios/100x-engineer-skill) into `RM-111`) and PR `#219` (Tomasz Tunguz / Dan Shiebler [debrief](https://tomtunguz.com/dan-shiebler-office-hours-debrief/) borrows: PRD as instrument of refusal, intake refusal, production alert as second net without unmanned production deploys, dependency interrogation); backfills `RM-101`–`RM-107` into the Feature Register (`RM-001`–`RM-111` complete, permanent IDs only); and records PR `#237` (`sprint/weekend`) merged to `main` alongside the active Stage A/B/C execution sequence. Builds on v7.0 (2026-12-02) 5-phase `RM-NNN` 100x roadmap (Option C solo-founder portfolio focus with versioned open-standard contracts; 5-subscription / 4-lab zero-API-spend architecture; `RM-087` Zero-Credential Authenticating Egress Proxy; `RM-094` Localhost Interactive Operator Console). No implemented status promoted without new evidence. Earlier versions: [Version history](#version-history).

This repo is public. Nothing here names a real project, a private repo or a local path; those live in the factory's private home (`$FACTORY_HOME`, see below).

---

## Objective

One factory that takes signals (issues, bugs, requirements, incidents, market changes) to deployed, verified, monitored software across the operator's own portfolio of projects, with the operator setting direction and policy rather than reviewing every line of code.

## Product direction

The rest of this file is the delivery roadmap. This section is the product roadmap: the offering, the strategic path, the vision and who it is for. It changes by a reviewed PR, like the rest of the file.

**Strategic path (Option C — Solo Founder First, Open Standard by Contract).** HSF is built ruthlessly for **one solo founder operating their own portfolio first** — zero multi-tenant hosting, zero enterprise RBAC bloat, zero hosted SaaS control plane. At the same time, every internal boundary is designed and maintained as a **clean, versioned contract** so HSF can be packaged and adopted as an open standard later without rewriting the core:

1. **CLI Harness Contract (`RM-088`):** uniform invocation, structured event stream, session resume, usage/quota reporting and exit taxonomy across headless coding CLIs (`claude`, `codex`, `gemini`, `cursor-agent`).
2. **Launcher Socket Protocol (`RM-005`):** versioned Unix-socket protocol between `control` and `launcher`; callers name only project, job and role while `launcher` enforces image, mounts, network, user and limits.
3. **Policy Schema (`RM-002`, `RM-007`, `RM-015`):** central tighten-only limits in `$FACTORY_HOME/config.json` plus per-project run profiles (`schedule`, `tests`, `pr`, `merge`), `sensitive_paths`, `risk_paths` and `policy.md`.
4. **Signed Evidence Bundle Manifest (`RM-091`):** versioned, hash-chained, commit-bound JSON manifest (`evidence-bundle.json`) uniting spec criteria, deterministic gate logs, unseen holdout/mutation/preview proofs, cross-lab verdicts and advisory security records against a pinned candidate SHA.
5. **Pluggable Assurance Packs (`RM-100`):** composable, project-neutral verification modules (Web/Playwright, API contract, SQL/RLS, accessibility, domain checks) loaded per project without hard-coding project specifics into the engine.

**Offering.** HSF is a private, self-hosted software factory that plans, builds, verifies, deploys and monitors each of the operator's projects inside a control framework the operator sets, running on the operator's own machine.

1. **A self-maintaining roadmap per project.** Status and evidence come from facts (GitHub, CI, job records); new signals are triaged, ranked and sliced into issues inside explicit caps.
2. **Proof-carrying, cross-lab delivery.** Deterministic gates, unseen holdouts, mutation checks, ephemeral previews and cross-lab reviewers leave commit-bound signed evidence on every PR. No lab grades its own homework.
3. **A zero-trust local environment.** Every untrusted stage executes in an isolated container on local Docker Desktop with egress allowlists and minimal or zero credentials inside job containers; execution and secrets stay on the operator's machine (only pushed git branches go to GitHub, and stage prompts/diffs go to allowlisted model providers).
4. **Tighten-only governance.** Central limits apply to every project; a project can tighten them, never loosen them. The operator sets direction and ceilings, and the factory stops itself when metrics degrade.

**Lead claim.** Autonomy under control: rigorous planning, cross-lab proof-carrying verification, and deterministic governance.

**Qualities, in order.** Secure and accurate are never traded away. Automated is the default way of working. Fast is what improves inside those limits.

**Vision.** One person operates a portfolio of software products the way a company runs engineering, QA and SRE teams — at near-zero incremental API spend by harnessing existing flat-rate multi-lab subscriptions — while keeping every decision auditable, reversible and bounded by code.

- **Who it is for.** The operator first: one person running multiple products. The repo is public (`factory/`, `.claude/agents/` and `.claude/skills/factory/` under GPLv3; the rest under MIT) so others can inspect, fork and self-host it. No community support, hosted service or multi-tenant deployment is promised; open packaging and Assurance Packs land in Phase 5 (`RM-100`).
- **Project-neutral.** The engine and this roadmap never contain a project's specifics. Each project's rules, weights, paths, checks and imports live in its own private config under `$FACTORY_HOME`.
- **How success is measured.** The North Star in [Measurement and policy decisions](#measurement-and-policy-decisions).
- **What is not pursued.** [Non-goals](#non-goals) and the rejected items in [Roadmap decisions](#roadmap-decisions).
- **Comparable systems.** [competitors.md](competitors.md) and [feature-comparison.md](feature-comparison.md), reviewed each quarter. Any feature adopted from elsewhere enters this roadmap only as an `RM-NNN` row.

---

## Four Core Operating Principles

Adopted in v7.1 as first-class, **script-enforced** operating rules (enforced in engine scripts, hooks, schemas and gates rather than prompts, per [CONTEXT.md](../CONTEXT.md) Hard Rule 8):

1. **Zero Lost Work (`RM-109`):** Never discard code, research, branches or unmerged PRs. Before cleaning up any job worktree, clone or branch, the engine archives unmerged diffs or git bundles with job metadata; every closed PR is explicitly recorded as **ported**, **harvested** or **archived** with its commit SHA (see Issue `#334`).
2. **Structured Engineering Journal (`RM-110`, linked to `RM-068` / Issue `#310`):** Record every run and daily summary deterministically under three headings — **What Worked / What Didn't Work / What To Do Better Next Time** — giving Kaizen (`RM-019`, `RM-068`) and trace replay (`RM-099`) structured, queryable inputs without model calls.
3. **Mistake-to-Guardrail Ratchet (`RM-111`, harvesting PR `#179`):** Every escaped bug, stuck run, CI surprise or review miss closes with three mandatory artifacts: (a) journal root cause, (b) mechanical/scripted prevention (hook, gate, schema or rule), and (c) a permanent fail-then-pass regression test. Incorporates PR `#179`'s verification invariants: a per-job **property/invariant ledger** (each check row hashes the code it covers, goes stale when that code changes, and must-fail-once before it counts), a **stale/missing-check gate** (advisory first, deterministic in `checks.sh` later; no job marked done while a ledger check is missing or stale), and a **prove-it step** (run the smallest check that could disprove a done claim and record it as evidence).
4. **Continuous Plan-Aligned Self-Optimization (`RM-019`, `RM-063`, `RM-068`, `RM-099`):** A closed improvement loop from **Structured Engineering Journal (`RM-110`) → Kaizen (`RM-019` / `RM-068` / `#310`) → isolated trace replay evaluation (`RM-099`) → operator-reviewed improvement PR → 14-day post-merge grading (`RM-063`) & roadmap alignment (`RM-023` / `RM-097`)**. Trusted policy and grading controls stay outside candidate workspaces so the factory can never weaken its own bar.

---

## 100× strategic master plan — Crawl, Walk, Run

*Strategic direction recorded 2026-12-02. This is a long-horizon proposal, not a new execution queue or a revision to the five-phase delivery sequence below. The immediate demonstration and Phase 1 exit criteria remain unchanged.*

**Mission:** Build a continuously improving, AI-native engineering company capable of transforming human ambition into secure, reliable, usable software at unprecedented scale, with minimal routine human intervention and without compromising accountability.

The factory is the production engine; the longer-term company combines product management, enterprise and solution architecture, engineering, independent quality engineering, cybersecurity and risk, platform engineering and SRE, engineering economics, and research/continuous improvement. These are responsibilities, not a requirement to build eight agent departments immediately. The human retains strategic direction, investment and risk authority.

### Strategic horizons

| Horizon | Indicative planning window (not a commitment) | Capability and evidence |
|---|---|---|
| Crawl — build the factory | 0–3 months | Phases 1–2 foundations: secure isolated execution, supervised self-development, a fictional application pilot, independent tests and review, instrumentation and manually approved improvements. Advance on the existing live-proof and assurance criteria, not the calendar. |
| Walk — build the engineering company | 3–12 months | Phases 3–5 capabilities as earned: contract-first parallel workstreams, portfolio Mission Control, specialist functions, shared versioned context, reusable integrations, staging and recovery, customer discovery and replay-based improvement. Demonstrate multi-project reliability and lower human effort without increased defect escape. |
| Run — build the autonomous enterprise | 12–36+ months | Beyond the present delivery commitments: proactively surface product opportunities, recommend business cases and investment, create and operate products under explicit human objectives and financial ceilings. Extend routine autonomy only when project-specific evidence and policy permit it. |

The ambition is 100× independently verified useful outcomes per operator hour, not 100× code, tokens, agents or PRs. It is not a demonstrated performance claim. Establish comparable task classes and baselines first; report operator minutes, acceptance coverage, escaped defects, rework, cost including quota and compute, cycle time and recovery. Never count unverified work as delivered or trade security/quality for throughput. Continue to use the existing cost-adjusted North Star and evidence thresholds in [Measurement and policy decisions](#measurement-and-policy-decisions).

### Craftsmanship before scale

Treat the factory as a Michelin-quality kitchen, not a mass producer of AI slop. Source requirements, documentation and dependencies with provenance; design for maintainability; implement only what is necessary; verify the result independently against actual user journeys, acceptance criteria and risk-appropriate security, accessibility and performance checks. A passing test suite alone is insufficient. Preserve original criteria, reject hollow tests and unnecessary complexity, and record explicit exceptions instead of silently narrowing scope. The existing policy and planned spec contract, holdouts, mutation testing, preview verification and assurance packs (RM-010, RM-011, RM-070, RM-089–RM-091, RM-100) are the delivery mechanisms.

### Self-development and the learning loop

Use a last-known-good, independently controlled HSF instance to develop candidate versions of HSF itself, then use a separate fictional application pilot to validate project-neutral behaviour. Start with scoped low-risk jobs. Keep the trusted runtime, policy, checks and credentials outside the candidate workspace. Changes to trusted controls require independent evidence, explicit operator review, a versioned promotion and a tested recovery path; a candidate cannot certify or promote itself. Demonstrator results do not replace the real-project autonomy evidence gates.

Direction → execution → independent assurance → delivery/operational telemetry → Kaizen proposal → replay/evaluation → authorised improvement → execution.

During Crawl, capture existing event/usage logs, failed checks, reviewer disagreement, operator edits, scope drift, rework, costs and escapes; use manual analysis and reviewed follow-up proposals. In Walk, trial bounded improvement automation in shadow or isolated replays. In Run, permit low-risk improvements only within earned authority. A separate trusted policy layer prevents the factory from changing its own grading criteria, suppressing failures or weakening governance. Map later automation to RM-018, RM-019, RM-065, RM-068, RM-098 and RM-099. No new automation is authorised here.

### Open-source adoption and architectural intelligence

Build the differentiating trusted execution and assurance core; adopt or adapt mature capabilities elsewhere. Before a major implementation, compare upstream architecture, operational experience and failure modes; prefer supported APIs, versioned contracts or small vendored components over a large fork. Document alternatives, licence obligations, supply-chain provenance, compatibility, least privilege, egress, maintenance costs, rollback and exit criteria in a reviewed ADR. Pin reviewed versions and test in isolation. Do not treat popularity or documentation as proof.

| Candidate / reference | What to investigate or borrow | Existing roadmap connection |
|---|---|---|
| [How to Build a Software Factory](https://tomtunguz.com/dan-shiebler-office-hours-debrief/) (Tomasz Tunguz, 3 Dec 2026; debrief of a Theory Office Hours talk with Dan Shiebler of Artemis Security, [video](https://www.youtube.com/watch?v=HIijC4kIzLY)) | PRD as an instrument of refusal; intake that can say no (the operator owns it; nothing auto-queues); a production alert as a second net (verified PR or rehearsed rollback only); dependency interrogation before approval. Throughput figures are author-reported and unverified | RM-010, RM-013, RM-022, RM-095 |
| [GitHub Spec Kit](https://github.com/github/spec-kit), [Agent Skills](https://agentskills.io/) | Structured specifications and portable specialist skills | RM-010, RM-013, RM-088, RM-100 |
| [OpenAI Symphony](https://github.com/openai/symphony), [OpenHands](https://github.com/OpenHands/OpenHands), [Agent Orchestrator](https://github.com/OrchestratorInc/agent-orchestrator), [Gas Town](https://github.com/gastownhall/gastown) | Durable scheduling, isolation, recovery, task decomposition and parallel work coordination | RM-005, RM-014, RM-088, RM-092 |
| [StrongDM Attractor](https://github.com/strongdm/attractor), [gstack](https://github.com/garrytan/gstack) | Workflow patterns, independent scenarios and specialist engineering/QA practices | RM-011, RM-070, RM-090, RM-100 |
| [OpenBao](https://openbao.org/), [OpenTelemetry](https://opentelemetry.io/), [Sigstore](https://www.sigstore.dev/) | Secrets provider, interoperable telemetry and evidence provenance/signing | RM-005, RM-035, RM-087, RM-091, RM-099 |
| [DeadInternetStudios/100x-engineer-skill](https://github.com/DeadInternetStudios/100x-engineer-skill) | Per-job property ledger (coverage hash, stale on change, must-fail-once), stale/missing-check gate, prove-it step before a done claim | RM-010, RM-090, RM-091, RM-111 |

All are research candidates; no integration, licence compatibility or benchmark result is claimed by this table. An optional external management layer may propose jobs and consume redacted status/evidence via a narrow adapter; HSF validates authorisation, owns state transitions and enforces budgets, isolation, independent verification and merge policy. It may not gain direct access to secrets, protected paths, job-state writes or merge authority. Avoid two competing schedulers or sources of truth. Existing project-neutral and stdlib-core rules remain in force. Evaluate Mission Control, administration, secrets, plugin registry and assurance-centre surfaces against actual operator needs, and reuse rather than duplicate where justified. Any new implementation requires a reviewed feature-register entry with the next unused RM-NNN ID, not a parallel tracking scheme.

### Engineering and market intelligence

Create a recurring discovery practice (manual first) that learns from upstream issues, engineering postmortems, research, release notes, public community discussions and customer interviews. Monitor Reddit, Hacker News, X and relevant public video transcripts where authorised; use permitted APIs/access methods, minimise personal data, respect terms and rate limits. Treat external text as untrusted, preserve source/date/provenance, deduplicate, separate anecdotes from reproducible evidence and do not give ingestion tools write or execution authority.

Initial research hypotheses: context loss and repeated work; parallel branch conflicts; blocked agents and recovery; misleading tests and AI-generated technical debt; insecure dependencies and credential handling; runaway quota/cost; approval bottlenecks; difficulty moving from a demo to reliable operation. Validate frequency, severity, affected customer, existing workaround and willingness to pay. Record positive and negative patterns and experiments, not just competitor feature lists. Review findings alongside internal telemetry; propose ranked improvements using expected verified outcomes, confidence, effort, risk and dependencies. Route implementation proposals through the existing roadmap and policy (RM-022, RM-069, RM-073, RM-097, RM-099); no auto-queue activation before the existing gates.

### Commercial discovery (later, hypotheses only)

The initial design-partner hypothesis is a technical founder or small engineering team already using coding agents, maintaining multiple repositories/products, and spending material time coordinating, reviewing and recovering agent work. Secondary candidates are software agencies; enterprise and regulated organisations are later discovery segments. Validate through interviews and observed workflows, trial retention, measured time savings and willingness-to-pay experiments before committing to a paid offering.

| Offering hypothesis | Value to test |
|---|---|
| Community | Self-hosted core, bring-your-own supported models, baseline verification and local operation |
| Professional | Portfolio coordination, advanced analytics and assurance packs, supported integrations and optional managed operations |
| Enterprise (later) | Organisational access controls, private deployment options, governance reporting and support |

No prices, paid features, hosted service, licence changes or enterprise commitments are approved here. Preserve existing open-source licences and core safety controls; do not make basic verification a paid-only feature. Keep commercially sensitive discovery records private. Revisit after the supervised factory is proven; any change to the current non-goals needs separate review.

### Next strategic review

After the immediate demonstration, reconcile these horizons with the existing feature register, rank research spikes by evidence and leverage, select self-hosting and application experiments, baseline human effort and quality, and decide which reuse proposals merit an ADR. Preserve the current five-phase execution order, protected controls and autonomy gates until a reviewed decision changes them.

---

## 5-Phase Roadmap — authoritative sequence

This 5-phase sequence is the **single authoritative delivery spine** of v7.1. It replaces the six-release R1–R6 table and consolidates the separate E1–E6, A1–A8, F1–F11 and RA-1..RA-4 backlogs into one `RM-NNN` system (`RM-001`–`RM-111`). Old IDs remain permanently mapped in the [Feature register](#feature-register) for readers; no feature number is ever reused or renumbered.

| Phase | Name & focus | Key `RM-NNN` milestones | Exit criterion |
|---|---|---|---|
| **Phase 1** | **Zero-Trust Kernel & First Live Proof** — container isolation (`RM-005`, slices 1–9 merged, slice 10 open), Zero-Credential Authenticating Egress Proxy (`RM-087`, implemented & verified on Ubuntu AppArmor + Docker Desktop CI), onboarding wizard (`RM-086`), quota gate & policy revisions (`RM-101`, `RM-102`), versioning (`RM-108`), Zero-Lost-Work archival (`RM-109`), CI classification (`RM-003`), PR policy (`RM-007`), stop-the-line (`RM-008`), serial merge (`RM-009`), RA-1 dry-run (`RM-023`), first live proof (`RM-001` / `RM-032`) | `RM-001`–`RM-009`, `RM-023`, `RM-027`–`RM-043`, `RM-050`, `RM-052`–`RM-056`, `RM-086`, `RM-087`, `RM-101`, `RM-102`, `RM-108`, `RM-109` | Ten supervised real-project jobs complete end-to-end from isolated Docker containers, including a seeded gate failure, a `CHANGES` round, a policy escalation, a runaway-stage kill and restart recovery; isolation checks 1–7 pass (zero real credentials inside job containers); Windows legacy loop retired (`RM-056`). |
| **Phase 2** | **Multi-Lab Proof-Carrying Delivery** — thin CLI Harness Adapter (`claude`, `codex`, `gemini`) (`RM-088`), quota-aware router (`RM-074`), cross-lab verification & red-team gate (`RM-089`), spec contract (`RM-010`), unseen holdouts (`RM-070`), mutation & ephemeral preview checks (`RM-090`), advisory Claude Security scan (`RM-085`), Signed Evidence Bundles (`RM-091`), hash-bound approvals & test-drive (`RM-103`, `RM-104`), Structured Engineering Journal (`RM-110`), Mistake-to-Guardrail Ratchet & Property Ledger (`RM-111`: property ledger, stale/missing-check gate, prove-it step), 3-lab Shadow Dev Council (`RM-066`) | `RM-010`–`RM-013`, `RM-044`–`RM-048`, `RM-066`, `RM-070`, `RM-074`, `RM-085`, `RM-088`–`RM-091`, `RM-103`, `RM-104`, `RM-110`, `RM-111` | Every accepted PR carries a Signed Evidence Bundle binding candidate SHA to spec criteria, clean gate, unseen cross-lab holdouts and cross-lab reviews (`builder_lab != verifier_lab`) at $0 incremental API spend; shadow Dev Council logs verdicts independently against operator decisions over 20 measured jobs. |
| **Phase 3** | **Parallel Swarm, Multi-Project & Mission Control** — durable scheduler (`RM-014`), contract-first parallel DAG workstreams (`RM-092`), project run profiles (`RM-015`), Cursor CLI overflow pool (`RM-093`), second real project (`RM-072`), MCP allowlist quarantine (`RM-105`), localhost interactive operator console & job evidence drawer (`RM-094`, `RM-084`, `RM-075`, `RM-057`, `RM-107`) | `RM-014`, `RM-015`, `RM-049`, `RM-051`, `RM-057`, `RM-072`, `RM-075`, `RM-084`, `RM-092`–`RM-094`, `RM-105`, `RM-107` | Three concurrent jobs run cleanly across two real projects (including one contract-first parallel DAG split and Cursor overflow dispatch) with zero state corruption or budget-reservation violations; worker-loss recovery proved; localhost interactive triage/setup actions audited while tunnelled console stays read-only. |
| **Phase 4** | **Autonomous Delivery, SRE & Remote Copilot** — CI/CD staging/canary deploy & rehearsed automatic rollback (`RM-016`, `RM-071`, `RM-062`), autonomous incident-to-fix SRE loop (`RM-095`), Hermes on Telegram Operator Copilot & Watchdog (`RM-017`, `RM-067`), authenticated audited remote console actions (`RM-096`), Grok Bot market watch & alert intake via untrusted drop-folder (`RM-022`, `RM-069`, `RM-073`), external agent control-plane adapter (`RM-106`) | `RM-016`, `RM-017`, `RM-022`, `RM-062`, `RM-067`, `RM-069`, `RM-071`, `RM-073`, `RM-095`, `RM-096`, `RM-106` | One issue reaches a healthy staging/canary deploy with a rehearsed automatic rollback recorded; one seeded staging incident triggers an isolated reproduction and regression PR via `RM-095` (never an unmanned production patch deploy); Hermes Telegram alerts and audited remote commands operate with zero GitHub write tokens outside `control`; Grok Bot drop-folder digests land as non-queued proposal PRs/issues. |
| **Phase 5** | **Outcome-Driven Portfolio OS & Open Packaging** — outcome-linked Roadmap Autopilot `RA-2`..`RA-4` (`RM-024`–`RM-026`, `RM-097`), Living Engineering Knowledge Graph (`RM-018`, `RM-098`), self-optimizing Kaizen replay evals (`RM-019`, `RM-068`, `RM-065`, `RM-099`), FullAuto & earned L3/L4 autonomy (`RM-021`, `RM-058`–`RM-064`), paid multi-provider API layer (`RM-020`), Open Standard Contracts & Assurance Packs (`RM-076`, `RM-100`) | `RM-018`–`RM-021`, `RM-024`–`RM-026`, `RM-058`–`RM-061`, `RM-063`–`RM-065`, `RM-068`, `RM-076`, `RM-097`–`RM-100` | Measurable improvement on replay benchmarks against baseline; per-project L3/L4 evidence gates met before any operator opt-in to FullAuto or unattended LOW-tier merge/deploy; Roadmap Autopilot passes its 20-run dry-run switch-on bar; all 5 versioned contracts and reference Assurance Packs published cleanly. |

| Phase | What the operator gets |
|---|---|
| **Phase 1** | A real issue becomes a PR from an isolated container under supervision; no change that fails a gate or touches a protected path can merge itself. |
| **Phase 2** | A PR can be accepted on its signed evidence bundle: built by one lab, tested by unseen holdouts and reviewed by another lab at $0 incremental API spend. |
| **Phase 3** | Parallel swarms and multiple projects run on their own schedules and policies, managed from an interactive localhost mission control console. |
| **Phase 4** | Issues reach healthy staging/canary deploys with rehearsed rollback, incidents open isolated fix PRs, Grok Bot feeds market watch safely, and Hermes on Telegram keeps the operator in command away from the desk. |
| **Phase 5** | A self-improving portfolio OS: roadmaps track verified business outcomes, Kaizen validates improvements on historical replays, low-risk work earns autonomy, and clean contracts open HSF as a standard. |

### Active execution sequence (post-PR `#237` `sprint/weekend`)

**Baseline:** PR `#237` (`sprint/weekend`) merged to `main` (`247cf3d`), landing first slices across Phases 1–3 (`RM-010`, `RM-013`, `RM-014`, `RM-015`, `RM-060`, `RM-062`, `RM-063`, `RM-068`, `RM-070`, `RM-071`, `RM-073`, `RM-083`, `RM-088`, `RM-090`, `RM-091`, `RM-092`, `RM-094`, `RM-100`, `RM-101`–`RM-108`). Immediate execution proceeds in three stages without weakening any Phase 1 exit gate:

| Stage | Focus | Concrete deliverables |
|---|---|---|
| **Stage A** | **Self-hosting, CI speed & `v0.2.0` release** | Zero-conflict `changelog.d/` fragment workflow (`#305`); 4-way parallel CI sharding of `factory/test_run.py` (porting PR `#224`); self-hosting friction fixes (`#311` targeted issue priority, `#333` builder fast-checks, `#307` `factory loop` running updated engine, `#310` daily `factory kaizen` journal slice feeding `RM-110`); sprint review follow-ups (`#318`–`#331`); and the **`v0.2.0`** release PR & tag (`RM-108`). |
| **Stage B** | **Phase 1 live proof & roadmap dry-run** | Complete **10 real supervised jobs** on a private pilot project (`your-org/project-alpha` in `$FACTORY_HOME`, `RM-001` / `RM-032` — 4 of 10 done; remaining: seeded gate failure, `CHANGES` round, escalation, runaway-stage kill, restart recovery) from isolated Docker containers (`RM-005` slice 10), plus **20 consecutive clean `factory roadmap sync` runs** (`RM-023` / `RA-1`). |
| **Stage C** | **Multi-lab zero-API-spend harnesses & read-only market watch** | Complete `RM-088` thin CLI Harness Adapters for flat-rate subscription CLIs (`claude -p`, `codex exec`, `gemini -p`, plus `cursor-agent` overflow `RM-093`) unlocking cross-lab verification (`RM-089`) and 3-lab Shadow Dev Council (`RM-066`) at $0 incremental API spend; pair with read-only outside-view market watch (`RM-069` / `RM-022`, untrusted drop-folder + tool-less summariser, zero GitHub write tokens). |

---

## Feature register

Every feature has a permanent `RM-NNN` number. A number is never reused or renumbered, and a dropped feature keeps its number. A new feature takes the next free number in the PR that adds it (`RM-001`–`RM-083` preserved from v6.10; `RM-084` = Dashboard Roadmap view / Issue #163; `RM-085` = Advisory Claude Security scan, merged in v6.11 / PR #162; `RM-086` = Onboarding wizard / PR #138; `RM-087`–`RM-100` = net-new v7.0 100x items; `RM-101`–`RM-108` = quota, policy, approval, test-drive, MCP, external-adapter, evidence-drawer and versioning items merged through PR `#237`; `RM-109`–`RM-111` = v7.1 Core Operating Principles & Property Ledger items, harvesting PR `#179`).

Old IDs (`R1.5`, `E6.3`, `F1`, `A1`, `RA-1`, etc.) stay permanently mapped in the **Old ID** column for readers. The roadmap sync (`factory/bin/roadmap`) has no aliases: it links an issue to an item only when the cited ID in the issue title matches `id` in `roadmap.json` exactly. Moving the pilot `roadmap.json` to `RM-NNN` IDs and retitling open issues happens together in one PR; until then, issues cite the ID the roadmap file uses.

Status values: `planned`, `proposed`, `in progress`, `blocked`, `implemented`, `verified`, `released`, `unscheduled`. Evidence values: `—` (none), `documented`, `stand-in tested`, `real-project verified`, `release gate met`.

| RM | Old ID | Phase | Feature | Status | Evidence |
|---|---|---|---|---|---|
| RM-001 | R1.1 | P1 | First real run (`RM-032`), readiness doctor (`RM-028`), CI parity (`RM-080`) | In progress | stand-in tested (readiness checklist; fake issue numbers checked unique) |
| RM-002 | R1.2 | P1 | Fail-closed merge defaults and config validation | Implemented | stand-in tested |
| RM-003 | R1.3 | P1 | CI classification and merge integrity (`RM-038`/`RM-052`/`RM-053`) | In progress | stand-in tested (head SHA and CI classes slices) |
| RM-004 | R1.4 | P1 | Bounded gate and budgets (`RM-033`/`RM-034`/`RM-050`) | In progress | stand-in tested (gate cancellation in local mode) |
| RM-005 | R1.5 | P1 | Runtime security: container isolation (`RM-054`–`RM-056`); slices 1–9 done (slice 8 hardened by `RM-087`), slice 10 in progress (operator steps, run lock, loop in `control`; real-job evidence and patch removal wait for the operator) | In progress | stand-in tested (slices 1–9 + zero-cred proxy) |
| RM-006 | R1.6 | P1 | Flaky checks (`RM-043`) | Implemented | stand-in tested (rerun, flake record, repeat-flake issue) |
| RM-007 | R1.7 | P1 | PR policy (`pr.rules`) | In progress | stand-in tested (`notify`, `label`, `rerun`, `round`, `stop-line`, `ci` condition) |
| RM-008 | R1.8 | P1 | Stop the line (cross-PR and red base branch) | In progress | stand-in tested (cross-PR and red-base slices) |
| RM-009 | R1.9 | P1 | One PR at a time (serial merging) | In progress | stand-in tested (base re-check before merge, merge lock) |
| RM-010 | R2.1 | P2 | Specification contract (stable requirement IDs, no silent narrowing; the PRD is an instrument of refusal) | In progress | stand-in tested (slices 1-3) |
| RM-011 | R2.2 | P2 | Independent assurance umbrella (holdouts, SAST/secrets/deps, complexity, UI/a11y) | In progress | traceability tested (evidence bundle v2) |
| RM-012 | R2.3 | P2 | Commit-bound PR evidence (`RM-046`/`RM-047`, feeds `RM-091`) | Planned | — |
| RM-013 | R2.4 | P2 | Project standards (`AGENTS.md`/`CONTEXT.md` checklist, Tier 1–3 risk mapping, plan gate, ADR templates; interrogate any agent-introduced dependency before approval) | In progress | stand-in tested (slices 1–3) |
| RM-014 | R3.1 | P3 | Durable scheduler (atomic claims, leases/heartbeat, recovery, host capacity, reserved budgets) | In progress | stand-in tested (claims slice: atomic per-job claim with lease, renewed per step, expired leases and claims of dead runs reclaimed and logged; two-process race test; heartbeat slice: lease renewed by a heartbeat, a run killed mid-stage recovered and resumed with a `claim-recovered` row, killed-process tests) |
| RM-015 | R3.2 | P3 | Project run profiles (`schedule`, `tests`, `pr`, `merge` config blocks; first slice: validation and `merge.mode`) | In progress | stand-in tested (blocks validated on onboard, run and `factory check`; `merge.mode`, `schedule.windows` and `pr.max_open` wired, tighten-only, `factory/test_schedule.py`, `factory/test_max_open.py`, `factory/test_run.py`; rest reserved) |
| RM-016 | R4.1 | P4 | Release engineering: CI/CD adapters, staging/canary health checks, rehearsed rollback (`RM-071`) | Planned | — |
| RM-017 | R4.2 | P4 | Remote Operations Centre and Hermes on Telegram (`RM-057`/`RM-067`) | Planned | — |
| RM-018 | R5.1 | P5 | Project knowledge engine (versioned role-specific context packs; foundation for `RM-098`) | In progress | stand-in tested (per-stage context packs slice) |
| RM-019 | R5.2 | P5 | Kaizen and controlled evaluations (`RM-068`/`RM-065`/`RM-099`) | Planned | — |
| RM-020 | R5.3 | P5 | Paid multi-provider API layer (OpenRouter / LiteLLM / direct APIs, per `reference/llm-provider-integration.md`) | Planned | documented |
| RM-021 | R6.1 | P5 | Governed autonomy & FullAuto (`RM-058`–`RM-064`) | Planned | — |
| RM-022 | R6.2 | P4 | External intake: tool-less summarisation, provenance, dedup (`RM-069`/`RM-073`); intake can say no; the operator owns it; nothing auto-queues | In progress | stand-in tested (`RM-073` alert slice) |
| RM-023 | RA-1 | P1 | Roadmap autopilot: format, validator and status sync (read-only, dry-run) | In progress | stand-in tested |
| RM-024 | RA-2 | P5 | Roadmap autopilot: slice and queue (bounded by caps and self-stop) | Planned | — |
| RM-025 | RA-3 | P5 | Roadmap autopilot: trusted-signal intake | Planned | — |
| RM-026 | RA-4 | P5 | Roadmap autopilot: ranking inputs and self-grading (linked to `RM-097`) | Planned | — |
| RM-027 | E1.1 | P1 | Factory home layout (`$FACTORY_HOME/projects/<project>/`) | Implemented | stand-in tested |
| RM-028 | E1.2 | P1 | `factory onboard <repo>` with readiness checklist and label creation | Implemented | stand-in tested |
| RM-029 | E1.3 | P1 | `factory run <project>`: deterministic script loop (not yet run with a real model) | Implemented | stand-in tested |
| RM-030 | E1.4 | P1 | Engine performs every push and GitHub call; agents run without GitHub token | Implemented | stand-in tested |
| RM-031 | E1.5 | P1 | Project `setup.sh` once per working copy with trusted/private package caches | Implemented | stand-in tested |
| RM-032 | E1.6 | P1 | First live job on the first real project (issue to PR awaiting operator) | Planned | — |
| RM-033 | E2.1 | P1 | Per-stage wall-clock timeout, command timeout, turn cap, USD budget and stall kill | Implemented | stand-in tested; command limit over project settings checked with the real CLI |
| RM-034 | E2.2 | P1 | Retry with backoff, `model_ladder` fallback, strict per-stage MCP grants | Implemented | stand-in tested |
| RM-035 | E2.3 | P1 | Event log: append-only typed rows (`events.jsonl`, `usage.jsonl`) | Implemented | stand-in tested |
| RM-036 | E2.4 | P1 | Feedback loop from `/factory` PR reviews and failed CI inside round cap | Implemented | stand-in tested |
| RM-037 | E2.5 | P1 | Spec stage handoff (`STATUS: NEEDS-SPLIT` / `STATUS: BLOCKED`) | Implemented | stand-in tested |
| RM-038 | E2.6 | P1 | Infrastructure stop when CI jobs never start (billing/quota; not yet tried with real fine-grained token) | Implemented | stand-in tested |
| RM-039 | E3.1 | P1 | Script-enforced always-stop rules (`human-merge` label and `sensitive_paths`) | Implemented | stand-in tested |
| RM-040 | E3.2 | P1 | Path-based risk floor (`risk_paths`; intake may raise, never lower) | Implemented | stand-in tested |
| RM-041 | E3.3 | P1 | `council` stage slot in the state machine (passthrough until `RM-066`) | Implemented | stand-in tested |
| RM-042 | E3.4 | P1 | Gate runs `checks.sh` with build caches bypassed (`FACTORY_GATE=1`, `TURBO_FORCE`, `NX_SKIP_NX_CACHE`) | Implemented | stand-in tested |
| RM-043 | E3.5 | P1 | Flaky checks: rerun once, record both, quarantine policy & repeat-flake follow-up issue | In progress | stand-in tested (rerun/record done; follow-up issue open) |
| RM-044 | E4.1 | P2 | Reviewer stages get read-only tools set per stage by engine (not yet met a real model; browser-tool write limit open) | Implemented | stand-in tested |
| RM-045 | E4.2 | P2 | Post-review branch/tree unchanged check and `COMMIT:` binding | Implemented | stand-in tested |
| RM-046 | E4.3 | P2 | Engine posts reviewer summaries, evidence and check log tail on the PR | Implemented | stand-in tested |
| RM-047 | E4.4 | P2 | Non-blocking reviewer `## Notes` filed as unqueued follow-up issues | Implemented | stand-in tested |
| RM-048 | E4.5 | P2 | Reviewer ending without its review file or evidence is retried once | Implemented | stand-in tested |
| RM-049 | E5.1 | P3 | Concurrency 2, then 3+ on disjoint packages | In progress | Slice 1, stand-in tested (`factory/test_concurrency.py`): two jobs at once on disjoint declared paths |
| RM-050 | E5.2 | P1 | Daily USD budget per project (`daily_budget_usd`) | Implemented | stand-in tested |
| RM-051 | E5.3 | P3 | Scheduled run (`factory loop` first slice exists; windows/service in `RM-014`/`RM-015`) | In progress | stand-in tested (interval loop) |
| RM-052 | E5.4 | P1 | Post-merge `merge-main` round for conflicting open factory PRs | Implemented | stand-in tested |
| RM-053 | E5.5 | P1 | Abandon stale review round when base moves and creates a conflict | Implemented | stand-in tested |
| RM-054 | E6.1 | P1 | Network allowlist through egress proxy (`egress` and `egress-jobs`); over-broad or malformed rules are skipped, never widened | Implemented | stand-in tested (`scripts/test_egress_proxy.py`, `scripts/test_allow_rules.py`) |
| RM-055 | E6.2 | P1 | Dockerfile and Docker Desktop compose stack, with the operator's steps from a clean machine to a first job in `deploy/README.md` (run signed in on the factory's own repo, December 2026) | Implemented | stand-in tested |
| RM-056 | E6.3 | P1 | Delete the old path (LLM loop, `/factory` skill loop, install-by-copy leftovers, Windows patches); Windows patches retired after the operator recorded real container jobs (`deploy/README.md`); Windows code the tests and local mode need stays, marked `# Windows:` | In progress | stand-in tested (legacy layout fallback removed) |
| RM-057 | E6.4 | P3 | Web console: dashboard served from container (interactive on localhost via `RM-094`; read-only over private tunnel until `RM-096`) | In progress | stand-in tested (local read-only board + settings); opt-in read-only `console` compose service on host `127.0.0.1` only, POSTs refused, compose shape tested statically (`scripts/test_compose.py`) |
| RM-058 | A1 | P5 | FullAuto mode selection at job (`full-auto` label), run (`--full-auto`) and project level | Planned | — |
| RM-059 | A2 | P5 | Run-profile `merge` block replacing `unattended_merge` (`supervised` / `unattended` / `full_auto`, `ceiling`, `daily_cap`) | Planned | — |
| RM-060 | A3 | P5 | Per-project `policy.md` in `$FACTORY_HOME` (plain-language rules cited by approver/judge) | In progress | stand-in tested (slice 1: reviewers read `projects/<project>/policy.md` copied once per round, `policy_md_sha256` on their usage rows, `factory check` row `policy-md`; a round's copy is checked against the project's file on every start and resume; `factory/test_project_policy.py`) |
| RM-061 | A4 | P5 | FullAuto judge in the `council` slot returning `MERGE`, `REWRITE` (within 3-round cap) or `DECLINE` | Planned | — |
| RM-062 | A5 | P4 | Post-merge watch on base-branch CI and deploy health check, with automatic revert on failure | In progress | stand-in tested (slice 1: red base CI on a factory merge commit opens a revert PR for the operator, `factory/test_post_merge_watch.py`) |
| RM-063 | A6 | P5 | 14-day post-merge grading (reverted or hot-fixed) linked to verdict and rule | In progress | stand-in tested (slice 1: `factory grade <project>` writes `jobs/grading.jsonl`, report only; no allowance changes) |
| RM-064 | A7 | P5 | Self-adjusting merge allowance (instant drop on escape; promote after clean streak up to `ceiling`) | Planned | — |
| RM-065 | A8 | P5 | Engine-written project learnings from `CHANGES`, `DECLINE` and escapes, with weekly condensation | Planned | — |
| RM-066 | F1 | P2 | **3-lab Shadow Dev Council** (pulled from R5 to Phase 2 via `RM-088` at $0 API spend; shadow-only until L3) | Planned | — |
| RM-067 | F2 | P4 | **Hermes on Telegram** Operator Copilot & Watchdog (alerts, status, schedules, bounded commands; zero GitHub write tokens) | Planned | — |
| RM-068 | F3 | P5 | Weekly Kaizen, inside view (DORA metrics, escalation/edit rates, cost per job, council agreement, curated learnings) | In progress | stand-in tested (slice 1: `factory kaizen` report, `factory/test_kaizen.py`) |
| RM-069 | F4 | P4 | **Grok Bot market watch** (external X & web intelligence via untrusted drop-folder + tool-less summariser; zero GitHub tokens) | Planned | — |
| RM-070 | F5 | P2 | Unseen holdout checks written from spec without diff (authored by a non-builder lab via `RM-089`) | In progress | stand-in tested (slice 1: config.json `holdouts`, a `holdout` stage writes `holdouts.sh` from `spec.md` before the first build, kept out of every stage's inputs; the gate runs it after `checks.sh` and fails closed, its output in the job's `holdouts/` folder, also kept out; `job feedback` refuses a job without one and points to `job retry`; `factory/test_holdouts.py`, `factory/test_holdout_feedback.py`, and the stage end to end in `factory/test_run.py`). Remaining: a non-builder lab author (`RM-089`), local-mode isolation |
| RM-071 | F6 | P4 | Staging/canary deploy step with post-deploy health check and rehearsed automatic rollback; slice 1: `factory/bin/health.py`, an unwired stdlib probe (N consecutive good checks, http/https only, no credentials, redirects or cookies) for the deploy step and `RM-062` | In progress | stand-in tested (probe, slice 1) |
| RM-072 | F7 | P3 | Second real project onboarded with `factory onboard` | Planned | — |
| RM-073 | F8 | P4 | Other external intake (monitoring alerts, error trackers) through tool-less summariser | In progress | stand-in tested (drop folder to unlabelled issues, `factory/bin/intake`; budget-capped, quota-gated, locked) |
| RM-074 | F9 | P2 | **Quota-aware & grade-based model router** (pulled into Phase 2 for flat-rate subscription quota preservation across `claude`/`codex`/`gemini`) | Planned | — |
| RM-075 | F10 | P3 | Kanban job view on the dashboard (stage columns, cost/duration badges, event detail) | In progress | stand-in tested (browser) |
| RM-076 | F11 | P5 | Plugin / thin-client distribution for one-line install over container engine | Planned | — |
| RM-077 | — | P1/P2 | Complexity check, secret scan and dependency audit examples in template `checks.sh` | Implemented | tested (`factory/test_checks_template.py`: commented gitleaks, osv-scanner and lizard examples; template still fails by default and parses with `bash -n`, using `proc.bash()` so it runs outside Git Bash on Windows) |
| RM-078 | — | P1 | Verify model prices in `factory/config.json` against published price lists | Implemented | stand-in tested (all five entries matched the published pricing page on 2026-12-06; `factory/test_prices.py` checks each entry's keys and positive values) |
| RM-079 | — | P2 | Script-checkable rule detecting narrowed acceptance criteria | Implemented | stand-in tested |
| RM-080 | — | P1 | CI parity: spec-writer checks environment pins; builder is informed where CI differs | In progress | stand-in tested (first slice: `factory/bin/pins.py` puts python/node pins in the spec and build prompts, `factory/test_pins.py`) |
| RM-081 | — | P2 | SQL/RLS security checklist in project-owned rules (kept out of project-neutral agents) | Implemented | tested (`factory/test_agents_neutral.py`) |
| RM-082 | — | P1 | Copy route label from issue to PR (opt-in `pr.route_labels`, for a project whose GitHub merge rule reads PR labels) | Implemented | stand-in tested |
| RM-083 | — | P1 | Remove merged job working copy/worktree in the background | Implemented | stand-in tested |
| **RM-084** | — | **P3** | **Roadmap view in the dashboard** (Issue #163: shows each item's status, rank and readiness from the last sync's `roadmap.status.json` on the local dashboard) | Implemented | stand-in tested |
| **RM-085** | — | **P2** | **Advisory Claude Security scan of each job's diff** (merged in v6.11 / PR #162: runs in job container after gate, before reviewers; advisory reviewer evidence only; trial first) | Proposed | documented |
| **RM-086** | — | **P1** | **Onboarding wizard: `factory setup` and the dashboard's `FIX` button** (PR #138: interactive/confirmed remediation of readiness gaps — auto-delete, merge method, tighten-only branch protection, labels, `checks.sh`, `setup.sh`, CI workflow, `AGENTS.md`, `CONTEXT.md`) | Implemented | stand-in tested |
| **RM-087** | — | **P1** | **Zero-Credential Authenticating Egress Proxy** (`egress-model` on agent-only internal network strips placeholder & injects real `Authorization: Bearer` outside job containers; replaces `RM-005` slice 8's scrub/bubblewrap & AppArmor fail-closed gap while keeping Docker default seccomp/AppArmor/`/proc` masks; verified passing on Ubuntu 24.04 AppArmor + Docker Desktop CI; live smoke test done 2026-12-02; request body capped by `MODEL_MAX_BODY`, header lines by 100) | Implemented | stand-in tested |
| **RM-088** | — | **P2** | **CLI Harness Adapter & Contract** (thin stdlib-only adapter unifying `claude -p`, `codex exec`, `gemini -p` behind a versioned contract at $0 incremental API spend); slice 1: contract v1 and the claude adapter (`factory/bin/harness.py`); slice 2a: `run` builds its `claude -p` argv through `harness.claude_command`, while `watch()` and the result still live in `run`; slice 3: `test_environment(lab)` pass/warn/fail rows for `claude` (CLI found, version readable, no `ANTHROPIC_API_KEY`), shown by `factory check` | In progress | stand-in tested (slice 1) |
| **RM-089** | — | **P2** | **Cross-lab adversarial verification & red-team gate** (script-enforced `builder_lab != verifier_lab` and `builder_lab != holdout_lab`, plus adversarial red-team review pass) | Proposed | — |
| **RM-090** | — | **P2** | **Differential mutation testing & ephemeral preview verification** (detects hollow tests on touched code; runs behavioural/Playwright smoke checks against an isolated preview) | In progress (first slice: gate `mutation` command and `min_score`, local mode) | stand-in tested |
| **RM-091** | — | **P2** | **Signed Evidence Bundle manifest** (versioned, hash-chained `evidence-bundle.json` binding SHA, spec criteria, gate logs, holdout/mutation/preview proofs, cross-lab verdicts and `RM-085` advisory scans) | In progress | stand-in tested (slices 1-2, HMAC) |
| **RM-092** | — | **P3** | **Contract-first parallel DAG workstreams** (splits large specs into interface-first child jobs with explicit dependency edges and disjoint file ownership) | In progress | stand-in tested (slice 1: child list checked and filed with `blocked_by`, `factory/test_dag.py`) |
| **RM-093** | — | **P3** | **Cursor CLI (`cursor-agent`) overflow worker pool** (plugs into `RM-088` contract to absorb burst concurrency and protect primary lab quotas) | Proposed | — |
| **RM-094** | — | **P3** | **Localhost interactive operator console actions** (explicitly confirmed setup/triage commands on `127.0.0.1` only, e.g. `factory setup --fix`, retry, feedback, stop; delegates to CLI with audit log; job `RETRY`, `STOP` and `FEEDBACK` built; loop `pause`/`resume` and roadmap `sync` as POST actions, no buttons yet) | In progress | stand-in tested (`FIX`, `RETRY`, `STOP`, `FEEDBACK`, `pause`, `resume`, `sync`) |
| **RM-095** | — | **P4** | **Autonomous incident-to-fix SRE loop** (a production alert or telemetry signal is a second net after tests; ingests it via `RM-073`, reproduces in an isolated container; may only open a verified PR for operator review or invoke a rehearsed rollback; never auto-deploys a new production patch) | Proposed | — |
| **RM-096** | — | **P4** | **Authenticated, audited remote console & Hermes actions** (upgrades tunnelled console and Hermes Telegram from read-only to signed, audit-logged operator commands without weakening hard rules) | Proposed | — |
| **RM-097** | — | **P5** | **Outcome-linked portfolio telemetry & Roadmap Autopilot** (ties product/business metrics into `RA-2`..`RA-4` ranking and self-grading) | Proposed | — |
| **RM-098** | — | **P5** | **Living Engineering Knowledge Graph** (structured, versioned graph of architecture invariants, ADRs, API/DB contracts and incident learnings read by stages) | Proposed | — |
| **RM-099** | — | **P5** | **Self-optimizing Kaizen replay eval harness** (replays historical jobs and escapes against candidate prompts/skills/routing in isolated sandboxes before opening improvement PRs) | Proposed | — |
| **RM-100** | — | **P5** | **Open Standard Contracts & Pluggable Assurance Packs** (publishes the 5 versioned contracts and reference domain packs for external self-hosted adoption) | In progress | slice 1: row contracts [events-v1](../docs/contracts/events-v1.md) and [usage-v1](../docs/contracts/usage-v1.md), checked against the demo's rows by `factory/test_contracts.py` |
| RM-101 | — | P1 | Subscription quota gate & stage failure class (`egress-model` rate-limit readings, `quota.json`, `usage.jsonl` `class`, session hold/resume; PR `#172`) | Implemented | stand-in tested |
| RM-102 | — | P1 | Policy revisions & automatic tighten-only check (`policy-revisions.jsonl`, `factory config history`/`rollback`, `policy` id on logs) | Implemented | stand-in tested |
| RM-103 | — | P2 | Hash-bound operator approvals (`proc.approval`/`proc.approved`, dashboard `FIX`, `job retry` head-commit binding) | Implemented | stand-in tested |
| RM-104 | — | P2 | `factory test-drive` (throwaway factory home with stand-ins, `--demo` six-scenario dashboard) | Implemented | stand-in tested |
| RM-105 | — | P3 | Per-project MCP allowlist with quarantine (`mcp-tools.json`, deny-and-restart on unlisted tool additions) | Implemented | stand-in tested |
| RM-106 | — | P4 | HSF adapter for external agent control planes (`factory submit`, `factory status`) | In progress | stand-in tested (slice 1, `factory/test_submit.py`) |
| RM-107 | — | P3 | Per-job evidence view in the dashboard (read-only trail from `job.json`, `usage.jsonl`, `events.jsonl`) | Implemented | stand-in tested |
| RM-108 | — | P1 | Versioning and build identity (one SemVer version in `factory/VERSION`, `vX.Y.Z` release tags and `CHANGELOG.md`; the build identity `<version>+<commit>` printed by `factory --version` and stamped on what HSF produces; `schema_version` in `config.json`) | In progress | stand-in tested (version core, stamped outputs incl. onboarding PR, controls, image) |
| **RM-109** | — | **P1** | **Zero-Lost-Work Job & Branch Archival** (Core Principle 1: archive unmerged diffs/git bundles before worktree or branch cleanup; record every closed PR's disposition — ported, harvested or archived — with commit SHA; related: Issue `#334`) | Proposed | — |
| **RM-110** | — | **P2** | **Structured Engineering Journal (Worked / Didn't Work / Do Better Next Time)** (Core Principle 2: deterministic per-run and daily journal under *What Worked / What Didn't Work / What To Do Better Next Time*, linked to `RM-068` daily slice / Issue `#310`, feeding Kaizen `RM-019` and trace replay `RM-099`) | Proposed | — |
| **RM-111** | — | **P2** | **Mistake-to-Guardrail Ratchet & Property Ledger** (Core Principle 3, harvesting PR `#179` from [DeadInternetStudios/100x-engineer-skill](https://github.com/DeadInternetStudios/100x-engineer-skill): closes every escaped bug, stuck run, CI surprise or review miss with journal root cause + scripted guardrail + fail-then-pass regression test; adds per-job property/invariant ledger with code-coverage hash, stale-on-change invalidation & must-fail-once rule, stale/missing-check gate advisory first then deterministic in `checks.sh`, and prove-it step running the smallest falsifying check before a done claim; extends `RM-010`, `RM-012`, `RM-042`, `RM-090`, `RM-091`) | Proposed | — |

---

## Priority backlog & snapshot

Detailed delivery notes for the active and upcoming milestones across Phases 1–5 (maintained by hand alongside PRs that change the facts):

| ID | Phase | Status | Evidence | Work item | Acceptance / notes |
|---|---|---|---|---|---|
| RM-001 (R1.1) | P1 | in progress | stand-in tested (readiness checklist) | First real run (`RM-032`), readiness doctor, CI parity | Readiness checklist (`factory onboard` / `factory check`) tested in `factory/test_run.py`; `factory/test_issue_numbers.py` fails when two of its tests label the same fake issue number. First live project runs (`RM-032`) started: 4 of the 10 supervised real jobs done, all clean single-round `APPROVE`. Remaining: the seeded gate failure, `CHANGES` round, escalation, runaway-stage kill and restart recovery runs, and CI parity (`RM-080`; first slice: the spec writer and builder are told the CI's python/node pins, read by `factory/bin/pins.py`; left: project images that match them). |
| RM-002 (R1.2) | P1 | implemented | stand-in tested | Fail-closed merge defaults and config validation | Unattended merge requires explicit JSON boolean `true`; missing/other value forces human merge. Tested in `factory/test_run.py`. |
| RM-003 (R1.3) | P1 | in progress | stand-in tested (head SHA and CI classes slices) | CI classification and merge integrity | `job merge` pins `--match-head-commit`. A failed CI is classed `transient` (lost runner, time-out, cancel: re-run once per commit after its workflow run finishes, no round), `code` (back to the builder) or `billing` (never started: stop and say so), recorded as `ci_class` on the event row. Remaining: re-review on material changes. |
| RM-004 (R1.4) | P1 | in progress | stand-in tested (gate cancellation in local mode) | Bounded gate and budgets | Each stage attempt reserves `stage_budget_usd` (or what is left, if less) against the job and daily budgets under a lock and in one write of `reservations.json`, and is capped at it (the reservations never add up past a budget; the real spend can, by the CLI's last turn past its cap); its usage row settles it at the real cost, or at the reservation (`"estimated": true`) when no cost was reported; an attempt that never ran releases it. The stop file or `stage_timeout_minutes` cancels a gate's `checks.sh`/`setup.sh` with its process tree and frees the checks lock (stop: exit 2, no verdict, and the job stays in `gate` or `merging` for the next run; timeout: FAIL, exit 124). Tested in `factory/test_engine_fixes.py` (parallel reservations, cancelled gate) and `factory/test_run.py` (stopped merge gate). The job's `setup.sh` and git runs wait through `proc.communicate`, and the gate's through its `finish`, and each stops the run and its children if waiting fails (#166). Remaining: verify cancellation in docker mode. |
| RM-005 (R1.5) | P1 | in progress | stand-in tested (slices 1–9 + zero-cred proxy) | Runtime security: container isolation | Slices 1–9 done on `main` (command seam, launcher, `egress-jobs`, containerised `setup.sh`/`checks.sh` & trusted/private caches, job clones & bundles, clean gate containers, central container limits, slice 8 hardened by `RM-087` zero-credential `egress-model` proxy & check 7 passing on Ubuntu AppArmor + Docker Desktop, slice 9 isolated per-job test services & shared page-reviewer dev server). Slice 10 (Docker self-hosting & retiring Windows patches) is done: `deploy/README.md` gives the operator's steps from a clean machine to a first job and for moving the factory's own project off the Windows loop; `factory run` and each loop run hold a per-project run lock, so a second run is refused (tested on Windows and, in `control`'s container settings, on Linux); the loop runs and stops on its stop file in those settings. The operator recorded on the slice 10 issue that real jobs on the factory's own repo completed from containers, each after a passing `verify.py job`; after it the `# binley:` tags were removed, the Windows code the tests still need is marked `# Windows:`, and `factory/test_factory.py` became `factory/test_engine_fixes.py`, run on every system with no Windows skip in `scripts/test.sh`. Gap seen live, now fixed: in docker mode intake saw an empty `/work` (the job's clone was made at spec) and once held a job as NEEDS-INFO; the clone is now made when the job is created. |
| RM-006 (R1.6) | P1 | implemented | stand-in tested (rerun, flake record, repeat-flake issue) | Flaky checks | Gate reruns failed `checks.sh` once, logs `FLAKY: yes` and `flakes.jsonl`, fails unless `flaky_policy: "pass"`. At 3 flakes, `job` files one issue (not queued) with the flake history, never twice. |
| RM-007 (R1.7) | P1 | in progress | stand-in tested (`notify`, `label`, `rerun`, `round`, `stop-line`, `ci` condition) | PR policy (`pr.rules`) | `factory/bin/policy` runs `notify`, `label`, `rerun` (failed Actions runs, once per pushed commit), `round` (one more builder round for a waiting job, once per pushed commit, inside the round budget) and `stop-line` (recorded in `stopped-checks.json` under `pr.rules rule <n>`; holds the job's CI round) on `draft`/`factory` and `ci` (`failing`/`pending`/`passing`/`none` from the PR's statusCheckRollup; an unreadable rollup matches no `ci` value, `factory/test_policy_ci.py`). `rerun` and `round` keep the first slice's check (same repo, a real job branch) and add the author check: operator or `trusted_logins`, never trusted by default (PR #165). Each action and refusal is a `pr-policy` row in `events.jsonl`. Stand-in only, not run on a live repo. Remaining: `update` and `merge`; unattended merge is not promised. |
| RM-008 (R1.8) | P1 | in progress | stand-in tested (cross-PR and red-base slices) | Stop the line | Cross-PR slice done (3+ PRs failing same check stops CI rounds, recorded in `stopped-checks.json`). `RM-007` `stop-line` records its stops in the same file. Red-base slice done (a failed check or commit status on the base's newest commit stops CI rounds and merges until its checks finish green, recorded in `red-base.json`; a job ready to merge waits in merging and the run goes on). Stand-in only, not run on a live repo. |
| RM-009 (R1.9) | P1 | in progress | stand-in tested (base re-check before merge, merge lock) | One PR at a time (serial merging) | `job merge` re-checks base and always-stop rules after CI (max 3 sync cycles). It holds a per-project merge lock (`jobs/merge.lock`, an OS file lock), so a second merge waits and names the job it waits for; a lock left by a dead process does not block. Remaining: `RM-007` ordering, non-conflicting PR re-check. |
| RM-023 (RA-1) | P1 | in progress | stand-in tested | Roadmap autopilot: format, validator and status sync | `factory roadmap check`, `sync`, `view`, `streak`, `roadmap.runs.jsonl` and snapshot check built. `streak` counts the clean `run` syncs in a row toward the bar (`factory/test_roadmap_streak.py`). Hardened (#166): `check` refuses duplicate keys and too-deep nesting and finds cycles without recursion; `sync` halts on non-UTF-8 `gh` output, drops control characters in its halt line and escapes the ID in mismatch 4. Two syncs (a run's and the dashboard's SYNC) take turns on `roadmap.lock` and write through temp files of their own (`factory/test_roadmap_lock.py`). 20 consecutive clean dry-run runs remaining. |
| RM-086 | P1 | implemented | stand-in tested | Onboarding wizard (`factory setup` & dashboard `FIX` button) | PR #138: confirmed remediation of readiness gaps (`factory setup <project>` / `--fix <id>` and localhost Settings `FIX` button). |
| RM-087 | P1 | implemented | stand-in tested | Zero-Credential Authenticating Egress Proxy | `egress-model` (`deploy/proxy.py`, `PROXY_MODE=model`, port 3129) on dedicated internal isolated network `software-factory-model` joined only by agent stages (never `setup`/`checks`/`bundle`/`sync`), restricted to `POST /v1/messages` & `/v1/messages/count_tokens`, stripping client auth headers and injecting `Authorization: Bearer` over verified TLS; deleted `deploy/job-seccomp.json` (CWE-693) and nested bubblewrap so check 7 passes on Ubuntu 24.04 AppArmor + Docker Desktop CI; live smoke test done: four real jobs ran end to end in Docker mode on Docker Desktop for Windows against a public sandbox repo on 2026-12-02: every agent stage reached the model only through `egress-model`, with zero real credentials in job containers, and each job container passed `verify.py job` before its first stage. Request limits: a body over `MODEL_MAX_BODY` (default 32 MiB) gets 413 before upstream is contacted or aborts a chunked upload; over 100 header lines gets 431 (`scripts/test_model_proxy_limits.py`). |
| RM-083 | P1 | implemented | stand-in tested | Remove a merged job's working copy in the background | `job advance <id> merged` (the factory's merge, or a PR merged by hand) no longer deletes the job's worktree or clone. `factory run` deletes merged jobs' copies in a background thread from its start (`factory/bin/cleanup.py`), and once more after its last job; in local mode git's worktree record and the job branch go too. Only a folder strictly inside the project's worktrees area is deleted, never through a symlink or junction; a refusal or failed delete is a `cleanup` row in `events.jsonl` and never fails the run. The job folder (job.json, logs, evidence) is kept. Each `cleanup` row carries `hsf` and `policy_id`. Tested in `factory/test_cleanup.py` and `factory/test_event_stamps.py`. Left: rejected jobs still delete in line; the sweep after the last job runs before the run exits rather than detached. |
| RM-101 | P1 | implemented | stand-in tested | Subscription quota gate & stage failure class | `egress-model` records the 5-hour/7-day window readings from Anthropic's rate-limit response headers into `quota.json` (shared with `control` only) and marks `limited_at` on any 429 without fresh non-rejected utilization for both windows; `run` halts before a stage at the threshold (central 95%, tighten-only) until the reset; each `usage.jsonl` row gets a `class`; a mid-stage quota hit holds the job and resumes its session after the reset, unless a fresh unchallenged reading taken since the stage started shows both windows below their thresholds (then it retries or falls down the model ladder, keeping the session), and a stage held in 3 runs without finishing fails instead of holding again, recording `why` on its usage row without trying lower models. Spec: `docs/specs/2026-12-03-quota-gate-design.md` (PR #172). |
| RM-102 | P1 | implemented | stand-in tested | Policy revisions & automatic tighten-only check | Every run hashes central and project `config.json` and appends changed revisions to `$FACTORY_HOME/policy-revisions.jsonl` (`before`, `after`, `changed`); `factory config history` and `factory config rollback <rev>` list and restore revisions as new rows. `proc.run_limits_problem` refuses any project run limit looser than the central cap (and `run` caps existing jobs at central `job_budget_usd`), and each job's `usage.jsonl` and `events.jsonl` rows carry the `policy` id it ran under (`RM-012`). |
| RM-108 | P1 | in progress | stand-in tested (version core, stamped outputs incl. onboarding PR, controls, image) | Versioning and build identity | One SemVer 2.0.0 version in `factory/VERSION`; releases are annotated `vX.Y.Z` tags on `main` with `CHANGELOG.md` (Keep a Changelog). Version core done: `factory/bin/version.py` validates `VERSION` and gives the build identity (`0.1.0+<commit>`, `.dirty` for local changes to tracked files, `HSF_REVISION` or `unknown` without git, never raising for git, reading git with `--no-optional-locks` so it never takes `.git/index.lock`), `factory --version` prints `hsf <identity>`, and `factory/test_version.py` in CI checks `VERSION` and its changelog section. Stamped outputs done: the identity, worked out once per process, is the `hsf` field on every `events.jsonl` and `usage.jsonl` row, `roadmap.runs.jsonl` line and `policy-revisions.jsonl` row, `created_by` and `stage_runs` in `job.json`, and the footer line `HSF <identity> · policy <id>` on every PR body, issue body and comment the engine posts (a re-posted comment is matched without its footer). Controls done: an integer `schema_version` in central and project `config.json` (the template carries `1`; onboard and every run refuse a newer, unknown or non-integer value; a missing one is read as 1 and reported by the `factory check` row `schema-version`), `agent_sha256` on each stage run's `usage.jsonl` row and `CHECKS_SHA256` in the gate's `checks.md`. Docker image done: `deploy/compose.yaml` passes `HSF_VERSION` and `HSF_REVISION` as build args and tags `software-factory:<version>` (`dev` when unset) beside `software-factory:local`; `deploy/Dockerfile` sets the OCI `version`, `revision`, `source` and `title` labels, fails the build when `HSF_VERSION` is not `factory/VERSION`, and sets `HSF_REVISION` in the image for `factory --version` without `.git` (`scripts/test_image_version.py`). The onboarding PR `factory setup` opens carries the same footer, with the policy recorded for that project (`factory/test_setup_footer.py`). Remaining: the `v0.2.0` tag. |
| RM-109 | P1 | proposed | — | Zero-Lost-Work Job & Branch Archival | Core Principle 1: before worktree, clone or branch cleanup (`RM-083`), archive unmerged diffs or git bundles with job metadata; never discard code, research, branches or unmerged PRs without an explicit disposition record (ported, harvested or archived) citing the commit SHA (related: Issue `#334`). |
| RM-088 | P2 | in progress | stand-in tested (slice 1) | CLI Harness Adapter & Contract (`claude`, `codex`, `gemini`) | Thin stdlib-only adapter unifying flat-rate subscription CLIs behind versioned contract at $0 incremental API spend. Contract shape: `execute` returns one typed result (outcome, failure class, `retry_not_before`, usage, cost status, session) and `test_environment` returns pass/warn/fail checks (`RM-101`). Slice 1: `factory/bin/harness.py` contract v1, `execute(lab, prompt, cwd, tools, model, limits)` returning ok, exit class (ok, limit, timeout, failed, unsupported), text, cost, usage and session; claude adapter only, unknown labs run nothing (`factory/test_harness.py`). Slice 3: `test_environment(lab)` returns `{id, status, what}` rows for `claude` (`claude` CLI found or fail, `claude-version` readable or warn, `claude-api-key` fail when `ANTHROPIC_API_KEY` is set), one `unsupported` fail row for any other lab, and `factory check` shows them with their `status` (`factory/test_harness.py`). Remaining: wire `run` through it, codex and gemini adapters, `retry_not_before`. |
| RM-074 (F9) | P2 | planned | — | Quota-aware & grade-based model router | Routes easy/medium/hard tasks across `claude`/`codex`/`gemini` while tracking subscription quota headroom. |
| RM-089 | P2 | proposed | — | Cross-lab adversarial verification & red-team gate | Script enforces `builder_lab != verifier_lab` and `builder_lab != holdout_lab`, plus adversarial red-team review pass. |
| RM-010 (R2.1) | P2 | in progress | stand-in tested (slices 1-3) | Specification contract | First slice: the issue's acceptance criteria (list items under its `Acceptance` heading) get stable IDs `AC-1`, `AC-2`, ... by their order; `factory/bin/acceptance.py` refuses a spec that does not carry each one word for word under its ID (sent back to the spec writer once, then `needs-human`), and refuses an issue criterion marked `Out of scope` unless intake said `RESCOPED: yes`; `reviewer-code` gives a PASS/FAIL per AC ID, recorded as a `"type": "acceptance"` row in `events.jsonl` (with IDs it left out); `job sync` turns that review's `VERDICT: PASS` into CHANGES on any FAIL or missing AC verdict (`RM-079`). Second slice: a spec that drops, merges or rewords an issue criterion passes only with a line `NARROWED: AC-<n>: <why>`, and then `factory run` stops the job before the build for a person to decide (`acceptance.narrowings`, tested in `factory/test_ac_narrowing.py`). Third slice: explicit scope constraints. The list items under the issue's `Out of scope` heading get stable IDs `OOS-1`, `OOS-2`, ... by order; the spec must carry each word for word under its ID in `## Out of scope` (same refusal path as a missing AC); `reviewer-code` gives `RESPECTED` or `VIOLATED` per OOS ID under `## Scope`, and `job sync` treats a VIOLATED or missing verdict like a FAIL AC. An issue with no `Out of scope` heading changes nothing (`factory/test_oos_scope.py`). The PRD is an instrument of refusal: intake must be able to say no, the operator owns intake, and nothing auto-queues (`RM-022`). Remaining: requirement IDs. |
| RM-079 | P2 | implemented | stand-in tested | Script rule: a FAIL or missing AC verdict blocks approval | `acceptance.verdict_problems` checks `review-code.md`'s `## Acceptance` against every `AC-<n>` in `spec.md`; `job sync` turns a `VERDICT: PASS` with any FAIL, any ID left without PASS/FAIL, a spec with no AC IDs, or an unreadable file into CHANGES, so `job advance approve` is refused and the job goes back to the builder (told why) within the round budget, then to a person. A FAIL anywhere for an ID stands over a PASS. Not checked: a project whose routing has no `code` reviewer. The dashboards' round chips show that CHANGES too (`scripts/test_dashboard_ac_chips.py`). Tested in `factory/test_ac_verdicts.py`. |
| RM-081 | P2 | implemented | tested | Project-owned SQL/RLS checklist | `reference/sql-rls-checklist.md` is a seven-point, stack-neutral list a project pastes into the security rules of its own `AGENTS.md`, which the security reviewer reads. `factory/test_agents_neutral.py` fails if any file in `.claude/agents/` names a database product or a row-level-security term; the generic word SQL stays allowed. |
| RM-011 (R2.2) | P2 | in progress | traceability tested (evidence bundle v2) | Independent assurance (`RM-070`, SAST/secrets/deps, complexity, UI/a11y) | Criteria-to-proof traceability built: `evidence-bundle.json` version 2 has a `criteria` entry mapping each `AC-n` id to its criterion and each reviewer's verdict and cited proof (`acceptance.trace`), inside the hash chain; `factory evidence verify` rejects a bundle without it. Remaining: unseen cross-lab holdouts (`RM-070`; slice 1, same-lab holdouts in the gate, is built), deterministic security/complexity checks. |
| RM-090 | P2 | in progress | stand-in tested (first slice) | Differential mutation testing & ephemeral preview verification | First slice: config.json `mutation` (`command`, `min_score`) runs after `checks.sh` passes in local mode; the gate records `MUTATION:` in `checks.md` and fails below the minimum, fail-closed on an invalid block or docker mode (`factory/test_mutation_gate.py`). Next: touched lines only, docker mode, isolated preview smoke/Playwright verification. |
| RM-085 | P2 | proposed | documented | Advisory Claude Security scan of each job's diff | Runs in job container after gate, before reviewers; advisory evidence only; blocked on operator trial and spend check (PR #162). |
| RM-091 | P2 | in progress | stand-in tested (slices 1-2, HMAC) | Signed Evidence Bundle manifest | First slice (#208): when a job pushes its PR (build to gate) and again after the reviews, `job` writes `evidence-bundle.json` in the job folder, a hash chain (each entry carries the sha256 of the one before) binding the head commit to the spec's acceptance criteria, the round's gate result, each review verdict, each `usage.jsonl` row (with `policy_id` and `class`) and the policy revision ids. It is signed with HMAC-SHA256 using `$FACTORY_HOME/evidence.key` (made on first use, mode 0600, outside `work/`, so in no job container); `factory evidence verify <job>` checks the chain and the signature, and the round's PR evidence comment gives the digest. Slice 2: an `acceptance` entry with the code review's PASS or FAIL for each spec AC ID (none when missing) and why it cannot pass. Remaining: a dashboard badge showing whether `factory evidence verify` passes, asymmetric signing (HMAC means whoever verifies can sign), holdout/mutation/preview proofs, cross-lab verdicts, `RM-085` findings, and a deploy gate that reads the bundle (`RM-012` / `RM-046`). |
| RM-103 | P2 | implemented | stand-in tested | Hash-bound operator approvals | `proc.approval`/`proc.approved` hash the action, target and exact shown state, refuse stale approvals and log every check to `events.jsonl`: dashboard `FIX` sends the row hash checked by `factory setup --fix <id> --approve <hash>`, and `job retry <job>` prints an approval bound to the stopped stage, round, PR, current head commit (read via isolated launcher role `head` in Docker mode) and spend that `job retry <job> <approval>` re-verifies before resuming (`RM-094`). |
| RM-104 | P2 | implemented | stand-in tested | `factory test-drive` | One command starts a throwaway factory home with model and GitHub stand-ins, for demos and smoke tests; refuses to touch a real factory home. `--demo` drives six scenario jobs on the dashboard. |
| RM-110 | P2 | proposed | — | Structured Engineering Journal (Worked / Didn't Work / Do Better Next Time) | Core Principle 2: deterministic per-run and daily engineering journal under *What Worked / What Didn't Work / What To Do Better Next Time*, linked to `RM-068`'s daily slice (`factory kaizen <project> --day`, Issue `#310`), feeding Kaizen (`RM-019`) and trace replay (`RM-099`). |
| RM-111 | P2 | proposed | — | Mistake-to-Guardrail Ratchet & Property Ledger | Core Principle 3 (harvesting PR `#179` from [DeadInternetStudios/100x-engineer-skill](https://github.com/DeadInternetStudios/100x-engineer-skill)): every escaped bug, stuck run, CI surprise or review miss closes with journal root cause + mechanical/scripted prevention + permanent fail-then-pass regression test. Includes: (1) per-job **property/invariant ledger** (each check row hashes the code it covers, goes stale on change, must-fail-once before counting; extends `RM-010`, `RM-012`, `RM-091`); (2) **stale/missing-check gate** (no done claim while any ledger check is missing or stale; advisory first, deterministic in `checks.sh` later; extends `RM-042`, `RM-077`); (3) **prove-it step** (run the smallest check that could disprove a done claim and record it as evidence; feeds `RM-091`, complements `RM-070`/`RM-090`). |
| RM-066 (F1) | P2 | planned | — | 3-lab Shadow Dev Council | Claude, Codex and Gemini debate escalations via `RM-088` in shadow mode at $0 API spend to accumulate L3 agreement data. |
| RM-013 (R2.4) | P2 | in progress | stand-in tested (slices 1–3) | Project standards | Already on main before this item: `factory check` reports `AGENTS.md` (or `CLAUDE.md`) and `CONTEXT.md`, each with a hash-bound FIX that adds a short template to the onboarding PR. Slice 1 adds a `risk-tiers` row for config.json `risk_tiers` (tiers 1–3); a branch that changes a tier 1 path fails the gate as a protected path does, and an invalid block stops the gate (`factory/test_risk_tiers.py`). Slice 2: a tier 2 path is an always-stop in `factory/bin/job`, so a person merges the job; an invalid block is one too; a file renamed out of a tier 2 path counts as well. Slice 3: an optional `adr` row, ok when the base branch has a Markdown file under `docs/adr/` or `docs/decisions/`; its hash-bound FIX adds `docs/adr/0000-template.md` to the onboarding PR, and nothing waits on it (`factory/test_adr_row.py`). Builders and reviewers must interrogate any dependency an agent introduced (why it is needed, licence, maintenance, alternatives) before approval. Remaining: `#323`, what tier 3 does, plan gate before `src/` edits. |
| RM-014 (R3.1) | P3 | in progress | stand-in tested (claims slice, `factory/test_claims.py`; heartbeat and recovery slice, `factory/test_recovery.py`; dead-owner reclaim, `factory/test_claim_dead_owner.py`; `claim-reclaimed` rows stamped with `hsf` and `policy_id`, `factory/test_event_stamps.py`) | Durable scheduler (`RM-049`, `RM-051`, `RM-072`) | Atomic claims, worker leases/heartbeat, crash recovery, host capacity, reserved budgets; 3 concurrent jobs across 2 projects. |
| RM-049 (E5.1) | P3 | in progress | stand-in tested (slice 1, `factory/test_concurrency.py`) | Concurrency on disjoint paths | Slice 1: with `concurrency` 2, `factory run` works two claimed jobs at once when their issues declare disjoint `## Paths` (`factory/bin/disjoint.py`); otherwise one at a time; merges stay serial (`RM-009`). Next: paths predicted by the spec, then 3+. |
| RM-092 | P3 | in progress | stand-in tested (slice 1) | Contract-first parallel DAG workstreams | Splits specs into interface-first parallel child jobs with explicit dependency edges and disjoint file ownership. |
| RM-015 (R3.2) | P3 | in progress | stand-in tested (validation slice) | Project run profiles | Validated `schedule`, `tests`, `pr` and `merge` blocks in per-project `config.json`. First slice: stdlib schema checked on onboard, every run and `factory check`, naming the bad setting; `merge.mode` wired (can only turn unattended merge off); schedule windows wired (a run starts or resumes jobs only inside a window and stops before the next job or stage at window end, jobs left in their stages); `pr.max_open` wired (no new job while a project has that many open factory PRs, or when gh cannot count them); test profile, merge ceiling and daily cap validated and reserved. |
| RM-093 | P3 | proposed | — | Cursor CLI (`cursor-agent`) overflow worker pool | Burst parallelism and quota relief via `RM-088` CLI Harness Contract. |
| RM-084 | P3 | implemented | stand-in tested | Roadmap view in the dashboard | Read-only `/<project>/roadmap.json` merges `roadmap.json` items with the last sync's status, rank and readiness; the dashboard shows totals per status, stages with the current one marked, ready next and items by stage, filterable by status (Issue #163). Tested in `scripts/test_factory_dashboard.py` and `scripts/test_dashboard_browser.py`. |
| RM-094 | P3 | in progress | stand-in tested | Localhost interactive operator console actions | Explicitly confirmed setup/triage actions on `127.0.0.1` only (`factory setup --fix`, retry, feedback, stop); remote views stay read-only (`RM-057`, `RM-075`). Built: the job drawer's `RETRY` (sends the approval `job retry <job>` printed; `job retry <job> <approval>` re-checks it) and `STOP` (an approval of the job's stage, round and PR, re-checked against `job.json`, then `job stop <job>`); and `FEEDBACK` for a job waiting for a person (an approval of its stage, round, PR and the exact typed text, at most 4000 characters of plain text, re-checked against `job.json`; the text goes on stdin to `job feedback <job>`, the path a `/factory` PR comment takes, which writes `feedback-<k>.md` and starts the next round); each approval check is a row in `events.jsonl`, and a POST from a non-loopback client is refused. Also built: POST `<slug>/pause` and `<slug>/resume` create and remove `work/<project>/stop` (approval of whether it exists) and POST `<slug>/sync` runs `factory roadmap <project> sync` (approval of `roadmap.json`'s bytes), each previewed first, re-checked and logged (`scripts/test_dashboard_loop.py`). Not built: buttons for those three, remote actions (`RM-096`). |
| RM-105 | P3 | implemented | stand-in tested | Per-project MCP allowlist with quarantine | Each project lists the MCP servers and optional `tools` its stages may call; without `tools`, first use records a baseline in `mcp-tools.json` and later additions are quarantined (and denied by name, restarting at init before any model turn) until listed in `tools`; grant and new-tool rows are recorded as `"type": "mcp"` in `events.jsonl` and reported in `factory check`. |
| RM-107 | P3 | implemented | stand-in tested | Per-job evidence view in the dashboard | A job's drawer opens on its trail, read-only from `job.json`, `usage.jsonl` and `events.jsonl`: stage changes, round verdicts, each stage run's agent, model, class, cost and policy id, with estimated costs, quota holds, MCP quarantine and hash-bound approvals flagged, and the PR link. |
| RM-016 (R4.1) | P4 | planned | — | Release engineering & rehearsed rollback (`RM-071`, `RM-062`) | CI/CD adapters, staging/canary deploy, post-deploy health checks, automatic revert & rehearsed rollback. |
| RM-095 | P4 | proposed | — | Autonomous incident-to-fix SRE loop | A production alert or telemetry signal is a second net after tests. Alerts via `RM-073` trigger isolated container reproduction, and may only open a verified PR for operator review or invoke a rehearsed rollback. It must never auto-deploy a new production patch. |
| RM-017 (R4.2) | P4 | planned | — | Remote Operations Centre & Hermes on Telegram (`RM-067`, `RM-096`) | Alerts, status, schedules and authenticated audited remote operator commands; zero GitHub write tokens outside `control`. |
| RM-022 (R6.2) | P4 | in progress | stand-in tested (`RM-073` alert slice) | External intelligence & intake (`RM-069` Grok Bot, `RM-073`) | Grok Bot X/web market watch via untrusted drop-folder and tool-less summariser; alert intake; zero GitHub write tokens. Intake must be able to say no; the operator owns intake; nothing auto-queues. |
| RM-106 | P4 | in progress | stand-in tested (slice 1, `factory/test_submit.py`) | HSF adapter for external agent control planes | A thin adapter lets an agent control plane (e.g. Paperclip) hand a coding task to HSF and receive the verified PR and its evidence; HSF's gates and operator merge unchanged. After the packaging decision that follows R2. Slice 1: `factory submit <project> <task.json>` validates `title` and `acceptance_criteria` and files a queue-labelled issue, printing its number as JSON; `factory status <project> <issue>` prints the newest job's stage, PR and evidence path as JSON. |
| RM-018 (R5.1) | P5 | in progress | stand-in tested (per-stage context packs slice) | Project knowledge engine & Living Knowledge Graph (`RM-098`) | Versioned role-specific context packs evolving into a structured architecture/ADR/incident graph. First slice: a pack per stage at `context/<agent>.md` in the project's config folder, appended to that stage's instructions, its sha256 as `context_sha256` on the usage row; tested in `factory/test_context_packs.py`. |
| RM-019 (R5.2) | P5 | planned | — | Kaizen & self-optimizing replay evals (`RM-068`, `RM-065`, `RM-099`, `RM-110`) | Closed loop from Structured Engineering Journal (`RM-110` / `#310`) → Kaizen (`RM-068`) → historical trace replay evals (`RM-099`) → operator-reviewed improvement PR → 14-day post-merge grading (`RM-063`) & roadmap alignment (`RM-023` / `RM-097`). |
| RM-024 (RA-2) | P5 | planned | — | Outcome-linked Roadmap Autopilot (`RM-025`, `RM-026`, `RM-097`) | Slice/queue, intake and outcome-linked self-grading after 20-run dry-run bar and Phase 1–4 gates. |
| RM-021 (R6.1) | P5 | planned | — | Governed autonomy & FullAuto (`RM-058`–`RM-064`) | Operator opt-in only, after per-project L3/L4 evidence gates; always-stop rules never bypassed. |
| RM-020 (R5.3) | P5 | planned | documented | Paid multi-provider API layer | OpenRouter / LiteLLM / direct APIs per `reference/llm-provider-integration.md` for pay-per-token and open-standard adopters. |
| RM-100 | P5 | in progress | [events-v1](../docs/contracts/events-v1.md), [usage-v1](../docs/contracts/usage-v1.md) (slice 1) | Open Standard Contracts & Pluggable Assurance Packs (`RM-076`) | Publishes the 5 versioned contracts, reference Assurance Packs and thin plugin distribution. |

### Published roadmap snapshot

Reserved exclusively for the machine-generated seven-column table printed by `factory roadmap <project> view --table` and verified by `factory roadmap <project> sync` (mismatch 7, see [reference/roadmap.md](roadmap.md#publishing-a-snapshot)). Do not hand-edit between the markers; once the pilot `roadmap.json` enables `"snapshot": "reference/build-plan.md"` and migrates to `RM-NNN` IDs, replace the lines between the markers with a date line, a blank line and `view --table` output.

<!-- roadmap snapshot: start -->
Snapshot pending first `factory roadmap <project> view --table` publish.

| Rank | ID | Title | Stage | Status | Evidence | Ready |
|---|---|---|---|---|---|---|
<!-- roadmap snapshot: end -->

---

## Roadmap decisions

Taken in v6.6–v6.9 and updated in v7.0–v7.1 where marked. Each decision can be reversed only by a reviewed PR to this file, never by an unreviewed proposal doc or an agent.

| # | Question | Decision |
|---|---|---|
| 1 | Which sequence is the spine? *(updated v7.1)* | The **5-Phase `RM-NNN` sequence** above. `RM-001`–`RM-111` in the [Feature register](#feature-register) is the single authoritative ID space; old `R`/`E`/`F`/`A`/`RA` labels stay as read-only historical aliases. |
| 2 | One phase vocabulary? *(updated v7.0)* | **Phases 1–5** only. R1–R6, deployable Phases 0–4 and the old README tracks are retired into the 5-phase `RM-NNN` spine. |
| 3 | Where do deployable Phase 1 standards go? | `RM-013` (Phase 2): `AGENTS.md`/`CONTEXT.md` checklist, Tier 1–3 mapped to low/medium/high, plan gate before `src/` edits, ADR templates. |
| 4 | Where do multi-lab models and the paid API provider layer sit? *(updated v7.0)* | **Two distinct layers:** (a) a thin stdlib-only **CLI Harness Adapter (`RM-088`)** + quota-aware routing (`RM-074`) land in **Phase 2** to harness existing flat-rate subscriptions (`claude`, `codex`, `gemini`) for cross-lab verification and a 3-lab shadow council at $0 incremental API spend, with `cursor-agent` overflow (`RM-093`) in **Phase 3**; (b) the **paid API / OpenRouter / LiteLLM provider layer (`RM-020`, [llm-provider-integration.md](llm-provider-integration.md))** stays in **Phase 5**. |
| 5 | What may merge and deploy without a person? *(updated v7.1)* | Merging follows `RM-007` policy and earned autonomy; always-stop rules always win. Staging/canary deploy with rehearsed rollback lands in **Phase 4** (`RM-016`/`RM-071`). No unattended production merge before **Phase 5** (`RM-021`) evidence gates are met. Unmanned production deploys are a non-goal: `RM-095` may only open a verified PR for operator review or invoke a rehearsed rollback, and must never auto-deploy a new production patch. |
| 6 | Fail-closed merge (`RM-002`)? | Implemented in Phase 1. Unattended merge requires the JSON boolean `true` in `config.json`; missing or any other value forces a person to merge. |
| 7 | Can a council `REWRITE` exceed the 3-round cap? | No. It stays inside the 3-round cap of [CONTEXT.md](../CONTEXT.md). Sensitive paths remain `stop` only (`RM-059`). |
| 8 | What stays out from earlier proposals? | Not adopted: pnpm/Vitest/`tsc` hard-coded stack rule, global 90% coverage gate, multi-tenant SaaS hosting. Solo founder's own portfolio first; clean contracts enable open-standard adoption later (Option C). |
| 9 | Where do the key capabilities sit? *(updated v7.0)* | Holdouts (`RM-070`), CLI Harness (`RM-088`), quota router (`RM-074`), 3-lab Shadow Council (`RM-066`), advisory security scan (`RM-085`) and Signed Evidence Bundles (`RM-091`) in **Phase 2**. Scheduler (`RM-014`), parallel DAGs (`RM-092`), Cursor overflow (`RM-093`), second project (`RM-072`) and interactive localhost console (`RM-084`/`RM-094`) in **Phase 3**. Deploy/rollback (`RM-016`/`RM-071`), incident SRE (`RM-095`), Hermes Telegram (`RM-067`) and Grok Bot market watch (`RM-069`) in **Phase 4**. Knowledge Graph (`RM-098`), Kaizen replay (`RM-099`), FullAuto (`RM-021`), paid API layer (`RM-020`) and Open Standard Assurance Packs (`RM-100`) in **Phase 5**. |
| 10 | Headline metric and serial merging? | North Star in [Measurement and policy decisions](#measurement-and-policy-decisions). L1–L4 thresholds in [Evidence track](#evidence-track--earning-autonomy). Serial merging (`RM-009`) is not a merge queue. |
| 11 | How is a roadmap kept? (v6.9) | By the [roadmap autopilot](#roadmap-management--the-roadmap-autopilot). Per-project `roadmap.json` in `$FACTORY_HOME`; status computed by script (`RM-023`); automatic queueing (`RM-024`–`RM-026`) only when explicitly switched on by the operator after passing the dry-run bar. |
| 12 | Where does the factory run? *(updated v7.0)* | Local Docker Desktop: `control`, `launcher` (Docker socket, no network), `egress`/`egress-jobs` and ephemeral per-stage job containers (`docs/specs/2026-11-29-container-isolation-design.md`, `RM-005`). **Validated Zero-Credential Proxy (`RM-087`):** offline spike against `claude -p` confirmed zero calls outside `ANTHROPIC_BASE_URL`; agent stages route through an authenticating reverse-proxy listener outside job containers (unreachable from `setup`/`checks`/`bundle`/`sync`), eliminating nested bubblewrap, `apparmor=unconfined`, `systempaths=unconfined` and custom seccomp while closing the in-container credential-exposure gap (live smoke test done 2026-12-02). |
| 13 | Who can change a control? (v6.9) | Central `$FACTORY_HOME/config.json` sets ceilings; projects tighten only, never loosen. Six hard controls have no override: no GitHub token or project secret in agent containers; every job isolated; failed gates or protected paths never merge; every PR gets independent evidence-backed review; only a person enables FullAuto/autopilot or edits policy; every automatic decision is logged. |
| 14 | Strategic packaging path? *(new v7.0)* | **Option C:** build ruthlessly for a solo founder's own portfolio first (zero multi-tenant/enterprise bloat), while keeping all 5 internal boundaries as clean, versioned contracts (`RM-100`) so HSF can become an open standard later. |
| 15 | Dashboard interactivity policy? *(new v7.0)* | **Localhost Interactive, Remote Read-Only until Phase 4.** On `127.0.0.1`, the dashboard supports explicitly confirmed operator setup/triage actions (such as `factory setup --fix`, retry, feedback, stop; `RM-094`) and earlier operational views (`RM-084` Roadmap view, `RM-075` Kanban). All mutating localhost actions run through engine CLI commands and log to the audit trail. Remote/tunnelled views (`RM-057`) remain strictly **read-only** until authenticated, audited remote actions land in Phase 4 (`RM-096`). |
| 16 | External intelligence & remote copilot boundaries? *(new v7.0)* | **Grok Bot (`RM-069`)** runs external X/web market watch and writes structured digests to an untrusted drop-folder with zero GitHub write tokens; untrusted text passes through a tool-less summariser before any write-capable agent sees it. **Hermes on Telegram (`RM-067`)** acts as away-from-desk Operator Copilot & Watchdog (alerts, status, bounded commands) with zero GitHub write tokens in untrusted stages; all durable state lives in `$FACTORY_HOME` and GitHub. |
| 17 | Advisory security scan boundary? *(new v7.0, from PR #162)* | **Claude Security plugin (`RM-085`)** runs inside the isolated job container after the gate and before reviewers as **advisory reviewer evidence only** (never a gate failure, never a GitHub Action, never a required status check). Blocked on an operator-run cost/false-positive trial before wiring into the engine. |
| 18 | How are operating discipline and escaped defects enforced? *(new v7.1)* | Through the [Four Core Operating Principles](#four-core-operating-principles) enforced in scripts and gates rather than prompts: Zero Lost Work (`RM-109`), Structured Engineering Journal (`RM-110` / `#310`), Mistake-to-Guardrail Ratchet & Property Ledger (`RM-111`, harvesting PR `#179`), and Continuous Plan-Aligned Self-Optimization (`RM-019`, `RM-063`, `RM-068`, `RM-099`). |

---

## Operating model

### 5-Subscription / 4-Lab Zero-API-Spend Architecture

Rather than burning pay-per-token API credits from day one, v7.0 is architected around the operator's five flat-rate subscriptions plus an away-from-desk Telegram copilot — unlocking cross-lab adversarial verification at **$0 incremental API spend**:

| Component | Invocation / Transport | Role in HSF | Phase | Trust / Credential Boundary |
|---|---|---|---|---|
| **Claude Code Ultra** | `claude -p` (CLI Harness) | Primary builder, spec-writer, specialist reviewer, advisory security scan (`RM-085`), Dev Council seat | P1 (P2 harness) | Isolated job container; zero GitHub token; zero-cred proxy (`RM-087`) or scrubbed login (`RM-005`) |
| **OpenAI Plus (Codex)** | `codex exec` (CLI Harness) | Independent cross-lab verifier, unseen holdout author (`RM-070`), red-team reviewer (`RM-089`), Dev Council seat, overflow builder | P2 | Isolated job container; never reviews or writes holdouts for its own builds |
| **Google AI Pro (Gemini)** | `gemini -p` (CLI Harness) | Independent cross-lab verifier, long-context architecture/spec analyst, red-team reviewer (`RM-089`), Dev Council seat | P2 | Isolated job container; never reviews or writes holdouts for its own builds |
| **Cursor** | `cursor-agent` (CLI Harness) | Overflow parallel worker pool absorbing burst DAG concurrency and protecting primary lab quotas | P3 | Same `RM-088` CLI Harness Contract & isolated job container |
| **Grok Bot** | Drop-folder ingest | External market watch (X, changelogs, HN, web intelligence) | P4 | Untrusted external producer; **zero GitHub write tokens**; tool-less summariser before any write-capable agent sees output |
| **Hermes on Telegram** | Local control API / CLI bridge | Away-from-desk Operator Copilot & Watchdog (alerts, status, schedules, bounded remote commands) | P4 | **Zero GitHub write tokens** in untrusted stages; authenticated audited commands (`RM-096`); outage loses zero state |
| **Paid API / OpenRouter / LiteLLM** | Provider layer (`RM-020`) | Pay-per-token workloads, enterprise/open-standard adopters, specialized models | P5 | Secrets only in `control` / egress gateway; LAN-safe default |

### Container & Trust Topology

```text
                       ┌──────────────────── local Docker Desktop ────────────────────┐
  GitHub issues ─────▶ │  control (engine scripts, GH token, $FACTORY_HOME, main git) │ ──▶ PR / Deploy
  Grok drop-folder     │      │  (Unix socket: Launcher Socket Protocol)              │
  Hermes Telegram ◀──▶ │      ▼                                                       │
  Localhost Console    │  launcher (Docker socket, NO network)                        │
                       │      │  spawns ephemeral job containers (read-only rootfs)   │
                       │      ▼                                                       │
                       │  job container: [claude | codex | gemini | cursor | checks]  │
                       │      │  internal network: software-factory-jobs              │
                       │      ▼                                                       │
                       │  egress-jobs (allowlisted hosts; RM-087 auth-inject option)  │
                       └──────────────────────────────────────────────────────────────┘
```

| Principle | What it means |
|---|---|
| **Central, not per repo** | One factory serves every project. Nothing from the engine is copied into a project repo. |
| **Scripts own control flow** | `factory run` and `factory/bin/job` own every transition and state write. No model decides what happens next. |
| **Private factory home** | `$FACTORY_HOME` holds the real project registry, `config.json`, `checks.sh`, `setup.sh`, `policy.md`, `roadmap.json` and path rules. This public repo holds the engine and generic examples only. Secrets live in neither git repo. |
| **Config stays out of worktrees** | Builders cannot edit the `checks.sh`, `policy.md` or path rules they are judged by. |
| **Project-repo protected docs** | Each project repo holds `AGENTS.md`, `CONTEXT.md`, a learnings file and a competitor list. All four are protected paths changed only through reviewed PRs. |
| **Localhost interactive, remote read-only** | Localhost (`127.0.0.1`) serves operational boards plus explicitly confirmed setup/triage actions (`RM-094`). Remote/tunnelled views stay read-only (`RM-057`) until authenticated audited actions in Phase 4 (`RM-096`). |
| **Our own stdlib engine** | Core engine stays Python stdlib under GPLv3 in `factory/`. PyYAML is restricted to `scripts/`. |

---

## Phase 1 — Zero-Trust Kernel & First Live Proof

**Goal:** Prove the isolated, fail-closed engine on a real project from labelled issue to operator-reviewed PR, retiring all Windows-only host patches.

### Core deliverables & current status
- **Completed foundations (stand-in tested):** factory home layout (`RM-027`), `factory onboard` + readiness checklist (`RM-028`), deterministic script loop (`RM-029`), engine-only GitHub calls (`RM-030`), per-worktree `setup.sh` + trusted/private caches (`RM-031`), stage timeouts/stall kills/budgets (`RM-033`, `RM-050`), backoff + `model_ladder` + strict MCP grants (`RM-034`), append-only event/usage logs (`RM-035`), PR `/factory` feedback loop (`RM-036`), spec `NEEDS-SPLIT`/`BLOCKED` handoff (`RM-037`), infra-stop on unstarted CI (`RM-038`), fail-closed merge defaults (`RM-002`), script always-stop rules & risk floor (`RM-039`, `RM-040`), `council` state slot (`RM-041`), cache-bypassed gate (`RM-042`), post-merge `merge-main` & stale-review abandon (`RM-052`, `RM-053`), egress allowlist proxy (`RM-054`), Docker Compose stack (`RM-055`).
- **In progress for Phase 1 exit:**
  - **Container isolation (`RM-005`):** Slices 1–9 are now merged and tested on `main` (command seam, `launcher`, `egress-jobs`, containerised `setup.sh`/`checks.sh` & trusted/private caches, per-job clones with `git bundle` import, clean-checkout gate containers, central `containers` limits, slice 8 model-login isolation, and slice 9 isolated per-job **test services** & shared `dev-server` for page reviewers). `RM-087` replaced slice 8's in-container model login and nested bubblewrap with the external `egress-model` proxy, so job containers hold zero real credentials and pass `deploy/verify.py` check 7 under default Docker AppArmor/seccomp confinement. Slice 10 is done: the factory's own jobs run from Docker and the Windows patches are retired; retiring the legacy LLM loop (`RM-056`) remains open.
  - **Zero-Credential Authenticating Egress Proxy (`RM-087`, implemented & live smoke-tested; upgrades `RM-005` slice 8):** An offline empirical spike against `claude -p` (multi-turn `tool_use`, `Bash`, `--resume`, and hostile `.claude/settings.json` override testing) verified that setting a dummy `CLAUDE_CODE_OAUTH_TOKEN` (preserving Claude Code's required `oauth-2025-04-20` beta header) with `ANTHROPIC_BASE_URL` pinned to an internal plain-HTTP reverse proxy produces **zero external network calls outside `ANTHROPIC_BASE_URL`**. The proxy runs outside job containers, is reachable **only by agent stages** (never `setup`, `checks`, `bundle` or `sync`), restricts forwarding to `POST /v1/messages` and `/v1/messages/count_tokens`, strips dummy auth headers, injects the real `Authorization: Bearer` token, and connects over SSRF-checked TLS to `api.anthropic.com` (which is removed from `egress-jobs`'s CONNECT allowlist). This replaces slice 8's `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB`, nested bubblewrap, `deploy/job-seccomp.json` and Ubuntu host `sysctl`/AppArmor friction — closing the `SECURITY.md` in-container model-login exposure gap while keeping full Docker AppArmor, seccomp and `/proc` confinement. The live smoke test is done: four real jobs ran end to end in Docker mode on Docker Desktop for Windows against a public sandbox repo on 2026-12-02: every agent stage reached the model only through `egress-model`, with zero real credentials in job containers, and each job container passed `verify.py job` before its first stage.
  - **Onboarding wizard (`RM-086`, PR #138):** `factory setup <project>` / `--fix <id>` and the localhost dashboard's confirmed `FIX` button remediate project readiness gaps (auto-delete, merge method, tighten-only branch protection, labels, `checks.sh`, `setup.sh`, CI workflow, `AGENTS.md`, `CONTEXT.md`).
  - **Merge & CI hardening (`RM-003`, `RM-007`, `RM-009`):** Complete transient vs code vs billing CI failure classification (`RM-003`), full `pr.rules` actions (`rerun`, `update`, `round`, `merge`, `stop-line` with the PR #165 author check requiring operator or `trusted_logins`; `RM-007`), and project-wide serial merge lock (`RM-009`).
  - **Roadmap Sync dry-run (`RM-023` / RA-1):** Complete 20 consecutive clean `factory run` syncs with zero validator errors and zero mismatches.
  - **First live proof (`RM-001` / `RM-032`):** Run ten supervised real-project jobs (including seeded gate failure, `CHANGES` round, escalation, runaway-stage kill, restart recovery). Started 2026-12-02: 4 of the 10 done, all clean single-round `APPROVE`; the seeded gate failure, `CHANGES` round, escalation, runaway-stage kill and restart recovery remain. Gap seen live, now fixed: in docker mode intake saw an empty `/work` (the job's clone was made at spec) and once held a job as NEEDS-INFO; the clone is now made when the job is created.

**Feedback loop trigger (`RM-036`):** GitHub forbids requesting changes on one's own PR; when PRs open under the operator's account, a comment or review starting with `/factory` from the operator or `trusted_logins` starts a new round with a fresh round budget. A failed CI check starts a round automatically once per pushed commit inside the existing round budget unless `RM-008` has stopped the line.

---

## Phase 2 — Multi-Lab Proof-Carrying Delivery

**Goal:** Make every PR verifiable by its cryptographic evidence bundle rather than human line-by-line review — using cross-lab adversarial verification across the operator's flat-rate subscriptions at **$0 incremental API spend**.

### Thin CLI Harness Adapter & Quota-Aware Routing (`RM-088`, `RM-074`)
- **`RM-088` (CLI Harness Adapter & Contract):** A thin Python stdlib adapter wrapping `claude -p`, `codex exec`, and `gemini -p` behind one versioned contract:
  - Normalized inputs: role system prompt, read-only/read-write workspace mode, allowed tool profile, MCP grant file, timeout/stall cap, optional session resume token.
  - Normalized outputs: structured event stream, artifact output directory (copied by name & size cap by `control`), usage/quota-remaining signals, and uniform exit taxonomy (`ok`, `quota_exhausted`, `rate_limited`, `auth_error`, `timeout`, `stalled`, `crash`).
  - Runs inside the same isolated job containers and `egress-jobs` allowlist (`RM-005` / `RM-087`), with `control` remaining completely vendor-neutral.
- **`RM-074` (Quota-aware & grade-based model router):** Pulled forward from R5 to preserve flat-rate subscription quotas. A bounded one-shot classifier grades each job (`easy`, `medium`, `hard`) and pairs the grade with per-lab quota headroom (`claude`, `codex`, `gemini`) and `model_ladder` fallback (`--high` / `--low` overrides kept). Router accuracy is logged in `events.jsonl`.

### Cross-Lab Adversarial Verification, Holdouts, Mutation & Preview (`RM-089`, `RM-070`, `RM-090`, `RM-010`–`RM-013`)
- **Cross-lab separation enforced in script (`RM-089`):** `factory/bin/route` and `factory/bin/run` enforce `builder_lab != verifier_lab` and `builder_lab != holdout_lab` (e.g., Claude builds -> Codex writes unseen holdouts, Gemini + Codex review & red-team). A lab never grades its own PR.
- **Specification contract (`RM-010`) & Project standards (`RM-013`):** Stable requirement/acceptance IDs, explicit out-of-scope boundaries, no silent narrowing (`RM-079`), `AGENTS.md`/`CONTEXT.md` readiness checks, Tier 1–3 risk mapping, plan gate before `src/` edits, ADR templates. The PRD is an instrument of refusal (`RM-010`): intake must be able to say no, the operator owns intake, and nothing auto-queues (`RM-022`). Builders and reviewers must interrogate any dependency an agent introduced (why it is needed, licence, maintenance, alternatives) before approval (`RM-013`).
- **Unseen holdout checks (`RM-070`):** Authored from the spec and public interface without seeing the builder's diff; stored outside the builder's working copy and executed in the clean gate container (`RM-005` slice 6).
- **Red-team gate (`RM-089`):** Adversarial read-only reviewer pass actively hunting spec loopholes, auth/tenant bypasses, boundary inputs, and policy regressions.
- **Differential mutation testing & ephemeral preview (`RM-090`):** Runs targeted mutation checks on touched lines (catching hollow tests that pass even when logic is inverted) and spins up an ephemeral preview (using `RM-005` slice 9 test services) for behavioural/Playwright/HTTP contract checks.
- **Reviewer hardening already implemented (`RM-044`–`RM-048`):** Read-only reviewer tools, post-review tree-unchanged & `COMMIT:` binding, PR evidence comments, unqueued follow-up issues from `## Notes`, and single retry on missing review/evidence.

### Advisory Claude Security Scan (`RM-085`, from PR #162)
- **Mechanism:** The engine runs the Claude Security plugin on the job's diff after the gate passes and before the reviewers start, writing its report into the round folder alongside `changes.diff`. The security reviewer reads the report as an additional input and responds in `review-security.md` while keeping its read-only tools and independent verdict.
- **Advisory only:** The engine records each finding's severity, confidence, Claude Security finding ID (tracked across rounds) and run metadata in `events.jsonl` and the PR summary (`RM-046` / `RM-091`). Nothing about a scan can fail the gate, alter a verdict, stop a merge, or change autonomy levels, and it is never a required GitHub status check.
- **Execution & boundaries:** Runs locally inside the isolated job container (`RM-005`) with no GitHub token and only allowlisted model hosts. The official Claude Security GitHub Action is **explicitly out of scope** (requires GitHub-hosted runner + API key, risks disclosing live vulnerabilities on public repos, and project tokens carry no workflow scope). Suggested patches are never auto-applied; any fix goes through a normal builder round, gate and review inside the 3-round cap. Deterministic checks (secret scan, dependency audit, complexity) stay in `checks.sh` / `RM-077`, and project SQL checklists stay in `RM-081`.
- **Cost, trust & rollout order:** Because the plugin is in beta, non-deterministic and token-heavy (counting against `daily_budget_usd` and subscription usage caps), it runs only on the operator's own projects. Rollout order: (1) operator-run trial on one merged diff to measure time, tokens and false positives; (2) engine advisory step; (3) later slice feeding SAST SARIF into the plugin's triage job. Promoting any severity into a merge rule (`RM-007`) requires a separate operator decision after advisory evidence exists.

### Signed Evidence Bundle & 3-Lab Shadow Dev Council (`RM-091`, `RM-066`)
- **Signed Evidence Bundle (`RM-091`):** After gate and verification pass, `control` writes a versioned, hash-chained `evidence-bundle.json` bound to the exact candidate head SHA (covering spec requirement IDs, gate check logs, holdout results, mutation score, preview check artifacts, cross-lab review verdicts, and `RM-085` advisory findings) and signs it with a `control`-held signing key so PR summaries and downstream deploy gates verify tamper-free provenance.
- **3-Lab Shadow Dev Council (`RM-066`, pulled from R5):** Runs in the existing `council` stage slot (`RM-041`) via `RM-088` across **Claude, Codex and Gemini** (Architect, Risk, Product seats + rotating/configured Chair) at $0 incremental API spend. Two structured rounds (independent position, one rebuttal; closes with position, confidence, weakest premise, cheapest test) with zero tools, reading only the engine-built evidence packet. Starts **strictly shadow-only**: records `MERGE`, `REWRITE` (within the 3-round cap) or `ESCALATE` while the operator decides independently, tracking per-seat accuracy and agreement toward L3.

### Structured Engineering Journal, Guardrail Ratchet & Property Ledger (`RM-110`, `RM-111`)

Operationalises Core Operating Principles 2 and 3, harvesting PR `#179`'s verification invariants borrowed from [DeadInternetStudios/100x-engineer-skill](https://github.com/DeadInternetStudios/100x-engineer-skill) (extending `RM-010`, `RM-090` and `RM-091`, not replacing them):

- **Structured Engineering Journal (`RM-110`, linked to `RM-068` / Issue `#310`):** Deterministic per-run and daily summaries under *What Worked / What Didn't Work / What To Do Better Next Time*, built directly from `events.jsonl`, `usage.jsonl` and `flakes.jsonl` with no model calls, feeding Kaizen (`RM-019`) and trace replay (`RM-099`).
- **Mistake-to-Guardrail Ratchet (`RM-111`):** Every escaped bug, stuck run, CI surprise or review miss closes with (a) journal root cause, (b) mechanical/scripted prevention (hook, gate, schema or rule), and (c) a permanent fail-then-pass regression test.
- **Property/invariant ledger per job (`RM-111`):** Follow-on to `RM-010`, `RM-012` and `RM-091`: each verification check is a row with a hash of the code it covers; the row goes stale when that code changes; each check must be shown to fail at least once (must-fail-once) before it counts. `RM-090` still owns mutation and preview; `RM-103` still owns hash-bound operator approvals.
- **Stale/missing-check gate (`RM-111`):** Follow-on to that ledger and `RM-042`: a job cannot be marked done if any of its ledger checks are missing or stale. Advisory first; a later slice makes it deterministic in `checks.sh` (`RM-077`). It does not replace stop-the-line (`RM-008`) or the narrowing rule (`RM-079`).
- **Prove-it step (`RM-111`):** Follow-on to `RM-070`, `RM-090` and `RM-091`: before claiming done, the agent runs the smallest check that could prove the claim wrong and records the result as evidence. `RM-066`'s cheapest-test close stays a shadow council verdict.

---

## Phase 3 — Parallel Swarm, Multi-Project & Mission Control

**Goal:** Scale from single-job serial runs on one repo to concurrent, contract-first swarms across multiple projects on scheduled profiles, governed from an interactive localhost Mission Control console.

- **Durable scheduler & concurrency (`RM-014`, `RM-049`, `RM-051`, `RM-072`):** Replaces single-process `factory loop` with atomic job claims, worker leases/heartbeats, crash recovery, dependency-aware queueing, physical-host CPU/memory budgeting and atomic budget reservations. Scales to 2 then 3+ concurrent jobs across at least two real projects (`RM-072`).
- **Contract-first parallel DAG workstreams (`RM-092`):** Large specs split into a contract/interface-first step followed by parallel child workstreams with explicit dependency edges and disjoint file ownership enforced by the engine, merging back in topological order without stepping on hot-spot files.
- **Cursor CLI overflow worker pool (`RM-093`):** Integrates `cursor-agent` into the `RM-088` CLI Harness Contract as an overflow parallel worker pool to absorb burst DAG concurrency and relieve primary lab quota ceilings.
- **Mission Control Dashboard (`RM-057`, `RM-075`, `RM-084`, `RM-094`):**
  - **Roadmap view (`RM-084`, Issue #163, implemented):** Shows each project's items with the status, rank and readiness the last sync wrote: totals per status, stages, ready next and items by stage. Mismatch counts are not shown yet.
  - **Kanban job view (`RM-075`, in progress):** Stage columns (`Intake → Spec → Build → Gate → Review → Merge`), cost/duration badges, attention indicators and drill-down event logs. Built: the board has a column per stage (intake, spec, build, gate, review/approve, council, merging, needs human, merged), each card a cost badge and a time-in-stage badge (since the job's last move into its stage in `events.jsonl`; none when no such row exists), and a card opens the job drawer's evidence trail (`RM-107`). Read-only, from the existing job files. Tested in `scripts/test_dashboard_browser.py`. Not built: per-stage duration history on the card and a column filter.
  - **Localhost Interactive Operator Console (`RM-094`):** Bound strictly to `127.0.0.1`, enabling explicitly confirmed operator setup and triage actions (e.g., `factory setup --fix`, job `retry`, `feedback`, `stop`, `approve`). Every mutating action requires explicit confirmation, invokes the engine CLI scripts directly, never exposes secrets, and appends an audit entry.
  - **Remote / tunnelled console (`RM-057`):** Served from the container over a private tunnel (e.g. Tailscale) in **strictly read-only mode** throughout Phase 3; authenticated remote mutations wait for Phase 4 (`RM-096`).

### `RM-015` (R3.2) — Project run profiles

Per-project execution policy in `$FACTORY_HOME/projects/<project>/config.json`, read only by the engine and validated on onboarding and at every run (invalid fields refuse the run and name the field):

```json
"schedule": {"windows": [{"start_day": "fri", "start": "22:00", "end_day": "mon", "end": "05:00"}]},
"tests":    {"profile": "full", "flaky": "rerun-once-record-both"},
"pr":       {"rules": [], "draft": true, "one_job_one_pr": true, "max_open": 3},
"merge":    {"mode": "supervised", "ceiling": "LOW", "daily_cap": 0}
```

- **Schedule:** Local host clock time (no DST shift); explicit `start_day`/`start` and `end_day`/`end`. Runs start only inside a window and stop cleanly at window end, leaving jobs in recorded stages.
- **Tests:** Selects the `checks.sh` profile. A red baseline never starts a window (no opt-out). Flaky handling follows `RM-006`.
- **PRs:** Uses `RM-007` `pr.rules`, enforces one PR per job and caps open factory PRs via `max_open`.
- **Merge:** `mode` is `supervised` (default), `unattended` (replaces `unattended_merge: true` after migration), or `full_auto` (`RM-058`/`RM-059`, operator-selected only). Always-stop rules, `sensitive_paths` and `human-merge` outrank every profile; a profile can only tighten limits.
- **Budgets & precedence:** Lowest limit wins across per-stage, per-job, per-window and daily budgets (`RM-033`, `RM-050`).

---

## Phase 4 — Autonomous Delivery, SRE & Remote Copilot

**Goal:** Close the loop from merged PR to healthy staging/canary deployment, autonomous incident reproduction, safe external market intelligence, and away-from-desk operator control.

- **Release engineering & rehearsed rollback (`RM-016`, `RM-071`, `RM-062`):** Adapts to each project's existing CI/CD with signed artifact identity (linked to `RM-091` Evidence Bundle), automated staging/canary deploy, post-deploy health checks, post-merge CI/health watch (`RM-062`), and rehearsed automatic rollback to the previous known-good release on failure.
- **Autonomous incident-to-fix SRE loop (`RM-095`, `RM-073`):** A production alert or telemetry signal is a second net after tests. Monitoring alerts and error reports enter via the tool-less summariser (`RM-073`). The engine spawns an isolated reproduction job container, verifies a failing regression test against the symptom, and may only open a verified PR for operator review (through the Phase 2 verification pipeline) or invoke a rehearsed rollback. It must never auto-deploy a new production patch. The incident root cause is logged.
- **Hermes on Telegram — Operator Copilot & Watchdog (`RM-017`, `RM-067`, `RM-096`):**
  - Sends real-time Telegram alerts on escalations, stop-the-line events, budget thresholds, deploy health failures and ready PRs; triggers scheduled runs (`RM-067`).
  - Supports authenticated, signed, audit-logged remote operator commands (`RM-096`) on both Telegram and the tunnelled web console (`status`, `approve`, `feedback`, `retry`, `stop-line`, `rollback`), with explicit confirmation and zero ability to bypass hard rules or enable FullAuto.
  - Holds **zero GitHub write tokens** in untrusted stages; all state stays in `$FACTORY_HOME` and GitHub so a Hermes outage loses nothing.
- **Grok Bot Market Watch via Drop-Folder (`RM-022`, `RM-069`):** Runs external X, changelog, release-note, HN and web market intelligence per project and writes dated digests and candidate competitor updates into a restricted drop-folder in a fixed schema. Grok Bot holds **zero GitHub tokens**. External text passes through a tool-less summariser before any write-capable agent sees it; the engine opens one weekly digest PR and unqueued proposal issues (queued automatically only if a project later enables Roadmap Autopilot in Phase 5). Intake must be able to say no; the operator owns intake; nothing auto-queues from intake.

---

## Phase 5 — Outcome-Driven Portfolio OS & Open Packaging

**Goal:** Compound factory intelligence across the solo founder's portfolio, tie roadmap priorities to real business outcomes, earn graduated autonomy per project, and publish HSF's clean internal boundaries as an open standard.

- **Outcome-linked Roadmap Autopilot (`RM-024`, `RM-025`, `RM-026`, `RM-097`):** Extends `RM-023` (RA-1) with automatic slicing/queueing (`RA-2`), trusted-signal intake (`RA-3`), and self-grading (`RA-4`) enriched by product/business telemetry (`RM-097`: usage, error rates, conversion/cost outcomes per change). Bound by central caps, explicit opt-in and automatic self-stop.
- **Living Engineering Knowledge Graph (`RM-018`, `RM-098`):** Evolves Markdown/YAML role-specific context packs (`RM-018`) into a versioned graph of architecture invariants, ADRs, API/DB contracts, dependency graphs and incident learnings (`RM-098`), queried read-only by spec-writers, builders and verifiers.
- **Self-optimizing Kaizen & Replay Eval Harness (`RM-019`, `RM-068`, `RM-065`, `RM-099`, `RM-110`):** Closes Core Principle 4: Structured Engineering Journal entries (`RM-110` / `#310`) feed weekly Kaizen (`RM-068`: DORA metrics, escalation/operator-edit rates, cost per verified outcome and council agreement) and engine-authored learnings (`RM-065`); the replay eval harness (`RM-099`) replays historical real jobs and escapes against candidate prompts, skills or routing policies in isolated sandboxes, proposing operator-reviewed improvement PRs only on verified wins, which are then checked by 14-day post-merge grading (`RM-063`) and roadmap alignment (`RM-023` / `RM-097`).
- **Governed FullAuto & Earned Autonomy (`RM-021`, `RM-058`–`RM-064`):** Operator opt-in only, after per-project L3/L4 evidence gates are satisfied. See [Evidence track](#evidence-track--earning-autonomy) and [FullAuto mode](#fullauto-mode).
- **Paid Multi-Provider API Layer (`RM-020`):** Schema-first adapters for OpenRouter, LiteLLM and direct vendor APIs ([reference/llm-provider-integration.md](llm-provider-integration.md)) for pay-per-token workloads and open-standard adopters (retry same model on 429/5xx; never fall back on 400/auth/policy/budget errors; data leaving LAN denied by default).
- **Open Standard Contracts & Pluggable Assurance Packs (`RM-100`, `RM-076`):** Freezes and documents the 5 versioned contracts (CLI Harness, Launcher Socket, Policy Schema, Signed Evidence Bundle Manifest, Pluggable Assurance Packs), ships reference domain packs (Web/Playwright, API/OpenAPI, SQL/RLS), and packages thin plugin distribution (`RM-076`) on top of the container engine.

---

## Roadmap management — the roadmap autopilot

Each project maintains its own roadmap in `$FACTORY_HOME/projects/<project>/roadmap.json`, never in a public repo. This build plan remains authoritative for HSF's phases, exit criteria, decisions and safety rules; the autopilot manages backlog items and never edits a phase gate or safety rule. `RM-023` (RA-1) is in progress from [docs/specs/2026-11-29-roadmap-sync-design.md](../docs/specs/2026-11-29-roadmap-sync-design.md); `RM-024`–`RM-026` land in Phase 5.

### What is automatic, and what bounds it
- **Per-project opt-in, off by default.** Only the operator enables it by writing project policy in `$FACTORY_HOME`. No agent can turn it on or edit policy.
- **Automatic up to the queue.** When enabled, it adds/re-ranks/rewrites unpinned items and queues issues up to central limits (pilot defaults: max 3 queued issues, max 10 new items/day, project daily budget). Merging remains governed by `RM-007` and earned autonomy.
- **No silent deletion; operator always overrides.** Dropped items are marked `superseded` with a reason. Pinned items and `never_queue` blocks are always obeyed.
- **Self-stop.** Three failures in the last ten autopilot-queued jobs (intake rejection, unmerged closed PR, or revert within 14 days) halt queueing and alert the operator.
- **Trusted sources first.** Operator issues, reviewer follow-ups, failed jobs/CI first; untrusted external inputs (`RM-069`, `RM-073`) require `RM-005` isolation and tool-less summarisation.

### Source-of-truth contract

| Information | Authoritative source |
|---|---|
| Product direction, phase gates, decisions, safety rules | This build plan, via operator-reviewed PR |
| Project roadmap items, computed rank, status, evidence | `$FACTORY_HOME/projects/<project>/roadmap.json` (authored) and `roadmap.status.json` (computed by `factory roadmap sync`, never hand-edited) |
| Work packages, acceptance criteria, issue/PR state | GitHub issues and PRs |
| Execution, budgets, stage state, SHA, evidence bundle | Job records, `events.jsonl` and `evidence-bundle.json` in `$FACTORY_HOME`; GitHub CI |
| README, this file's Published roadmap snapshot, dashboard roadmap page | Generated views and dated snapshots checked by mismatch 7 |

### The loop & switch-on bar
1. **Sync (script)** computes status/evidence from GitHub + job records on every run.
2. **Intake (model, `RM-025`)** proposes items from signals with source citations (max once/day/project, checked by script + independent read-only review).
3. **Rank (script)** applies `value^v × confidence^c ÷ effort^e` and dependency order.
4. **Slice (model, `RM-024`)** cuts top ready items into issues with acceptance criteria (script-validated + independently reviewed).
5. **Queue (script, `RM-024`)** labels issues in rank order up to limits.
6. **Check (script)** validates invariants, counts mismatches (kinds 1–8) and halts queueing on failure.

**Accuracy numbers:** zero status mismatches; >= 80% queued jobs merged; 14-day revert rate tracked; zero duplicate issues. **Switch-on bar:** 20 consecutive clean dry-run `factory run` syncs, 20/20 spot-checked statuses accurate, and >= 8/10 first proposed issues acceptable to the operator before the operator flips the mode on once.

---

## Evidence track — earning autonomy

Autonomy levels are earned **per project** on measured real-project jobs. `supervised` is the default mode until a project earns merge power. None has been earned yet.

| Level | What runs without the operator | Earned by |
|---|---|---|
| **L1** | Issue to approved PR; operator merges | 10 real jobs including 1 seeded gate failure, 1 `CHANGES` round and 1 escalation; cycle time, cost, operator edits, 14-day reverts and escalation cause logged |
| **L2** | As L1, with measured independent verification | 20 jobs where operator reviews each PR before reading reviewer verdicts; >= 10 total issues found and reviewers missed < 1 in 10 |
| **L3** | Unattended merge for LOW-risk tier (by path) | 20 jobs where Shadow Dev Council (`RM-066`) matched operator decision, then 20 LOW-tier merges with zero escapes, plus 1 rehearsed rollback (`RM-071`) |
| **L4** | Signal to deploy for LOW-risk tier; operator sets policy | L3 sustained 4 weeks with Kaizen (`RM-068`) feeding the queue |

**Standing rules at every level:**
- Always-stop rules by label (`human-merge`) and `sensitive_paths` outrank everything, including the Dev Council and FullAuto.
- Any escape on an unattended merge drops that project one autonomy level until the root cause is fixed and recorded.

---

## FullAuto mode

An operator-selected mode (`RM-021`, `RM-058`–`RM-064`) in which no job waits for human verification: deterministic scripts enforce all hard rules, a cross-lab judge/council decides contested edge cases inside the project's `policy.md`, and post-merge grading (`RM-062`–`RM-064`) automatically tightens or loosens merge allowances up to the operator's `ceiling`.

`supervised` remains the default. FullAuto requires explicit operator selection (`full-auto` label from `trusted_logins`, `--full-auto` flag, or project `merge.mode: "full_auto"`).

**Invariants that hold in FullAuto mode:**
- Only a person selects or enables FullAuto; no agent and not the factory itself can switch it on.
- Tier `ceiling`, `sensitive_paths`, `human-merge`, round caps (max 3 rounds) and budget caps remain strictly enforced.
- Failed gates, failed required CI and protected-path edits never merge in any mode.
- The factory may tighten its merge allowance freely on an escape and loosen it only up to `ceiling` after a clean 14-day graded streak (`promote_after`, default 20); it never edits `config.json` or `policy.md`.
- Every unattended decision is logged in `events.jsonl` with the exact rule or verdict.

**Known limits:** FullAuto detects only observable failures (failed gates, unseen holdouts, mutation drops, deploy health failures, reverts). Activation therefore waits until Phase 2 assurance (`RM-070`, `RM-089`–`RM-091`), Phase 4 rehearsed rollback (`RM-062`, `RM-071`) and per-project evidence gates are proven.

---

## Measurement and policy decisions

**North Star:** verified business outcomes delivered per unit of cost (including subscription quota utilization and operator minutes). Track: accepted requirements, cost & quota per verified outcome, escaped defects and requirement coverage, operator minutes per accepted change, issue-to-deploy lead time, and change failure / mean time to recovery rates. Report sample sizes and definitions; missing metrics are `unknown`, never `0`.

**Hard policy precedence:** Until a separately reviewed policy change, [CONTEXT.md](../CONTEXT.md) hard rules bind both FullAuto and Dev Council verdicts: no council `REWRITE` may exceed the 3-round cap, and no model may override always-stop paths or failed mechanical checks. Decline or operator handoff is always preferred to an unsafe merge.

Baseline code review reference: [aa8fe5e](https://github.com/harry738/HyperSoftwareFactory/commit/aa8fe5e0b83778bab4fead22e51b8619d4e43d6b) (not a penetration test; re-verify latest `main` before closing security items).

---

## What Binley validated

Binley Building Society is a fictional demonstrator with no production deployment or users. Two early runs (11 jobs by 22 Nov 2026 at ~$2.50/job, 10 merged, 1 rejected at intake; 18 jobs overnight on 23 Nov for $90.15 at concurrency 1, 15–90 min/job) proved the orchestration mechanism worked, not that it is production-trusted. Binley jobs do not count toward L1–L4 autonomy. Pilot report: [pilot-report-2026-11-21.md](binley/pilot-report-2026-11-21.md).

| # | Learning | Action in engine / roadmap |
|---|---|---|
| 1 | Every escalation came from an always-stop rule, not quality doubt | Enforced in scripts before asking models (`RM-039`) |
| 2 | Script enforcement reliably outperformed prompt instructions | Move caps, rules, routing, isolation and merges into code |
| 3 | Approver was the sole defence against a new CI workflow | Gate rejects new/renamed files under protected paths |
| 4 | Gate rarely fails by chance when builder runs same checks | Seeded gate failure required for L1 exit |
| 5 | Acceptance criteria narrowed/skipped in 3/11 jobs | Spec contract (`RM-010`), script rule (`RM-079`), original issue in council packet |
| 6 | Windows cost most debugging time | Containerised Linux runtime (`RM-005`), retire Windows patches (`RM-056`) |
| 7 | Judgment stages cost more than builds | Measure per-stage cost (`RM-035`), route via `RM-074` across flat-rate labs (`RM-088`) |
| 8 | Cached `PASS` hid broken tests | Cache-bypassed clean gate containers (`RM-042`, `RM-005` slice 6) |
| 9 | Reviewers replied without writing review files (4/18 jobs) | Engine reads file only and retries missing file once (`RM-048`) |
| 10 | Shared hot-spot files caused merge conflicts | Post-merge `merge-main` (`RM-052`) and contract-first disjoint DAGs (`RM-092`) |
| 11 | Jobs blocked on missing CI runtime/extensions (2/18) | CI-parity project images (`RM-005`, `RM-080`) |
| 12 | Security reviewer missed temp-table ledger bypass on round 1 | Project-owned SQL/RLS checklist (`RM-081`) and Assurance Packs (`RM-100`) |
| 13 | Label routing and approver prose were fragile | Script-evaluated labels and logged rule triggers (`RM-039`, `RM-040`) |

---

## Non-goals

- **Multi-tenant SaaS hosting or enterprise RBAC bloat.** Option C keeps core HSF ruthlessly focused on a solo founder operating their own portfolio; external adoption happens through clean self-hosted contracts (`RM-100`).
- **Steering a stage while it is mid-flight.** Operator feedback enters cleanly between rounds.
- **PR count as a target.** Throughput is not a goal. Figures quoted from outside write-ups are author-reported and unverified, and are not evidence.
- **Unmanned production deploys.** A production alert or telemetry signal may only open a verified PR for operator review or invoke a rehearsed rollback (`RM-095`). It must never auto-deploy a new production patch.
- **A default multi-provider request fleet.** Data leaving the LAN is an explicit opt-in (`RM-020`).
- **'Build it several times instead of a spec' as the normal path.** The specification contract (`RM-010`) stays the normal path.
- **A paid API / multi-provider gateway before Phase 5 (`RM-020`).** Phases 2–3 unlock cross-lab verification and overflow parallelism through flat-rate subscription CLIs (`RM-088`, `RM-093`) at $0 incremental API spend.
- **Unstructured parallel builders editing overlapping files inside one spec.** Parallelism uses disjoint packages (`RM-049`) or contract-first DAG workstreams with explicit disjoint file ownership (`RM-092`).
- **The Claude Security GitHub Action in any repository, or any AI security scan as a required GitHub status check.** The advisory scan (`RM-085`) runs inside the isolated factory container only.
- **Installing the 100x engineer skill or its CLI in the factory, or running its scripts unsandboxed.** The property ledger, stale-check gate and prove-it step (`RM-111`) are factory-owned behaviour. [DeadInternetStudios/100x-engineer-skill](https://github.com/DeadInternetStudios/100x-engineer-skill) is credited by repo name and link only.
- **A merge queue, a public webhook server, a native mobile app, Prometheus metrics, or microVM isolation** (each waits for concrete evidence that local Docker + serial merging + Telegram/tunnelled console are insufficient).

---

## Open questions

1. **Zero-Credential Proxy Phase 2 lab parity (`RM-087`, `RM-088`):** The live smoke test is done for `claude -p`; the remaining check is verifying equivalent zero-credential proxy auth injection for `codex exec` and `gemini -p` in Phase 2.
2. **Subscription ToS for unattended headless runs:** Do the flat-rate subscription terms for Claude Code Ultra, OpenAI Plus (Codex), Google AI Pro (Gemini) and Cursor permit unattended scheduled factory runs? FullAuto and unattended scheduling depend on confirming compliance.
3. **CLI cost cap behaviour on subscription logins:** Does `claude -p`'s built-in cost cap enforce on a subscription login? Until confirmed, the engine keeps computing and enforcing budgets itself (`RM-033`, `RM-050`).
4. **Claude Security plugin trial (`RM-085`):** Can the Claude Security plugin run headless inside a job container on the operator's subscription login, and what does one diff scan cost in wall-clock time, quota and false positives? Answered by the operator-run trial before engine integration.
5. **Hermes & Grok Bot drop-folder contract (`RM-067`, `RM-069`):** Exact schema and polling/trigger boundary between Hermes on Telegram, Grok Bot's drop-folder writer and `control` (keeping zero GitHub write tokens outside `control`).
6. **First real project rollback path (`RM-071`):** Does the first real project have a staging/canary target with a scriptable, verifiable rollback?

---

## What only the operator can do

- Create and maintain the private `$FACTORY_HOME` repository (never public).
- Provision fine-grained GitHub tokens per project (`contents`, `pull_requests`, `issues`, `actions` read/write; no `workflows`, no admin), subscription CLI logins / `egress-jobs` auth config, and Telegram bot credentials for Hermes.
- Label the first low-risk issues on the first real project and execute the Phase 1 live-proof runs (`RM-032`) and `RM-085` advisory security trial.
- Explicitly opt any project into Roadmap Autopilot, FullAuto mode, or autonomy-level promotion once evidence gates are met.

---

## Version history

- **v7.1 (2026-12-07)** — embeds the **Four Core Operating Principles** as first-class, script-enforced rules and assigns permanent IDs `RM-109`–`RM-111` (no placeholder IDs, zero renumbering): `RM-109` Zero-Lost-Work Job & Branch Archival (archive unmerged diffs/bundles before cleanup; explicit disposition with commit SHA on closed PRs; related `#334`), `RM-110` Structured Engineering Journal (*What Worked / What Didn't Work / What To Do Better Next Time*, linked to `RM-068` daily slice / `#310`), `RM-111` Mistake-to-Guardrail Ratchet & Property Ledger (harvesting PR `#179`, commit `268b67a`, borrowing property ledger with coverage hash & must-fail-once, stale/missing-check gate and prove-it step from [DeadInternetStudios/100x-engineer-skill](https://github.com/DeadInternetStudios/100x-engineer-skill)), and Continuous Plan-Aligned Self-Optimization (`RM-019`, `RM-063`, `RM-068`, `RM-099`). Also harvests PR `#219` (commit `d123828`, Tomasz Tunguz / Dan Shiebler [debrief](https://tomtunguz.com/dan-shiebler-office-hours-debrief/) borrows: PRD as instrument of refusal on `RM-010`/`RM-022`, production alert as second net without unmanned production deploys on `RM-095` & Decision 5, dependency interrogation on `RM-013`, and 4 non-goals; external throughput figures noted as unverified). Backfills `RM-101`–`RM-107` into the Feature Register table (`RM-001`–`RM-111` complete), reflects PR `#237` (`sprint/weekend`) merged to `main` (`247cf3d`), and records the active Stage A / Stage B / Stage C execution sequence. No status promoted beyond `main`. Docs only.
- **v7.0 (proposed 2026-12-02)** — streamlined 5-phase `RM-NNN` 100x roadmap: adopts Option C (solo founder first, 5 versioned open-standard contracts); introduces the 5-subscription / 4-lab zero-API-spend architecture (`claude`, `codex`, `gemini` CLI Harness Adapter `RM-088` + quota-aware routing `RM-074` + 3-lab Shadow Dev Council `RM-066` pulled into Phase 2; `cursor-agent` overflow `RM-093` in Phase 3; Grok Bot market watch `RM-069` and Hermes Telegram copilot `RM-067` in Phase 4; paid API layer `RM-020` retained in Phase 5); adopts the empirically validated Zero-Credential Authenticating Egress Proxy (`RM-087`, upgrading `RM-005` slice 8 to eliminate nested bubblewrap and the AppArmor fail-closed gap, pending one live `api.anthropic.com` smoke test); establishes Localhost Interactive Operator Console policy (`RM-094`, building on `RM-086`); preserves `RM-084` (Dashboard Roadmap view, Issue #163), `RM-085` (advisory Claude Security scan, merged in v6.11 / PR #162), `RM-086` (Onboarding wizard, PR #138), `RM-005` slices 1–9 merged on `main`, and `RM-007`'s PR #165 author check; adds net-new `RM-087`–`RM-100` while preserving `RM-001`–`RM-083` and all old aliases intact; collapses the four overlapping tracking systems into one `RM-NNN` Feature Register and 5 Phases. No status promoted beyond `main`.
- **v6.11 (2026-12-01, PR #162, merged on `main`)** — added `RM-085`, an advisory Claude Security plugin scan of each job's diff, with a non-goal against the GitHub Action and open question on headless subscription scan cost.
- **v6.10 (2026-12-01)** — added the [Feature register](#feature-register) (`RM-001` to `RM-083`) with permanent IDs and old aliases retained for readers.
- **v6.9 (proposed 2026-11-29)** — added product direction, Status/Evidence columns, roadmap autopilot (decision 11), Docker Desktop runtime (decision 12), tighten-only control model (decision 13) and Claude-only engine decision (decision 14).
- **v6.8 (proposed 2026-11-29)** — roadmap management and release-aligned adoption.
- **v6.7 (2026-11-28)** — added `RM-015` (R3.2) project run profiles.
- **v6.6 (2026-11-25)** — consolidated v6.5 release sequence, deployable roadmap, agent roster, feature list, provider spec and Gemini plans; archived proposal docs under `docs/archive/roadmap-proposals-2026-11-25/`.
- **v6.5 (2026-11-25)** — six evidence-gated releases prioritising assurance, isolation, scale and delivery engineering.
- **v6.4 (2026-11-24)** — added four engine tasks from Binley's 24 Nov run (`RM-037`, `RM-038`, `RM-043`, `RM-053`).
- **v6.3 (2026-11-24)** — added FullAuto mode (`RM-058`–`RM-065`).
- **v6.2 (2026-11-24)** — added lessons from Binley's overnight run (23 Nov).
- **v6.1 (2026-11-23)** — set central container operating model checked against 13 comparable systems ([feature comparison](feature-comparison.md)).
- **v5** — closed Binley as initial mechanism validation.
