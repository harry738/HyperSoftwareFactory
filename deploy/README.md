# The factory container

Four services from one image, and a job container for each agent stage:

- `control` runs the engine (`factory`, `run`, `job`, `gate`) and holds the GitHub token, the factory home and the job records. It is on a Docker network with no route out, and has no Docker socket.
- `launcher` (`factory/bin/launcher`) holds the Docker socket and has no network at all. It listens on a Unix socket in the `launcher` volume, which only `control` shares, and starts job containers.
- `egress` (a small proxy, `proxy.py`) forwards HTTPS for `control` to the hosts on the control list and nothing else.
- `egress-jobs` is the same proxy for job containers, with the job list. It is the only other member of the `software-factory-jobs` network, which job containers join; that network has no route out and no address on the Docker host. If a proxy is down, nothing leaves the containers behind it.

From the repo root:

```sh
docker compose -f deploy/compose.yaml up -d --build
docker compose -f deploy/compose.yaml exec control python /opt/factory/deploy/verify.py   # no token needed; exit 0
docker compose -f deploy/compose.yaml logs egress egress-jobs                             # ALLOW / DENY lines
```

Then, once per project:

```sh
docker compose -f deploy/compose.yaml exec -e GH_TOKEN control factory onboard <owner/repo>
docker compose -f deploy/compose.yaml exec -T control sh -c 'cat > factory-home/projects/<project>/checks.sh' < checks.sh
docker compose -f deploy/compose.yaml exec -e GH_TOKEN control factory run <project>
```

`setup.sh` and `config.json` in the same folder are written the same way. Save them with LF line endings.

Tokens are passed at run time, from the shell or `deploy/.env` (ignored by git): `CLAUDE_CODE_OAUTH_TOKEN` and the project's `GH_TOKEN`. `CLAUDE_VERSION` pins Claude Code (the apt version, such as `2.1.323-1`); `PLAYWRIGHT_VERSION` adds Chromium for projects with pages.

Clones, worktrees and job records are in the `software-factory-work` volume, mounted at `factory-home/work` in `control`. An install from before the launcher kept them in the `home` volume, where the new mount hides them: copy that folder into the new volume before upgrading, or let running jobs finish first.

## Job containers

With `{"runner": "docker"}` in `factory-home/config.json`, each agent stage, each `setup.sh` run and the gate's `setup.sh` and `checks.sh` run in a new container that the launcher starts and removes when it exits. A request from `control` names a project, a job, a role (the stage's agent, or `setup`, `setup-base`, `setup-gate`, `checks`, `bundle` or `sync`), a command and values for `CLAUDE_CODE_OAUTH_TOKEN` and the two shell time limits, and nothing else. The launcher refuses any other field, any other environment name, and a project or job that is not a plain folder name. It decides the rest itself: the image and the CPU, memory and process limits from the `containers` blocks of `factory-home/config.json` and the project's `config.json` (see [reference/config.md](../reference/config.md#central-container-limits); only the `factory-home` folder of the `home` volume is mounted, read-only, in `launcher` for this, never the logins in `.claude` and `.config`, and in no job container), user 10001, no capabilities, `no-new-privileges`, a read-only root filesystem, a `tmpfs` for `/tmp`, the `software-factory-jobs` network with the proxy settings for `egress-jobs`, and these mounts from the work volume:

| In the container | From | |
|---|---|---|
| `/work` | the job's own git clone; for `setup-base`, a clean copy of the base branch's commit; for `setup-gate` and `checks`, the gate's clean checkout of the commit it checks | writable for the builder, `setup`, `setup-base`, `setup-gate`, `checks` and `sync`, read-only for every other stage |
| `/out` | an empty folder for this run | writable |
| `/job` | a copy of the job folder without `job.json` and the cost rows; for `setup`, `setup-base`, `setup-gate` and `checks`, only the script; for `sync`, only the bundle it fetches | read-only |
| `/home/factory/.claude` | the job's Claude session folder (agent stages only) | writable, so a retried stage resumes |
| `/checks` | the builder only: the project's `checks.sh`, without the rest of its config folder | read-only |
| `/cache` | the project's package cache, with `XDG_CACHE_HOME` and `npm_config_cache` pointing into it: the job's private cache for the builder and `setup`, the trusted cache for `setup-base` and `checks`, a fresh copy of the trusted cache for `setup-gate` | writable, except the trusted cache for `checks` |

