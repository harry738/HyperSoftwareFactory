# Security and governance

The factory is a supervised pilot, not a production security boundary or an autonomous delivery service. Follow [CONTEXT.md](CONTEXT.md) and the [build plan](reference/build-plan.md).

## Reporting a vulnerability

Report suspected vulnerabilities privately through GitHub private vulnerability reporting, which is enabled for this repository: open the repository's **Security** tab, choose **Advisories**, then **Report a vulnerability** (`/security/advisories/new` under the repository URL). Do not post secrets or exploit details in public issues, pull requests or discussions. No dedicated response SLA is claimed.

## Supported configuration

Security claims in this file hold only for this configuration:

| Setting | Value | Default |
|---|---|---|
| `runner` (central `config.json`) | `docker` | none: `factory run` refuses to start until it is set |
| `evidence_gate` (project `config.json`) | on (`true`) | off: set it |
| `unattended_merge` | `false`, with required branch protection on the project | `false` |

The `local` runner is supported for development and tests only. It is not a security boundary: worktrees do not sandbox agents, and the engine and agent stages run as one user on the host.

## Controls

| Control | Current position |
|---|---|
| Scripted control flow and state | Implemented; agents do not own transitions |
| Private project rules and checks | Outside the builder worktree; in docker mode, not mounted into job containers |
| GitHub credentials | Engine owns API/push operations; GitHub tokens stripped from stage environments and never enter job containers |
| Model credential (docker mode) | The factory runs Claude Code headless with a credential the operator supplies. No real credential is in a job container: `egress-model`, an operator-run proxy, holds it outside job containers, strips the placeholder token and adds the `Authorization: Bearer` header over TLS to `api.anthropic.com` for `POST /v1/messages` and `/v1/messages/count_tokens` only; script/git containers cannot reach `egress-model`; job containers keep Docker's default seccomp, AppArmor and `/proc` masks; root-owned managed settings block project hooks and deny credential files, and `run` pins `ANTHROPIC_BASE_URL` in `--settings`; isolation check 7 verifies all of this before each job |
| Independent reviews | Read-only tools and branch-unchanged checks; in docker mode, read-only `/work` mount |
| Quality and risk gates | Scripted checks, protected paths, label/path policy and bounded repair |
| Cost/time controls | Stage/job/daily budgets and stage time/turn limits in code |
| Container and egress | Local Docker image/proxy checks passed; slices 1–9 implemented (zero-credential model proxy and test services); slice 10 (host-loop retirement) open |
| Anti-slop complexity threshold, full secret isolation | Target controls, not fully implemented |
| Audit evidence | Append-only event, usage and policy logs, plus a hash-chained, SSH-signed evidence bundle per job (below). The logs themselves are not signed |

## Signed evidence bundles

Each job folder holds `evidence-bundle.json`, written by `factory/bin/job` when it pushes the branch and again after the reviews (`factory/bin/evidence.py`, `RM-091`; format in [docs/contracts/evidence-bundle-v3.md](docs/contracts/evidence-bundle-v3.md)).

**What is signed.** The bundle is a hash chain of entries: the head commit, the spec's acceptance-criteria map, the round's gate result, each review verdict, the job's usage rows and the policy revisions they name, and, when on, the holdouts and mutation proofs. Each entry carries the sha256 of the one before it; the digest is the hash of the last entry, so it covers the whole chain. Version 3 signs that digest with `ssh-keygen -Y sign` (namespace `hsf-evidence`) using `$FACTORY_HOME/evidence-signing-key`, an ed25519 key made on first write with owner-only permissions. Its public key goes once into `$FACTORY_HOME/evidence.allowed_signers`, which is never rewritten; a new bundle that does not verify against it is not written.

**What is verified.** `evidence.verify` checks the chain, the digest, the signature (`ssh-keygen -Y verify` against the allowed signers file; it never reads the private key), that each proof kind the gate entry requires appears once and is bound to the bundle's commit, and, given the job folder, that the holdouts log and mutation-lines file still have the hashes the bundle records. With `evidence_gate` on, `evidence_stop()` in `factory/bin/job` is an always-stop reason unless the bundle is version 3, verifies, has exactly one `commit` and one `gate` entry, is for the reviewed head commit, this round and this job, and its gate entry is `PASS` for that same head. A missing or unreadable bundle, a version 2 (HMAC) bundle, a separation entry whose builder family is unknown, or any error is itself the reason (fail closed). The job then goes to `needs-human` and the engine will not merge it. `factory evidence verify <job>` runs the same verification by hand.

