# Replay benchmark (`factory bench`) — design

**Status:** proposed, 2026-12-11. The operator chose the direction (scorecard first, then speed; replay tasks from a private project's history; the real pipeline with an offline `gh`) and left the remaining choices to this design.
**Build plan:** `RM-099` (replay evaluations), pulled forward from Phase 5 as its first slices. It feeds `RM-068` (Kaizen) and the speed work that follows.
**Scope:** a fixed, repeatable set of coding tasks that the factory runs end to end, offline, with a score per run. The score says whether an engine change made the factory better, worse or no different. Nothing in the job pipeline changes.

## Why

HSF claims speed and security. Today nothing measures either on a fixed workload. `factory kaizen` and `grade` report on live jobs, but live issues differ every time, so a better week cannot be told apart from easier issues. Without a fixed workload, an engine change that slows the gate or lowers the pass rate goes unnoticed, and "best in class" is a claim with no number behind it.

The industry method is replay: take real changes that were already merged with tests, reset the code to before the change, give the agent the original request, and check the result with the change's own tests, which the agent never sees. SWE-bench uses it. This design applies it to the factory as a whole, not just the model.

## Terms

| Term | Meaning |
|---|---|
| suite | A frozen set of tasks with a version, e.g. `pilot-v1`. Scores are compared only within one suite version |
| task | One replayed change: a base commit, a brief and a hidden test patch |
| hidden tests | The tests the original change added or changed. Only the scorer applies them |
| resolved | The job reached PR-ready **and** every `FAIL_TO_PASS` and `PASS_TO_PASS` test passed on its branch |
| bench project | A factory project (`$FACTORY_HOME/projects/<bench project>/`) whose origin is a local bare clone, never GitHub |

## What lives where

| Piece | Where | Purpose |
|---|---|---|
| `factory/bin/bench.py` | public repo | `import`, `setup`, `run`, `compare`. Generic: knows nothing about any one project |
| `factory/bin/bench_gh.py` | public repo | Offline `gh` stand-in for bench runs |
| `factory/test_bench.py` | public repo | Tests with the existing claude stand-in, a tiny local git repo, no network |
| Suite, mirror, results | `$FACTORY_HOME/projects/<bench project>/bench/` | Private. The source project's name, code and scores never enter the public repo |

## Task format

One JSON object per line in `bench/<suite>/tasks.jsonl`. Field names are SWE-bench's, so public SWE-bench tasks load later without conversion:

| Field | Meaning |
|---|---|
| `instance_id` | `<suite>-<n>` |
| `repo` | Path of the local mirror (or, for public tasks later, `owner/name`) |
| `base_commit` | The parent of the original change |
| `problem_statement` | The brief the factory receives as the issue body |
| `test_patch` | Unified diff of the original change's test files |
| `FAIL_TO_PASS` | Test IDs that fail at `base_commit` with `test_patch` and pass at the fix |
| `PASS_TO_PASS` | Test IDs that pass at both |
| `source_pr`, `fix_sha` | HSF extras, for the record. The factory never sees them |
| `title` | Optional HSF extra: the linked issue's title, else the PR's. The factory never sees it |
| `tags` | Optional HSF extra: a list, empty at import, that the operator may edit before freezing. The factory never sees it |

Rows without `title` or `tags` (suites imported before them) load and run unchanged.

`bench/<suite>/suite.json` holds the suite version, the test command and `frozen: true|false`. A frozen suite is never edited. A change means a new suite version.

## Commands

### `factory bench import <project> --from <owner/repo> --suite <name>`

Run by the operator, once per suite. It reads the source repo and never writes to it.

1. `git clone --mirror` the source once into `bench/mirror.git`. Later imports `fetch` into it.
2. List merged PRs with `gh pr list --state merged` (read-only). Keep those whose diff touches both test files and non-test files.
3. Brief: the linked issue's title and body if the PR closes one, otherwise the PR title and body. Fenced code blocks and diff hunks are removed from the brief, so the answer is not handed over.
4. Split the PR's diff into the source change and `test_patch` (test paths come from the suite's test globs, default `tests/**`, `**/test_*.py`). A PR whose change touches a test-harness file outside the test globs (see Score) is dropped with reason `fix changes test harness`: scoring puts back the fix's copies of those files, so they would hand over part of the answer.
5. **Validate.** On the operator's machine (the source repo's merged code), at `base_commit` with `test_patch` applied, run the test files the patch touches: the failing IDs become `FAIL_TO_PASS`, and a task with none is dropped. At `fix_sha`, every `FAIL_TO_PASS` must pass, and the IDs that pass at both become `PASS_TO_PASS`. A task whose tests error at either commit (missing service, broken setup) is dropped.
6. Write `tasks.jsonl` (default cap 20, newest first) and `dropped.jsonl` with one reason per dropped PR. `frozen` starts `false`. The operator reads the briefs and sets `frozen: true`. `run` refuses an unfrozen suite unless `--draft` is given, and a draft run's results are marked as a draft and never compared.

