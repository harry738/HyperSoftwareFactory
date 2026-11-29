# Onboarding wizard — design

**Status:** approved by the operator, 2026-11-29.
**Build plan:** extends E1.2 (`factory onboard` and its readiness checklist) and E6.4 (the dashboard's Settings page).
**Scope:** bring an onboarded project's GitHub repo up to the settings the factory relies on, item by item, with the operator confirming each change.

## Why

The readiness checklist reports gaps but fixes none of them. One repo ran for weeks with "Automatically delete head branches" off and gathered 72 stale merged branches. Each project should get the same settings: branch protection, CI, labels, the merge method and the agents' rule files. Then nothing depends on the operator remembering to set them.

## Shape

- `factory/bin/setup.py` holds one fix per item. `factory/bin/factory` imports it the same way it imports `proc.py`.
- `readiness_rows()` stays read-only. Each row gains an `id`, and a `change` when it can be fixed: one line naming the exact change (for example `PATCH repos/{owner}/{repo} delete_branch_on_merge=true`). `factory check --json` adds `id` and `change` to each row, alongside `ok`, `what` and `fix`.
- `factory setup <project>` is the wizard. For each failing row with a fix it prints what is wrong, why it matters and the exact change, then asks `Fix? [y/N]`. The default is no.
- `factory setup <project> --fix <id>` applies one fix without asking. The dashboard calls it after the operator confirms in the browser.
- `factory onboard` ends with `Run the setup wizard now? [y/N]` when stdin is a terminal. Otherwise it prints the `factory setup <name>` line, so scripts and tests behave as before.

## Items

| id | Check | Fix |
|---|---|---|
| `auto-delete` | `delete_branch_on_merge` is on | Turn it on. `job merge` already copes with a branch GitHub has deleted |
| `merge-method` | The repo allows the `merge_method` in `config.json` | Allow that method. The other methods are left as they are |
| `protection` | The base branch requires a PR and at least one status check, and forbids force-pushes and deletion | PUT the protection, tighten-only (below) |
| `labels` | Every label in `labels` exists | Create the missing ones, as onboarding does |
| `checks-sh` | `checks.sh` is not the template | Write the detected command into the private `checks.sh`, so the gate and CI run the same checks |
| `setup-sh` | `setup.sh` exists (optional) | Write the detected install step |
| `ci` | A workflow exists | Add `.github/workflows/checks.yml`, with one job, `checks`, running the detected command, to the onboarding PR |
| `agents` | `AGENTS.md` or `CLAUDE.md` exists | Add a starter `AGENTS.md` to the onboarding PR |
| `context` | `CONTEXT.md` exists | Add a starter `CONTEXT.md` to the onboarding PR |
| `token` | Explain only | Classic token: list its scopes from `X-OAuth-Scopes` and warn on broad ones (`delete_repo`, `admin:*`). Fine-grained token: list the permissions the factory needs and probe the read ones. No fix: the operator creates tokens |

The existing rows (gh and Claude Code signed in, CI runs readable, tests in the repo, MCP grants, PR policy) stay as they are, with ids and no fix.

### Detected command

The command comes from the repo's markers, first match wins:

| Marker | Install (`setup.sh`) | Checks |
|---|---|---|
| `package.json` with a `test` script | `npm ci` | `npm test` |
| `go.mod` | none | `go test ./...` |
| `Cargo.toml` | none | `cargo test` |
| a tracked `test_*.py` or `*_test.py`, or `pytest.ini` | `pip install -r requirements.txt` when that file exists | `python -m pytest` |

With no marker, the `checks-sh` and `ci` rows have no fix and keep their advice. In `factory setup` the operator can edit the command before it is written.

### Tighten-only protection

A project can tighten controls, never loosen them. The PUT body starts from the current protection and only adds:

- a required PR review block (0 approvals: the operator merges their own PRs), kept as it is when one exists;
- required status checks: the existing contexts, plus the check-run names on the base branch's head commit, plus `checks` once that workflow is on the base branch; `strict` is kept, or true when new;
- force-pushes and deletion forbidden.

`enforce_admins`, push restrictions and any stricter existing setting are kept. With no CI checks yet, the fix still requires a PR, and the row tells the operator to run the wizard again after CI's first run.

## Credentials

Settings fixes need Administration: write, which the project's token should not have. The wizard uses whichever login `gh` is signed in as. On a 403 or 404 it stops that fix, prints the exact `gh api` command and the repo's settings page, and moves on, so the operator runs it under their own admin login. The wizard never asks for a token or prints one.

## Onboarding PR

Each file fix commits onto the branch `factory/onboarding` in the clone, pushes it, and opens a PR against the base branch, or adds to the open one. The operator reviews and merges it. A file that already exists on the base branch is never overwritten.

## Dashboard

A Settings row with a `change` gets a Fix button. The confirm dialog shows the `change` text. On confirm the page POSTs `/<slug>/fix` with `{"id": "<id>"}` as `application/json`. The server already refuses a Host other than localhost. It also refuses an Origin other than its own and any other content type, so another web page cannot trigger a fix. It runs `factory setup <project> --fix <id>`, clears the cached checklist and returns the output. File fixes from the dashboard use the detected command unedited.

## Testing

In the style of `factory/test_run.py`, with the fake `gh` extended for repo GET and PATCH, protection GET and PUT, check-runs and the onboarding PR:

- `--fix` for each fixable item changes what the fake GitHub holds, and `factory check` then shows the row as `yes`;
- tighten-only: existing contexts, review settings and `enforce_admins` survive the PUT;
- a 403 prints the command and leaves the setting as it was;
- `factory onboard` with stdin not a terminal asks nothing;
- the onboarding PR holds the chosen files and never overwrites one already on the base branch.

`scripts/test_factory_dashboard.py`: a POST with a foreign Origin or a form content type is refused, and one from the page runs the fix.
