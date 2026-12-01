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

**No model and no project code runs where the GitHub token, a project secret or the Docker socket is.** The model login is the one exception, and the Secrets section says how it is limited.

Three things run untrusted content today: agent stages (`claude -p`), `checks.sh` and `setup.sh`. All three move into job containers. The engine stays in the control container and treats everything a job container wrote as data.

## Containers

| Container | Runs | Holds | Network |
|---|---|---|---|
| `control` | The engine scripts: `factory`, `run`, `job`, `gate`, `route` | The GitHub token, the factory home, the main clone of each project, job records | Egress proxy, control list |
| `launcher` | One small script that starts job containers | The Docker socket | None |
| `egress` | `proxy.py`, as today | The allowlists | Inside and outside |
| job container, a new one for each stage run | One agent stage, or `checks.sh`, or `setup.sh` | Its own job's working copy, an output folder for that run, and the model login | Egress proxy, job list |

`control`, `launcher` and `egress` are long-lived services in `deploy/compose.yaml`. A job container lives for one stage run and is removed when it exits.

### Why a launcher

Starting a container needs the Docker socket, and the socket is root on the host. The control container handles untrusted data all day: model output, repository content, review files. If it held the socket, one flaw in the engine would reach every container on the machine.

So the socket lives in `launcher`, which has no network and accepts one kind of request over a Unix socket shared with `control`: run this command for this project and job in this role. The launcher, not the caller, decides the image, the mounts, the network, the user, the dropped capabilities and the resource limits. The caller cannot name a mount or a flag.

A general Docker socket proxy was considered and rejected: such proxies filter by API endpoint, not by argument, so they cannot stop a request that mounts the host filesystem.

### What the launcher fixes for every job container

- **Image:** the project's image from the central configuration. The default is the factory's base image.
- **User:** the unprivileged factory user, all capabilities dropped, `no-new-privileges`, read-only root filesystem, a `tmpfs` for `/tmp`.
- **Mounts:** this job's working copy (read-write for the builder, read-only for reviewers), an empty output folder for this run (read-write), the inputs this stage needs from the job's records (read-only), this job's Claude session folder (read-write, so a retried stage can resume), and the package caches as described under Volumes. Nothing else. Not the job's engine records, not the factory home, not the main clone, not another job's files, not the Docker socket.
- **Network:** an internal network whose only other member is `egress`. No route to the host or to any other container. Job containers get a shorter allowlist than `control`: the model service and the project's package registries, and not GitHub. The engine does every GitHub call and hands a job its code, so a job has no use for GitHub, and GitHub is the easiest allowed host to carry data out through.
- **Claude Code settings:** a root-owned managed settings file in the image carries the permission rules a project's own settings cannot override. Stages keep today's flags: only the tools the stage is granted, no project or operator settings for narrowed agents, and no MCP server the project configuration did not grant.
- **Environment:** an explicit list. Everything else is dropped.
- **Limits:** CPU, memory and process limits from the central configuration.
- **Lifetime:** the container is removed on exit, and killed when the caller hangs up, which is how stage time limits and stall kills keep working.

## Files and git

### Job records

`job.json`, the cost and event rows, and each stage's accepted output are engine records. They stay in the control container and are never mounted writable into a job container, so `factory/bin/job` remains the only writer of job state in fact, not only by convention.

A stage run gets an empty output folder. When the run ends, the engine copies in only the files that role is expected to write, by name and within a size limit, and ignores everything else. A stage cannot change its own stage, its review routing or another stage's review.

### Working copies

Each job gets its own clone, made by the control container from its main clone, in place of today's `git worktree`. A worktree keeps its git data inside the main clone, so the job container would need write access to the main clone to commit. A separate clone needs none.

### Commits leave a job container as a bundle

The job's clone is writable by the agent, so its git configuration and hooks are untrusted. A git command run inside it by the engine could execute what the agent put there, and a push from it could hand the GitHub token to a credential helper the agent configured.

So the engine never runs git with a job's clone as its repository. When a stage that commits ends, the launcher runs one fixed command in a job container that writes the new commits to a bundle file in that run's output folder. The control container fetches that bundle into its own main clone with object checking on, and does every diff, protected-path check and push from there.

### The gate runs in a fresh container

Today the gate runs `checks.sh` in the folder the builder worked in, so a builder could leave altered dependencies behind and pass its own gate. The gate will instead check out the candidate commit from the control container's clone into a clean working copy, run `setup.sh`, then run `checks.sh`, each in a new job container. The builder's own pre-check keeps using its working copy.

This is slower, because dependencies install twice. The project's trusted cache limits the cost. Security outranks speed here.

### Volumes

- `work`: clones, job folders and job records, in a Docker named volume. Not a Windows folder: bind-mounted Windows paths are slow and their file locks have broken test runs on this machine.
- Factory home (project configuration, policies): the operator's private git repository, mounted into `control` only.
- Package caches: one per project, never shared between projects.
  - The **trusted cache** is written only by a setup run on a commit that is already on the base branch. It is read-only everywhere else.
  - A job's own setup runs project code from a branch, so it writes to a **private cache** that starts from the trusted one and is thrown away with the job.
  - The gate's clean run reads the trusted cache only. It never consumes anything a job's setup wrote.
  - The design does not rely on a package manager checking a cached file before it uses it.

