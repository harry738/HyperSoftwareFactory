# AGENTS.md

Rules for changing this repo, for people and agents. What the product is and its hard rules are in [CONTEXT.md](CONTEXT.md).

## Layout

| Path | What's in it |
|---|---|
| `factory/bin/` | The engine: `factory` (command line), `run` (the loop), `job` (state machine), `gate`, `route`, `frontier`, `roadmap`, `launcher` (starts job containers), `proc.py`, `setup.py` (the onboarding wizard), `version.py` (the version and build identity) |
| `factory/config.json`, `factory/checks.sh` | Templates that `factory onboard` copies into a project's config folder |
| `.claude/agents/`, `.claude/skills/factory/`, `.claude/hooks/` | The stage agents, the `/factory` skill and the hook that blocks hand merges |
| `scripts/` | The registry wizard, the multi-project dashboard, and `test.sh` |
| `config/` | Examples only. `config/self.example/` is this repo's own project config |
| `reference/` | The [build plan](reference/build-plan.md) (what exists, what is next) and the longer-term architecture |

## Setup and tests

```bash
pip install -r requirements.txt
bash scripts/test.sh
```

A factory job does not run the full `bash scripts/test.sh` during a stage: see [Factory jobs: leave the engine suite out](#factory-jobs-leave-the-engine-suite-out).

`scripts/test.sh` runs every `test_*.py` under `scripts/` and `factory/` and stops at the first failure. `scripts/test.sh engine` runs only `factory/test_run.py`, and `scripts/test.sh others` runs the rest; CI runs those two side by side on each OS, and one `test (<os>)` check per OS passes only when all four pass. It needs Python 3, git and bash, and `lsof` on Linux. It needs no GitHub access and makes no model calls.

- Tests are plain Python scripts: `test_*` functions with bare `assert`, run from `__main__`. There is no test framework.
- `factory/test_run.py` runs the central layout end to end, with stand-ins for `gh` and `claude`.
- `factory/test_factory.py` covers the Windows patches and runs only on Windows; `scripts/test.sh` skips it elsewhere.
- A pull request runs that suite on Ubuntu and Windows, and skips it on both when the diff is docs-only. A push to `main` always runs both.

### Factory jobs: leave the engine suite out

This binds every factory job agent: the builder and any other stage agent.

- During a stage, do not run the engine suite: not `scripts/test.sh engine`, not `factory/test_run.py` directly, and not the full `bash scripts/test.sh`, which includes it. Not in the foreground, not in the background. This holds when the change touches the engine too.
- Why: `factory/test_run.py` takes 45 to 70 minutes and prints nothing while a test runs, so the stage stall timer (`stage_stall_minutes`) stops the job.
- Run the job's checks command instead. For this repo it runs `scripts/test.sh others`. Single test files other than `factory/test_run.py` are fine too, for example `python factory/test_self_checks.py`.
- The required CI checks run `factory/test_run.py` on every pull request before merge. A builder that adds or changes a test in `factory/test_run.py` says in `build.md` that CI will be the first run of it.

The only page is the dashboard: `cd factory && python -m http.server`, then open `/dashboard.html`. Its user is the operator.

## Conventions

- `factory/` uses the Python standard library only. PyYAML is the one dependency, and only `scripts/` uses it.
- Scripts in `factory/bin/` have no file extension and start with a docstring that gives their usage.
- `factory/bin/job` is the only writer of job state.
- Enforce in scripts and platform settings, not in prompts. `factory run` owns the control flow; no model decides what happens next.
- The agents are project-neutral: nothing in `.claude/agents/` names or assumes a project. A project's rules live in that project's own `AGENTS.md`.
- A `# ponytail:` comment marks a deliberate simplification and names its limit. A `# binley:` comment marks a Windows patch, to be deleted once the container works.
- `factory/**`, `*.sh` and the agent definitions use LF line endings (`.gitattributes`).
- `factory/`, `.claude/agents/` and `.claude/skills/factory/` are GPLv3; the rest is MIT. Vendored skills keep their own licences.
- `README.md` and the build plan's status column describe what exists. A change in behaviour updates them.
- Every feature has an RM-NNN number from the [Feature register](reference/build-plan.md#feature-register). A new feature takes the next free number in the same PR that adds it; numbers are never reused or renumbered. An issue for a feature cites its number in parentheses as the last parenthesis of its title, for example `Add the base-branch slice (RM-008, slice 2)`. That is how the roadmap sync maps issues to items, and it matches the cited ID exactly, with no aliases. This rule takes effect when the pilot `roadmap.json` moves to RM-NNN ids and the open issues citing old IDs are retitled, in one PR; until then, issues cite the ID the roadmap file uses.

## Versioning and releases

- One version for HSF, [SemVer 2.0.0](https://semver.org/spec/v2.0.0.html), in `factory/VERSION` (`RM-108`). While it is 0.x, a minor version brings features or breaking changes and a patch brings fixes.
- The build identity is the version plus the commit as build metadata, such as `0.1.0+abc1234`, with `.dirty` for local changes to tracked files; `factory --version` prints it. Without git it uses `HSF_REVISION`, else `unknown`.
- A change updates the `[Unreleased]` section of [CHANGELOG.md](CHANGELOG.md) ([Keep a Changelog](https://keepachangelog.com/en/1.1.0/)) in the same PR, naming its RM number.
- A release is one PR that bumps `factory/VERSION` and turns `[Unreleased]` into `## [X.Y.Z]`. After it merges, the operator tags the merge commit on `main`: `git tag -a vX.Y.Z -m "HSF X.Y.Z"` and `git push origin vX.Y.Z`.
- `factory/test_version.py`, run by `scripts/test.sh` in CI, fails when `VERSION` is not valid SemVer or `CHANGELOG.md` has no `## [<VERSION>]` section.

## Merging

- A pull request merges only when GitHub reports it mergeable and every required CI check has passed on its current head commit.
- The operator merges, or an assistant session the operator has told to merge green pull requests. That session merges with `--match-head-commit`, so nothing pushed after the checks can slip in, and it skips anything that is not green.
- Factory stage agents never merge by hand: factory jobs merge through `factory/bin/job merge`, and `.claude/hooks/no-hand-merge.py` blocks a hand merge in installs that load it. Unattended factory merges still follow `unattended_merge` and the always-stop rules in CONTEXT.md.

## Friction

- When building or running HSF costs you time (slow or flaky CI, a merge conflict, a missing tool, a confusing command), tell the operator in one line: what happened, what it cost, what you did. The operator keeps a private friction log and triages it weekly into issues.
- Do not file an issue for it yourself; the weekly triage checks for duplicates and words it for this public repo.

## Public repo

This repo is public. Nothing in it names a real project, a private repo or a local path: not code, tests, docs, examples or commit messages. Those live in the private factory home (`$FACTORY_HOME`), with each project's `checks.sh`, `setup.sh` and path rules. Secrets are in neither. Examples use placeholders such as `your-org/project-alpha`.

## Code Review Rules

Codex follows this section ([Review GitHub pull requests with Codex](https://learn.chatgpt.com/docs/third-party/github)). CodeRabbit reads this file too. The same list is in [`.coderabbit.yaml`](.coderabbit.yaml). Both review the full diff.

- Fail-closed gates.
- Races, concurrency, and locking.
- CI status, cancellation, rerun, and pagination edge cases.
- Evidence bound to the head SHA.
- Security.
- Docs drifting from behaviour.
- Tests proving fail-then-pass.
- Pure style and README wording are low priority. Mark them as such. They stay in scope.

## Build Rules for Operator Agents

These rules bind a coding agent that changes this repo in its own session (Claude Code, Cursor, Codex). A factory job agent keeps following [.claude/agents/builder.md](.claude/agents/builder.md), and follows [Factory jobs: leave the engine suite out](#factory-jobs-leave-the-engine-suite-out) instead of rule 2.

1. **Spec gate** (principle 2, spec before build). Start the build, and open its pull request, from an approved issue or a roadmap row (an RM number, or RM-TBD) that already existed before this session's first commit. Link that issue or row in the pull request body. RM-TBD means a row that already existed and has no number yet. Writing it in the pull request does not create the row.
2. **Pre-push self-check** (principle 3, fail-then-pass evidence). Before every push and every pull request update, run `bash scripts/test.sh`, the command CI runs. Paste that command and its result on the pull request. When the run covered one operating system, name it and why the other was not run.
3. **Size cap.** Keep one job to about 5 files or about 150 changed lines. Split a larger change into stacked pull requests, and keep each pull request in the stack inside that cap. Make each commit one concern: a feature, a fixture, docs, or a review fix.
