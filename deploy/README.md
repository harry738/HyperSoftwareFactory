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

Before a job's first stage in a run, `run` starts `verify.py job` in a job container with the builder's mounts. It checks that there is no GitHub token in the environment or in a readable file, no Docker socket, no sign of the factory home, the main clone, the job records or other jobs' files, a read-only root filesystem, no way out except the job list through `egress-jobs` (GitHub refused, by name and by address), and no connection to the Docker host. If a check fails, the run stops before any stage.

Not done yet, so docker mode is not ready for real jobs: intake sees an empty `/work`, since the job's clone is made after it; and the reviewers' dev server still runs in `control` (slice 9). Job containers share one network, so two at once could reach each other; one job runs at a time. The design is `docs/specs/2026-11-29-container-isolation-design.md`.

## Checked on Docker Desktop for Windows

On Docker Desktop for Windows with Engine 29.8.2, `factory/test_launcher_docker.py` ran the launcher, both proxies and an engine container as above, took two issues through intake in job containers, and ran the network checks:

- **The socket mount.** `/var/run/docker.sock:/var/run/docker.sock` works from a Windows host. In the container the socket is `root:root` with mode 660, so the launcher runs as user 10001 with group 0 added (`group_add` in `compose.yaml`). On a Linux host the socket's group is usually `docker`: set `DOCKER_GID` to its number.
- **The volume mounts for one job.** `--mount type=volume,...,volume-subpath=<project>/...` mounted the worktree, the output folder, the inputs (read-only) and the session folder of one job from one named volume. A read-only subpath refused writes, and a subpath that does not exist refuses to start the container, so `run` makes each folder first.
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
- **The launcher holds the Docker socket,** which is root on the Docker host. It takes only the one request above, has no network, and talks only to `control`.
- Image builds and the proxy container have ordinary network access.
