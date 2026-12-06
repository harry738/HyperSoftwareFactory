<div align="center">

<img src="docs/assets/banner-retro-teal-hyper.png" width="100%" alt="HyperSoftwareFactory. Build with agents. Verify with evidence." />

# HyperSoftwareFactory

**Build with agents. Verify with evidence.**

**An open-source, self-hosted software factory that turns GitHub issues into independently verified pull requests.**

Orchestrate specialist AI agents, enforce engineering standards, control costs and govern delivery across projects from one central control plane.

[![CI](https://github.com/harry738/HyperSoftwareFactory/actions/workflows/tests.yml/badge.svg)](https://github.com/harry738/HyperSoftwareFactory/actions/workflows/tests.yml)
[![Pilot](https://img.shields.io/badge/status-pilot-e8bc70?style=flat-square&labelColor=091b23)](reference/build-plan.md)
[![Claude Code](https://img.shields.io/badge/engine-Claude_Code-55e6bc?style=flat-square&labelColor=091b23)](INTEGRATIONS.md)
[![Python](https://img.shields.io/badge/Python-3.x-7bb7e4?style=flat-square&labelColor=091b23)](requirements.txt)
[![MIT](https://img.shields.io/badge/root-MIT-7bb7e4?style=flat-square&labelColor=091b23)](LICENSE)
[![GPLv3](https://img.shields.io/badge/engine-GPLv3-55e6bc?style=flat-square&labelColor=091b23)](factory/LICENSE)

[Quick start](#quick-start) · [Onboard with Skill](SKILL.md) · [Capabilities](#factory-capabilities) · [Architecture](#how-it-works) · [Evidence](#evidence-and-performance) · [Roadmap](#roadmap)

<img src="docs/assets/banner-assembly-line-retro-sharp.png" width="100%" alt="Illustrative factory assembly line: planning, building, testing, reviewing and policy-controlled decisions." />

<sub>Factory-floor illustration. Merge remains subject to policy, checks and operator approval.</sub>

</div>

> [!IMPORTANT]
> **Supervised pilot.** The central runner has passed end-to-end tests with GitHub and model stand-ins. Its first signed-in run on a real project remains open. The Docker image and network proxy have been locally tested; hard engine/agent separation, Dev council, deployment, rollback and external intake remain incomplete or planned. [Build plan and current status](reference/build-plan.md).

## See the factory

<div align="center">
<img src="docs/assets/factory-flow.gif" width="100%" alt="Illustrative workflow from a GitHub issue through intake, specification, build, verification and decision, with rework and escalation." />
<br/>
<sub>Conceptual animation, not a recording of the running software.</sub>
</div>

**See the evidence:** [Binley pilot report](reference/binley/pilot-report-2026-11-21.md) · [Reproduce the tests](#development) · [Run the local dashboard](#control-room).

Real recordings of issue-to-PR execution, the control room and failed-gate recovery are outstanding. [Demonstration capture plan](docs/demo-capture-plan.md).

## The problem

Coding agents can generate software quickly. They do not, by themselves, provide a governed software delivery lifecycle.

| Challenge | Factory approach |
|---|---|
| Agents drift from requirements | Structured specs and acceptance criteria |
| Code is generated and self-approved | Separate builder and independent reviewers |
| Tests or quality controls can be weakened | Deterministic checks and project policy outside the builder worktree |
| Unpredictable execution costs | Stage, job and daily budgets; a stage that reports no cost is charged its whole stage budget |
| Multiple repositories are difficult to operate | Central CLI and multi-project dashboard |
| Human approval becomes a bottleneck | Evidence-based, progressive autonomy (planned) |
| Failures recur without learning | Event evidence and planned weekly Kaizen |

The factory is not another coding assistant. It is the control plane around coding assistants: **scripts own the workflow; agents perform bounded tasks; evidence and policy govern decisions.**

## Quick start

| Human onboarding | Agent-assisted onboarding |
|---|---|
| Follow the commands below on Linux/WSL. | Give your coding agent [SKILL.md](SKILL.md) and ask it to guide you through a supervised first run. |

**Requirements:** Python 3, Git 2.28 or newer, bash, lsof on Linux, authenticated GitHub CLI, installed and signed-in Claude Code, and a project with meaningful tests and required CI. Model execution may incur costs.

```bash
git clone https://github.com/harry738/HyperSoftwareFactory.git
cd HyperSoftwareFactory
python -m pip install -r requirements.txt

python factory/bin/factory test-drive   # optional: one job end to end with stand-ins, before any sign-in

export FACTORY_HOME="$HOME/factory-home"
python factory/bin/factory onboard your-org/project-alpha
```

`factory test-drive` needs only Python 3, Git 2.28 or newer and bash: no network, tokens, Docker or signed-in Claude. It makes a throwaway factory home in a new temporary folder (printed first and kept afterwards; delete it when done), seeds a tiny demo project with a local bare repo as its origin, and runs one issue through intake, spec, build, gate, review and approval to a PR waiting for you, using the same stand-ins for `gh` and `claude` as `factory/test_run.py`. It starts no service and writes no cron entry. It refuses to run while `FACTORY_HOME` points at a factory home, so it never touches yours. Before the job runs, and again at the end, it prints the dashboard command for that home; `--pace <seconds>` (0-60) makes each stand-in stage wait that long, so the board shows the job move. `factory test-drive --demo` seeds six issues instead (a clean approval, a gate fix, a CHANGES round, a protected-path escalation, a usage-limit hold and a `human-merge` wait) and runs them on the dashboard until you stop it; see [the demo runbook](reference/running-the-central-factory.md#the-test-drive-demo).

Onboarding creates a private clone and project configuration, creates on the repo each label named in `labels` in `config.json` (an existing label is left as it is), and prints a readiness checklist. It shows whether `gh` and the `claude` CLI are signed in (`claude auth status`; a signed-in desktop app does not sign in the CLI, so fix it with `claude auth login`) and which `claude --version` is installed. Its `tests in the repo` row is `yes` for a `test` script in `package.json`, a `tests` or `test` folder, `pytest.ini`, `go.mod` or `Cargo.toml`, or a `test_*.py` or `*_test.py` file that git tracks at any depth (untracked and ignored files do not count).

`factory setup project-alpha` is the onboarding wizard (`factory onboard` offers to start it when run in a terminal). For each checklist row it can fix, it explains the gap, shows the exact change and makes it only when you answer `y`: head branches deleted on merge, the repo allowing `merge_method`, branch protection on the base branch (a PR and the CI checks that run on PRs required, force-pushes and deletion forbidden; tighten-only, so an existing stricter setting is kept, and it is changed only when this login can read it), the factory's labels, `checks.sh` and `setup.sh` from the command it detects (`npm test`, `pnpm test`, `yarn test`, `go test ./...`, `cargo test` or `python -m pytest`, which you can edit), and a CI workflow running the same commands, `AGENTS.md` and `CONTEXT.md`, which go to one PR on the branch `factory/onboarding` for you to merge. A file already on the base branch is never overwritten. Settings changes use the login `gh` has; when it lacks Administration: read and write, the wizard says to run it under an admin login, with the settings page. The `token scopes` row warns when `gh` uses a classic token. `factory setup project-alpha --fix <id>` makes one row's change without asking; the ids are in `factory check --json`. With `--approve <hash>` it makes it only if the row, and a digest of what the fix will send or write (the protection PUT body, the labels, the file text), is still exactly the one approved (`RM-103`). Only the dashboard's FIX sends `--approve`: `--fix` without it, typed by a person at the command line, is not bound to any hash.

Before running:

1. Implement the project's `checks.sh` under `$FACTORY_HOME/projects/project-alpha/` (the template deliberately fails).
2. Review `config.json`, protected/sensitive paths, risk tiers, budgets and base branch; keep `unattended_merge: false`. An unattended merge needs the JSON boolean `true`: a missing key or any other value means a person merges, so a project that relied on the old default must set the key explicitly. `model_ladder` lists models best first: when a stage's model is unavailable (usage limit, no access, or a CLI too old for it), the stage moves to the next one down. A project onboarded before the key existed has no fallback until it adds it. `mcp` grants MCP servers stage by stage: each entry gives a `server` definition, a `why` and the `stages` that may use it (for example `builder`), and optionally the `tools` they may call. A tool a server adds after its first use is quarantined until the operator lists it in `tools` ([config reference](reference/config.md#mcp)). No stage gets any other server, and the readiness checklist lists each grant and its reason. When `checks.sh` fails, the gate runs it once more; a fail then a pass is a flake, marked `FLAKY: yes` in `checks.md` and logged to `flakes.jsonl` in the jobs folder. `flaky_policy` decides it: `"fail"` (the default, and any value but `"pass"`) fails the gate, `"pass"` passes it. `stage_command_timeout_minutes` (default 30) is the longest one shell command in a stage may run, so a long test suite runs in one command; it is capped at `stage_timeout_minutes` and at `stage_stall_minutes` (default 35). The stall clock sees only the CLI's own events, and the CLI sends none while a command runs, even if the command prints, so a project that raises the command limit raises the stall limit above it too. A project onboarded with the old 20-minute stall limit gets 20-minute commands until it raises that limit. `pr.rules` is the PR policy: an ordered list, run for every open PR at the start of each run, where the first match wins. Each rule has an `if` (`draft`, `factory`, each `true` or `false`; a factory PR is a same-repo PR on a job's branch), a `then` and a `why`. `then` is `notify`; `label`, with a `label` to add; `rerun`, which re-runs the PR's failed GitHub Actions runs once per pushed commit; `round`, which sends a waiting job's PR back to the builder once per pushed commit, inside its round budget; or `stop-line`, which records the PR in `stopped-checks.json` and holds its job's CI round while the rule matches. `rerun` and `round` act only on a factory PR whose author is the operator or on `trusted_logins`, and every rerun, round, stop and refusal is a row in `events.jsonl`. `update` and `merge` are not built: a rule naming them refuses the run. A PR no rule matches is notified. An invalid policy refuses the run, and the readiness checklist names the rule and the field. `risk_tiers` maps paths to tiers `"1"`, `"2"` and `"3"` (`RM-013`): a branch that changes a tier 1 path fails the gate as a protected path does, and one that changes a tier 2 path is an always-stop, so a person merges it; tier 3 changes nothing yet. The readiness checklist's `risk-tiers` row says whether any path is mapped ([config reference](reference/config.md#risk_tiers)). `schema_version` (`RM-108`) is the schema of the project's and the central `config.json`: onboard and every run refuse a newer or unknown one, and a missing one is read as `1` and reported by the checklist's `schema-version` row. Each stage run's `usage.jsonl` row records `agent_sha256`, the sha256 of the agent definition it ran with, and `checks.md` records `CHECKS_SHA256`, the sha256 of the `checks.sh` the gate ran. `holdouts` (`RM-070`, off by default) has a `holdout` stage write `holdouts.sh` from `spec.md` before the first build, and the gate runs it after `checks.sh`, so a failing or missing one fails the gate ([config reference](reference/config.md#holdouts)). An optional `projects/project-alpha/policy.md` (`RM-060`) is copied into each review round for the reviewers to cite, its sha256 goes on their usage rows as `policy_md_sha256`, and a `policy.md` that is a link or a folder stops the review (checklist row `policy-md`). A project can keep a context pack per stage at `context/<agent>.md` in its config folder (`RM-018`), for example `context/builder.md`: the stage gets it after the agent's own instructions, its row records the pack's sha256 as `context_sha256` (null without one), and a pack that is not UTF-8 stops the stage.
3. `$FACTORY_HOME/config.json` is the factory-wide configuration, read by every project and never written by the engine. `runner` says how agent stages, `checks.sh` and `setup.sh` run: `local` (the default) starts them as local processes; `docker` runs each agent stage, each `setup.sh` run and the gate's `checks.sh` in its own job container through the launcher in [deploy/](deploy/README.md), with a trusted package cache per project, written only by `setup.sh` on the base branch's commit, and a private cache per job. In `docker` mode each job has its own git clone, in which the engine runs no git: its commits come back as a bundle that the engine checks before it takes them. The gate checks a clean checkout of the job's commit, with `setup.sh` and `checks.sh` each in a new job container, never the builder's clone. Any other value refuses the run. A project's `config.json` cannot set it. Its `containers` block states the most any project's job containers may do: the permitted images and hosts, and the CPU, memory and process limits. A project's own `containers` block picks at or below them, and a project that sets nothing gets the base image, the base hosts and the default limits; a project outside a limit is refused at onboarding and at the start of every run, naming the setting ([reference/config.md](reference/config.md#central-container-limits)). Top-level numeric run limits (`job_budget_usd`, `daily_budget_usd`, `stage_budget_usd`, `stage_max_turns`, `stage_timeout_minutes`, `stage_command_timeout_minutes`, `stage_stall_minutes`, `quota_5h_pct`, `quota_7d_pct`) are enforced the same way: a project looser than a central cap is refused naming the setting, and a central `job_budget_usd` ceiling also constrains existing resumed jobs ([reference/config.md](reference/config.md#central-run-limits)). When the 5-hour or 7-day subscription window reaches `quota_5h_pct` or `quota_7d_pct`, `factory run` halts before starting a stage until the reset; a mid-stage usage-limit cut holds the job and resumes its session on a later run unless a fresh reading taken during the stage (with no unmeasured 429 after it) shows both windows below their thresholds, in which case the stage retries or falls down `model_ladder`, and a stage held in 3 runs without finishing fails instead of holding again, recording `why` on its usage row. Every run records changes to either `config.json` as append-only rows in `$FACTORY_HOME/policy-revisions.jsonl` and stamps the active `policy` id on `usage.jsonl` and `events.jsonl` rows, beside the build identity as `hsf` (`RM-108`), which also goes on each policy revision, each `roadmap.runs.jsonl` line and `job.json` (`created_by`, and `stage_runs` with the identity per stage and round), and every PR body and comment the engine posts ends with the line `HSF <identity> · policy <id>`; `factory config history` lists revisions and `factory config rollback <rev>` restores one as a new revision ([reference/config.md](reference/config.md#policy-revisions)). Each job also keeps a signed, hash-chained `evidence-bundle.json` binding its PR's head commit to the spec's acceptance criteria, the gate, the reviews, its usage rows and those policy revisions. `factory evidence verify <job>` checks it ([reference/config.md](reference/config.md#evidence-bundles)).
4. Provide `AGENTS.md` or `CLAUDE.md` and `CONTEXT.md` in the project. Enable required CI and branch protection.
5. Keep the factory home and credentials outside public repositories.

Label a small issue `factory` with acceptance criteria. Then run:

```bash
python factory/bin/factory run project-alpha 42
python factory/bin/factory status project-alpha
python factory/bin/factory submit project-alpha task.json   # RM-106: file {"title", "acceptance_criteria": [...]} as a queued issue; prints {"issue": N} JSON
python factory/bin/factory status project-alpha 42        # RM-106: that issue's job stage, PR and evidence path as JSON
python factory/bin/factory kaizen project-alpha   # the Kaizen report for the last 7 days (RM-068); --days N, --json
python factory/bin/factory check project-alpha   # the readiness checklist again; --json for the rows
python factory/bin/factory setup project-alpha   # the onboarding wizard: fix each row it can, asking first
python factory/bin/factory roadmap project-alpha check   # check projects/project-alpha/roadmap.json; reads only
python factory/bin/factory roadmap project-alpha sync    # compute each item's status and rank into roadmap.status.json; write ROADMAP.md; log the sync in roadmap.runs.jsonl; report a stale published snapshot
python factory/bin/factory roadmap project-alpha view    # print ROADMAP.md; --table prints the snapshot table; reads only
python factory/bin/factory roadmap project-alpha streak  # count clean run syncs in a row toward 20; reads only
python factory/bin/factory config history                # list append-only policy revisions from policy-revisions.jsonl
python factory/bin/factory config rollback 2             # restore revision 2 to its config.json as a new revision
python factory/bin/factory grade project-alpha           # grade factory merges 14+ days old: reverted, hot-fixed or clean, into jobs/grading.jsonl; report only (RM-063)
python factory/bin/factory --version                     # the build identity, e.g. hsf 0.1.0+abc1234 (RM-108); in the image, from HSF_REVISION
# Process the project's queue when ready:
python factory/bin/factory run project-alpha
# Or work it every 600 seconds until a stop file appears:
python factory/bin/factory loop project-alpha --every 600
touch "$FACTORY_HOME/work/project-alpha/stop"   # from another terminal: stop the loop after its current run
# Answer a job that stopped for a person (retry, feedback, reject, stop; stdin passes through). Pick one:
python factory/bin/factory job project-alpha retry 42                # a limit stopped it: shows it and prints an approval
python factory/bin/factory job project-alpha retry 42 <approval>     # put it back where it stopped, if it has not changed
python factory/bin/factory job project-alpha feedback 42 < note.md   # or, waiting in needs-human: another round with your note
```

The scripts in `factory/bin/` other than `factory` need both `FACTORY_HOME` and `FACTORY_PROJECT`, which `factory run` and `factory job` set for them; without both, a script stops and says how to set them. It also stops when `FACTORY_PROJECT` is not a plain folder name or the project has no `config.json`.

Replace 42 with your issue number. Every run first fast-forwards the project's clone to `origin/<base>` and prints the commit it reads from. A merged job's working copy is not deleted at the merge: each run deletes merged jobs' copies in the background from its start, and once more after its last job, only inside the project's worktrees area and never through a link; a refused or failed delete is a `cleanup` row in `events.jsonl` and does not fail the run (`RM-083`). A clone on another branch, with uncommitted changes, that git cannot read, that cannot fetch or that has diverged stops the run with a `checkout:` message and is left untouched. The loop waits 600 seconds after each run ends, then starts the next. The stop file, `$FACTORY_HOME/work/project-alpha/stop`, takes effect only after the current run exits. The loop does not delete it, so remove it before you start the loop again. A second run for the same project, from `factory run` or another loop, is refused while one is in progress. Each run also claims a job before it moves it, with a lease renewed each step (`RM-014`): a job another run holds is left, and an expired lease is reclaimed as a `claim-reclaimed` row in `events.jsonl`. To stop a hung run, create the stop file, then end the `run` process (or press Ctrl+C in the loop's terminal). The job stays in the stage it last recorded, as after a failed stage, and the next run resumes it: within five minutes of the kill the job's claim still holds it, and after that the run prints a `recovery:` line and resumes it (`RM-014`). Review checks, PR evidence and the operator decision before merging. No packaged pip CLI or production-ready FullAuto is claimed. [Running the central factory](reference/running-the-central-factory.md) covers the full command line, the factory home, `job` commands for one project and asking for another round from a pull request.

### Control room

```bash
python scripts/factory-dashboard.py
# Open http://localhost:8020/
```

The local dashboard (`http://localhost:8020/`, the pixel layout; the previous layout is at `/dashboard.html`) shows a board per project from the private factory home or legacy registry, plus GitHub PRs using authenticated `gh`. It reads the project list again on each page load. For a test-drive home, start it with the command `factory test-drive` prints: without that env it reads `~/factory-home`, your real home, and asks the real `gh` and `claude`. On a test-drive home the board says it runs on stand-ins. Its Settings page (the `SETTINGS` button) shows a factory-home project's readiness checklist (`factory check`), with a confirmed `FIX` button (`RM-086`) on each row the wizard can fix — showing the exact change and, when confirmed, running `factory setup <project> --fix <id> --approve <hash>` (localhost `Host`, matching `Origin`, JSON body; the hash is of the row the page showed and a digest of what the fix will write, so a row or payload that changed since is not fixed, `RM-103`) — plus its job, stage and daily budgets with today's spend, models, MCP grants, gate limits, paths and the full `config.json`, with values under secret-looking keys and MCP `headers`/`env` values shown as `[hidden]` (MCP `url` and `args` are shown unchanged, so keep MCP credentials in `headers` or `env`, never in `url` or `args`). Other settings are changed in `config.json` or with the `factory` command. The board is a Kanban (`RM-075`): a column per stage (intake, spec, build, gate, review/approve, council, merging, needs human, merged), each card with its cost and time in its current stage (from `jobs/events.jsonl`), and a card opens the job's drawer with its event trail. Below the board, the Roadmap view (`RM-084`) shows a factory-home project's roadmap as the last `factory roadmap <project> sync` wrote it: a count and a bar per status, each stage with the current one marked, the ready items by rank, and every item by stage, filterable by status. It is read-only and computes nothing. A factory-home job's drawer has a confirmed `RETRY` button when a limit stopped the job, `FEEDBACK` (a text box) while it waits for a person after a build, and `STOP` while it runs (`RM-094`). Each first shows what it would do: `RETRY` shows what `job retry <job>` prints and sends back its approval, which `job retry <job> <approval>` re-checks; `STOP` shows the job's stage, round and PR, and the server re-checks that approval against `job.json` before it runs `job stop <job>` (the job goes to needs-human, as when a limit is hit; a stage already running is not killed); `FEEDBACK` shows the job's stage, round and PR, and its approval also binds the exact text (plain text, at most 4000 characters), which the server re-checks against `job.json` before it passes the text on stdin to `job feedback <job>`, as a `/factory` PR comment does: the builder reads it as `feedback-<k>.md` in a new round. Each approval check is a row in the project's `jobs/events.jsonl`. POST `<slug>/pause` and `<slug>/resume` create and remove the project's stop file, and POST `<slug>/sync` runs `factory roadmap <project> sync`, each previewed and approval-bound the same way (no buttons yet). These POSTs need a loopback client as well as the `Host`, `Origin` and JSON checks above. Under the v7.0 roadmap, localhost (`127.0.0.1`) may expand to further explicitly confirmed operator triage actions (Phase 3, `RM-094`), while remote/tunnelled views (`RM-057`) remain read-only until authenticated audited actions in Phase 4 (`RM-096`). [Use cases](USE_CASES.md).

A job opens on its evidence (`RM-107`): its stage changes, round verdicts and each stage run with its agent, model, class, cost and policy id, with estimated costs, quota holds, MCP quarantine and hash-bound approvals flagged. It reads only the job's `job.json` and `usage.jsonl` and the jobs folder's `events.jsonl`, and shows only named fields. The job's files follow.

## Factory capabilities

<table>
<tr><td width="50%"><b>01 / ORCHESTRATE</b><br/>Central CLI, durable job state, GitHub issue intake, bounded retries.<br/><sub>Implemented; stand-in tested</sub></td><td width="50%"><b>02 / ENGINEER</b><br/>Specifications, headless Claude Code, per-job worktrees, project context.<br/><sub>Implemented; stand-in tested</sub></td></tr>
<tr><td><b>03 / VERIFY</b><br/>Deterministic gates, independent code/security/UI/UX review, PR evidence.<br/><sub>Implemented; stand-in tested</sub></td><td><b>04 / GOVERN</b><br/>Risk/path routing, approval rules, cost/time caps, protected paths.<br/><sub>Implemented; hard isolation incomplete</sub></td></tr>
<tr><td><b>05 / OPERATE</b><br/>Local project dashboard, job status and append-only events.<br/><sub>Implemented; web console planned</sub></td><td><b>06 / IMPROVE</b><br/>Dev council, holdout checks, Kaizen, market watch, earned autonomy.<br/><sub>Holdout checks slice 1 built (RM-070); the rest planned</sub></td></tr>
</table>

**Status language:** implemented means code exists, not that a real project has proved it. Pilot evidence is from the fictional Binley demonstrator; stand-in tests verify scripted behaviour, not model quality or production security.

[Configuration and detailed implementation status](reference/build-plan.md) · [Security and residual risks](SECURITY.md) · [Use cases](USE_CASES.md)

## Integration ecosystem

| Current | Validated in part | Planned / research |
|---|---|---|
| Claude Code, GitHub / gh, Git, Python, bash | Docker image, launcher and network proxy | Codex CLI, Gemini CLI, Cursor CLI (flat-rate harnesses), Grok Bot (drop-folder market watch), Hermes on Telegram, 3-lab Dev council |
| Local multi-project dashboard | Central runner stand-in tests | Context7, Modern Web Guidance, Crawl4AI, paid multi-provider API layer (Phase 5) |

[Full integration matrix](INTEGRATIONS.md). Claude Code is the current development engine; Phase 2 introduces a thin CLI Harness Adapter (`claude`, `codex`, `gemini`) for cross-lab verification on flat-rate subscriptions, Phase 3 adds `cursor-agent` overflow workers, and Phase 5 adds the paid multi-provider API layer.

## How it works

### 01 / The working factory

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart TD
    I["GitHub issue"] --> T["Intake"] --> S["Specification"] --> B["Builder / worktree"]
    B --> G{"Deterministic gate"}
    G -- FAIL --> F["Bounded repair"]
    F --> B
    G -- PASS --> R["Independent reviewers"]
    R -- CHANGES --> F
    R -- ACCEPT --> A{"Policy / approver"}
    A -- Human required --> H["Operator"]
    A -- Permitted --> P["PR / merge decision"]
    H --> P
    F -- Limit reached --> H
    P -. CI / PR feedback .-> B
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class I input
    class T,S,B,G,R,P factory
    class A,H decision
    class F blocked
```

The deterministic runner owns orchestration; `factory/bin/job` is the state writer. The engine performs GitHub operations, and agent stages run without GitHub tokens in their stage environment. Checks and reviewer-requested changes trigger bounded rework (three rounds by default). A failed check that also fails on three or more open PRs stops the line: it starts no round until fewer PRs fail it, and the run says so once. A failed check or commit status on the base branch's newest commit stops the line too, required or not: no CI round starts and nothing merges until every check on its newest commit has finished green. A job ready to merge waits in merging while the rest of the run goes on. A reviewer verdict cannot override required CI or protected paths. The default supervised posture requires operator approval.

### 02 / Central multi-project control plane

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart TD
    C["Factory CLI / scripted controller"] --> F["Private FACTORY_HOME"]
    subgraph P["Project workspaces"]
      A["Project A config / checks"] -. policy .-> WA["Clone / worktrees A"]
      B["Project B config / checks"] -. policy .-> WB["Clone / worktrees B"]
    end
    F --> A & B
    C --> WA & WB
    WA --> GA["Agents / gate / PR A"]
    WB --> GB["Agents / gate / PR B"]
    GA --> E["Job records / events"]
    GB --> E
    E --> D["Local dashboard"]
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class C,F,WA,WB,GA,GB,D factory
    class A,B decision
    class E input
```

Project configuration is outside the builder worktree. This is logical separation, not a guarantee of host or tenant isolation. A second real project is a roadmap milestone.

### 03 / Security and trust boundaries

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart TD
    O["Operator / private policy"] --> E["Scripted engine"]
    G["GitHub / required CI"] <--> E
    E --> A["Agent stage / worktree"]
    A --> V["Gate / independent review"]
    V --> E
    E --> H{"Merge permission"}
    H -- Stop --> O
    E -. target hard boundary .-> S["Engine / agent isolation"]
    S -. planned assurance .-> N["Validated secret and egress controls"]
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class G input
    class E,A,V factory
    class O,H decision
    class S,N learning
```

| Enforced / implemented | Incomplete / target |
|---|---|
| Script-owned transitions, external checks, label/path policy, bounded repair, scoped review tools and branch-unchanged checks | Hard engine/agent user separation; production-validated host and secret isolation; complexity gate |
| Docker image/proxy tested locally | Signed-in end-to-end container run |
| Append-only events and PR evidence | Stronger audit integrity and independent holdout assurance |

Some UI/UX reviewer tools can still write outside the worktree. Worktrees are not sandboxes. [Security guidance](SECURITY.md) · [Hard rules](CONTEXT.md).

### 04 / Target lifecycle

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart TD
    S["External signals / planned"] -.-> I["GitHub intake"] --> B["Spec / build"] --> V["Verify / review"]
    V --> A{"Policy / operator"}
    A --> P["PR / merge"]
    P -.-> D["Deploy / rollback"]
    D -.-> M["Monitor"]
    M -.-> K["Weekly Kaizen"]
    K -. improvement issues .-> I
    V -. shadow decisions .-> C["Dev council"]
    C -. advisory .-> A
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class S input
    class I,B,V,P factory
    class A decision
    class C,D,M,K learning
```

Dashed links indicate target functionality. The [build plan](reference/build-plan.md) takes precedence over the [reference architecture](reference/software-factory-reference-architecture.md) where they differ.

## Evidence and performance

<div align="center">

| 29 | 10 | ~$2.50 | $90.15 |
| :---: | :---: | :---: | :---: |
| Jobs across two demonstrator runs | Merged PRs in first run | First-run agent cost per job | Agent cost for second run (18 jobs) |

</div>

**First run, by 22 Nov 2026:** 11 jobs; ten merged (one by the factory, nine by people), one rejected at intake. Eight of the human merges followed policy escalations. **Second run, 23 Nov:** 18 jobs; 15–90 minutes per job at concurrency 1.

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#091b23","primaryColor":"#18343d","primaryTextColor":"#e3eeef","primaryBorderColor":"#55e6bc","lineColor":"#7bb7e4","secondaryColor":"#10262f","tertiaryColor":"#10262f","clusterBkg":"#10262f","clusterBorder":"#3d7470","edgeLabelBackground":"#10262f","fontFamily":"monospace"}}}%%
flowchart LR
    J["11 pilot jobs"] --> F["1 factory merge"]
    J --> H["9 human merges"]
    J --> R["1 intake rejection"]
    classDef factory fill:#18343d,stroke:#55e6bc,color:#e3eeef
    classDef input fill:#18343d,stroke:#7bb7e4,color:#e3eeef
    classDef decision fill:#18343d,stroke:#e8bc70,color:#e3eeef
    classDef blocked fill:#18343d,stroke:#f27e75,color:#e3eeef
    classDef learning fill:#18343d,stroke:#bdabed,color:#e3eeef
    class J input
    class F factory
    class H decision
    class R blocked
```

Binley is a fictional demonstrator with no production deployment or users. The pilot validated the earlier mechanism, not production autonomy or the new central engine on a real project. Only the first job has a written pilot report. [Pilot report](reference/binley/pilot-report-2026-11-21.md) · [Build plan: what Binley validated](reference/build-plan.md#what-binley-validated).

### What we will measure

| Dimension | Metric |
|---|---|
| Velocity | Issue-to-PR cycle time |
| Quality | First-pass verification and defect escape |
| Economics | Agent cost per verified change |
| Reliability | Job completion, retries and failures |
| Autonomy | Human intervention and policy escalation |
| Effectiveness | Acceptance criteria coverage |
| Improvement | Change in outcomes over time |

These are proposed scorecard metrics, not claimed measurements. Event-log automation is future work.

## Autonomy and governance

Autonomy is earned **per project**, through measured work on a real project. None has been earned yet.

| Level | Capability | Evidence threshold |
|---|---|---|
| L1 | Issue to approved PR; operator merges | Ten measured real-project jobs |
| L2 | Measured independent verification | Twenty jobs independently assessed against reviewers |
| L3 | Low-risk merge | Council agrees with operator over twenty jobs, then twenty low-risk merges without escape |
| L4 | Low-risk signal to deploy | L3 sustained four weeks |

FullAuto is a planned operator-selected alternative, not built. Hard policy boundaries and required checks must still apply. [Autonomy criteria and FullAuto](reference/build-plan.md#fullauto-mode).

## Target architecture

Design direction, not live deployment. Signals, council decisions, deployment, monitoring and Kaizen are target-state capabilities. The [build plan](reference/build-plan.md) decides what is built and what comes next.

```mermaid
flowchart LR
    S["Signals"] --> I["Intake"] --> T["Triage"] --> SP["Spec"] --> B["Build"] --> V["Verify"] --> D["Deploy"] --> M["Monitor"] --> L["Learn"]

    SP -.- G1{{"Dev council<br/>advisory, shadow first"}}
    D -.- G2{{"Deploy risk<br/>gate"}}
    L -.- K[["Weekly Kaizen"]]
    K -. "improvement items" .-> I

    classDef gate fill:#fff3cd,stroke:#d39e00,color:#000
    class G1,G2 gate
```

Eight stages, two gates, one weekly Kaizen review, and five security boundaries.

| Document | What it covers |
|---|---|
| [Reference architecture](reference/software-factory-reference-architecture.md) | The vision: stages, gates, verification, security, observability |
| [Build plan](reference/build-plan.md) | Operating model, release sequence, engine tasks, decisions |
| [Multi-project architecture](reference/factory-multi-project-architecture.md) | How one factory serves many project repositories |
| [Context7](reference/context7-docs-mcp.md), [Modern Web Guidance](reference/modern-web-guidance-google-mwg.md) | Planned build-floor integrations |

### Dev council

A Chair and three seats (Architect, Risk and Product), drawn from different model vendors, debate a job that would otherwise go to the operator. It starts in shadow mode: it records a verdict, and the operator's decision still counts. It earns merge power only after it has agreed with the operator for long enough. Until then its verdicts are advisory, and always-stop rules outrank them.

### Signal intake

Social links, bug reports, customer feedback and alerts enter a triage queue and are routed to a project. External content is untrusted, so a tool-less model call summarises it before any agent that can write code sees it.

### Build and independent verification

An approved spec is built by Claude Code in an isolated worktree, following a playbook for each task type. The build gets three review-fix rounds by default (`max_rounds` in `factory/config.json`), and operator feedback grants a fresh budget. Verifiers run as a separate job with read-only tokens, and their checkout is mounted read-only, so they cannot change the code they review. A read-only token alone does not stop local file writes: a tester writes tests from the spec alone, a reviewer checks standards and the spec, a lint check looks at complexity, a scanner covers supply chain, credentials and egress, and a behavioural verifier runs the change as a user would.

### Security boundaries

| Boundary | What it blocks |
|---|---|
| **Isolation** | An agent touching the host or other projects |
| **Egress** | Any destination not on the allowlist |
| **Supply chain** | Unapproved package hosts |
| **Credentials** | Real secrets entering the agent sandbox |
| **Budget** | Runs exceeding a hard USD, token or time cap, and unpinned model versions |

### Observability and Kaizen

Every stage transition appends one event row. A weekly review reads failures, cost, cycle time and escape rate from that log and records improvement items.

## Hard constraints

1. **No unreviewed output.** Every PR is reviewed by at least one independent verifier.
2. **Evidence-based verification.** A bare "PASS" counts as inconclusive.
3. **Anti-slop gate.** A complexity increase above 50% on touched files blocks the PR for architecture review.
4. **A bounded round budget.** Each job starts with a budget of review-fix rounds, three by default (`max_rounds` in `factory/config.json`). Operator feedback grants a fresh budget. This stops agent cycles from running forever.
5. **Secrets stay outside the sandbox.**

The target is to enforce these by the platform (branch protection, token scopes, runner budgets) rather than by agent instructions. The working factory enforces the round budget and the evidence rule in its scripts today, and a code review that gives FAIL, or no verdict, for any acceptance criterion ID in the spec counts as CHANGES, never a pass. When the factory merges, it pins the commit its merge gate passed: if anything is pushed to the branch after the gate, GitHub refuses the merge and the job goes to a person. After CI passes and before it merges, it re-checks the base branch and the always-stop rules, and hands the job to a person if the base keeps moving. A PR merged outside the factory is recorded as merged without checking the factory's review evidence. Required GitHub reviews and branch protection are separate controls, and they do not verify that evidence.

## Use cases

| Scenario | What to inspect |
|---|---|
| Deliver a small feature or bug fix | Spec, tests, reviews and PR |
| Recover from a failed check | Gate output, bounded rework and stop |
| Escalate a protected or sensitive change | Policy decision and human handoff |
| Operate multiple projects | Local boards and PR status |

[Walkthroughs and commands](USE_CASES.md).

## Roadmap

### Strategic north star

**Build a continuously improving AI-native engineering company, capable of delivering Michelin-quality software at scale.** HSF begins as a supervised, self-hosted production engine for a solo operator's portfolio. Its long-term ambition is to coordinate product, architecture, engineering, independent assurance, security, SRE and continuous improvement under human-defined objectives and governance.

| Horizon | What we aim to prove |
|---|---|
| **Crawl — build the factory** | Secure execution; HSF develops candidate versions of itself under independent control; a separate fictional application pilot; quality evidence and operator-approved learning. |
| **Walk — build the engineering company** | Multiple projects, parallel engineering, reusable plugins, shared knowledge, Mission Control and operational recovery. |
| **Run — build the autonomous enterprise** | Proactive product discovery, outcome-linked portfolio decisions and bounded self-improvement, with earned autonomy. |

**Quality before scale.** Source requirements and dependencies responsibly, preserve architectural intent, reject unnecessary complexity and independently verify usable software. The 100× ambition is verified outcomes per operator hour, subject to quality, security and cost constraints — not a measured result or a claim about code-generation speed.

**Reuse before reinvention.** Evaluate established open-source solutions and architectural patterns through narrow replaceable interfaces. HSF retains authority over execution, security, evidence and merge decisions. Learn from upstream engineering experience, community pain points and internal telemetry; validate improvement proposals before adoption.

[Read the 100× strategic master plan](reference/build-plan.md#100-strategic-master-plan--crawl-walk-run) for the horizons, adoption candidates, Kaizen loop and future customer discovery hypotheses. These are long-term proposals, not new release commitments. The current five-phase delivery sequence and all autonomy gates remain unchanged.

### Technical delivery roadmap

One roadmap: the [build plan](reference/build-plan.md) (v7.0 proposed). It sets the 5-phase `RM-NNN` delivery sequence, contracts, decisions and feature register (`RM-001`–`RM-100`). Its [product direction](reference/build-plan.md#product-direction) sets the solo-founder-first, open-standard-by-contract strategy (Option C). Its [roadmap autopilot](reference/build-plan.md#roadmap-management--the-roadmap-autopilot) section describes how each project's roadmap stays current. The phases and exit criteria are summarised here.

**Now: Phase 1 — Zero-Trust Kernel & First Live Proof.** Next are container isolation completion (`RM-005` slice 10 and upgrading slice 8 to the Zero-Credential Authenticating Egress Proxy `RM-087`), the onboarding wizard (`RM-086`), the first supervised jobs on a real project (`RM-001` / `RM-032`), CI classification (`RM-003`), PR policy (`RM-007`) and serial merging (`RM-009`).

| Phase | Focus | Exit |
|---|---|---|
| Phase 1 — Zero-Trust Kernel & First Live Proof | Container isolation (`RM-005`, slices 1–9 merged, slice 10 open), Zero-Credential Authenticating Egress Proxy (`RM-087`, implemented & CI-verified on Ubuntu AppArmor + Docker Desktop), onboarding wizard (`RM-086`), fail-closed merge, CI classification, PR policy, stop-the-line, serial merge, RA-1 dry-run | Ten supervised real jobs from isolated containers, including a seeded gate failure, a `CHANGES` round, an escalation, a runaway-stage kill and restart recovery |
| Phase 2 — Multi-Lab Proof-Carrying Delivery | CLI Harness Adapter (`claude`, `codex`, `gemini`; `RM-088`), quota-aware router (`RM-074`), cross-lab verification & red-team (`RM-089`), unseen holdouts (`RM-070`), mutation & ephemeral preview (`RM-090`), advisory security scan (`RM-085`), Signed Evidence Bundles (`RM-091`), 3-lab Shadow Dev Council (`RM-066`) | Every accepted PR carries a Signed Evidence Bundle with `builder_lab != verifier_lab` at $0 incremental API spend; shadow council logged over 20 jobs |
| Phase 3 — Parallel Swarm, Multi-Project & Mission Control | Durable scheduler (`RM-014`), contract-first parallel DAGs (`RM-092`), project run profiles (`RM-015`), Cursor CLI overflow (`RM-093`), second project (`RM-072`), localhost interactive console & Roadmap/Kanban views (`RM-094`, `RM-084`, `RM-075`, `RM-057`) | Three concurrent jobs across two real projects without state corruption or budget violations; worker-loss recovery proved; localhost actions audited while remote console stays read-only |
| Phase 4 — Autonomous Delivery, SRE & Remote Copilot | Staging/canary deploy & rehearsed automatic rollback (`RM-016`, `RM-071`, `RM-062`), autonomous incident-to-fix SRE loop (`RM-095`), Hermes on Telegram & authenticated remote actions (`RM-017`, `RM-067`, `RM-096`), Grok Bot drop-folder market watch (`RM-022`, `RM-069`) | One issue reaches healthy staging with rehearsed rollback; seeded incident opens isolated fix PR; Hermes & Grok operate with zero GitHub write tokens outside `control` |
| Phase 5 — Outcome-Driven Portfolio OS & Open Packaging | Outcome-linked Roadmap Autopilot `RA-2`..`RA-4` (`RM-024`–`RM-026`, `RM-097`), Living Engineering Knowledge Graph (`RM-018`, `RM-098`), Kaizen replay evals (`RM-019`, `RM-099`), FullAuto earned autonomy (`RM-021`), paid multi-provider API layer (`RM-020`), Open Standard Contracts & Assurance Packs (`RM-100`) | Measured improvement on replay benchmarks; per-project L3/L4 evidence gates met before operator opt-in; 5 versioned contracts and reference Assurance Packs published |

Autonomy levels L1–L4 are earned per project on real jobs and are defined in the build plan.

The existing queue label remains the execution authorisation mechanism; roadmap rank cannot bypass engine policy. `RA-1` (`factory roadmap check|sync|view`) is in dry-run; automatic queueing (`RA-2`–`RA-4`) is planned for Phase 5.

This is a product summary, not a change to delivery order. Multi-tenant SaaS hosting, mid-run steering, a paid API gateway before Phase 5, a merge queue, a webhook server and a mobile app are not in scope.

## Documentation

| Guide | Purpose |
|---|---|
| [Onboard with Skill](SKILL.md) | Safe agent-assisted central onboarding |
| [Use cases](USE_CASES.md) | Workflows and commands |
| [Integrations](INTEGRATIONS.md) | Current, planned and candidate components |
| [Security](SECURITY.md) | Trust boundaries and residual risk |
| [Build plan](reference/build-plan.md) | Authoritative implementation roadmap |
| [Roadmap file](reference/roadmap.md) | The per-project `roadmap.json` format, `factory roadmap check`, the computed `roadmap.status.json` and `ROADMAP.md` that `factory roadmap sync` writes, the run log `roadmap.runs.jsonl`, the sync at the start of `factory run`, `factory roadmap view`, and how to publish a snapshot of the table |
| [Reference architecture](reference/software-factory-reference-architecture.md) | Target design, security and observability |
| [Multi-project architecture](reference/factory-multi-project-architecture.md) | One factory, many repositories |
| [Competitor analysis](reference/feature-comparison.md) | Comparative research |
| [Brand system](docs/brand/brand-system.md) | Documentation, diagram and dashboard conventions |
| [Demo capture plan](docs/demo-capture-plan.md) | Real product recording backlog |
| [Archived README](docs/archive/README-2026-11-25.md) · [Original rendered location](https://github.com/harry738/HyperSoftwareFactory/blob/351b660f8c53e8a79003ffd746bfa9d34be74c20/README.md) | Exact pre-redesign source; use the historical root link for working relative links |

### Repository map

| Path | Purpose |
|---|---|
| [factory/](factory/) | Engine CLI, state machine, gates, routing and dashboard |
| [.claude/agents/](.claude/agents/) | Specialist agent definitions |
| [.claude/skills/](.claude/skills/) | Legacy per-repo factory skill and vetted skills |
| [config/](config/) | Example registry, self configuration and README template |
| [scripts/](scripts/) | Tests, dashboard server and legacy registry wizard |
| [deploy/](deploy/) | Docker and network proxy |
| [reference/](reference/) | Build plan, research and Binley pilot |
| [docs/](docs/) | Brand, assets and archived documentation |

The central registry is the factory home's `projects/` folder, and central onboarding uses `factory onboard`. The legacy per-repo registry is `config/projects.yaml`: only `scripts/factory-onboard.py` (the `--interactive` wizard, which also writes it) and `scripts/factory-dashboard.py` read it.

## Development

```bash
python -m pip install -r requirements.txt
bash scripts/test.sh
```

CI uses the same test entry point. The version is in `factory/VERSION` (SemVer); changes are recorded in [CHANGELOG.md](CHANGELOG.md), and `factory --version` prints the version and commit ([AGENTS.md](AGENTS.md#versioning-and-releases)). The central runner is tested with stand-ins for GitHub and Claude; Windows-only tests are skipped elsewhere. See [AGENTS.md](AGENTS.md) for repository conventions.

## Contributing

Read [AGENTS.md](AGENTS.md), [CONTEXT.md](CONTEXT.md) and the [build plan](reference/build-plan.md). Open an issue to discuss changes, then submit a PR with evidence. Follow the [brand standard](docs/brand/brand-system.md) for diagrams and documentation. Never disclose private projects, local paths or secrets.

## Origin and license

Synthesised from public work on agentic software development, including Factory.ai, Claude Code, Islo, Matt Pocock's skills, Lauren Tan's Poteto Mode and Dexter Horthy's software-factory talk.

**License:** [MIT](LICENSE), except `factory/`, `.claude/agents/` and `.claude/skills/factory/`, which are GPLv3 (see [factory/LICENSE](factory/LICENSE); from zazencodes-season-3 `src/software-factory-claude-code-v2`, with local patches). Vendored skills keep their own MIT licences.

<div align="center"><b>BUILD WITH AGENTS. VERIFY WITH EVIDENCE.</b></div>
