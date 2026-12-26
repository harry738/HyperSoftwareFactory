# The factory container

Five services from one image, and a job container for each stage run:

- `control` runs the engine (`factory`, `run`, `job`, `gate`) and holds the GitHub token, the factory home and the job records. It is on a Docker network with no route out, and has no Docker socket.
- `launcher` (`factory/bin/launcher`) holds the Docker socket and has no network at all. It listens on a Unix socket in the `launcher` volume, which only `control` shares, and starts job containers.
- `egress` (a small proxy, `proxy.py`) forwards HTTPS for `control` to the hosts on the control list and nothing else.
- `egress-jobs` is the same CONNECT proxy for job containers, with the job list (project package registries only — no GitHub and no direct Anthropic CONNECT tunnels). It is the only other member of `software-factory-jobs`, which job containers join; that network has no route out and no address on the Docker host.
- `egress-model` is an operator-run component: it runs `proxy.py` in authenticating reverse-proxy mode (`PROXY_MODE=model`, port 3129) on `software-factory-model`, a separate internal network joined only by **agent stages** (never `setup`, `setup-base`, `setup-gate`, `checks`, `bundle` or `sync`). It holds the operator-supplied credential (`CLAUDE_CODE_OAUTH_TOKEN`) outside job containers, accepts only `POST /v1/messages` and `/v1/messages/count_tokens`, strips client `Authorization`/`x-api-key` headers, injects `Authorization: Bearer <token>`, and forwards over verified TLS to `api.anthropic.com`. It refuses a request body over `MODEL_MAX_BODY` bytes with 413 (default 32 MiB; a value that is not a positive integer falls back to the default, with one log line; no request header can raise it) and more than 100 header lines with 431. If a proxy is down, nothing leaves the containers behind it.

The image installs the repo's `requirements.txt` (PyYAML, an exact version with the hash of every release file, installed with `--require-hashes`) at build time, as root, into the root-owned system site-packages, so the factory's own checks run in a job container with no install and no network at job time. Other projects' dependencies still come from each project's `setup.sh`.

## From a clean machine to a first job

The operator does these steps; nothing in the factory does them on its own. Run them from the repo root, with `dc` short for the compose command: `alias dc='docker compose -f deploy/compose.yaml'`.

1. Install Docker Desktop (or a recent Linux Docker Engine) and clone this repo.
2. Write the tokens into `deploy/.env`, which git ignores, and nowhere else: `GH_TOKEN=` the project's GitHub token and `CLAUDE_CODE_OAUTH_TOKEN=` the model credential you supply for the factory: one made only for it, which you can revoke and replace. Which credential you use, and complying with the model provider's terms for this use, is the operator's responsibility.
3. Start the services and check them:

   ```sh
   dc up -d --build
   dc exec control python /opt/factory/deploy/verify.py   # no token needed; exit 0
   dc logs egress egress-jobs egress-model                # ALLOW / DENY lines
   ```