### `factory bench setup <project> <suite>`

Creates the bench project once: a `refs/bench/<instance_id>` ref in the mirror on each task's base commit so no base is ever garbage-collected, a bare `bench/origin.git` that holds only the first task's base (see Reset), then `factory onboard <origin.git> --name <project>` with the offline `gh`. It sets `unattended_merge` to `false`, and lowers `job_budget_usd` to at most 15 and `daily_budget_usd` to at most 100. The operator puts the project's `checks.sh` (and `setup.sh`, if needed) in `projects/<project>/` first, as for any project.

### `factory bench run <project> <suite> [--tasks id,…] [--smoke] [--resume <run-id>]`

Tasks run one at a time, because the bench project's run lock allows one run.

For each task:

1. **Reset.** Under the engine's own run lock (`work/<project>/run.lock`; a factory run or loop holding it stops the bench run, no row, `--resume` later), bundle leftover branches and move any leftover `work/<project>/jobs` into the task folder. A missing or broken origin or clone is skipped here and made anew below. The trusted package cache (`work/<project>/caches/trusted` and its `trusted-commit` stamp) is deleted, so the job's `setup-base` fills it from this task's base, not from an earlier task's newer one. Then make `bench/origin.git` anew with `git init --bare` and a fetch of only `base_commit` from the mirror as `main`, and make the engine's clone anew with `git clone --no-local`. A fetch sends only objects reachable from the base, so no later commit, fix or hidden test is in the origin, the engine's clone, or the job clones and worktrees made from it. Each task starts with an empty queue.
2. **Factory run.** Start the engine's run script for the bench project, as `factory run` does but under the lock bench already holds, with `FACTORY_GH` set to `bench_gh.py`, `GH_TOKEN` and the other GitHub tokens removed, and `BENCH_TASK` pointing at a brief file that holds only `instance_id` and `problem_statement`. Every stage is real: intake, spec, holdouts, build, the gate in Docker, review. The bench project's own `config.json` sets its budgets, and the central quota gate applies as usual.
3. **Stop point.** The job ends at PR-ready (the shim recorded `pr create` and review approved), needs-human, rejected or failed. Merging is never attempted: the bench project has `unattended_merge` unset, so policy stops at PR-ready.
4. **Score.** As the gate checks a commit: the project's `setup.sh` (launcher role `setup-gate`, with a fresh cache copy), then the tests (`checks`, with the trusted cache read-only and the gate's checks values: `FACTORY_GATE=1`, the build-cache switches and the project's `gate_env`), each in a new job container of the project's image and limits on the job network. Each mounts the writable score checkout (`work/<project>/runs/bench-score/gate/work`, repacked so it holds its own git objects, and removed afterwards) and its script, so the code under test never sees the factory home, the bench folder or another task's hidden tests. Each script prints a start line first; output without it, or the launch client's own error, means the container never ran the script or lost it, which is an error, not the branch's. Before the branch, the fix itself is scored the same way: unless its `FAIL_TO_PASS` and `PASS_TO_PASS` all pass there, the task is an error (import validated on the host, so this catches an image or `setup.sh` that cannot run the suite). `setup.sh` failing on the branch is unresolved with that reason. Bench runs git in the checkout only before any container has seen it, as the gate does with its clean checkout (a container can write `.git`, and its config could make host git run commands): the harness and `.pyc` scrub and the hidden tests go in first, then `setup.sh`, then the tests. What `setup.sh`'s run of the branch's build code changes in the checkout counts as code under test. Bench checks out the job branch from the task's origin, puts back the fix's own test-harness files (`conftest.py` anywhere, `pytest.ini`, `pytest.toml`, `.pytest.toml`, `.pytest.ini`, `tox.ini`, `setup.cfg`, `pyproject.toml`, `sitecustomize.py`, `usercustomize.py`, `*.pth`, and every file in a `*.dist-info` or `*.egg-info` folder; deleted where the fix has none), deletes every `.pyc` file, applies `test_patch`, and runs `FAIL_TO_PASS` then `PASS_TO_PASS` with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, so pytest loads only plugins the suite's `test_cmd` names with `-p`. The default `test_cmd` imports pytest before the checkout goes on the path (`python -P`), so a `pytest.py` on the branch cannot replace it. A harness path that is a link or a folder, sits under a link or a file, or resolves outside the checkout is never written through: the task is unresolved with that reason. If the patch does not apply (the job edited the same test lines), the task counts as unresolved with reason `test_patch_conflict`. If the tests print no result or time out, the task is unresolved with reason `tests did not run`: import saw the same command pass at `fix_sha`, so a crash or hang is the branch's. A container that never ran its script is an error. This limits interference with scoring; it does not stop it: code on the branch runs inside the test process and can still rewrite what it reports.
5. **Record.** Move the job folder into the task folder (`bench/runs/<run-id>/<instance_id>/jobs/`), then append one row to `bench/runs/<run-id>/results.jsonl` before starting the next task. A stopped run continues with `--resume <run-id>`, which skips tasks that already have a row.