Package caches are one per project, in the project's part of the work volume. The trusted cache is written only by `setup-base`: when it was not filled from the base branch's current commit, `job` runs `setup.sh` on a clean copy of that commit (from `git archive`, so nothing of a job's) before the job's own setup. A job's own `setup.sh` runs in its worktree with a private cache that starts as a copy of the trusted one and is deleted when the job is merged or rejected. The gate's `checks.sh` reads only the trusted cache, and the gate's `setup.sh` a copy of it that the gate deletes when it ends. Nothing relies on a package manager checking a cached file: what a job wrote never reaches the trusted cache or another job. The builder's checks command is `bash /checks/checks.sh`. The gate's cache-off values (`FACTORY_GATE`, `TURBO_FORCE`, `NX_SKIP_NX_CACHE` and `gate_env`) are set in the command the container runs.

Each job's working copy is its own clone of the main clone, made by `control` when the job enters spec, and `control` never runs git in it: the agent can change its config and hooks. The job's commits come back as a bundle. After the builder, the launcher runs one fixed command (role `bundle`) that writes the job's branch to `/out/job.bundle`, and `job` takes it into the main clone under the job's branch only when it carries that branch alone and `git index-pack --strict` accepts its objects; otherwise the job goes to a person with the reason. Every diff, protected-path check and push uses the main clone. Before a merge, and for a merge-main round, `job` writes origin/<base> to a bundle that role `sync`'s fixed command fetches into the clone, and merges there before a merge; the merge comes back as a bundle too. `bundle` and `sync` run only their own command, with no model login and no cache.

The gate never checks the builder's clone. It fetches the job's branch and origin/<base> from the main clone into a new working copy (`runs/<job>/gate/work`), checks out the commit it checks, runs `setup.sh` on it in one new container (role `setup-gate`) and `checks.sh` in another (role `checks`), and deletes the working copy when it ends, pass or fail. A dependency the builder edited in its own clone is installed afresh, so the edit cannot pass the gate. `checks.md` names the commit checked out. `gate --merge` takes the same path on the merge `job` took back from the clone.

After the stage, `run` copies in only the one file that stage writes (`intake.md`, `spec.md`, `build.md`, its own review, `decision.md`), up to 1 MB and never through a link. When `run` stops a stage for its time limit or a stall, the launcher sees the caller hang up and kills the container.

### The model login

`claude -p` needs the model login, and it runs next to the agent's shell commands, so the login is limited:

- It reaches an agent stage's container in the environment only (`CLAUDE_CODE_OAUTH_TOKEN`, passed by name), never in a file, and never reaches `setup.sh`, `checks.sh`, `bundle` or `sync`.
- The launcher sets `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` for every agent stage, and a request cannot change it. A stage loads the project's settings, whose `env` block the branch under build can edit, so `run` also pins the scrub in `--settings` and the managed settings pin it in theirs; either outranks the project's. Claude Code then leaves the login out of the environment of the shell commands, hooks and MCP servers it starts. It also forces Claude Code's permission mode to `default`; stages already name every tool they allow.
- The scrub needs Claude Code's sandbox: with the scrub on, Claude Code refuses to start without bubblewrap and runs every shell command inside it. The image has `bubblewrap` and `socat`. Bubblewrap needs user namespaces, which Docker's default seccomp profile refuses to a container without `CAP_SYS_ADMIN`, so agent stages run with `job-seccomp.json`: Docker's default profile with `clone`, `mount`, `pivot_root`, `umount2` and `unshare` allowed, and still no capabilities. Script and git runs keep Docker's default profile. `job-seccomp.json` is Docker's default profile (github.com/moby/profiles, `seccomp/default.json`) with one rule added at the end; regenerate it the same way when Docker's changes. Bubblewrap also mounts, which Docker's default AppArmor profile denies, so on a host that runs AppArmor agent stages also run with `apparmor=unconfined`; and it mounts a fresh `/proc`, which the kernel refuses while Docker masks paths in the container's `/proc`, so agent stages also run with `systempaths=unconfined`. Script and git runs keep Docker's profile and masks. A host whose AppArmor restricts unprivileged user namespaces (Ubuntu 23.10 and later, including GitHub's Ubuntu 24.04 runners) applies that restriction to unconfined processes, so set `kernel.apparmor_restrict_unprivileged_userns=0` there. Without either, every agent shell command fails, check 7 fails and the run stops before any stage. Docker Desktop's engine runs no AppArmor.
- `managed-settings.json` is installed root-owned at `/etc/claude-code/managed-settings.json`, where neither a project's settings nor the operator's can override it. It is for job containers only: `control` hides it behind an empty `/etc/claude-code` that nobody can write to (`compose.yaml`), since its sandbox cannot start under `control`'s seccomp profile and local mode runs stages there. It pins `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`, denies reading or editing the credentials file and reading `gh`'s login, disables bypass-permissions mode, loads no hooks but its own (it has none), so a hook that the branch under build adds to the project's settings does not run, and runs an agent's shell commands in the sandbox, which can write only in the working copy, `/out` and `/cache` and cannot read the credentials file. The sandbox relays every host to `egress-jobs`, which keeps the job list. What still runs outside the sandbox, beside Claude Code, and can read the login is in [SECURITY.md](../SECURITY.md): the MCP servers `config.json` grants a stage, commands the project's settings list in `sandbox.excludedCommands`, and helper commands they name, such as `apiKeyHelper`.
- The project's settings could also try to send the login elsewhere: a model endpoint, a provider switch, a proxy or a TLS switch in their `env` block. `run` pins those too in `--settings` (`LOGIN_ROUTE` in `factory/bin/proc.py`): the model service's address, the other providers off, the launcher's own proxy values and TLS checks on. This rests on Claude Code's documented settings order; check 7 does not yet test it against real Claude Code.
- Each job has its own session folder, mounted only into that job's agent stages, so a retried stage resumes its session in a new container and no other job sees it.