4. Turn on job containers: write `{"runner": "docker"}` (and any `containers` limits, see [reference/config.md](../reference/config.md#central-container-limits)) to the central config:

   ```sh
   dc exec -T control sh -c 'cat > factory-home/config.json' < config.json
   ```

5. Onboard the project and give it its checks:

   ```sh
   dc exec -e GH_TOKEN control factory onboard <owner/repo>
   dc exec -T control sh -c 'cat > factory-home/projects/<project>/checks.sh' < checks.sh
   dc exec -e GH_TOKEN control factory check <project>
   ```

6. Run one issue, then read its PR, checks and job records before you merge it yourself:

   ```sh
   dc exec -e GH_TOKEN control factory run <project> <issue>
   dc exec control factory status <project>
   ```

7. To keep working the queue, list the projects in `deploy/.env` and start `control` again. Its command, `factory supervise`, starts one `factory loop <project> --every <FACTORY_LOOP_EVERY>` for each project in `FACTORY_LOOP_PROJECTS` (names separated by spaces or commas; `FACTORY_LOOP_EVERY` is in seconds, default `600`). With no project listed it starts nothing and idles, as before.

   ```sh
   # deploy/.env
   GH_TOKEN=<token>
   FACTORY_LOOP_PROJECTS=<project>
   FACTORY_LOOP_EVERY=600
   ```

   ```sh
   dc up -d
   dc logs control
   dc exec control tail factory-home/work/<project>/loop.log
   ```

   Before you list a project, stop any loop for it outside `control`, such as a scheduled task on the host. The run lock does not work across factory homes, so two loops would build the same queue.

   Listed projects start again whenever `control` starts (`dc up`, `dc restart` or a reboot). A loop that exits non-zero is restarted after `FACTORY_LOOP_EVERY` seconds, then twice as long each time up to 15 minutes; after 5 such exits in a row it is left down until `control` restarts. A name that is not an onboarded project is skipped. `dc logs control` shows each start, skip, exit and restart; each loop's output goes to `work/<project>/loop.log`.

   The stop file still stops a listed project. It is read between runs, so a run in progress finishes first. The loop does not delete the file, and `control` does not start a project whose stop file exists, so the project stays stopped until you remove the file and restart `control`.

   ```sh
   dc exec control touch factory-home/work/<project>/stop
   dc exec control rm factory-home/work/<project>/stop
   dc restart control
   ```

   For a project that is not listed, you can still start a loop by hand. A loop started with `dc exec -d` does not start again when `control` restarts. Do not start one for a listed project: its runs are only refused by the run lock.

   ```sh
   dc exec -d -e GH_TOKEN control sh -c 'factory loop <project> --every 600 >> factory-home/work/<project>/loop.log 2>&1'
   ```

`factory run` and each run of the loop hold `work/<project>/run.lock`. A second run for the same project, from another `factory run` or a second loop, is refused while one is in progress and exits 1 with `a run for <project> is already in progress`. The lock is held by the run's `factory` process and by the run it starts, so it goes when both have ended, however they end, and a crashed run leaves nothing to clean up. On Windows only the `factory` process holds it: if you end that process alone, end its `run` process too. Only `control` should run a project: a loop on the host and one in `control` use different factory homes, so they do not see each other's lock.

`setup.sh` and `config.json` in the same folder are written the same way. Save them with LF line endings.

Tokens are passed at run time, from the shell or `deploy/.env` (ignored by git): `CLAUDE_CODE_OAUTH_TOKEN` (used by `egress-model` in docker mode, and by `control` only in local mode) and the project's `GH_TOKEN` (`control` only). `CLAUDE_VERSION` pins Claude Code (the apt version; the Dockerfile's default is used when it is unset, and an empty value takes the current stable release, unpinned); `PLAYWRIGHT_VERSION` adds Chromium for projects with pages. `CODEX_CLI_VERSION` and `GEMINI_CLI_VERSION` add the codex and gemini CLIs (`RM-088`): empty installs nothing, and a version needs its `CODEX_CLI_INTEGRITY` or `GEMINI_CLI_INTEGRITY`, the npm tarball's sha512 in SRI form, or the build fails. `PYTHON_VERSION` (default `3.14`) and `NODE_VERSION` (default `24`) pick the python and node base images; with neither set the image is built as before. Every base image is pinned by digest: `PYTHON_DIGEST` and `NODE_DIGEST` are the digests of the default tags, so a build at another version clears them, and a build whose python or node is not the version asked for fails. When a project's CI pins other versions, the `ci-pins` row of `factory check` names the build command, for example `docker build --build-arg PYTHON_VERSION=3.11 --build-arg PYTHON_DIGEST= --build-arg NODE_VERSION=20 --build-arg NODE_DIGEST= -f deploy/Dockerfile -t software-factory:<project> .`; add that image to the central `containers.images` and set it as the project's `containers.image`. Add `--build-arg HSF_VERSION=$(cat factory/VERSION) --build-arg HSF_REVISION=$(git rev-parse --short=7 HEAD)` to that command so the image records the commit it was built from.

To stamp the image with HSF's version and commit (`RM-108`), build with both set:

```sh
HSF_VERSION=$(cat factory/VERSION) HSF_REVISION=$(git rev-parse --short HEAD) docker compose -f deploy/compose.yaml build
```

The image is then also tagged `software-factory:<version>` beside `software-factory:local`, which every service and job container runs, and carries the OCI labels `org.opencontainers.image.version` and `org.opencontainers.image.revision` (`docker inspect software-factory:local`). `HSF_REVISION` is set in the image, so `factory --version` in a container, which has no `.git`, prints `hsf <version>+<commit>`. A `HSF_VERSION` other than `factory/VERSION` fails the build. Built without them, the extra tag is `software-factory:dev`, the labels are empty and `factory --version` prints `+unknown`.

Clones, worktrees and job records are in the `software-factory-work` volume, mounted at `factory-home/work` in `control`. An install from before the launcher kept them in the `home` volume, where the new mount hides them: copy that folder into the new volume before upgrading, or let running jobs finish first.

## Updating the engine

To move the engine to the newest `main`, run from the repo root on the host:

```sh
python deploy/update.py [--wait <seconds>]   # --wait defaults to 3600
```

It refuses, exits 1 and changes nothing when the checkout has uncommitted or untracked files, is not on branch `main`, cannot fast-forward to `origin/main`, or `control` is not running or cannot report its version (see [Updating by hand](#updating-by-hand)). When `control` already runs `origin/main`, it prints `already at <identity>` and stops. Otherwise it takes every project's `run.lock` inside `control`, so a `factory run` or loop run in progress finishes and no new one starts; it never stops a run. If a run is still going after `--wait` seconds, it gives up with nothing built or restarted. It also gives up without a restart if the checkout changed while it waited, or if the lock holder in `control` ended before the restart (past its deadline, or `control` restarted). Once it holds every lock it fast-forwards the checkout, builds the image with `HSF_VERSION` and `HSF_REVISION`, recreates the services with `up -d --no-build --force-recreate`, and checks that `factory --version` in `control` reports the new commit.

A loop run on the host is protected too: when `FACTORY_HOME` is set and is an existing folder, the update first takes the `run.lock` of every project in it (`FACTORY_HOME/work/<name>/run.lock`, the lock `factory run` takes), within the same `--wait`, and keeps them until it ends. If a host run is still going when the wait ends, it gives up with nothing built or restarted:

```text
update: a run on the host is still in progress for <name> after <wait>s; nothing was built or restarted
```

Only one update runs at a time per checkout. A lock in its git directory (`hsf-update.lock`, with the holder's PID in `hsf-update.pid`; neither shows in `git status`) makes a second update refuse at once, with nothing changed:

```text
update: another update is already running (pid <pid>); nothing was changed
```

Every lock is released when the update ends, however it ends; a lock file left by a killed update does not block the next one.

Recreating `control` ends anything else running in it: do not run an update while a manual `factory job`, `grade` or `roadmap sync` is running. The opt-in `console` is not recreated: run `dc --profile console up -d --force-recreate console` after an update. Loops listed in `FACTORY_LOOP_PROJECTS` start again with the new `control` (step 7); a loop started by hand with `dc exec -d` has ended and has to be started again.

An update rebuilds the base image, `software-factory:local`, and no other. At its end it names each other image in the central `containers.images` whose recorded commit is not the new one, or that is missing or cannot be inspected, with a build command to complete:

```text
project image software-factory:<project>: built from <old>; the engine is now <new>
```

This is a warning: the update still exits 0. `built from <old>` says only that the image is from another commit, not that it is broken, so expect it after every update; the image still holds that commit's engine files, and a job in it can fail when the engine now needs newer ones. An image built without `HSF_REVISION` shows `none recorded`. The project's own build arguments are not recorded in the image, so add them to the command yourself. The warning is not repeated: a second run that prints `already at <identity>` checks no images.

### Updating by hand

When `control` is running but `factory --version` fails in it, for example because its image is older than that command, `deploy/update.py` changes nothing and says so. Update by hand from the repo root, on a clean checkout of `main`. Nothing holds the run locks for you here, so stop the work first:

1. List the stop files that already exist and note them: those projects were stopped on purpose and must stay stopped. Then, for each other project, create the stop file. For every project, wait for its run to finish (this returns when its run lock is free). Start no `factory run` until the end, and stop any loop on the host too.

   ```sh
   dc exec control sh -c 'ls factory-home/work/*/stop'   # "No such file" means there are none
   dc exec control touch factory-home/work/<project>/stop
   dc exec control flock factory-home/work/<project>/run.lock true
   ```

2. Move the checkout, then build the image with its version and commit:

   ```sh
   git fetch origin main && git merge --ff-only origin/main
   HSF_VERSION=$(cat factory/VERSION) HSF_REVISION=$(git rev-parse --short=7 HEAD) docker compose -f deploy/compose.yaml build
   ```

3. Remove only the stop files you created in step 1 (a listed project without one starts building again), recreate the services and check that `control` reports the new commit:

   ```sh
   dc exec control rm factory-home/work/<project>/stop
   dc up -d --no-build --force-recreate
   dc exec control factory --version
   ```

4. Rebuild the project images listed in the central `containers.images`, if any: nothing names them on this path.

## Job containers

With `{"runner": "docker"}` in `factory-home/config.json`, each agent stage, each `setup.sh` run and the gate's `setup.sh` and `checks.sh` run in a new container that the launcher starts and removes when it exits. A request from `control` names a project, a job, a role (the stage's agent, or `setup`, `setup-base`, `setup-gate`, `checks`, `bundle` or `sync`), a command and values for the two shell time limits (`BASH_MAX_TIMEOUT_MS`, `BASH_DEFAULT_TIMEOUT_MS`), and nothing else — never `CLAUDE_CODE_OAUTH_TOKEN` or `GH_TOKEN`. The launcher refuses any other field, any other environment name, and a project or job that is not a plain folder name. It decides the rest itself: the image and the CPU, memory and process limits from the `containers` blocks of `factory-home/config.json` and the project's `config.json` (see [reference/config.md](../reference/config.md#central-container-limits); only the `factory-home` folder of the `home` volume is mounted, read-only, in `launcher` for this, never the logins in `.claude` and `.config`, and in no job container), user 10001, no capabilities, `no-new-privileges`, Docker's default seccomp, AppArmor and `/proc` masks, a read-only root filesystem, a `tmpfs` for `/tmp`, the `software-factory-jobs` network with the proxy settings for `egress-jobs`, for agent stages only the `software-factory-model` network with `ANTHROPIC_BASE_URL=http://egress-model:3129` and a synthetic placeholder `CLAUDE_CODE_OAUTH_TOKEN=factory-proxy-placeholder`, and these mounts from the work volume:

| In the container | From | |
|---|---|---|
| `/work` | the job's own git clone; for `setup-base`, a clean copy of the base branch's commit; for `setup-gate` and `checks`, the gate's clean checkout of the commit it checks | writable for the builder, `setup`, `setup-base`, `setup-gate`, `checks` and `sync`, read-only for every other stage |
| `/out` | an empty folder for this run | writable |
| `/job` | a copy of the job folder without `job.json`, `usage.jsonl`, `isolation.md` and `evidence-bundle.json`; for `setup`, `setup-base`, `setup-gate` and `checks`, only the script; for `sync`, only the bundle it fetches | read-only |
| `/home/factory/.claude` | the job's Claude session folder (agent stages only) | writable, so a retried stage resumes |
| `/checks` | the builder only: the project's `checks.sh`, without the rest of its config folder | read-only |
| `/cache` | the project's package cache, with `XDG_CACHE_HOME` and `npm_config_cache` pointing into it: the job's private cache for the builder and `setup`, the trusted cache for `setup-base` and `checks`, a fresh copy of the trusted cache for `setup-gate` | writable, except the trusted cache for `checks` |

Package caches are one per project, in the project's part of the work volume. The trusted cache is written only by `setup-base`: when it was not filled from the base branch's current commit, `job` runs `setup.sh` on a clean copy of that commit (from `git archive`, so nothing of a job's) before the job's own setup. A job's own `setup.sh` runs in its worktree with a private cache that starts as a copy of the trusted one and is deleted when the job is merged or rejected. The gate's `checks.sh` reads only the trusted cache, and the gate's `setup.sh` a copy of it that the gate deletes when it ends. Nothing relies on a package manager checking a cached file: what a job wrote never reaches the trusted cache or another job. The builder's checks command is `bash /checks/checks.sh`. The gate's cache-off values (`FACTORY_GATE`, `TURBO_FORCE`, `NX_SKIP_NX_CACHE` and `gate_env`) are set in the command the container runs.

Each job's working copy is its own clone of the main clone, made by `control` when the job enters spec, and `control` never runs git in it: the agent can change its config and hooks. The job's commits come back as a bundle. After the builder, the launcher runs one fixed command (role `bundle`) that writes the job's branch to `/out/job.bundle`, and `job` takes it into the main clone under the job's branch only when it carries that branch alone and `git index-pack --strict` accepts its objects; otherwise the job goes to a person with the reason. Every diff, protected-path check and push uses the main clone. Before a merge, and for a merge-main round, `job` writes origin/<base> to a bundle that role `sync`'s fixed command fetches into the clone, and merges there before a merge; the merge comes back as a bundle too. `bundle` and `sync` run only their own command, with no model access and no cache.

The gate never checks the builder's clone. It fetches the job's branch and origin/<base> from the main clone into a new working copy (`runs/<job>/gate/work`), checks out the commit it checks, runs `setup.sh` on it in one new container (role `setup-gate`) and `checks.sh` in another (role `checks`), and deletes the working copy when it ends, pass or fail. A dependency the builder edited in its own clone is installed afresh, so the edit cannot pass the gate. `checks.md` names the commit checked out. `gate --merge` takes the same path on the merge `job` took back from the clone.

After the stage, `run` copies in only the one file that stage writes (`intake.md`, `spec.md`, `build.md`, its own review, `decision.md`), up to 1 MB and never through a link. When `run` stops a stage for its time limit or a stall, the launcher sees the caller hang up and kills the container.

### Model login isolation (`egress-model`)

- **Zero real credentials in job containers.** `CLAUDE_CODE_OAUTH_TOKEN` lives in `egress-model`, never in a job container or `launcher`. Because the container holds no real secret, job containers need no nested bubblewrap sandbox, no custom seccomp profile, no `apparmor=unconfined`, no `systempaths=unconfined`, and no host `sysctl` changes — they work identically on Docker Desktop and on Linux Docker engines with AppArmor (such as Ubuntu 24.04).
- **Agent-only network access.** Only agent stages join `software-factory-model`; `setup`, `setup-base`, `setup-gate`, `checks`, `bundle` and `sync` cannot reach `egress-model` at the network layer.
- **Root-owned managed settings.** `/etc/claude-code/managed-settings.json` is installed root-owned in the image, disables bypass-permissions mode, denies reading credential files, and sets `allowManagedHooksOnly: true` (with no hooks) so project hooks in `.claude/settings.json` cannot run. `launcher` sets `ANTHROPIC_BASE_URL=http://egress-model:3129` and `run` pins `proc.login_route(...)` in `--settings` (above `.claude/settings.json`). `control` mounts an empty tmpfs over `/etc/claude-code` so local mode inside `control` stays unaffected.
- **Per-job session isolation.** Each job has its own session folder mounted only into that job's agent stages, so retries resume in a new container and no other job sees it.

Before a job's first stage in a run, `run` starts `verify.py job` in a job container with the builder's mounts. It checks that there is no GitHub token in the environment or in a readable file, no Docker socket, no sign of the factory home, the main clone, the job records or other jobs' files, a read-only root filesystem, no way out except the job list through `egress-jobs` (GitHub and direct Anthropic CONNECT tunnels refused), no connection to the Docker host, and check 7: zero real Anthropic credentials in env/files/`/proc`, root-owned managed settings, `egress-model` enforcing its path/method allowlist with 403, and a real Claude Code run through `proxy.py`'s authenticating reverse proxy stripping the placeholder and injecting the real Bearer token upstream while blocking project hooks. A project may commit fake key fixtures: `run` lists, from its own clone at the job's base commit (`git merge-base origin/<base> <job branch>`, never the job's checkout), the regular files of up to 1,000,000 bytes whose blob matches a token pattern, as `path → blob hash` in `isolation-exempt.json` in the run's read-only `/job`, and passes `--exempt=/job/isolation-exempt.json`. Both token scans skip a match in a checkout file only when it is not a symlink, not under a symlinked folder, and the git blob hash of its bytes equals the listed one; each such file is reported as a note in `isolation.md`. A match anywhere else, or in a changed file, fails as before, and a manifest that cannot be built or read exempts nothing. If a check fails, the run prints every `FAIL` line of the check as well as its last lines, and stops before any stage.

A project's test services and the reviewers' dev server run in containers too. For the builder, the setup runs, `checks.sh` and the page reviewers, the launcher makes a network private to that run, starts each service the project's `containers.services` declares on it, from the central `service_images` list, with no volume, and for a page reviewer the project's `dev_server` as `dev-server`, then the job container on the job network and that one (plus `software-factory-model` for agent stages). A job's two page reviewers share one such network, with one set of services and one dev server, since two dev servers in one working copy would fight over what they write there. They go when the run ends, passes, fails or is killed (for the page reviewers, when the last one ends); at start the launcher removes any a previous launcher on the same work volume left. Nothing in `control` and no other job's container is on that network.

The job's clone is made when the job is created, so intake reads the code in `/work` (read-only). Not done yet: job containers share one network, so two at once could reach each other; one job runs at a time. The design is `docs/specs/2026-11-29-container-isolation-design.md`.

### Other labs' model proxies (opt-in)

`egress-model-codex` and `egress-model-gemini` (`RM-088`) are proxies like `egress-model` for another lab's login, each alone on its own internal network (`software-factory-model-<lab>`) with no volume. Neither starts with a plain `up -d`; each has its own profile, `lab-codex` or `lab-gemini`:

```sh
dc --profile lab-codex up -d egress-model-codex
```

Each reads three names from the shell or `deploy/.env`: `MODEL_UPSTREAM_HOST`, `MODEL_PROFILE` (the lab's JSON profile) and `FACTORY_LAB_<LAB>_TOKEN` (`FACTORY_LAB_CODEX_TOKEN` or `FACTORY_LAB_GEMINI_TOKEN`), the only credential the service receives, so the profile's `credential_env` must name it. Both services read the same `MODEL_UPSTREAM_HOST` and `MODEL_PROFILE`, so start each lab with its own values. Until the profile and credential are set, the proxy refuses every request with 503. No lab can run a stage yet: this version has no adapter for codex or gemini.

## Read-only dashboard (opt-in)

`console` (`RM-057`) serves the dashboard from the image, beside `control`, and starts only when its profile is named:

```sh
dc --profile console up -d console   # then open http://127.0.0.1:8020/ (FACTORY_CONSOLE_PORT for another port)
```

It is read-only: it has no token, mounts the factory home and the job records read-only (never the logins in the rest of `home`), and runs with `FACTORY_DASHBOARD_READONLY=1`, so every POST (`FIX`, `RETRY`, `STOP`, `FEEDBACK`) is refused. The port is published on the host's `127.0.0.1` only, never `0.0.0.0`. It is on its own `console` network with no proxy and no outbound NAT, so pull requests and the readiness checks show as unavailable. For the actions, run the dashboard on the host (`RM-094`). It is not in `control` because `control`'s network has no route to publish a port and `control` holds the GitHub token. The script is mounted from this checkout: rebuild the image after pulling so the two match.

## Moving the factory's own project off the Windows loop

Slice 10 of the design, now done: the factory's own repo runs from `control`, and the operator recorded on its issue the container jobs that completed. The steps stay here for any project moving off a host loop.

1. Stop the Windows loop with its own stop file and let its current run finish. Never run it and a loop in `control` for the same project at once: they use different homes, so the run lock cannot see across them.
2. Onboard the factory's own repo in `control` with `runner: docker` (steps 1 to 6 above) and run real issues on it from there.
3. Record in the slice 10 PR, or a comment on its issue, which jobs completed from containers and that `verify.py job` passed before each one's first stage.
4. Only then, in a separate PR: retire the Windows loop's patches. For the factory this is done: the old Windows-patch tags are gone, the fixes that apply everywhere are plain code, the Windows code the tests and local mode still need is marked `# Windows:`, and `factory/test_factory.py` became `factory/test_engine_fixes.py`, which runs on every system.

## Checked on Docker Desktop for Windows

On Docker Desktop for Windows, `factory/test_launcher_docker.py` and `factory/test_services_docker.py` ran the launcher, proxies, test services and an engine container as above:

- **The socket mount.** `/var/run/docker.sock:/var/run/docker.sock` works from a Windows host. In the container the socket is `root:root` with mode 660, so the launcher runs as user 10001 with group 0 added (`group_add` in `compose.yaml`). On a Linux host the socket's group is usually `docker`: set `DOCKER_GID` to its number.
- **The volume mounts for one job.** `--mount type=volume,...,volume-subpath=<project>/...` mounted the worktree, the output folder, the inputs (read-only) and the session folder of one job from one named volume. A read-only subpath refused writes, and a subpath that does not exist refuses to start the container, so `run` makes each folder first.
- **Zero-credential model proxy.** With `egress-model` holding `CLAUDE_CODE_OAUTH_TOKEN` on `software-factory-model` and job containers keeping Docker's default seccomp, AppArmor and `/proc` masks, a real Claude Code stage completed and resumed across containers while holding zero real credentials; `egress-model` stripped the placeholder and injected the real Bearer token upstream; and a `checks` script container could not reach `egress-model`.
- **The loop in `control`'s settings.** `factory/test_run_lock.py` ran `factory loop` in a stock `python:3.14-slim-bookworm` image, not the built factory image or the compose `control` service, with `control`'s settings: user 10001 with a read-only root, no capabilities, `no-new-privileges`, an init and no network: it ran the queue and stopped on its stop file, and a second `factory run` was refused while the run lock was held (flock on Linux).
- **The job network.** From a job container on an internal network with `gateway_mode_ipv4: isolated`, only project hosts went through `egress-jobs` (GitHub, Anthropic CONNECT, other hosts, `control`'s proxy, a bystander container and a listener on the Docker host were refused). With `egress-jobs` stopped, nothing left the container.

## Hosts

There are two CONNECT allowlists, built from the files in `allow/`, one host per line; `.example.com` matches subdomains only:

| List | Files | Used by |
|---|---|---|
| control | `base.txt` and `control.txt` (GitHub and the model service) | `control`, through `egress` |
| job | `base.txt` (empty by default) and every project's file, never `control.txt` | job containers, through `egress-jobs` |

So GitHub and direct Anthropic CONNECT tunnels are reachable from `control` and not from a job container: the engine does every GitHub call, and agent stages reach `api.anthropic.com` only through `egress-model`. For a project's registries, create `allow/<project>.txt` (ignored by git); it adds to the job list only. `base.txt` and `control.txt` are not project names. Save it as UTF-8 (PowerShell's `>` writes UTF-16, which the proxy skips; the other files still apply). It takes effect on the next request. The project files are combined, so every job gets every project's hosts.

- npm: `registry.npmjs.org`
- pip: `pypi.org`, `files.pythonhosted.org`

## What it does not protect against

- **In `local` mode, engine, agents and project code are one user.** Agents can likely read the tokens through `/proc`, and can write review files, project config and job state in the volume. In `docker` mode agent stages, `checks.sh` and `setup.sh` run in job containers without those.
- **Allowed hosts can carry data out:** from `control`, any GitHub repository or gist; from a job, a registry publish on the job list.
- **Compromised code in an agent stage can spend inference quota:** while it cannot read or exfiltrate `CLAUDE_CODE_OAUTH_TOKEN`, it can send `POST /v1/messages` requests to `egress-model` until the stage's timeout kills the container. Script and git containers cannot reach `egress-model`.
- **The CONNECT proxy checks the requested host name only.** It does not read the TLS traffic.
- **The launcher holds the Docker socket,** which is root on the Docker host. It takes only the one request above, has no network, and talks only to `control`.
- Image builds and the proxy containers have ordinary network access.
