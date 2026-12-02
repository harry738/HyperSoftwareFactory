# Security and governance

The factory is a supervised pilot, not a production security boundary or an autonomous delivery service. Follow [CONTEXT.md](CONTEXT.md) and the [build plan](reference/build-plan.md).

| Control | Current position |
|---|---|
| Scripted control flow and state | Implemented; agents do not own transitions |
| Private project rules and checks | Outside the builder worktree; logical separation, not hard filesystem isolation |
| GitHub credentials | Engine owns API/push operations; GitHub tokens stripped from stage environments |
| Model login (docker mode) | In the job container's environment only, scrubbed from the commands Claude Code starts, credentials file denied and project hooks off by root-owned managed settings, one session folder per job; isolation check 7 tests it before each job and reports the gap below |
| Independent reviews | Read-only tools and branch-unchanged checks; some UI/UX tools can still write elsewhere |
| Quality and risk gates | Scripted checks, protected paths, label/path policy and bounded repair |
| Cost/time controls | Stage/job/daily budgets and stage time/turn limits in code |
| Container and egress | Local Docker image/proxy checks passed; signed-in run and hard engine/agent separation open |
| Anti-slop complexity threshold, full secret isolation | Target controls, not fully implemented |
| Audit evidence | Append-only events and PR evidence; not a cryptographically signed audit trail |

## Safe operating posture

Keep `unattended_merge: false` and required branch protection. Use a disposable or low-risk project first. Keep project names, paths, secrets, logs and private configs outside public repositories. Review each job and its evidence. Keep the dashboard bound to localhost. Do not treat a model verdict as permission to bypass a gate or protected path.

No autonomy level has been earned on a real project. FullAuto is planned and operator-selectable only; hard policy boundaries must continue to apply. Do not rely on planned controls to protect production data.

## The model login gap

The factory runs on a Claude subscription, and `claude -p` needs that login in every agent stage's job container. The operator accepted this gap on 2026-11-29; the design is `docs/specs/2026-11-29-container-isolation-design.md`, section "Secrets", and `deploy/README.md` says how it is limited.

- **What can still read the login:** Claude Code holds it in its own environment. Any process running as the same user beside Claude Code in the job container can read that environment from `/proc`. Outside the sandbox, beside Claude Code, run: the MCP servers that `config.json` grants a stage (the operator's choice; a project's `.mcp.json` loads none), any command that the project's settings list in `sandbox.excludedCommands`, and helper commands that the project's settings name for Claude Code to run itself, such as `apiKeyHelper`. Each can read the login, and the branch under build can edit the project's settings. Hooks in the project's settings do not run: the managed settings load only their own hooks, and they have none. The project's settings should not be able to change where Claude Code sends the login either: an agent stage pins the model endpoint, the other providers' switches, the proxy and the TLS check (`LOGIN_ROUTE` in `factory/bin/proc.py`) in `--settings`, which Claude Code's documented settings order puts above the project's env block. Unit tests check that the pin is passed; no test yet runs real Claude Code with hostile project settings to prove it wins. The shell commands an agent runs do not get the login and run in Claude Code's sandbox, but a flaw in Claude Code, its sandbox or the kernel would let them reach it. Check 7 reports, before each job, whether the login could be read from the Claude Code process, both ways; the run prints the answer and keeps it in the job folder's `isolation.md`.
- **What that exposes:** whoever holds the login can use the operator's subscription as the operator, until the token is revoked: spend its usage, and read or write whatever that account can reach through the model service. It is not a GitHub token and gives no access to the repositories. A job can reach the model service and the job list's package registries only, and a registry could still carry the login out, for example in a package it publishes.
- **How to revoke it:** make the login a token for the factory alone (`claude setup-token`), never a personal session. If it may have leaked, revoke it from the Claude account it was made for, make a new one with `claude setup-token`, put it in `deploy/.env` as `CLAUDE_CODE_OAUTH_TOKEN`, and restart `control` (`docker compose -f deploy/compose.yaml up -d control`). Stop the factory first if a job is running. Job containers take the login from `control` at every stage, so nothing else holds a copy.

The gap closes if the factory moves to an API key behind a gateway that adds it outside the job container, which is documented for API keys only.

## Residual risk and reporting

Worktrees do not sandbox agents. Agent and engine currently share a container user; a malicious input or dependency may still cross logical boundaries. Reviewers' tool restrictions are not equivalent to OS-enforced read-only access. Verify isolation and credentials before any sensitive workload. Report suspected vulnerabilities privately to the repository maintainer (for example through GitHub private vulnerability reporting if enabled). Do not post secrets or exploit details in public issues. No dedicated response SLA is claimed.
