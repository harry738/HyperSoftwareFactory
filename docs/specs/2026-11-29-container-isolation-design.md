# Container isolation on Docker Desktop — design

**Status:** draft for operator review, 2026-11-29. Nothing here is built.
**Build plan rows:** R1.5 (runtime security), E1.4 (hard separation), E6.2 (the container), E6.3 (delete the old path).
**Scope:** how the factory runs on local Docker Desktop so that agents and project code are separated from the engine, from each other and from everything else on the machine.

## Why

The factory runs today as one Windows user: engine, agents and project code share one account, one filesystem and one set of credentials. `deploy/` already puts the factory behind an egress proxy, but inside that container the engine and the agents are still one user, and `deploy/README.md` says agents can probably read the tokens.

The operator's requirements:

- The factory runs on local Docker Desktop and is the controlled environment for every project.
- Security is never traded for speed.
- Other systems run on the same Docker engine. A factory job must not be able to reach them or their data.

This design delivers the R1 exit line "demonstrate credential/workspace isolation".

## The rule everything follows from

**No model and no project code runs where a secret or the Docker socket is.**

Three things run untrusted content today: agent stages (`claude -p`), `checks.sh` and `setup.sh`. All three move into job containers. The engine stays in the control container and treats everything a job container wrote as data.

## Containers

| Container | Runs | Holds | Network |
|---|---|---|---|
| `control` | The engine scripts: `factory`, `run`, `job`, `gate`, `route` | The GitHub token, the factory home, the main clone of each project, job records | Egress proxy only |
| `launcher` | One small script that starts job containers | The Docker socket | None |
| `egress` | `proxy.py`, as today | The allowlists | Inside and outside |
| job container, a new one for each stage run | One agent stage, or `checks.sh`, or `setup.sh` | Its own job's working copy and job folder | Egress proxy only |

`control`, `launcher` and `egress` are long-lived services in `deploy/compose.yaml`. A job container lives for one stage run and is removed when it exits.

### Why a launcher

Starting a container needs the Docker socket, and the socket is root on the host. The control container handles untrusted data all day: model output, repository content, review files. If it held the socket, one flaw in the engine would reach every container on the machine.

So the socket lives in `launcher`, which has no network and accepts one kind of request over a Unix socket shared with `control`: run this command for this project and job in this role. The launcher, not the caller, decides the image, the mounts, the network, the user, the dropped capabilities and the resource limits. The caller cannot name a mount or a flag.

A general Docker socket proxy was considered and rejected: such proxies filter by API endpoint, not by argument, so they cannot stop a request that mounts the host filesystem.

### What the launcher fixes for every job container

- **Image:** the project's image from the central configuration. The default is the factory's base image.
- **User:** the unprivileged factory user, all capabilities dropped, `no-new-privileges`, read-only root filesystem, a `tmpfs` for `/tmp`.
- **Mounts:** this job's working copy (read-write for the builder, read-only for reviewers), this job's folder (read-write), this job's Claude session folder (read-write, so a retried stage can resume), and the package caches (read-only, except in a `setup` run). Nothing else. Not the factory home, not the main clone, not another job's files, not the Docker socket.
- **Network:** an internal network whose only other member is `egress`. No route to the host or to any other container.
- **Environment:** an explicit list. Everything else is dropped.
- **Limits:** CPU, memory and process limits from the central configuration.
- **Lifetime:** the container is removed on exit, and killed when the caller hangs up, which is how stage time limits and stall kills keep working.

## Files and git

### Working copies

Each job gets its own clone, made by the control container from its main clone, in place of today's `git worktree`. A worktree keeps its git data inside the main clone, so the job container would need write access to the main clone to commit. A separate clone needs none.

### Commits leave a job container as a bundle

The job's clone is writable by the agent, so its git configuration and hooks are untrusted. A git command run inside it by the engine could execute what the agent put there, and a push from it could hand the GitHub token to a credential helper the agent configured.

So the engine never runs git with a job's clone as its repository. When a stage that commits ends, the launcher runs one fixed command in a job container that writes the new commits to a bundle file in the job folder. The control container fetches that bundle into its own main clone with object checking on, and does every diff, protected-path check and push from there.

### The gate runs in a fresh container

Today the gate runs `checks.sh` in the folder the builder worked in, so a builder could leave altered dependencies behind and pass its own gate. The gate will instead check out the candidate commit from the control container's clone into a clean working copy, run `setup.sh`, then run `checks.sh`, each in a new job container. The builder's own pre-check keeps using its working copy.

This is slower, because dependencies install twice. A shared read-only package cache limits the cost. Security outranks speed here.

### Volumes

- `work`: clones, job folders and job records, in a Docker named volume. Not a Windows folder: bind-mounted Windows paths are slow and their file locks have broken test runs on this machine.
- Factory home (project configuration, policies): the operator's private git repository, mounted into `control` only.
- Package caches: a named volume, written only by `setup` runs.

