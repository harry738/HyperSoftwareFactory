# Running the central factory

How to run the factory from its own checkout against projects kept in a factory home: the command line, the folders it uses, the `job` commands for one project, and how a person asks for another round from a pull request.

## The command line

```text
factory onboard <owner/repo | git URL | path> [--name <project>]   register a project and clone it
factory run <project> [<issue>]                                    work the project's queue, or one issue
factory loop <project> --every <seconds>                           run the queue every <seconds> until work/<project>/stop exists
factory status [<project>]                                         jobs by stage, cost and time
factory check <project> [--json]                                   the readiness checklist again
factory roadmap <project> check                                    check the project's roadmap.json; reads only
factory roadmap <project> sync                                     compute each item's status into roadmap.status.json
factory roadmap <project> import <markdown file>                   write a new roadmap.json from a Feature register, once
factory test-drive                                                 one job end to end in a new throwaway home, with stand-ins
factory test-drive --demo [--pace <seconds>] [--port <port>]       six demo jobs on stand-ins, with the dashboard, until stopped
```

Run it from the factory's checkout as `python factory/bin/factory ...`.

- `onboard` clones the project into the factory home and writes its config folder. A git URL or a local path is cloned with `git`; `<owner/repo>` is cloned with `gh repo clone`. Without `--name`, the project name is the repo's name in lower case, with anything other than letters and digits turned into `-`. If the project's `config.json` already records a different `repo`, it refuses and changes nothing, so give a different project a different `--name`; the comparison is exact text, so an `owner/repo` and its git URL count as different. A `config.json` that is not a JSON object is refused, naming the file. Running `onboard` again with the same source skips the clone and prints the checklist again, but only when the existing clone's `origin` is that source (the same URL or folder, or for `<owner/repo>` a URL ending in it); a clone of another repo is refused and left as it is. It copies the `config.json` and `checks.sh` templates only where they don't exist yet. When it creates `config.json`, it adds `repo` (what you onboarded from) and sets `base_branch` from the clone's default branch (`origin/HEAD`), keeping the template's `main` when that can't be read, so check it; an existing `config.json` is left as it is. It then prints a readiness checklist.
- `run <project>` works every labelled issue in the project's queue; `run <project> <issue>` works one issue. It first looks at jobs waiting for a person, in case their pull request asks for another round (see below). Before anything else, every run fast-forwards the project's clone (`work/<project>/repo`, which intake reads) to `origin/<base>` and prints `checkout: <base> at <commit>`. A clone on another branch, with uncommitted changes to tracked files, that git cannot read, that cannot fetch or that has diverged stops the run with a `checkout:` line and exit 1, and is left untouched.
- `loop <project> --every <seconds>` starts `run <project>`, waits `<seconds>` (a whole number above 0) after it exits, and repeats; the interval counts from the end of one run to the start of the next, and only one run is in progress at a time. Before each run, and at least once a second while it waits, it looks for the stop file `work/<project>/stop`; when the file exists it prints `loop: stop file found, stopping` and exits 0. It never interrupts a run, except a gate's checks: `factory/bin/gate` cancels a running `checks.sh` or `setup.sh` when the stop file appears, killing its process tree and freeing the checks lock, and exits 2 with no verdict, so the job stays in its stage for the next run: the gate, or `merging` when `job merge` ran the gate, which then exits 1 without handing the job to a person. It never creates or deletes the stop file, so remove it before starting the loop again. Each run is logged as `loop: run <n> started <time>` and `loop: run <n> ended <time>, exit <code>`, in UTC. A failed run does not end the loop: its exit code is logged and the loop waits as usual.
- `run`, and each run of `loop`, holds `work/<project>/run.lock`. While one run for a project is in progress, another `factory run` or loop run for it is refused with `a run for <project> is already in progress` and exit 1, before anything starts. The lock is held by the run's `factory` process and by the `run` process it starts, so it is gone when both have ended, however they end. On Windows only the `factory` process holds it: if you end that process alone, end its `run` process too. In Docker, run the loop inside `control` ([deploy/README.md](../deploy/README.md#from-a-clean-machine-to-a-first-job)).
- `check <project>` prints the readiness checklist for an onboarded project, from its clone and config folder, as `onboard` does at the end. It clones nothing, creates no labels and writes nothing. With `--json` it prints the rows as `[{"ok": true, "what": "...", "fix": "..."}]`; the dashboard's Settings page shows them.
- `roadmap <project> check` checks `projects/<project>/roadmap.json` in the factory home against the format in [roadmap.md](roadmap.md). It prints `ok: <path>` and exits 0 for a valid file, and otherwise one line per problem and exit 1. It reads only that file: no `gh`, no `git`, nothing written.
- `roadmap <project> sync` refuses a file `check` refuses, with the same lines and exit 1. Otherwise it reads every issue and PR of the project with `gh` and every job record, computes each item's status, evidence and mismatches, and writes `projects/<project>/roadmap.status.json` in one step, then `ROADMAP.md` and `ROADMAP.html` beside it the same way; see [roadmap.md](roadmap.md#the-status-file). It prints one line per mismatch and `synced: <path>: ...`, and exits 0. When a read is incomplete it writes nothing and exits 2. It never writes `roadmap.json`, a job record or anything on GitHub.
- `roadmap <project> import <markdown file>` writes a new `projects/<project>/roadmap.json` from the first table under the file's `## Feature register` heading, through the same lock, `check` and edit log as the edit commands; see [roadmap.md](roadmap.md#importing-the-feature-register). It refuses, exit 1 with nothing written, when `roadmap.json` already exists or the table cannot be parsed or checked.
- `test-drive` needs no network, tokens, Docker or Claude sign-in. It prints the new temporary folder it makes (kept afterwards), onboards a demo project from a local bare repo there with `factory/test_run.py`'s stand-ins for `gh` and `claude`, and runs one issue to a PR waiting for a person. It refuses while `FACTORY_HOME` names a factory home (one with `projects/`, `config.json` or `work/`), starts no service and writes no cron entry. `test-drive --demo` is the same with six issues and the dashboard; see [The test-drive demo](#the-test-drive-demo).
- `status <project>` runs `job summary` for that project: a table of its jobs with issue, stage, PR, cost and time. `status` with no project does the same for every project in the factory home.