`--smoke` runs the suite's `smoke` list (three tasks in `suite.json`, chosen by the operator as the cheapest that validate).

### `factory bench compare <project> <run-a> <run-b>`

Prints both summaries side by side with the change, and a verdict line: `better`, `worse` or `no clear change`. It calls a run `worse` when, on the tasks both runs scored:

- the resolve count drops by 2 or more tasks (by 1 or more on the smoke set), or
- median wall minutes per task, or cost per resolved task, rises by 25% or more.

`better` needs the same margins the other way. Anything smaller is `no clear change`, because model runs vary and a suite of 20 cannot show small changes. Runs from different suite versions are refused.

## The offline `gh` (`bench_gh.py`)

The engine calls `gh` through `FACTORY_GH` already (the test suite relies on it). The shim reads `BENCH_TASK` and keeps its state in `bench/runs/<run-id>/<instance_id>/gh.json`.

- **Reads** answer from the task: one open issue labelled `factory`, numbered 1, with `problem_statement` as its body; PR views and lists from the state file; no CI checks (the gate is the check).
- **Writes** (`pr create`, `pr edit`, `issue edit`, labels, comments) are recorded in the state file and succeed.
- **Anything else exits non-zero** with `bench_gh: unsupported call: <args>` on stderr. The task's row gets `status: error` and that line, so a new engine call shows up as a loud error, never a silent pass.
- It holds no token and makes no network call. `GH_TOKEN` is unset for bench runs.

## Results

Each row of `results.jsonl`:

`instance_id, day, status (resolved|unresolved|error), outcome (pr-ready|needs-human|rejected|failed), reason, wall_min, stage_min {intake,spec,holdouts,build,gate,review}, gate_min, rounds, cost_usd, cost_status, f2p {passed,total}, p2p {passed,total}, engine_build, models`

`engine_build` is the RM-108 build identity, e.g. `0.3.0+abc1234`. The values come from the job's existing `usage.jsonl` and `events.jsonl`. Nothing new is measured inside the engine.

`bench/runs/<run-id>/summary.md` header: suite version, engine build, start and end, models seen. Then:

| Metric | Definition |
|---|---|
| Resolve rate | resolved ÷ (tasks − errors) |
| Errors | count, listed with reasons. Never folded into the rate |
| Median / p90 wall minutes per task | over scored tasks |
| Median gate minutes, mean rounds | over scored tasks |
| Cost per resolved task | total `cost_usd` ÷ resolved |
| Escalation rate | needs-human ÷ scored tasks |

The dashboard and `factory kaizen` do not read bench results in this design. `summary.md` is the scorecard.

## Smoke runs after an engine change

