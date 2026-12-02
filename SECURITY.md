# Security and governance

The factory is a supervised pilot, not a production security boundary or an autonomous delivery service. Follow [CONTEXT.md](CONTEXT.md) and the [build plan](reference/build-plan.md).

| Control | Current position |
|---|---|
| Scripted control flow and state | Implemented; agents do not own transitions |
| Private project rules and checks | Outside the builder worktree; in docker mode, not mounted into job containers |
| GitHub credentials | Engine owns API/push operations; GitHub tokens stripped from stage environments and never enter job containers |
| Model login (docker mode) | Zero real credentials in job containers: `egress-model` holds `CLAUDE_CODE_OAUTH_TOKEN` outside job containers, strips the placeholder token and injects the real `Authorization: Bearer` header over TLS to `api.anthropic.com` for `POST /v1/messages` and `/v1/messages/count_tokens` only; script/git containers cannot reach `egress-model`; job containers keep Docker's default seccomp, AppArmor and `/proc` masks; root-owned managed settings block project hooks and deny credential files, and `run` pins `ANTHROPIC_BASE_URL` in `--settings`; isolation check 7 verifies all of this before each job |
| Independent reviews | Read-only tools and branch-unchanged checks; in docker mode, read-only `/work` mount |
| Quality and risk gates | Scripted checks, protected paths, label/path policy and bounded repair |
| Cost/time controls | Stage/job/daily budgets and stage time/turn limits in code |
| Container and egress | Local Docker image/proxy checks passed; slices 1–9 implemented (zero-credential model proxy and test services); slice 10 (host-loop retirement) open |
| Anti-slop complexity threshold, full secret isolation | Target controls, not fully implemented |
| Audit evidence | Append-only events and PR evidence; not a cryptographically signed audit trail |

## Safe operating posture

Keep `unattended_merge: false` and required branch protection. Use a disposable or low-risk project first. Keep project names, paths, secrets, logs and private configs outside public repositories. Review each job and its evidence. Keep the dashboard bound to localhost. Do not treat a model verdict as permission to bypass a gate or protected path.

No autonomy level has been earned on a real project. FullAuto is planned and operator-selectable only; hard policy boundaries must continue to apply. Do not rely on planned controls to protect production data.

## Model login isolation (docker mode)

The factory runs on a Claude subscription (`CLAUDE_CODE_OAUTH_TOKEN`, generated with `claude setup-token` dedicated to the factory, never a personal session).

- **No real credential enters a job container.** `egress-model` sits on a dedicated internal network (`software-factory-model`) that only agent stage containers join (never `setup`, `setup-base`, `setup-gate`, `checks`, `bundle`, or `sync`). Agent stages receive only a synthetic placeholder (`factory-proxy-placeholder`) and `ANTHROPIC_BASE_URL=http://egress-model:3129`. `egress-model` accepts only `POST /v1/messages` and `POST /v1/messages/count_tokens`, strips client `Authorization` and `x-api-key` headers, injects `Authorization: Bearer <token>`, and forwards over verified TLS to `api.anthropic.com` (refusing private/loopback/link-local addresses). Direct CONNECT tunnels to `api.anthropic.com` and `platform.claude.com` are refused on `egress-jobs`.
- **What an attacker inside an agent container can and cannot do:** Compromised code, an MCP server or a hostile project setting inside an agent container cannot read, extract or exfiltrate `CLAUDE_CODE_OAUTH_TOKEN` — it does not exist in the container's environment, filesystem or `/proc`. Compromised code in an agent stage can still issue inference calls to `http://egress-model:3129/v1/messages` during that stage's bounded timeout (consuming subscription quota, not stealing credentials or reaching account/organization endpoints).
- **How to rotate or revoke:** Revoke the token from the Claude account it was created for, create a new one with `claude setup-token`, update `CLAUDE_CODE_OAUTH_TOKEN` in `deploy/.env`, and recreate `egress-model` with `docker compose -f deploy/compose.yaml up -d --force-recreate egress-model` (`docker compose restart` does not reload `deploy/.env`). Recreate `control` the same way when local mode uses that token.

## Residual risk and reporting

In `local` mode, worktrees do not sandbox agents and engine/agents share one user. In `docker` mode, an allowed package registry on the job list could still carry repository data out (for example via a package publish), and compromised code in an agent stage can consume inference quota until its stage timeout. Verify isolation and credentials before any sensitive workload. Report suspected vulnerabilities privately to the repository maintainer (for example through GitHub private vulnerability reporting if enabled). Do not post secrets or exploit details in public issues. No dedicated response SLA is claimed.