## The test-drive demo

`factory test-drive --demo` shows the dashboard while the factory drives jobs, with no model, no GitHub and no network. It makes a throwaway home as `test-drive` does, with the same refusal of a real factory home, and seeds six labelled issues whose stand-ins behave differently:

| Issue | What the board shows |
|---|---|
| #1 | One round, the approver says APPROVE; the PR waits for you (the demo runs on the local runner) |
| #2 | The gate fails in round 1; the builder fixes it in round 2 |
| #3 | The code reviewer asks for CHANGES in round 1; round 2 passes |
| #4 | The builder edits `CLAUDE.md`, a protected path: the gate fails every round and the job goes to needs-human |
| #5 | The builder hits the subscription's usage limit: the run halts, every job waits, and the job resumes from its stage after the stand-in's reset (10 stages' worth of pace, at least 10 seconds) |
| #6 | Labelled `human-merge`: every review passes, no approver is asked, and the PR waits for you to merge |

The demo's project turns `unattended_merge` on, but unattended merge needs the docker runner and the evidence gate (RM-002), so on the demo's local runner an approved job waits for you and the run prints `approved, but unattended merge needs runner "docker" ...: a person merges`; #6 waits because of its label instead. Each stage takes `--pace` seconds (0 to 60, default 3). It starts the dashboard on `--port` (default 8030, so a dashboard on 8020 is left alone), reading only the throwaway home and no `config/projects.yaml`, and runs `factory loop demo --every <pace>` (at least 1) until you stop it.

Runbook:

1. `pip install -r requirements.txt` once (the dashboard needs PyYAML; without it the demo runs and says the dashboard did not start).
2. Unset `FACTORY_HOME`, then run `python factory/bin/factory test-drive --demo` (add `--pace 5` for a slower walk-through).
3. Open the URL it prints, `http://localhost:8030/`. The jobs appear one at a time: all six take about ten minutes at the default pace, and the loop keeps running after them.
4. Stop with Ctrl+C, or create the `stop` file it names. The dashboard stops with it. The home is kept: delete the folder it printed first.

## The factory home

`factory` uses `$FACTORY_HOME`, or `~/factory-home` when `FACTORY_HOME` is unset. It holds two folders per project:

