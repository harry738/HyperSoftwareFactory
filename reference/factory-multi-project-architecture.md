# Factory Multi-Project Architecture

**Source:** Product Council design session, 2026-11-19
**Updated:** 2026-11-28

---

## Architecture

```
harry738/HyperSoftwareFactory  ← Factory platform (engine, agents, scripts, reference)
your-org/project-alpha         ← Project A
your-org/project-beta          ← Project B
your-org/project-gamma         ← Project C (future)
```

The factory lives in **HyperSoftwareFactory**, this repo. Its registry is the `projects/` folder in the factory home: one `config.json` per project, which records the project's repo. A project is registered when its folder holds a `config.json`.

**Today:** the central factory is built (build plan E1.1 to E1.5). One engine, installed once, runs every project from the factory home. The install by copy, with `factory/` and `.claude/` copied into the project repo, remains until E6.3 deletes it. What is still open is in the build plan's engine track.

### Factory home

The factory home is `$FACTORY_HOME` (default `~/factory-home`). It names real projects, so it is kept out of this public repo.

```
$FACTORY_HOME/
  projects/<project>/     the project's config folder
    config.json
    checks.sh
    setup.sh              optional
  work/<project>/         what the engine makes for the project
    repo/                 the clone
    worktrees/            one per job
    jobs/                 job state
```

## Config

Each project's `config.json` in the factory home is the engine's config. `factory onboard` writes it from the template `factory/config.json`, with the project's repo and base branch. Among its existing keys:

- `risk_paths`: path patterns that set a job's risk tier (E3.2).
- `job_budget_usd` and `stage_budget_usd`: the spend limits per job and per stage (E2.1).
- `daily_budget_usd`: the daily spend limit across the project's jobs, counted in UTC days (E5.2).

Planned, added later in the build plan: `deploy` (F6).

`config/projects.yaml` is the older registry. The engine does not read it; only the wizard and `scripts/factory-dashboard.py` do. It is gitignored: this repo is public, and the registry names real projects and paths on your machine. `config/projects.example.yaml` shows its shape:

```yaml
projects:
  alpha:
    name: "Project Alpha"
    repo: "your-org/project-alpha"
    roadmap: "docs/product/roadmap.yaml"
    inbox: "docs/product/roadmap-inbox/"
    council_enabled: true   # true = Full Council at gates 2/3; false = Chair-only Fast Council
    sprint_cadence: weekly
    alert_channel: "telegram:[YOUR_TELEGRAM_CHAT_ID]"
    path: "/path/to/project-alpha"   # local checkout, read by the dashboard
```

## How signals are routed

Today's intake is a labelled GitHub issue in the project's repo: `factory run <project>` works the open issues with the factory's queue label, at most 200 per run.

**Earlier design, not built and not in the build plan (v6.6):** a signal is tagged with a project slug and the factory writes a build spec into that project's `roadmap-inbox/`.

```
Signal arrives → triage → tagged with project slug ("alpha", "gamma")
                         │
                    ┌────▼────┐
                    │  CONFIG  │
                    └────┬────┘
                         │
               Factory writes build spec
               to that project's roadmap-inbox/
                         │
                         ▼
              Project's own repo gets the spec
              Claude Code builds → PR → merge → deploy
```

## Dashboard

`python scripts/factory-dashboard.py` serves one dashboard with a tab and a kanban board per project. It builds the boards from two sources:

- `config/projects.yaml`: a board reads `<path>/factory/jobs/`, so a project needs `path` set and the factory installed in that checkout.
- every factory-home project: a board reads `work/<project>/jobs/`. No `path:` entry is needed.

Each tab shows the jobs running and the jobs waiting on you, and lists the repo's newest 50 pull requests in any state. The list loads only when the project's `repo` is `owner/repo`; a git URL or a path shows the `gh` error instead.

Still planned, one table across all projects:

```
  PROJECT       | INTAKE | BUILD | VERIFY | DEPLOY | COST TODAY
  ──────────────┼────────┼───────┼────────┼────────┼───────────
  alpha         │   0    │   2   │   1    │   0    │  $14.23
  beta          │   1    │   0   │   0    │   0    │   $1.20
  gamma         │   0    │   0   │   0    │   0    │   $0.00
```

## Onboarding a new project

```bash
factory/bin/factory onboard <owner/repo | git URL | path> [--name <project>]
```

It clones the repo into `$FACTORY_HOME/work/<project>/repo`, creates the config folder `projects/<project>/` with `config.json` and `checks.sh` from the templates, and prints a readiness checklist: GitHub access, Claude Code, `checks.sh`, tests, CI, branch protection, `AGENTS.md` and `CONTEXT.md`.

A clone made from a local path has that path as `origin`. The factory pushes every job branch to `origin` and asks GitHub about the `repo` in the project's `config.json`, so before `factory run`, point both at GitHub: `git -C "${FACTORY_HOME:-$HOME/factory-home}/work/<project>/repo" remote set-url origin https://github.com/<owner>/<repo>.git`, and set `repo` in `projects/<project>/config.json` to `<owner>/<repo>`. The engine sets `GH_REPO` from that `repo`; a value of your own is not used.

The older path is the registry wizard:

```bash
# Interactive wizard
python scripts/factory-onboard.py --interactive

# Or CLI mode
python scripts/factory-onboard.py \
  --name gamma \
  --repo your-org/project-gamma \
  --council fast \
  --cadence weekly
```

The wizard:
1. Validates the slug and rejects one that is already registered
2. Checks the repo exists (interactive mode offers to create it, as a **private** repo)
3. Adds the project to `config/projects.yaml`
4. Writes drafts to `onboarding/<slug>/`: `roadmap.yaml` with a first RM, `roadmap-inbox/`, a `.factory.md` project card and a `README.md`

It does not push to the project repo. Review the drafts and commit them there yourself.

## Design decisions

| Decision | Why |
|---|---|
| Each project has its own repo | Own CI/CD, issues, PRs, secrets. Keeps concerns separate. |
| Factory lives in its own repo | One install, all projects benefit. |
| Config in YAML | The engine's config is one `config.json` per project in the factory home, kept out of this public repo. Only the wizard and `scripts/factory-dashboard.py` read `config/projects.yaml`. |
| Repo inbox pattern | Earlier design, not built and not in the build plan (v6.6). Claude would read from `origin/main`, so pushing to the inbox would be the delivery. |
| Vault stays local | Handovers are transient. Canonical docs live in GitHub. |
