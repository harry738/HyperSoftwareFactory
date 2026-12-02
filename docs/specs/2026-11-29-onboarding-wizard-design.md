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
| `ci` | A workflow exists, in the clone or on GitHub's base branch | Add `.github/workflows/checks.yml`, with one job, `checks`, to the onboarding PR. It runs the commands in `checks.sh` and `setup.sh` when the wizard wrote them, otherwise the detected ones |
| `agents` | `AGENTS.md` or `CLAUDE.md` exists, in the clone or on GitHub's base branch | Add a starter `AGENTS.md` to the onboarding PR |
| `context` | `CONTEXT.md` exists, in the clone or on GitHub's base branch | Add a starter `CONTEXT.md` to the onboarding PR |
| `token` | Explain only | Classic token: list its scopes from `X-OAuth-Scopes` and warn on broad ones (`delete_repo`, `admin:*`). Fine-grained token: list the permissions the factory needs (Contents, Issues, Pull requests and Actions: read and write; Checks: read). No fix: the operator creates tokens |

The existing rows (gh and Claude Code signed in, CI runs readable, tests in the repo, MCP grants, PR policy) stay as they are, with ids and no fix.

### Detected command

The command comes from the repo's markers, first match wins:

| Marker | Install (`setup.sh`) | Checks |
|---|---|---|
| `package.json` with a `test` script and `pnpm-lock.yaml` | `pnpm install --frozen-lockfile` | `pnpm test` |
| the same with `yarn.lock` | `yarn install --frozen-lockfile` | `yarn test` |
| the same with `package-lock.json` or `npm-shrinkwrap.json` | `npm ci` | `npm test` |
| the same with no lockfile | `npm install` | `npm test` |
| `go.mod` | none | `go test ./...` |
| `Cargo.toml` | none | `cargo test` |
| a tracked `test_*.py` or `*_test.py`, or `pytest.ini` | `python -m pip install pytest -r requirements.txt` when `requirements.txt` exists, otherwise `python -m pip install pytest` | `python -m pytest` |

The CI workflow adds the toolchain step for each: `setup-node` (and `corepack enable` for pnpm and yarn), `setup-go`, `setup-python`, or nothing for cargo.

npm's placeholder test script (`echo "Error: no test specified" && exit 1`) is not a test script. With no marker, the `checks-sh` and `ci` rows have no fix and keep their advice. In `factory setup` the operator can edit the command before it is written. The workflow writes each command as a YAML literal block, so an edited command cannot break the file, and the wizard re-reads the rows after each fix, so the CI row shows the command `checks.sh` now runs.

### Tighten-only protection

A project can tighten controls, never loosen them. The PUT body starts from the current protection and only adds:

- a required PR review block (0 approvals: the operator merges their own PRs), kept as it is when one exists;
- required status checks: the existing ones, with their app ids, plus the GitHub Actions checks every recent PR got: those triggered by `pull_request` (not skipped) on the head commit of each of the five newest merged PRs. Push-only jobs such as a deploy (even when triggered on same-repo PR branches), and path-filtered or removed jobs that miss some PRs, are excluded so nothing a PR fails to report becomes required. `strict` is kept, or true when new;
- force-pushes and deletion forbidden.

`enforce_admins`, push restrictions and any stricter existing setting are kept. With no CI check on a merged PR yet, the fix still requires a PR, and the row tells the operator to run the wizard again once one has merged; the onboarding PR is usually that one.

The body is built only from protection that was read. GitHub's "Branch not protected" 404 means there is none. Any other failure, such as a 403, another 404 or a timeout, leaves the state unknown. Then the row offers no change and `--fix protection` refuses, because a PUT built on an unknown state replaces whatever is set.

## Credentials

Settings fixes need Administration: read and write, which the project's token should not have. The wizard uses whichever login `gh` is signed in as. When that login cannot read a setting, the row offers no change and says to run `factory setup <project>` under an admin login (without the project's `GH_TOKEN`). When it can read the setting but the change is refused, the fix stops and says the same, with the repo's settings page. It prints no raw `gh api` command, because `{owner}/{repo}` in one would resolve to whatever repo the operator's shell is in. The wizard never asks for a token or prints one.

## Onboarding PR

Each file fix commits onto the branch `factory/onboarding` from a detached scratch worktree of the clone, pushes it, and opens a PR against the base branch, or adds to the open one. The clone keeps no local branch, so an interrupted fix leaves nothing that blocks the next one. The operator reviews and merges the PR. A file that already exists on the base branch is never overwritten.

The rows read GitHub, not the clone, for whether the base branch has a file and whether it is waiting on the open onboarding PR. That way a PR merged on GitHub counts before anyone pulls the clone, and a closed PR offers its files again. With no open PR, the next file fix starts the branch afresh from the base branch, replacing a leftover one with `--force-with-lease`, and opens a new PR.

Pushing a workflow file needs the `workflow` scope (Workflows: write), which a project token should not have. When git refuses that push, the fix says to run `factory setup <project> --fix ci` under the operator's own login.

## Dashboard

A Settings row with a `change` gets a Fix button. The confirm dialog shows the `change` text. On confirm the page POSTs `/<slug>/fix` with `{"id": "<id>"}` as `application/json`. The server already refuses a Host other than localhost. It also refuses an Origin other than its own and any other content type, so another web page cannot trigger a fix. It runs `factory setup <project> --fix <id>`, clears the cached checklist and returns the output. File fixes from the dashboard use the detected command unedited.

## Testing

In the style of `factory/test_run.py`, with the fake `gh` extended for repo GET and PATCH, protection GET and PUT, check-runs and the onboarding PR:

- `--fix` for each fixable item changes what the fake GitHub holds, and `factory check` then shows the row as `yes`;
- tighten-only: existing checks and their app ids, review settings, `enforce_admins` and conversation resolution survive the PUT; a push-only, skipped or removed job is not required;
- a login that cannot read the settings gets no change offered, and one that cannot write them is told what to do; nothing changes, and no body file is left behind;
- `factory onboard` with stdin not a terminal asks nothing;
- the onboarding PR holds the chosen files and never overwrites one already on the base branch.

`scripts/test_factory_dashboard.py`: a POST with a foreign Origin or a form content type is refused, and one from the page runs the fix.