| Folder | What it holds |
|---|---|
| `projects/<project>/` | The project's settings: `config.json`, `checks.sh` and an optional `setup.sh` |
| `work/<project>/` | What the factory works in: `repo/` (the clone), `worktrees/` (one per job) and `jobs/` (each job's state and files), and the optional `stop` file that ends `factory loop` |

`$FACTORY_HOME/config.json` is factory-wide. It must name a `runner` ([config reference](config.md#central-container-limits)): `factory run` refuses to start without one, and `factory check` shows it.

A project is registered when `projects/<project>/config.json` exists. Nothing of the factory's goes inside the project's repo. The factory home names real projects, so keep it out of any public repo.

## The project's security rules

The security reviewer reads the project's `AGENTS.md` (or `CLAUDE.md`) for its security rules. The stage agents stay project-neutral, so rules for a particular stack belong there. A project with a SQL database can paste the [SQL and row-level security checklist](sql-rls-checklist.md) into that section (`RM-081`).

## Running `job` commands for one project

`factory` passes only `status` through to `job`. For anything else, such as `job retry`, `job feedback` or `job reject`, call `factory/bin/job` directly with both `FACTORY_HOME` and `FACTORY_PROJECT` set:

```bash
export FACTORY_HOME=~/factory-home
export FACTORY_PROJECT=<project>

python factory/bin/job summary
python factory/bin/job retry <issue>                # shows what it would retry and prints its approval
python factory/bin/job retry <issue> <approval>     # retries exactly that
echo "Keep the old URL working." | python factory/bin/job feedback <issue>
echo "Out of scope for this project." | python factory/bin/job reject <issue>
```

`<issue>` can also be a job id such as `004-dark-mode`.

- `job retry` puts a job that a limit stopped back in the stage it stopped in, with a fresh budget. Run without an approval, it only shows the stage it stopped in, its round, PR, head commit and spend, and prints the approval for exactly that. Run with it, it retries only if none of those changed in between, and refuses otherwise (`RM-103`). Each approval it checks is a row in `events.jsonl`.
- `job plan <job> [<approval>]` approves the spec of a job the plan gate stopped and starts its build. Run without an approval, it only shows what it would approve and prints the approval for exactly that. It refuses any other stop, and a `spec.md` changed since the gate stopped the job (`RM-013`, [`plan_gate`](config.md#plan_gate)).
- `job feedback` reads your feedback from standard input and sends a job that waits for a person back to build. It refuses a job that a limit stopped in `intake` or `spec`, before anything was built: use `job retry` for that.
- `job reject` reads your reason from standard input and moves a job that waits for information or for a person to rejected. It posts the reason on the issue and, if the job has a pull request, closes it and tries to delete its remote branch. Like any finished job, it then tries to remove the job's worktree and local branch. Each deletion is best effort and most failures are silent, so a branch or worktree can be left behind, and unmerged work on the branch may be lost.

`python factory/bin/job` with no arguments lists every command.

`factory/bin/job` has no default for `FACTORY_HOME`. It stops, before reading or writing anything, when either variable is unset, when `FACTORY_PROJECT` is not a plain folder name (the rule `factory onboard` uses for `--name`), or when `$FACTORY_HOME/projects/<project>/config.json` is missing. The other scripts in `factory/bin/` do the same.

## Asking for another round from the pull request

Before it works the queue, `factory run` looks at each job that waits for a person and is still listed by `job queue`, which lists a waiting job only while its issue is open and carries the queue label; `factory run <project> <issue>` looks only at that issue. A round starts when a trusted person asked for one after the job stopped, or when CI that ran on the pull request's latest commit failed, once per commit and within the round budget. Failing those, a round also starts when the pull request conflicts with the base, once per commit and only while rounds are left in the budget. A round that failed CI, a conflict or the PR policy started ends back with a person, never in an unattended merge. Otherwise the job keeps waiting. Failed checks that GitHub never started (usually a billing or quota problem on the account) start no round either: fix the account, then re-run the checks on GitHub. Failed GitHub Actions jobs that lost their runner, timed out or were cancelled start no round: `job` re-runs them once per commit, here (even with no rounds left) and in the unattended merge's CI wait, and after that the job waits for a person. A cancel is re-run too, even one a person made on purpose. GitHub re-runs a workflow run only once it has finished, so the CI wait first waits for the rest of the run; a re-run GitHub refuses is not counted, and is tried again next time. Each failure gets a class, `billing`, `transient` or `code` (a real failure, which goes back to the builder), written as `ci_class` on the `events.jsonl` row of the stage change it caused (`RM-003`). `cmd_pr_feedback` and `cmd_merge_main` in `factory/bin/job` are the source of truth for the details, and `cmd_queue` for which jobs are looked at.

To ask, post a PR comment or review whose text starts with `/factory`. The rest of the text, and the inline review comments posted after the job stopped, become the builder's feedback; to pass on an earlier inline comment, repeat it in the `/factory` text. A changes-requested review counts too, but GitHub doesn't let the author of a pull request request changes on it, so that works only when the factory runs under a separate account.

Trusted means the operator (the account the factory's GitHub CLI is signed in as) and the logins listed in `trusted_logins` in the project's `config.json`. When the factory runs under a separate account, add your own login to `trusted_logins`, or your comments and reviews are ignored.
