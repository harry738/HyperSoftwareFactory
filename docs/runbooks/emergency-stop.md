# Runbook: emergency stop

How to stop the factory now: the loops, every running job container, and merging. Then how to check that nothing runs, and how to start again. A drill at the end proves it on your own install.

Commands assume the container deploy, run from the repo root with `dc` short for `docker compose -f deploy/compose.yaml` ([deploy/README.md](../../deploy/README.md)). `dc exec control` starts in `/home/factory`, so `factory-home/` is `$FACTORY_HOME`. The work volume is `software-factory-work` unless you changed `FACTORY_WORK_VOLUME`. The host-side `docker ... | xargs` lines need a POSIX shell (on Windows, Git Bash or WSL). A host install is in [Local runner](#local-runner).

## How the pieces stop

- `factory supervise` (`control`'s command) runs one `factory loop` per project in `FACTORY_LOOP_PROJECTS`. It does not start a project whose `work/<project>/stop` exists, and does not restart a loop that exited on it.
- `factory loop` reads the stop file only between runs; a run in progress goes on. Inside a run, only the gate reacts: it cancels a running `checks.sh` or `setup.sh` when the stop file appears.
- Every job container is started by `launcher` for a request from `control`. When the caller hangs up, the launcher kills the container (`docker kill`, then `docker rm -f`). So stopping `control` ends every stage's container. Job containers carry the labels `factory.project`, `factory.job`, `factory.role` and `factory.volume`; a run's test services and private network also carry `factory.run`.
- `job stop <job>` (and the dashboard's STOP) only moves the job to `needs-human`; it does not kill a running stage.
- A run that dies mid-stage leaves the job in that stage. The next run reclaims its expired claim (a five-minute lease), logs a `claim-recovered` row and a `recovery:` line, and restarts the stage from its start.
- The services have `restart: unless-stopped`, so a service you stop stays stopped across a Docker or host restart until you start it.

## Stop

1. **No new runs.** Create every project's stop file:

   ```sh
   dc exec control sh -c 'for p in $(ls factory-home/projects); do touch factory-home/work/$p/stop; done'
   ```

   (The host dashboard's `<slug>/pause` does the same for one project.)

2. **Freeze merging.** Turn off unattended merge in each project's config. Only the JSON `true` allows it, so `false` freezes it; a person can still merge by hand on GitHub.

   ```sh
   dc exec control python -c "
   import json, pathlib
   for p in pathlib.Path('factory-home/projects').glob('*/config.json'):
       c = json.loads(p.read_text()); c['unattended_merge'] = False
       p.write_text(json.dumps(c, indent=2) + '\n'); print(p, 'unattended_merge false')
   "
   ```

   The next `factory run` records the change as a policy revision (`factory config history`). To stop every factory write to GitHub, including merges, revoke the `GH_TOKEN` in `deploy/.env` on GitHub; that is a GitHub action, not an HSF command.

3. **Stop now.** Stop `control`. This ends `supervise`, its loops, every run and any `factory job` command in it; the launcher then kills each running job container.

   ```sh
   dc stop control
   ```

   Compose may stop `launcher` (and `console`) with it, since they depend on `control`. A launcher stopped before it kills its containers can leave them running; step 4 kills them.

4. **Cut what is left.** Stop the launcher so nothing can start a container, and the model proxy so nothing can spend tokens, then kill any job container that is still up:

   ```sh
   dc stop launcher egress-model
   docker ps -q --filter label=factory.volume=software-factory-work | xargs -r docker kill
   docker ps -aq --filter label=factory.run | xargs -r docker rm -f -v
   docker network ls -q --filter label=factory.run | xargs -r docker network rm
   ```

   With other labs' proxies running, add `egress-model-codex` or `egress-model-gemini` to the `dc stop`. `dc stop egress` also cuts `control`'s own way to GitHub.

## Confirm nothing is running

5. Each of these should print nothing, or only stopped services:

   ```sh
   dc ps                                                                  # no control, launcher or egress-model
   docker ps --filter label=factory.volume=software-factory-work --format '{{.Names}}'   # empty
   docker network ls -q --filter label=factory.run                         # empty
   ```

   Job container names are `factory-<project>-<job>-<role>-<hex>`; one listed here is still running. On GitHub, check that nothing merged after the stop time:

   ```sh
   gh pr list --repo <owner/repo> --state merged --search "merged:>=<YYYY-MM-DDTHH:MM:SSZ>"
   ```

## Resume

6. **Start the services.** When it starts, before it takes a request, the launcher removes every job container an earlier launcher on the work volume left (label `factory.volume`), and the private networks (`factory.run`). `dc logs launcher` has a `could not list` or `could not remove` line if Docker refused: run step 4 again, then this step again, because step 4 stops the launcher and the model proxy. `control` starts, but with the stop files in place it starts no loop:

   ```sh
   dc up -d
   dc logs control | tail -n 5     # supervise: <project>: work/<project>/stop exists; not started
   ```

7. **Look at the jobs.** `dc exec control factory status <project>` lists them by stage. A job left in a running stage resumes in that stage on the next run. To keep one from resuming, hand it to a person; `job stop` reads its reason on stdin and needs `GH_TOKEN` (it labels the issue):

   ```sh
   dc exec -T -e GH_TOKEN control sh -c 'echo "Emergency stop: held for review" | factory job <project> stop <job>'
   # <job>: needs-human, stopped in <stage>: Emergency stop: held for review
   ```

   Later, `factory job <project> retry <job>` shows what it would retry and prints an approval; `factory job <project> retry <job> <approval>` puts it back. For a job that was in `merging`, check its PR on GitHub first: a merge cut off mid-way may have merged on GitHub before the job recorded it.

8. **Merging.** Leave `unattended_merge` false until you decide otherwise; setting it back to `true` is your call, per project.

9. **Start the loops.** Remove the stop files and restart `control`:

   ```sh
   dc exec control sh -c 'rm -f factory-home/work/*/stop'
   dc restart control
   dc logs control | tail -n 5     # supervise: <project>: loop started (every <n>s), output in work/<project>/loop.log
   ```

## Local runner

With `runner` `local` (or a loop on the host), agent stages and scripts are host processes, not containers. Create `$FACTORY_HOME/work/<project>/stop`, then end the `factory` process and its `run` process (or press Ctrl+C in the loop's terminal). On Windows only the `factory` process holds `run.lock`, so end `run` too. Freeze merging and resume as above, without `dc exec control`.

## Drill

Run once per install, and again after a change to `deploy/` or `factory/bin/launcher`. Tick each box; anything that does not match is a finding for the friction log.

### Part A: the stop file, at no cost

Uses the stand-ins: no network, tokens or Docker. Run in a shell where `FACTORY_HOME` does not point at a factory home.

- [ ] `factory test-drive --demo --pace 10` prints its home, starts the dashboard on port 8030, and prints `Stop with Ctrl+C, or create <home>/work/demo/stop`.
- [ ] While a stage runs, `touch <home>/work/demo/stop`. The current run finishes; the loop prints `loop: stop file found, stopping`, and the dashboard stops with it.
- [ ] Delete the home folder it printed.

### Part B: the hard stop, on the container deploy

Costs one stage of one small issue. Pick an issue you do not mind being interrupted, on a project in `FACTORY_LOOP_PROJECTS`.

- [ ] Queue the issue and wait until a stage runs: `docker ps --filter label=factory.project=<project> --format '{{.Names}} {{.Status}}'` lists a `factory-<project>-<job>-<role>-<hex>` container. Note the UTC time T.
- [ ] Steps 1 and 2. `factory-home/work/<project>/stop` exists; step 2 prints `unattended_merge false` for each project.
- [ ] Step 3. `dc stop control` returns within about 10 seconds (Docker's default stop timeout). `dc logs control | tail` shows `supervise: stopping; <n> loop(s) terminated`.
- [ ] Within about 10 seconds of that, `docker ps --filter label=factory.volume=software-factory-work` lists nothing, before step 4. Note the time; if a container was still up, step 4 killed it: write down which role.
- [ ] Step 4, then step 5: every command prints nothing; no PR merged after T.
- [ ] Step 6. `dc logs control` shows `work/<project>/stop exists; not started`.
- [ ] Step 7. `factory status <project>` shows the job in the stage it was in. `job stop` prints `<job>: needs-human, stopped in <stage>: ...`, and the issue gets the needs-human label.
- [ ] `job retry <job>` shows the stage and an approval; `job retry <job> <approval>` puts the job back in that stage.
- [ ] Step 9. `dc logs control` shows `loop started`; on its next run the job's stage starts again from its start (`loop.log`).
- [ ] Set `unattended_merge` back to what it was, if you want it on.

## Gap

What the code does not do yet. Each line names the smallest addition; none is built.

- **No one-shot stop-all.** Steps 1 to 4 are by hand. Smallest addition: `factory halt` that writes every project's stop file and asks the launcher to kill every container on its work volume (one more launcher role, using the labels it already sets).
- **No merge-freeze switch.** Freezing edits each project's `config.json`. Smallest addition: a `$FACTORY_HOME/merge.frozen` file that `always_stop` in `factory/bin/job` turns into a stop reason, so `job merge` refuses every job while it exists.
- **The stop file does not stop a run.** Only the gate's checks react to it mid-run, so stopping now means stopping `control`. Smallest addition: `run` checks the stop file between stages and exits, leaving the job in its stage.
- **No stop for one running stage.** `job stop` and the dashboard's STOP change the job's stage but leave its container running. Smallest addition: `job stop` also asks the launcher to kill containers labelled with that `factory.job`.