**Limits.**

- `evidence_gate` is off by default. Off, bundles are still written and can be checked by hand, but nothing at merge time requires them to verify.
- Key custody is the operator's. The key and the allowed signers file live in `$FACTORY_HOME` on the factory host. Anyone who can read the key can sign a bundle, and anyone who can write `$FACTORY_HOME` can replace the allowed signers file. Back the key up, restrict the home to the operator's account, and keep a copy of the allowed signers line elsewhere if you need to detect a swap.
- With `runner: docker`, job containers mount only `$FACTORY_HOME/work`, so no agent stage can read the key. With the `local` runner, agent stages are host processes running as the operator and could read the key and forge bundles.
- A signature shows that this factory's key signed this content; it does not show the content is right. Gate results and review verdicts are what the engine recorded; a model verdict is still a model verdict.
- Version 2 (HMAC) bundles still pass `factory evidence verify` for old jobs, but `evidence_stop()` refuses them, because whoever can read the HMAC key can also forge one.

**What it does not protect against.** A compromised factory host or operator account; a stolen or replaced signing key; changes made on GitHub after the merge or outside the factory; tampering with the event, usage or policy logs between bundle writes (they are append-only by convention and only the rows a bundle names are covered); proof of when a bundle was signed (there is no external timestamp or transparency log); and bugs in the code the factory builds.

## Safe operating posture

Use the [supported configuration](#supported-configuration). Keep required branch protection. Use a disposable or low-risk project first. Keep project names, paths, secrets, logs and private configs outside public repositories. Review each job and its evidence. Keep the dashboard bound to localhost. Do not treat a model verdict as permission to bypass a gate or protected path.

No autonomy level has been earned on a real project. FullAuto is planned and operator-selectable only; hard policy boundaries must continue to apply. Do not rely on planned controls to protect production data.

## Model credential isolation (docker mode)

The factory runs Claude Code headless. The operator supplies the model credential it uses (read from `CLAUDE_CODE_OAUTH_TOKEN`), chooses which credential that is, and is responsible for complying with the model provider's terms for that use. Use a credential made only for the factory that you can revoke, never a personal session. `egress-model` is an operator-run component in the operator's own deployment.

- **No real credential enters a job container.** `egress-model` sits on a dedicated internal network (`software-factory-model`) that only agent stage containers join (never `setup`, `setup-base`, `setup-gate`, `checks`, `bundle`, or `sync`). Agent stages receive only a synthetic placeholder (`factory-proxy-placeholder`) and `ANTHROPIC_BASE_URL=http://egress-model:3129`. `egress-model` accepts only `POST /v1/messages` and `POST /v1/messages/count_tokens`, strips client `Authorization` and `x-api-key` headers, adds `Authorization: Bearer <credential>`, and forwards over verified TLS to `api.anthropic.com` (refusing private/loopback/link-local addresses). Direct CONNECT tunnels to `api.anthropic.com` and `platform.claude.com` are refused on `egress-jobs`.
- **What an attacker inside an agent container can and cannot do:** Compromised code, an MCP server or a hostile project setting inside an agent container cannot read, extract or exfiltrate the credential — it does not exist in the container's environment, filesystem or `/proc`. Compromised code in an agent stage can still issue inference calls to `http://egress-model:3129/v1/messages` during that stage's bounded timeout (consuming model quota, not stealing credentials or reaching account/organization endpoints).
- **How to rotate or revoke:** Revoke the credential where it was issued, issue a replacement, update `CLAUDE_CODE_OAUTH_TOKEN` in `deploy/.env`, and recreate `egress-model` with `docker compose -f deploy/compose.yaml up -d --force-recreate egress-model` (`docker compose restart` does not reload `deploy/.env`). Recreate `control` the same way when local mode uses that credential.

## Residual risk

In `local` mode, worktrees do not sandbox agents and engine/agents share one user. In `docker` mode, an allowed package registry on the job list could still carry repository data out (for example via a package publish), and compromised code in an agent stage can consume inference quota until its stage timeout. Verify isolation and credentials before any sensitive workload.