## Secrets

| Secret | Where it is | Who can read it |
|---|---|---|
| GitHub token | `control` environment, from `deploy/.env` | The engine only |
| Model login | See below | See below |
| Project secrets | Not in the factory at all | Nobody. Jobs use throwaway test data |

**The model login is an open point.** `claude -p` needs the model credential, and it runs in the job container next to the agent's shell commands. Hard control 1 says agents never hold a secret. Three ways to square this are listed under "Open questions", and the choice depends on what Claude Code documents. Until it is settled, the design assumes the weakest case: the model login is readable inside a job container, and the egress allowlist is what limits where it can be sent.

## Central limits

The central configuration gains a `containers` block. It follows the tighten-only rule: a project chooses at or below each limit, and silence means the safest value.

| Setting | Central limit means | A project may |
|---|---|---|
| Permitted images | The images any project may run jobs in | Pick one |
| Permitted hosts | The hosts any project may reach | Pick a subset |
| CPU, memory, processes per job | The most a job may use | Ask for less |
| Permitted service images | Databases and similar that tests may start | Pick a subset |

A project setting outside a limit refuses the run and names the setting, as invalid configuration does today.

## Test services

Some projects' checks need a database or another service. The launcher starts each declared service as its own container on a network private to that job, from the central list of permitted service images, with no volume from the host, and removes it with the job. A job never connects to a service that was already running. The dev server that the UI reviewers browse is project code too, and it runs the same way. This is the last slice; until it lands, the gate supports projects whose checks need no extra service.

## What changes in the engine

One seam: a function that runs a command for a job. In `local` mode it starts a process, as today, and the existing test suite keeps using it with its stand-ins. In `docker` mode it sends the request to the launcher. `run` uses it for agent stages, `gate` for `checks.sh`, and `job` for `setup.sh`.

The other changes are the ones described above: a clone per job instead of a worktree, bundle import after committing stages, and the clean gate run. `factory/bin/job` stays the only writer of job state.

## How it is proved

`deploy/verify.py` grows a second mode that the launcher runs inside a real job container. Every line must pass before a run starts:

1. The GitHub token is not in the environment and not on any readable path.
2. The Docker socket is absent.
3. The factory home, the main clone and another job's folder are not visible.
4. The root filesystem is read-only.
5. A host outside the allowlist cannot be reached, by name or by address.
6. The Docker host and other containers on the engine cannot be reached.

Engine tests cover the launcher's request handling with a stand-in for Docker: a request cannot name a mount, an image outside the central list is refused, and hanging up kills the job. One integration test runs where Docker is available and executes the six checks above for real.

## Slices

Each slice is one issue and one PR, in this order. The factory builds them on its own repo; changes to the gate, merging and isolation always stop for the operator.

| # | Slice | Done when |
|---|---|---|
| 1 | The run-a-command seam, `local` mode only | The existing suite passes with every stage, check and setup going through the seam |
| 2 | The launcher service and `docker` mode for agent stages | An agent stage runs in a job container; isolation checks 1 to 4 pass |
| 3 | Job network through `egress` only | Isolation checks 5 and 6 pass |
| 4 | `setup.sh` and the builder's `checks.sh` in job containers | No project code runs in `control` during a build |
| 5 | A clone per job, and commits imported as bundles | The engine runs no git command inside a job-writable repository |
| 6 | The gate in a fresh container from a clean checkout | A builder that tampers with its dependencies still fails the gate |
| 7 | Central `containers` limits and per-job resource limits | A project setting above a limit refuses the run |
| 8 | The model login decision, implemented | Hard control 1 holds for the model login, or the residual risk is recorded |
| 9 | Test services | A project whose checks need a database passes the gate |
| 10 | Run the factory's own jobs from Docker; retire the Windows loop and patches (E6.3) | Real jobs on the factory's own repo complete from containers |

Slices 1 to 6 are the minimum before any private project runs.

## Not in this design

- Parallel jobs. One job at a time until R3.
- MicroVM isolation, Kubernetes, remote hosts, Windows containers.
- The dashboard, deploy and the manager agent.
- Other model vendors.

## Open questions

1. **The model login.** Options, to be chosen from documented behaviour:
   a. A gateway in front of the model service that adds the credential, so the job container holds none.
   b. A documented Claude Code setting that hides the credential from the commands it spawns.
   c. Accept that the login is readable in the job container, keep the allowlist tight, and record the residual risk in the control register.
2. **Image updates.** Who rebuilds a project's image when its CI environment changes, and how the factory notices drift from CI.
3. **Docker Desktop specifics.** Whether mounting the Docker socket into `launcher` and volume subpath mounts behave on Docker Desktop for Windows as they do on Linux. To be checked in slice 2.