## Secrets

| Secret | Where it is | Who can read it |
|---|---|---|
| GitHub token | `control` environment, from `deploy/.env` | The engine only |
| Model login | See below | See below |
| Project secrets | Not in the factory at all | Nobody. Jobs use throwaway test data |

**The model login is the one credential a job container has to carry.** `claude -p` needs it, and it runs next to the agent's shell commands. What Claude Code documents:

- A gateway that adds the credential outside the container is documented for API keys. For a subscription login the documentation describes no such arrangement, so that route is closed while the factory runs on a subscription.
- `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` removes credentials from the environment of the commands, hooks and MCP servers that Claude Code starts. The documentation calls it one layer, and does not say whether it covers the subscription token.

The design therefore does four things and records what is left:

1. The login is passed in the environment only, with the scrub on, so the commands an agent runs do not inherit it.
2. The job allowlist has no GitHub, which removes the simplest place to send a stolen token.
3. An isolation check tries to read the login from a spawned command, from the session folder and from the parent process, and reports exactly what it could reach.
4. The login is a token made for this purpose, which the operator can revoke and replace.

**What is left:** a command running as the same user may still read the login from the Claude Code process itself, and a package registry on the allowlist can still carry data out. Until the first private project runs on trusted sources only (issues the operator wrote), this is the accepted gap. It closes if the factory moves to an API key behind a gateway, or if a gateway for subscription logins is documented.

**Decided by the operator, 2026-11-29:** keep the subscription and accept this gap. Hard control 1 now reads: agents never hold the GitHub token or a project secret, and the model login is limited as this design describes. The alternative, an API key behind a gateway for job containers, closes the gap and is billed per use; it stays available without a redesign.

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

## Sessions

Claude Code keeps session transcripts as plain text in its configuration folder, and a retried stage resumes from them. Each job gets its own session folder, mounted only into that job's containers, so one job cannot read another's transcripts and resume keeps working across containers.

## What changes in the engine

One seam: a function that runs a command for a job. In `local` mode it starts a process, as today, and the existing test suite keeps using it with its stand-ins. In `docker` mode it sends the request to the launcher. `run` uses it for agent stages, `gate` for `checks.sh`, and `job` for `setup.sh`.

The other changes are the ones described above: a clone per job instead of a worktree, bundle import after committing stages, and the clean gate run. `factory/bin/job` stays the only writer of job state.

## How it is proved

`deploy/verify.py` grows a second mode that the launcher runs inside a real job container. Every line must pass before a run starts:

1. The GitHub token is not in the environment and not on any readable path.
2. The Docker socket is absent.
3. The factory home, the main clone, the job's engine records and another job's files are not visible.
4. The root filesystem is read-only.
5. A host outside the job allowlist cannot be reached, by name or by address. GitHub is one of them.
6. The Docker host and other containers on the engine cannot be reached.
7. The model login is not in a spawned command's environment and not in a file. The check also reports whether it is readable from the Claude Code process, which is the known gap.

Engine tests cover the launcher's request handling with a stand-in for Docker: a request cannot name a mount, an image outside the central list is refused, and hanging up kills the job. One integration test runs where Docker is available and executes the six checks above for real.

## Slices

Each slice is one issue and one PR, in this order. The factory builds them on its own repo; changes to the gate, merging and isolation always stop for the operator.

| # | Slice | Done when |
|---|---|---|
| 1 | The run-a-command seam, `local` mode only | The existing suite passes with every stage, check and setup going through the seam |
| 2 | The launcher service and `docker` mode for agent stages, with engine records kept out of job containers | An agent stage runs in a job container; isolation checks 1 to 4 pass; a stage cannot change job state |
| 3 | Job network through `egress` only, with separate allowlists for `control` and for jobs | Isolation checks 5 and 6 pass |
| 4 | `setup.sh` and the builder's `checks.sh` in job containers, with a trusted cache per project and a private cache per job | No project code runs in `control` during a build; a job's setup cannot change what another job or the gate installs |
| 5 | A clone per job, and commits imported as bundles | The engine runs no git command inside a job-writable repository |
| 6 | The gate in a fresh container from a clean checkout | A builder that tampers with its dependencies still fails the gate |
| 7 | Central `containers` limits and per-job resource limits | A project setting above a limit refuses the run |
| 8 | Model login handling: scrub on, managed settings in the image, the login check | Isolation check 7 passes and the gap it reports is in the control register |
| 9 | Test services | A project whose checks need a database passes the gate |
| 10 | Run the factory's own jobs from Docker; retire the Windows loop and patches (E6.3) | Real jobs on the factory's own repo complete from containers |

Slices 1 to 8 are the minimum before any private project runs. The accepted model login gap assumes slice 8 is in place.

## Not in this design

- Parallel jobs. One job at a time until R3.
- MicroVM isolation, Kubernetes, remote hosts, Windows containers.
- The dashboard, deploy and the manager agent.
- Other model vendors.

## Open questions

1. **Image updates.** Who rebuilds a project's image when its CI environment changes, and how the factory notices drift from CI.
2. **Docker Desktop specifics.** Whether mounting the Docker socket into `launcher` and volume subpath mounts behave on Docker Desktop for Windows as they do on Linux. To be checked in slice 2.