Before a job's first stage in a run, `run` starts `verify.py job` in a job container with the builder's mounts. It checks that there is no GitHub token in the environment or in a readable file, no Docker socket, no sign of the factory home, the main clone, the job records or other jobs' files, a read-only root filesystem, no way out except the job list through `egress-jobs` (GitHub refused, by name and by address), and no connection to the Docker host. Check 7 covers the model login: the scrub is on, the managed settings are root's and carry the rules above, the scrub pin included, the session folder holds no credentials file, the login is in no readable file, a shell command that Claude Code starts does not have it, by name or value, and a hook in the project's settings does not run. For that, `verify.py` runs `claude` against a stand-in for the model service on 127.0.0.1 that answers with one shell command, with a stand-in login under the login's name, loading the project's settings as a stage does from a folder whose settings set the scrub to "0" and add hooks: it makes no model call and never sends the real login anywhere. If a check fails, the run stops before any stage. Check 7 also reports, without failing, whether the login can still be read from the Claude Code process, by a process beside it and by a shell command Claude Code starts in its sandbox; `run` prints those lines as `isolation: note:` and appends them to the job folder's `isolation.md`, which no stage sees. That is the accepted gap in [SECURITY.md](../SECURITY.md).

A project's test services and the reviewers' dev server run in containers too. For the builder, the setup runs, `checks.sh` and the page reviewers, the launcher makes a network private to that run, starts each service the project's `containers.services` declares on it, from the central `service_images` list, with no volume, and for a page reviewer the project's `dev_server` as `dev-server`, then the job container on the job network and that one. A job's two page reviewers share one such network, with one set of services and one dev server, since two dev servers in one working copy would fight over what they write there. They go when the run ends, passes, fails or is killed (for the page reviewers, when the last one ends); at start the launcher removes any a previous launcher on the same work volume left. Nothing in `control` and no other job's container is on that network.

Not done yet, so docker mode is not ready for real jobs: intake sees an empty `/work`, since the job's clone is made after it. Job containers share one network, so two at once could reach each other; one job runs at a time. The design is `docs/specs/2026-11-29-container-isolation-design.md`.

## Checked on Docker Desktop for Windows

On Docker Desktop for Windows with Engine 29.8.2, `factory/test_launcher_docker.py` ran the launcher, both proxies and an engine container as above, took two issues through intake in job containers, and ran the network checks:

