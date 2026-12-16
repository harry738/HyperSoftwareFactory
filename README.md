<div align="center">

<img src="docs/assets/banner-retro-teal-hyper.png" width="100%" alt="HyperSoftwareFactory. Build with agents. Verify with evidence." />

# HyperSoftwareFactory

**Build with agents. Verify with evidence.**

**A self-hosted, open-source software factory that turns GitHub issues into independently verified pull requests.**

Scripts own the workflow. Specialist agents do bounded work. Evidence and policy decide what merges.

[![CI](https://github.com/harry738/HyperSoftwareFactory/actions/workflows/tests.yml/badge.svg)](https://github.com/harry738/HyperSoftwareFactory/actions/workflows/tests.yml)
[![Version](https://img.shields.io/badge/version-0.2.0-55e6bc?style=flat-square&labelColor=091b23)](factory/VERSION)
[![Pilot](https://img.shields.io/badge/status-supervised_pilot-e8bc70?style=flat-square&labelColor=091b23)](reference/build-plan.md#phase-1--zero-trust-kernel--first-live-proof)
[![Claude Code](https://img.shields.io/badge/engine-Claude_Code-55e6bc?style=flat-square&labelColor=091b23)](INTEGRATIONS.md)
[![Python](https://img.shields.io/badge/Python-3.x_stdlib-7bb7e4?style=flat-square&labelColor=091b23)](requirements.txt)
[![MIT](https://img.shields.io/badge/root-MIT-7bb7e4?style=flat-square&labelColor=091b23)](LICENSE)
[![GPLv3](https://img.shields.io/badge/engine-GPLv3-55e6bc?style=flat-square&labelColor=091b23)](factory/LICENSE)

[What is HSF](#02--what-is-hsf) · [Approach](#04--the-hsf-approach) · [Architecture](#06--architecture) · [Quality](#08--quality-engineering) · [Security](#09--security-architecture) · [Features](#10--features-and-capabilities) · [Get started](#11--getting-started) · [Roadmap](#13--roadmap)

</div>

> [!IMPORTANT]
> **Supervised pilot, version 0.2.0.** The engine is tested end to end with stand-ins for GitHub and Claude. Four of the ten supervised real-project jobs required to finish Phase 1 have run, all approved in one round. No autonomy level has been earned. Read [status](#status-at-a-glance) before relying on any capability.

## 02 / What is HSF?

HSF is a control plane around coding agents. You label a GitHub issue; the factory writes a specification with acceptance criteria, has an agent build it in an isolated workspace, runs your project's own checks, sends the change to independent reviewers and opens a pull request carrying the evidence. A person merges unless the project's policy says otherwise.

**Who it is for:** a solo operator or small team running several repositories who wants agent speed without giving up engineering discipline. It needs a project with meaningful tests and required CI.

**Why verification matters:** an agent that writes code and judges its own work has no independent check. HSF separates building from verifying, keeps the rules outside the builder's reach and records why each decision was made.

**What it is not:** HSF does not replace Claude Code or other coding agents. It runs them as bounded stages and adds what they lack on their own: specification, gates, independent review, budgets, isolation and an audit trail.

The guiding analogy is a professional kitchen: specialist stations, written standards, checks at every pass, and quality built into the line rather than inspected at the end.

## 03 / The problem

Coding agents generate software quickly. They do not, by themselves, provide a governed delivery lifecycle.

| Limitation | Effect | HSF response |
|---|---|---|
| Code before specification | Agents solve the wrong problem or quietly drop requirements | Spec stage with stable acceptance-criterion IDs; narrowing must be declared and stops the job |
| Weak architectural governance | Changes drift from project rules | Project `AGENTS.md`, `CONTEXT.md` and `policy.md` read by every relevant stage (its hash is recorded as `policy_md_sha256` on usage rows) |
| Inconsistent security controls | Each session trusts different things | Engine-owned GitHub calls, per-stage tool and MCP grants, container isolation |
| Insufficient testing | Passing output is taken as working software | Project `checks.sh` run in a clean container, plus holdout checks the builder never sees |
| Poor traceability | Nobody can say why a change merged | Append-only event and usage logs; a signed evidence bundle per job |
| Uncontrolled permissions | Agents hold tokens they do not need | Agent stages run without GitHub tokens or real model credentials |
| Self-approval | The builder marks its own work | Separate reviewers with read-only tools; branch-unchanged checks |
| Accumulating debt | Fixes pile up unreviewed | Bounded rework rounds, follow-up issues for reviewer notes, report-only post-merge grading |
| Review overhead | People re-check everything | Evidence on the PR so a reviewer reads results, not raw diffs alone |

## 04 / The HSF approach

<img src="docs/assets/banner-assembly-line-retro-sharp.png" width="100%" alt="Illustrative factory assembly line: planning, building, testing, reviewing and policy-controlled decisions." />

<sub>Factory-floor illustration. Merge remains subject to policy, checks and operator approval.</sub>

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart LR
    I["ISSUE<br/>labelled factory"] --> S["SPEC<br/>criteria AC-n"] --> B["BUILD<br/>isolated workspace"] --> V{"VERIFY<br/>gate + review"}
    V -- PASS --> M{"MERGE<br/>policy decides"}
    V -- FAIL / CHANGES --> R["Bounded rework<br/>3 rounds default"]
    R --> B
    R -- limit reached --> H["Operator"]
    M -- person required --> H
    M -- permitted --> D["Merged"]
    H --> D
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class I input
    class S,B,V,D factory
    class M,H decision
    class R blocked
```

| Stage | Input | Output | Owner | Gate |
|---|---|---|---|---|
| **Issue** | GitHub issue labelled `factory` | Triaged job, risk rating, route | `intake` agent; engine applies script rules | Always-stop labels and `sensitive_paths`; risk floor from `risk_paths` (intake may raise, never lower) |
| **Spec** | Issue and project context | `spec.md` with `AC-n` criteria | `spec-writer` agent | Spec contract: every issue criterion kept, or `NARROWED:` declared and the job stops for a person. `NEEDS-SPLIT` and `BLOCKED` hand back |
| **Build** | Spec | Commits on a job branch | `builder` agent, in its own worktree or container | Stage time, turn, command and USD limits; stall kill |
| **Verify** | Job commit | `checks.md`, holdout result, review files | Engine runs `checks.sh` and `holdouts.sh`; reviewer agents judge | Gate fails closed; any `FAIL` or missing verdict on an `AC-n` counts as `CHANGES` |
| **Merge** | Passed gate and reviews | PR with evidence; merge or handoff | `approver` agent recommends; engine and policy decide | Required CI green on the pinned head commit; base re-checked; `unattended_merge` must be the JSON boolean `true`, otherwise a person merges |

A failed gate or a `CHANGES` verdict sends the job back to the builder with the failure attached. After three rounds (`max_rounds`) the job waits for a person, who can add feedback for a fresh round, retry or reject.

## 05 / How HSF works

`factory run` is a deterministic loop. It picks queued issues, moves each job one stage at a time and calls an agent only for the work inside a stage. `factory/bin/job` is the only writer of job state. No model decides what happens next.

| Component | Where | Status |
|---|---|---|
| Orchestration and job state | `factory/bin/run`, `factory/bin/job`, `factory/bin/factory` | Implemented, stand-in tested |
| Agent execution | Headless Claude Code; agents in [`.claude/agents/`](.claude/agents/) (intake, spec-writer, builder, holdout, four reviewers, approver) | Implemented |
| Skills | [`.claude/skills/`](.claude/skills/): vetted third-party skills | Implemented |
| Specification and planning | Spec contract (`factory/bin/acceptance.py`), `NEEDS-SPLIT` child lists | Implemented in part (`RM-010`) |
| Policy enforcement | `factory/bin/route`, `factory/bin/policy`, project and central `config.json` | Implemented |
| Build and test execution | `factory/bin/gate`, project `checks.sh` and `setup.sh` | Implemented |
| Verification | Reviewer agents, holdout stage, mutation threshold | Implemented in part (`RM-070`, `RM-090`) |
| Human approvals | `factory job retry/feedback/stop`, `/factory` PR comments, hash-bound dashboard actions | Implemented |
| Evidence collection | `events.jsonl`, `usage.jsonl`, `evidence-bundle.json` (`factory/bin/evidence.py`) | Implemented; bundle signing is a first slice (`RM-091`) |
| Observability | Local dashboard: Kanban, roadmap view, job evidence trail | Implemented, localhost |
| GitHub integration | Engine-only `gh` calls: issues, PRs, CI status, merges | Implemented |
| Container runtime | [`deploy/`](deploy/README.md): launcher, egress proxies, job containers | Implemented; the factory's own jobs run from it (`RM-005`) |
| Roadmap autopilot | `factory/bin/roadmap`: check, sync, view (read-only) | Dry-run (`RM-023`) |
| Cross-lab verification, Dev council, deploy and rollback | | Planned |

## 06 / Architecture

New here? Start with the one-page [architecture overview](docs/architecture-overview.md).

Diagrams show what the code does today. Dashed links are planned.

### System context

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart LR
    OP["Operator"] -- labels issues, approves, merges --> GH["GitHub<br/>issues, PRs, CI"]
    OP -- commands, dashboard --> HSF["HSF engine<br/>FACTORY_HOME"]
    HSF <-- gh, engine only --> GH
    HSF -- stages via proxy --> CL["Claude subscription<br/>api.anthropic.com"]
    HSF -- allowlisted egress --> PK["Package registries"]
    HSF -. planned .-> LABS["Codex / Gemini CLIs"]
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class OP decision
    class GH,CL,PK input
    class HSF factory
    class LABS learning
```

### Logical components

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart TD
    CLI["factory CLI"] --> RUN["run loop"]
    RUN --> JOB["job<br/>state writer"]
    RUN --> ROUTE["route / policy"]
    RUN --> STG["Agent stages"]
    RUN --> GATE["gate<br/>checks.sh, holdouts.sh"]
    RUN --> EVD["evidence.py"]
    JOB --> LOG["events.jsonl / usage.jsonl"]
    EVD --> BUN["evidence-bundle.json"]
    LOG --> DASH["Dashboard"]
    RM["roadmap"] --> DASH
    CFG["Central + project config.json"] --> ROUTE
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class CLI,RUN,JOB,STG,GATE,EVD,RM factory
    class ROUTE,CFG decision
    class LOG,BUN,DASH input
```

### End-to-end sequence

```mermaid
sequenceDiagram
    participant O as Operator
    participant G as GitHub
    participant E as Engine
    participant A as Agent stage
    participant C as Gate container
    O->>G: label issue "factory"
    E->>G: read queued issues
    E->>A: intake, then spec
    A-->>E: spec.md with AC-n
    E->>A: build (no GitHub token)
    A-->>E: commits as git bundle
    E->>C: checks.sh, holdouts.sh on clean checkout
    C-->>E: PASS / FAIL
    E->>A: reviewers (read-only)
    A-->>E: verdict per AC-n
    E->>G: push branch, open PR with evidence
    alt policy permits and CI green on pinned SHA
        E->>G: merge
    else person required
        O->>G: review evidence, merge
    end
```

### Trust boundaries

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart LR
    subgraph T1["Trusted: operator host"]
      OP["Operator"]
      HOME["FACTORY_HOME<br/>config, policy, logs"]
      CTRL["control<br/>engine + gh token"]
    end
    subgraph T2["Untrusted: job containers"]
      AG["Agent stage<br/>placeholder credential only"]
      CK["setup / checks"]
    end
    subgraph T3["Egress"]
      EM["egress-model<br/>holds model token"]
      EJ["egress-jobs<br/>allowlist"]
    end
    CTRL -- launcher --> AG & CK
    AG --> EM --> API["Model API"]
    AG & CK --> EJ --> NET["Allowed hosts"]
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class OP decision
    class HOME,CTRL factory
    class AG,CK blocked
    class EM,EJ input
    class API,NET input
```

GitHub tokens stay in `control`. The real model token stays in `egress-model`. Project rules and checks are not mounted into job containers. Job commits come back as a git bundle the engine checks before it takes them.

### Quality-gate pipeline

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart LR
    S["Spec contract"] --> B["Build limits"] --> C["checks.sh<br/>clean container"] --> HO["holdouts.sh"] --> MU["mutation min_score<br/>if set"] --> RV["Reviewers<br/>code, security, UI, UX"] --> CI["Required CI<br/>pinned head SHA"] --> P{"Policy"}
    C & HO & MU & RV & CI -- fail --> X["Rework or stop"]
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class S,B,C,HO,MU,RV,CI factory
    class P decision
    class X blocked
```

### Evidence and audit trail

Every stage transition appends a typed row to `jobs/events.jsonl`; every stage run appends cost, model, agent hash and policy id to `usage.jsonl`. Each row carries the build identity (`hsf 0.2.0+<commit>`) and the active policy revision. Each job keeps a hash-chained `evidence-bundle.json` binding the PR head commit to the spec's criteria, the gate, the reviews and its usage rows; `factory evidence verify <job>` checks it. Every PR body and comment the engine posts ends with `HSF <identity> · policy <id>`.

### Deployment

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart TD
    subgraph DD["Docker Desktop, one host"]
      CTRL["control"] --> L["launcher<br/>Docker socket, no network"]
      L --> J["Job containers<br/>one per stage"]
      J --> EJ["egress-jobs"]
      J --> EM["egress-model"]
      CTRL --> EG["egress"]
      CON["console<br/>read-only, 127.0.0.1, opt-in"]
    end
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class CTRL,L,J factory
    class EJ,EM,EG input
    class CON learning
```

Defined in [`deploy/compose.yaml`](deploy/compose.yaml). `runner: "local"` (the default) runs stages as local processes and is a test harness, not a security boundary. See [deploy/README.md](deploy/README.md).

## 07 / Architecture principles

| # | Principle | How HSF applies it | Status |
|---|---|---|---|
| 1 | Quality by design | Gates and reviews are stages in the loop, not an afterthought | Implemented |
| 2 | Specification-driven development | No build without a spec; acceptance criteria carry stable IDs to review | Implemented in part (`RM-010`) |
| 3 | Independent verification | Builder never reviews its own work; holdouts written before the build and hidden from it | Implemented; cross-lab verification planned (`RM-089`) |
| 4 | Secure by default | Fail-closed merge default; invalid config refuses the run | Implemented (`RM-002`) |
| 5 | Least privilege | Per-stage tools and MCP grants; no GitHub token or real model credential in agent stages | Implemented in docker mode |
| 6 | Human accountability | A person merges by default; only a person changes policy, budgets or modes | Implemented |
| 7 | Evidence over assertions | A bare `PASS` is inconclusive; verdicts cite criteria; evidence posted on the PR | Implemented |
| 8 | Reproducible execution | Clean-checkout gate, cache bypass, pinned head SHA, build identity on every record | Implemented |
| 9 | Modular architecture | Small single-purpose scripts; stdlib-only engine | Implemented; versioned contracts planned (`RM-100`) |
| 10 | Observability and traceability | Append-only logs, policy revisions, dashboard evidence trail | Implemented; signed audit trail in progress (`RM-091`) |
| 11 | Controlled autonomy | Autonomy earned per project against measured thresholds (L1 to L4) | Planned; none earned |
| 12 | Continuous improvement | Reviewer notes filed as issues; report-only post-merge grading; Kaizen reports | Implemented in part; replay benchmark stand-in tested (`RM-099`); journal planned (`RM-068`, `RM-110`) |

**Core operating principles ([build plan v7.1](reference/build-plan.md#four-core-operating-principles), script-enforced targets):**

1. **Zero Lost Work (`RM-109`):** Archive unmerged diffs/bundles before worktree or branch cleanup; record every closed PR's disposition with its commit SHA.
2. **Structured Engineering Journal (`RM-110`, linked to `#310`):** Deterministic per-run and daily summaries under *What Worked / What Didn't Work / What To Do Better Next Time*.
3. **Mistake-to-Guardrail Ratchet & Property Ledger (`RM-111`):** Close every escape, stuck run, CI surprise or review miss with journal root cause + scripted guardrail + fail-then-pass regression test, backed by a per-job property ledger (coverage hash, must-fail-once), stale/missing-check gate and prove-it step.
4. **Continuous Plan-Aligned Self-Optimization (`RM-019`, `RM-063`, `RM-068`, `RM-099`):** Journal → Kaizen → trace replay eval → reviewed improvement PR → 14-day post-merge grading and roadmap alignment.

## 08 / Quality engineering

Each gate below names where it lives. "Project-defined" means HSF runs it but the project supplies the commands.

| Gate | Implementation | On pass | On fail |
|---|---|---|---|
| Project checks (lint, tests, build) | `checks.sh` per project, run by `factory/bin/gate` in a fresh container on a clean checkout, caches bypassed (`FACTORY_GATE=1`) | Job goes to review | Rework round with the log tail; a fail-then-pass is marked `FLAKY` and fails by default (`flaky_policy`); a failure and its retry, each in a test file the branch does not change, pass when every required and every Actions CI check, and each Actions run as a whole, is green on the same head commit (`LOCAL_FAIL_OVERRIDDEN_BY_CI`), waiting up to `ci_override_wait_minutes` for CI still running on it |
| Holdout checks | `holdout` stage writes `holdouts.sh` from the spec before the build; kept out of every other stage ([config](reference/config.md#holdouts)) | Counted in the gate | Gate fails closed; a missing script fails too |
| Mutation threshold | Optional gate `mutation` command and `min_score`, in local mode and, in a checks container, in docker mode (`factory/test_mutation_gate.py`, `factory/test_mutation_docker.py`) | Counted in the gate | Gate fails below `min_score` or with no score |
| Secret scan, dependency audit, complexity | Commented opt-in examples (gitleaks, osv-scanner, lizard) in the `checks.sh` template | Project-defined | Project-defined |
| Protected and risk-tier paths | `protected_paths`, `sensitive_paths`, `risk_tiers` in `config.json` | Normal routing | Tier 1 or protected path fails the gate; tier 2 or sensitive path stops for a person |
| Independent review | `reviewer-code`, `reviewer-security`, `reviewer-ui`, `reviewer-ux` agents with read-only tools; branch-unchanged check after review | `VERDICT: PASS` | `VERDICT: CHANGES` starts a round; a missing review file is retried once; a head that moved past the reviewed one by more than a clean base merge or `changelog.d/` fragments goes back to review before merging |
| Spec contract | `factory/bin/acceptance.py` | Build starts | Narrowed criteria stop the job for a person |
| Required CI | GitHub checks read by the engine; merge pinned to the gate's head commit | Merge allowed by policy | CI round once per pushed commit; red base branch or a check failing on three or more PRs stops the line |
| Merge protection | `unattended_merge` must be `true`; `.claude/hooks/no-hand-merge.py` blocks hand merges | Engine merges with `--match-head-commit` | Person merges |
| Budgets and limits | Stage, job and daily USD budgets; turn, time, command and stall limits; subscription quota thresholds | Stage continues | Stage stopped; job held or sent to a person. A builder at its time limit with a READY `build.md` and its commits goes to the gate; a retried stage that stops again with nothing changed says so in `decision.md` |

**This repository's own CI** ([tests.yml](.github/workflows/tests.yml)) runs `bash scripts/test.sh` on Ubuntu and Windows for every PR and every push to `main`, split into an engine leg and an others leg. A docs-only PR skips the suite, and the classifier fails closed: anything it cannot classify runs the suite. Pull requests are also reviewed by CodeRabbit and Codex against the rules in [AGENTS.md](AGENTS.md#code-review-rules).

There is no SAST, SCA or secret scanning in this repository's CI today.

## 09 / Security architecture

HSF is a supervised pilot, not a certified security boundary. [SECURITY.md](SECURITY.md) has the full control table and residual risks.

| Area | Current control |
|---|---|
| Agent permissions | Per-stage tool lists set by the engine; MCP servers granted per stage with a reason; a tool a server adds later is quarantined until listed |
| Isolation | Docker mode: one container per stage, per-job clone, no project rules mounted, default seccomp and AppArmor; isolation checks run before each job. Local mode is not a sandbox |
| Secrets | GitHub tokens never enter stage environments. The model token lives only in `egress-model`, which injects it for two API paths |
| Authentication and authorisation | Engine uses the operator's `gh` login; `rerun` and `round` act only for the operator or `trusted_logins`; dashboard POSTs require loopback, matching `Host` and `Origin`, and a hash-bound approval |
| Supply chain | Package hosts on an allowlist; trusted package cache written only by `setup.sh` on the base commit; Python engine has no third-party dependencies |
| Code execution | Builder and checks run in job containers; job commits come back as a bundle the engine verifies |
| Audit logging | Append-only events, usage and policy revisions with build identity; evidence bundle per job |
| Controls governance | Central config sets ceilings; projects can only tighten |

**Residual risks, stated plainly:** compromised code in an agent stage can still spend subscription quota through `egress-model` until the stage times out. An allowed package registry could carry data out. Some UI and UX reviewer tools can write outside the worktree in local mode.

**Threat modelling:** no formal threat model is published yet. The controls above address risks named in the [OWASP Top 10 for LLM Applications](https://genai.owasp.org/llm-top-10/): excessive agency (per-stage grants, no tokens in stages), supply chain (egress allowlist, trusted cache) and prompt injection (read-only reviewers; a tool-less summariser for external content is planned, `RM-022`). Mapping to NIST CSF 2.0 and MITRE ATT&CK is not done. No certification or compliance is claimed.

## 10 / Features and capabilities

<a id="status-at-a-glance"></a>

| Capability | Status | Description | Evidence |
|---|---|---|---|
| Central CLI and factory home | Implemented | Onboard, run, loop, status, submit | `factory/bin/factory`, `factory/test_run.py` |
| Onboarding wizard | Implemented | Fixes readiness gaps after asking, tighten-only branch protection | `factory/bin/setup.py`, `factory/test_setup.py` (`RM-086`) |
| Test drive | Implemented | One job, or six scenario jobs, end to end with stand-ins | `factory/test_test_drive.py` (`RM-104`) |
| Deterministic job loop | Implemented | Script-owned stages and transitions | `factory/bin/run`, `factory/bin/job` (`RM-029`) |
| Spec contract | Partial | Stable `AC-n` IDs; no silent narrowing | `factory/test_ac_narrowing.py` (`RM-010`) |
| Deterministic gate | Implemented | `checks.sh` in a clean container, flake handling | `factory/bin/gate` (`RM-042`, `RM-006`) |
| Holdout checks | Partial | Written from the spec, hidden from the builder | `factory/test_holdouts.py` (`RM-070`) |
| Mutation threshold | Partial | Gate `min_score`, local mode | `factory/test_mutation_gate.py` (`RM-090`) |
| Independent reviewers | Implemented | Code, security, UI, UX with read-only tools | `.claude/agents/`, `RM-044`–`RM-048` |
| PR policy rules | Partial | `notify`, `label`, `rerun`, `round`, `stop-line` | `reference/config.md` (`RM-007`) |
| Stop the line | Partial | Cross-PR failures and red base branch | `RM-008` |
| Container isolation | Partial | Slices 1–10 done; job containers still share one network | `factory/test_launcher_docker.py`, `deploy/verify.py` (`RM-005`) |
| Zero-credential model proxy | Implemented | Real token never enters job containers | `deploy/proxy.py`, `scripts/test_egress_proxy.py` (`RM-087`) |
| Budgets and quota gate | Implemented | Stage, job, daily and subscription limits | `RM-033`, `RM-050`, `RM-101` |
| Policy revisions and rollback | Implemented | Append-only config history | `factory/test_policy_revisions.py` (`RM-102`) |
| Hash-bound approvals | Implemented | An approval binds the exact change shown | `RM-103` |
| Evidence bundle | Partial | Hash-chained, HMAC-signed first slice | `factory/test_evidence.py` (`RM-091`) |
| Dashboard | Implemented | Kanban, roadmap view, evidence trail, localhost actions | `scripts/factory-dashboard.py`, `scripts/test_dashboard_browser.py` |
| Concurrency | Partial | Two jobs on disjoint declared paths | `factory/test_concurrency.py` (`RM-049`) |
| Durable claims | Partial | Atomic claim with lease and reclaim; a reclaim is a `claim-reclaimed` row in `events.jsonl` | `factory/test_claims.py` (`RM-014`) |
| Roadmap autopilot | Partial | Read-only check, sync and view | `factory/test_roadmap*.py` (`RM-023`) |
| Post-merge grading | Partial | Report-only, 14 days on | `factory/test_grade.py` (`RM-063`) |
| Versioning and build identity | Implemented | SemVer, identity stamped on every record | `factory/test_version*.py` (`RM-108`) |
| Zero-lost-work job & branch archival | Planned | Archive unmerged diffs/bundles before cleanup; explicit closed-PR disposition | `RM-109` |
| Structured engineering journal | Planned | Deterministic Worked / Didn't Work / Do Better Next Time summaries | `RM-110` (`#310`) |
| Guardrail ratchet & property ledger | Planned | Per-job property ledger (coverage hash, must-fail-once), stale-check gate, prove-it step | `RM-111` |
| CLI harness for Codex and Gemini | Planned | Cross-lab builds and reviews | `RM-088` |
| Cross-lab verification | Planned | `builder_lab != verifier_lab` | `RM-089` |
| Dev council | Planned | Shadow verdicts beside the operator | `RM-066` |
| Deploy, canary and rollback | Planned | | `RM-016`, `RM-071` |
| FullAuto and earned autonomy | Planned | | `RM-021` |

"Implemented" means the code exists and passes stand-in tests, not that a real project has proved it. The [feature register](reference/build-plan.md#feature-register) holds the status of every `RM-NNN` item.

## 11 / Getting started

**Prerequisites:** Python 3, Git 2.28 or newer, bash (Git Bash on Windows), `lsof` on Linux. For real runs: an authenticated GitHub CLI, signed-in Claude Code (`claude auth status`) and a project with meaningful tests and required CI. Model execution uses your Claude subscription. Docker Desktop for container mode.

**Try it without signing in to anything:**

```bash
git clone https://github.com/harry738/HyperSoftwareFactory.git
cd HyperSoftwareFactory
python -m pip install -r requirements.txt
python factory/bin/factory test-drive          # one job, intake to PR, with stand-ins
python factory/bin/factory test-drive --demo   # six scenario jobs on the dashboard
```

`test-drive` makes a throwaway factory home in a temporary folder, uses no network, tokens or Docker, and refuses to run while `FACTORY_HOME` is set. It prints the dashboard address.

**Onboard a real project:**

```bash
export FACTORY_HOME="$HOME/factory-home"
python factory/bin/factory onboard your-org/project-alpha
python factory/bin/factory setup project-alpha    # wizard: fixes each readiness gap after asking
python factory/bin/factory check project-alpha    # readiness checklist; --json for the rows
```

Then edit `$FACTORY_HOME/projects/project-alpha/checks.sh` (the template fails on purpose), review `config.json` and keep `unattended_merge: false`. Label a small issue `factory` with acceptance criteria.

**Run:**

```bash
python factory/bin/factory run project-alpha 42          # one issue
python factory/bin/factory run project-alpha             # the queue
python factory/bin/factory loop project-alpha --every 600 # repeats the queue; picks up a new engine between runs
python factory/bin/factory status project-alpha
python factory/bin/factory archive project-alpha rm <job> [<approval>] [--lost-work]  # RM-109: preview a job's archive and its approval, then remove it under archive.lock
python factory/bin/factory kaizen project-alpha        # Kaizen report, last 7 days (RM-068); --days N, --day [YYYY-MM-DD] [--write] (RM-110), --json; graded merges (RM-063) and ratchet gaps (RM-111)
python factory/bin/factory ratchet project-alpha incident --kind escape --ref E-1 --at 2026-12-01T09:00:00Z --text "bug shipped"  # then: ratchet project-alpha link --ref E-1 --guard <g> --test <t> --commit <sha> (RM-111)
python factory/bin/factory roadmap project-alpha streak   # clean run syncs in a row toward 20; reads only
python factory/bin/factory job project-alpha feedback 42 < note.md
python factory/bin/factory evidence verify <job>
python factory/bin/factory lab-reset codex                # RM-074: clear a lab's down marker; the dashboard shows each lab's stage counts and DOWN
python factory/bin/factory --version
python factory/bin/factory roadmap project-alpha streak  # clean run syncs in a row toward 20 (RM-023)
```

**Dashboard:** `python scripts/factory-dashboard.py`, then open `http://localhost:8020/`. On `127.0.0.1` only, confirmed actions POST to `/pause`, `/resume` and `/sync` (the loop's stop file and a roadmap sync), beside FIX, RETRY, STOP and FEEDBACK.

**Tests:** `bash scripts/test.sh` (the command CI runs). `bash scripts/test.sh engine` and `bash scripts/test.sh others` run the two halves. No GitHub access or model calls.

**Container mode:** set `"runner": "docker"` in `$FACTORY_HOME/config.json` and follow [deploy/README.md](deploy/README.md).

**Troubleshooting:**

| Symptom | Fix |
|---|---|
| Checklist says Claude Code not signed in | A signed-in desktop app does not sign in the CLI: run `claude auth login` |
| Gate always fails | The `checks.sh` template fails until you write the project's commands |
| `checkout:` message stops the run | The project clone has local changes, another branch or has diverged; fix it by hand |
| A second run is refused | One run per project at a time; wait or stop the first |
| Stopping a loop | Create `$FACTORY_HOME/work/<project>/stop`; remove it before the next loop |

More: [operator guide](docs/operator-guide.md) · [full command line](reference/running-the-central-factory.md) · [config reference](reference/config.md) · [agent-assisted onboarding](SKILL.md) · [use cases](USE_CASES.md).

## 12 / Dashboard and user experience

The local dashboard shows a Kanban board per project (a column per stage, cost and time on each card), a read-only roadmap view, and a job drawer that opens on the job's evidence: stage changes, round verdicts and each stage run with its model, cost and policy id. On localhost it offers confirmed `FIX`, `RETRY`, `FEEDBACK` and `STOP` actions; each shows the exact change first and is bound to a hash the server re-checks. Remote or tunnelled views stay read-only. Details: [operator guide, control room](docs/operator-guide.md#control-room).

<img src="docs/assets/dashboard-test-drive.png" width="100%" alt="The local dashboard during factory test-drive --demo: a TEST DRIVE banner, a YOUR CALL banner for job 004 that edits CLAUDE.md, counters for 6 jobs, 1 running, 1 needing you and 4 merged, and a Kanban board with job 006 in REVIEW, job 004 in NEEDS HUMAN after three failed gate rounds, and merged jobs with their cost and round badges." />

A real capture of `factory test-drive --demo` on 2026-12-06, with stand-ins for GitHub and Claude, so no model calls and links point at `example.test`. Run that command to see the board yourself. A capture of a real issue-to-PR run is still planned ([capture plan](docs/demo-capture-plan.md)). The [illustrative animation](docs/assets/factory-flow.gif) is conceptual, not a recording.

## 13 / Roadmap

The [build plan](reference/build-plan.md) (v7.1) is the single roadmap. It numbers every feature `RM-NNN` (`RM-001`–`RM-111`) and orders the work in five phases.

**Delivered (0.2.0, including PR `#237` `sprint/weekend`):** central engine and factory home, onboarding wizard, deterministic loop and gate, independent reviewers, fail-closed merge, budgets and quota gate, container slices 1–9 with the zero-credential model proxy, policy revisions, hash-bound approvals, first slices of holdouts, mutation threshold, signed evidence bundles, durable claims, post-merge grading, Kaizen report and dashboard Kanban/roadmap/evidence views, and versioning. Details in [CHANGELOG.md](CHANGELOG.md).

**Active execution sequence (post-PR `#237`):** **Stage A** hardens self-hosting and CI speed (`changelog.d/` `#305`, 4-way CI sharding `#224`, self-hosting fixes `#307`/`#310`/`#311`/`#333` and `#318`–`#331`); **Stage B** completes Phase 1 live proof (10 supervised real-project jobs + 20 clean `factory roadmap sync` runs); **Stage C** completes `RM-088` multi-lab flat-rate CLI harnesses (`claude -p`, `codex exec`, `gemini -p`, `cursor-agent`) and read-only outside-view market watch (`RM-069`).

| Horizon | Phase | Focus | Exit criterion |
|---|---|---|---|
| **Now** | 1 · Zero-trust kernel and first live proof | Container slice 10 (`RM-005`), CI classification (`RM-003`), PR policy (`RM-007`), serial merge (`RM-009`), roadmap dry-run (`RM-023`), zero-lost-work archival (`RM-109`), ten real jobs (`RM-001`, `RM-032`) | Ten supervised real-project jobs from isolated containers, including a seeded gate failure, a `CHANGES` round, an escalation, a runaway-stage kill and restart recovery. 4 of 10 done |
| **Near term** | 2 · Multi-lab proof-carrying delivery | CLI harness (`RM-088`), cross-lab verification (`RM-089`), holdouts (`RM-070`), mutation and preview (`RM-090`), signed evidence (`RM-091`), structured journal (`RM-110`), guardrail ratchet & property ledger (`RM-111`), shadow Dev council (`RM-066`) | Every accepted PR carries a signed evidence bundle with `builder_lab != verifier_lab` |
| **Medium term** | 3 · Parallel work, multi-project, mission control | Durable scheduler (`RM-014`), parallel DAGs (`RM-092`), run profiles (`RM-015`), second project (`RM-072`), localhost console (`RM-094`) | Three concurrent jobs across two real projects without state corruption |
| | 4 · Delivery, SRE and remote operations | Staging deploy and rollback (`RM-016`, `RM-071`), incident-to-fix loop (`RM-095`), authenticated remote actions (`RM-096`) | One issue reaches healthy staging with rehearsed rollback |
| **Long term** | 5 · Outcome-driven portfolio and open packaging | Roadmap autopilot (`RM-024`–`RM-026`), knowledge graph (`RM-098`), Kaizen replay (`RM-099`), earned autonomy (`RM-021`), open contracts (`RM-100`) | Measured improvement on replay benchmarks; L3/L4 evidence before any opt-in |

Reliability, verification and operational maturity come before new surface area. Design specs for later phases are in [`reference/design/`](reference/design/) and [`docs/specs/`](docs/specs/).

## 14 / Architectural decisions and lessons learned

The build plan's [roadmap decisions](reference/build-plan.md#roadmap-decisions) table is the decision record; each can be reversed only by a reviewed PR to that file. Key decisions:

| Decision | Context and options | Rationale | Consequence |
|---|---|---|---|
| Scripts own control flow | Agent-driven loop vs script loop | The pilot showed script enforcement beat prompt instructions | `factory run` decides every transition; agents only work inside stages |
| Containers are the one engine | Host worktrees with Windows patches vs Docker | Worktrees are not sandboxes, and Windows cost the most debugging time | Local mode kept only as a test harness; Windows patches retired, the Windows code tests still need marked `# Windows:` (`RM-056`) |
| Zero-credential model proxy | Model login inside containers with nested sandboxing vs an external authenticating proxy | Removes the credential from the container and drops custom seccomp and unconfined AppArmor | Agents can still spend quota until timeout; stated as residual risk |
| Fail-closed merge | Merge-by-default vs person-by-default | A missing or mistyped setting must never allow a merge | `unattended_merge` must be the JSON boolean `true` |
| Tighten-only controls | Projects free to relax vs central ceilings | One project must not weaken the factory | Central config sets limits; a looser project is refused |
| Solo operator first, clean contracts | Multi-tenant SaaS vs own portfolio first | Avoids premature platform weight | Versioned contracts (`RM-100`) keep later adoption open |

**Lessons from the fictional demonstrator pilot** (29 jobs over two runs, November 2026; [pilot report](reference/binley/pilot-report-2026-11-21.md)):

- Every escalation came from an always-stop rule, not doubt about quality, so those rules moved into scripts (`RM-039`).
- Acceptance criteria were narrowed or skipped in 3 of 11 jobs. That led to the spec contract and the narrowing rule (`RM-010`, `RM-079`).
- A cached `PASS` hid broken tests. The gate now runs in a clean container with caches bypassed (`RM-042`).
- Reviewers sometimes replied without writing their review file (4 of 18 jobs). The engine now reads only the file and retries once (`RM-048`).
- In docker mode, intake once saw an empty workspace and held a job. The clone is now made when the job is created.

The full list is in [what the pilot validated](reference/build-plan.md#what-binley-validated). Demonstrator jobs do not count toward autonomy.

## 15 / Contributing

1. **Propose:** open an issue describing the problem and acceptance criteria. Every feature cites its `RM-NNN` number from the [feature register](reference/build-plan.md#feature-register) as the last parenthesis of the title; a new feature takes the next free number in the PR that adds it.
2. **Specify before building:** build only from an approved issue or an existing roadmap row, and link it in the PR.
3. **Follow the conventions** in [AGENTS.md](AGENTS.md): stdlib-only engine, `factory/bin/job` as the only state writer, enforcement in scripts rather than prompts, project-neutral agents, plain-Python tests with bare `assert`.
4. **Verify:** run `bash scripts/test.sh` before every push and paste the command and result on the PR, naming the OS it ran on. When the factory builds this repo, its gate checks ([`config/self.example/checks.sh`](config/self.example/checks.sh)) run `scripts/test.sh others`, because `factory/test_run.py` alone outruns the stage limit, and the builder's own checks run only the test files that cover what the branch changed (`scripts/touched_tests.py`); the required CI checks run `factory/test_run.py` on every pull request before merge. A factory job building this repo does not run `scripts/test.sh engine` or `factory/test_run.py` itself; the rule is in [AGENTS.md](AGENTS.md#factory-jobs-leave-the-engine-suite-out).
5. **Keep it small:** about 5 files or 150 changed lines per PR; stack larger changes.
6. **Record it:** update `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md) with the RM number, and update this README and the build plan's status when behaviour changes.
7. **Evidence:** show fail-then-pass for a fix. Required CI must be green on the head commit before merge; the operator merges.

This repository is public: never name a private project, a private repository, a local path or a secret. Diagrams and assets follow the [brand system](docs/brand/brand-system.md).

## Documentation

| Guide | Purpose |
|---|---|
| [Operator guide](docs/operator-guide.md) | Detailed onboarding, configuration and dashboard notes |
| [Running the central factory](reference/running-the-central-factory.md) | Full command line and factory home |
| [Config reference](reference/config.md) | Every configuration key |
| [Build plan](reference/build-plan.md) | Roadmap, feature register, decisions |
| [Security](SECURITY.md) | Controls and residual risk |
| [Use cases](USE_CASES.md) | Walkthroughs |
| [Integrations](INTEGRATIONS.md) | Current and planned components |
| [Onboard with Skill](SKILL.md) | Agent-assisted onboarding |
| [Roadmap file](reference/roadmap.md) | Per-project `roadmap.json` and sync |
| [Reference architecture](reference/software-factory-reference-architecture.md) | Target design |
| [Brand system](docs/brand/brand-system.md) | Visual and documentation standard |
| [Archived READMEs](docs/archive/) | Earlier versions, unchanged |

## Origin and licence

Synthesised from public work on agentic software development, including Factory.ai, Claude Code, Islo, Matt Pocock's skills, Lauren Tan's Poteto Mode and Dexter Horthy's software-factory talk.

**Licence:** [MIT](LICENSE), except `factory/` and `.claude/agents/`, which are GPLv3 (see [factory/LICENSE](factory/LICENSE); from zazencodes-season-3 `src/software-factory-claude-code-v2`, with local patches). Vendored skills keep their own MIT licences.

<div align="center"><b>BUILD WITH AGENTS. VERIFY WITH EVIDENCE.</b></div>