`factory loop` already re-execs itself when the engine changes (PR #340). With `bench.smoke_after_engine_change: true` in the bench project's `config.json` (default off), the loop runs `factory bench run <bench project> <suite> --smoke` once after it restarts on a new build identity and before it starts live work. It then writes one line to the loop log: the verdict from `compare` against the last smoke run on the previous build. It does not stop the loop. Controls only tighten, and stopping live work on a noisy three-task signal would be a new control that the operator has not asked for.

## Budget

The bench project has its own `config.json` budgets (`bench setup` lowers them to at most `$15` a job and `$100` a day), so a bench run never spends the live project's budget. The engine enforces the job cap as for any job: a job that hits it ends needs-human and is scored as unresolved. Because each task's job folder is moved out of `work/<project>/jobs`, the engine's own daily sum sees one task at a time, so `bench run` enforces the daily cap itself: before each task it adds up `cost_usd` over today's rows in every run of the project and stops starting tasks once the total reaches `daily_budget_usd`, printing the `--resume` command. The quota gate (RM-101) applies as for any project, so a heavy bench day pauses work instead of exhausting the subscription. Expected cost: smoke about $5–15, full suite about $45–150.

## Error handling

| Failure | Result |
|---|---|
| Mirror clone or origin setup fails | `status: error`, `reason: setup`, next task |
| The engine's run exits non-zero before any job stage (config, isolation, checkout) | `status: error`, `reason: environment: factory run exited <code>` |
| A scoring container never ran its script (launcher refusal or unreachable, docker cannot start it) or lost the launcher, the containers fail the fix itself, or scoring setup fails | `status: error`, `reason: setup: <why>` |
| The project's `setup.sh` fails or times out on the PR branch | `unresolved`, that reason |
| The hidden tests print no result or time out on the PR branch | `unresolved`, `reason: tests did not run` |
| A harness path on the PR branch is a link or a folder, or leaves the checkout | `unresolved`, that reason |
| The factory's runner is not `docker` | No row; the run refuses to start a task |
| `bench_gh` unsupported call | `status: error`, the call in `reason` |
| Daily cap reached | No row; the run stops starting tasks and prints the `--resume` command |
| Quota stop (a `quota` usage row) | `status: error`, `reason: quota` |
| Job ends needs-human, rejected or failed | Scored anyway, `unresolved` unless it reached PR-ready and passed |
| `test_patch` does not apply | `unresolved`, `reason: test_patch_conflict` |
| Run interrupted | Rows already written stand. `--resume` continues |

Errors are counted apart from the resolve rate, because they measure the bench setup, not the factory. A run with more than a quarter of its tasks as errors prints `results not comparable` and `compare` refuses it.

## Security and privacy

- The source repo is read only by `import`, with the operator's existing `gh` login. Bench runs have no token and no network for `gh`. The only git remote is a local bare repo.
- Hidden tests never enter the job's checkout, prompt or job folder, and the offline `gh` is given only the brief. `bench run` refuses to start a task unless `runner` is `docker` in `$FACTORY_HOME/config.json`: in local mode a stage agent runs on the host, sees `BENCH_TASK` and `BENCH_ORIGIN`, and can read the bench folder, where `tasks.jsonl` sits. Bench does not change the runner itself, since it is factory-wide and the operator's to set. `BENCH_ALLOW_LOCAL=1` lifts the refusal for the bench's own tests only. The scorer applies them in its own container after the job ends. The factory's own holdouts (RM-070) run as normal and are a different thing.
- The bench project's suite, mirror and results stay in `$FACTORY_HOME`. Public code, tests, docs and issues use only generic names.
- Job containers get the same isolation as live jobs (RM-005, RM-087). The bench changes no container setting.

## Testing

`factory/test_bench.py`, with a tiny local git repo as the source and the existing claude stand-in (`FACTORY_CLAUDE`):

1. `import` keeps a change whose test fails before and passes after, and drops one whose test passes before (reason recorded).
2. `import` removes fenced code from a brief.
3. `bench_gh` answers an issue read from the task, records `pr create`, and exits non-zero on an unknown call with the call on stderr.
4. `run` with a stand-in builder that writes the fix gives `resolved`; one that writes nothing gives `unresolved`; the hidden test file is absent from the job checkout.
5. `run --resume` skips tasks that have rows.
6. `compare` says `worse` for a two-task drop, `no clear change` for one, and refuses mixed suite versions.

Validation and scoring run the suite's `test_cmd` (in `suite.json`); the fixture's is a tiny runner script, so the tests need neither pytest nor Docker. The launcher path has a test with a stand-in for `proc.run_command`; a real container run needs Docker, so the operator's first baseline run exercises it.

## Slices

Each slice is one PR to `main`, about 150 lines with its test. All touch `factory/bin`, so all are `human-merge`.

| # | Slice | Blocked by |
|---|---|---|
| 1 | Task format, `suite.json`, `import` with validation and brief cleaning | — |
| 2 | `bench_gh.py` offline stand-in | — |
| 3 | `setup` and `run`: reset, factory run, scoring, `results.jsonl`, daily cap, `--resume` | 1, 2 |
| 4 | `summary.md` and `compare` | 3 |
| 5 | Smoke after an engine change in `factory loop` | 4 |

The slices were built and reviewed together, then landed as a stack of fifteen smaller PRs (this spec, then fourteen code layers, each adding whole functions in dependency order, roughly the order above).

Operator steps, outside the slices: put the bench project's `checks.sh` in `$FACTORY_HOME/projects/<project>/`, run `import` against the private source project, read the briefs, choose the smoke three, set `frozen: true`, run `setup`, and run the first full baseline.

## Out of scope

- Public SWE-bench tasks. The format is ready for them. Loading them needs per-repo environments: a later design.
- Running against a private GitHub mirror with real issues, PRs and CI. Add it as an option only if CI time turns out to matter.
- Dashboard or Kaizen views of bench results.
- Repeating each task several times to measure variance. Add `--repeat` when single runs prove too noisy to act on.
- Hand-written scenario tasks for the Phase 1 live-proof runs.

## What comes next

The first full baseline names the slowest and least reliable stage. The speed work (the operator's second priority) is designed from those numbers in a separate spec. Each speed change must show `better` or `no clear change` with a lower time on the suite before it is called done.