- **The socket mount.** `/var/run/docker.sock:/var/run/docker.sock` works from a Windows host. In the container the socket is `root:root` with mode 660, so the launcher runs as user 10001 with group 0 added (`group_add` in `compose.yaml`). On a Linux host the socket's group is usually `docker`: set `DOCKER_GID` to its number.
- **The volume mounts for one job.** `--mount type=volume,...,volume-subpath=<project>/...` mounted the worktree, the output folder, the inputs (read-only) and the session folder of one job from one named volume. A read-only subpath refused writes, and a subpath that does not exist refuses to start the container, so `run` makes each folder first.
- **The model login.** With Claude Code 2.1.326, `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` without bubblewrap stops Claude Code at startup, and with bubblewrap under Docker's default seccomp profile every shell command fails (`No permissions to create new namespace`); with `job-seccomp.json` and the managed settings, a shell command that Claude Code started had neither `CLAUDE_CODE_OAUTH_TOKEN` nor its value in its environment, could not read the credentials file, and found the login in no process's environment it could read. Claude Code wrote no credentials file to the session folder, and another container of the same job resumed the session.
- **The job network.** From a job container on an internal network with `gateway_mode_ipv4: isolated`, the model service and a project's host went through `egress-jobs`, and GitHub, other hosts by name or address, `control`'s proxy, a container on the default network and a listener on the Docker host did not. The network's first address, where the Docker host would be, refuses connections even when something on the host listens, so `verify.py` counts a refusal as no connection. With `egress-jobs` stopped, nothing left the container.

## Hosts

There are two allowlists, built from the files in `allow/`, one host per line; `.example.com` matches subdomains only:

| List | Files | Used by |
|---|---|---|
| control | `base.txt` (the model service) and `control.txt` (GitHub) | `control`, through `egress` |
| job | `base.txt` and every project's file, never `control.txt` | job containers, through `egress-jobs` |

So GitHub is reachable from `control` and not from a job container: the engine does every GitHub call. For a project's registries, create `allow/<project>.txt` (ignored by git); it adds to the job list only. `base.txt` and `control.txt` are not project names. Save it as UTF-8 (PowerShell's `>` writes UTF-16, which the proxy skips; the other files still apply). It takes effect on the next request. The project files are combined, so every job gets every project's hosts.

- npm: `registry.npmjs.org`
- pip: `pypi.org`, `files.pythonhosted.org`

## What it does not protect against

- **In `local` mode, engine, agents and project code are one user.** Agents can likely read the tokens through `/proc`, and can write review files, project config and job state in the volume. In `docker` mode agent stages, `checks.sh` and `setup.sh` run in job containers without those.
- **Allowed hosts can carry data out:** from `control`, any GitHub repository or gist; from `control` or a job, the model API with another key; from a job, a registry publish.
- **The proxy checks the requested host name only.** It does not read the TLS traffic.
- **The model login is in the job container.** Claude Code needs it and holds it in its own environment, where another process of the same user beside it can read it; a package registry on the job list could carry it out. See [SECURITY.md](../SECURITY.md).
- **Agent stages may create user namespaces.** `job-seccomp.json` allows it for Claude Code's sandbox. Inside one, a process has capabilities over that namespace only, but the kernel code it reaches that way is a larger attack surface than Docker's default allows.
- **Agent stages run without AppArmor.** Docker's default AppArmor profile denies the mounts Claude Code's sandbox makes, so agent stages drop it; seccomp, no capabilities, no-new-privileges, the read-only root and the non-root user still apply. A factory AppArmor profile (Docker's default plus the sandbox's mounts) would restore it.
- **Agent stages see the whole of their container's `/proc`.** Docker masks paths such as `/proc/kcore` and `/proc/keys` and makes `/proc/sys` read-only; the kernel will not mount the sandbox's fresh `/proc` while they are masked, so agent stages run with `systempaths=unconfined`. The stage runs as a non-root user with no capabilities, so those files stay unreadable or read-only to it, but some kernel information becomes readable.
- **The launcher holds the Docker socket,** which is root on the Docker host. It takes only the one request above, has no network, and talks only to `control`.
- Image builds and the proxy container have ordinary network access.
