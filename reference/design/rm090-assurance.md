# Design: deterministic assurance (RM-090, RM-070, RM-011)

Status: proposed design, docs only. Nothing here is built until its slice merges. Roadmap rows:
[RM-090](../build-plan.md#feature-register) (differential mutation testing and ephemeral preview verification),
[RM-070](../build-plan.md#feature-register) (unseen holdout checks, slice 1 built) and
[RM-011](../build-plan.md#feature-register) (independent assurance umbrella: holdouts, SAST/secrets/deps,
criteria-to-proof traceability). Phase 2 section: "Cross-Lab Adversarial Verification, Holdouts, Mutation & Preview"
in the [build plan](../build-plan.md).

## 1. Problem

Today a job passes the gate when the project's `checks.sh` exits 0 on a clean checkout, no protected path changed,
and (with `holdouts` on) the job's `holdouts.sh` exits 0. Then reviewers read `changes.diff` and give verdicts. Three
gaps remain:

1. **Hollow tests.** A builder can add tests that pass whatever the code does. `checks.sh` exiting 0 does not show
   that the tests on the touched lines would notice a wrong change. Nothing measures it.
2. **Behaviour is not run.** For a web project, the page reviewers (`reviewer-ui`, `reviewer-ux`) look at a dev server,
   but no deterministic script checks the running candidate against its contract (HTTP status, a smoke journey).
3. **No line from criterion to proof.** `acceptance.py` gives every issue criterion a stable `AC-N` and
   `reviewer-code` gives a PASS/FAIL per ID, but a PASS is a model's judgement. Nothing records which deterministic
   check, if any, proves each criterion. Secret, dependency and SAST scans exist only as commented examples in the
   template `checks.sh` (RM-077), and their results are not recorded apart from the checks' exit code.

## 2. Goals

- G1. Differential mutation testing on the lines a job touched, run by the engine, judged only by exit codes the
  engine observes, with a project threshold that fails the gate.
- G2. An ephemeral preview: the candidate commit served on a private network, with a project `preview.sh` run against
  it in a separate container; a failure fails the gate.
- G3. Finish RM-070's remaining isolation: holdouts bound by hash, holdout output kept from the builder, the holdout
  author's lab recorded (and refused when equal to the builder's once RM-088/RM-089 land), and local-mode holdouts
  marked as not unseen.
- G4. Deterministic secret, dependency and SAST scans run by the engine in a fixed scanner container on trees the
  engine extracted itself, reported per finding, blocking only on findings new against the base commit.
- G5. A per-round trace matrix from each `AC-N` to its proofs (holdout checks, preview checks, review verdicts),
  added to the signed evidence bundle (RM-091), with an opt-in rule that stops the job for the operator when a
  criterion has no deterministic proof.
- G6. All of it uses no model calls. The only model-backed step involved is the existing `holdout` stage.

## 3. Non-goals

- No model triage of findings (that is RM-085, advisory, separate).
- No change to the three-round cap, the always-stop rules, or who merges.
- No language-aware mutation engine. The operator set is textual and small (section 5.1); a project that wants a
  full tool (Stryker, PIT, mutmut) can call it from `checks.sh` as today.
- No hosted previews, no public preview URLs, no port published on the Docker host.
- No new GitHub status checks. Results go into `checks.md`, the round folder, the PR evidence comment and the bundle.
- No waiver command. A project's thresholds are changed only by the operator editing its private config, which is
  recorded as a policy revision (section 8).
- No preview, scans or mutation in local mode (`runner` other than `docker`); section 5.6 refuses them.
- Rule 3 (complexity above 50% blocks) is not designed here; RM-011 lists it, and it gets its own spec.

## 4. What exists today

| Piece | Where | What it does |
|---|---|---|
| Gate | `factory/bin/gate`, `gate()` | Reads the commit from the engine's clone (docker mode), `protected_changes()`, makes a clean checkout with `clean_checkout()` under `runs/<job>/gate/work`, runs `setup.sh` (`run_setup`, role `setup-gate`) then `checks.sh` (`run_checks`, role `checks`), retries once for flakes, then `run_holdouts()`. Writes `round-N/checks.md` with `GATE`, `COMMIT`, `CHECKS_SHA256`. Deletes the checkout in `finally`. Stop file and `stage_timeout_minutes` handled in `finish()`. `gate --merge` runs the same on the merge commit `job merge` synced. |
| Holdouts (RM-070 slice 1) | `factory/bin/run` (holdout stage before round 1, refuses when `n > 1`), `factory/bin/gate` `run_holdouts()`, `proc.holdouts_on()`, `.claude/agents/holdout.md` | `holdouts.sh` written from `spec.md` only; missing or failing fails the gate. `proc.ENGINE_RECORDS` keeps `holdouts.sh` out of every stage's `/job` copy. The holdout stage has its own session folder (`holdout-sessions/<job>`, launcher). |
| Holdout output gap | `proc.stage_folders()` copies the whole job folder except `ENGINE_RECORDS` at the top level | `round-N/holdouts.log` is inside the round folder, so a later builder round is given it. Its content can reveal the unseen checks. Fixed in slice 1 below. |
| Spec contract | `factory/bin/acceptance.py`: `issue_criteria`, `spec_entries`, `problems`, `verdicts`, `verdict_problems` | Stable `AC-N` IDs; a spec that drops one is refused; `reviewer-code` must PASS every ID (RM-079). |
| Evidence bundle (RM-091 slice 1) | `factory/bin/evidence.py` (`write`, `verify`, HMAC with `$FACTORY_HOME/evidence.key`), `factory/bin/job` `write_evidence()` | Hash chain of entries `commit`, `spec`, `gate`, `review`, `usage`, `policy`. The key is outside `work/`, so no job container can sign. `verify()` checks the chain, digests and HMAC only; it does not re-read files on disk. |
| Container roles | `factory/bin/launcher` `plan()`, `FIELDS`, `SCRIPTS`, `GATE`, `WRITES_WORK`; `proc.SERVICE_ROLES`, `proc.DEV_SERVER_ROLES`, `proc.run_hosts()` | A request has exactly the fields `project, job, role, command, env`. Script roles get no model network and no env values. `/work` is fixed by role: `runs/<job>/gate/work` for the gate roles, `worktrees/<job>` otherwise. A role in `DEV_SERVER_ROLES` joins the shared `factory-<project>-<job>-pages` network and its dev server mounts `worktrees/<job>`. |
| Run lease | `factory/bin/run` | A run's claim lease is about `4 × stage_timeout + 1200` seconds, renewed per step. `script('gate')` has no timeout of its own. |
| Output collection | `proc.collect()`, `proc.OUTPUT_LIMIT` (1 MB) | Copies only named files, no links, size-capped, from a run's `/out`. It does not list folders. |
| Scan examples | `factory/checks.sh` (RM-077) | Commented `gitleaks`, `osv-scanner`, `lizard` lines; `factory/test_checks_template.py`. |
| Policy record | `proc.record_policy()`, `policy_entries()` in `job` | Each event and bundle names the config revision it ran under. |

## 5. Design

All four checks are steps of the existing gate, after `checks.sh` passes, in this order: holdouts, preview, scans,
mutation (cheapest and most decisive first; mutation last because it runs the most containers). A step runs only when
every earlier step passed. Each step is off unless the project's config turns it on, and each writes its own record.
The gate's verdict is `PASS` only when every step that is on passed.

**Trees.** The gate works on four kinds of tree, none of which a later step takes from a tree an earlier container
wrote to after setup:

| Tree | Made by | From | Used by |
|---|---|---|---|
| `runs/<job>/gate/work` | `clean_checkout()` (today) | engine clone at `<commit>` | `setup.sh`, `checks.sh`, a single `holdouts.sh` |
| `runs/<job>/gate/pristine` | gate, `shutil.copytree(symlinks=True)` of `gate/work` **right after `setup.sh` and before `checks.sh`** | post-setup tree | source of every per-run copy below; never mounted itself |
| `runs/<job>/gate/{holdout,preview,mutant}` | gate, a fresh copy of `pristine` per run | `pristine` | one per-check holdout run, the preview run, one mutant run (or the mutation baseline) |
| `runs/<job>/gate/scan/{candidate,base}` | gate, `git archive` from the engine's clone of `<commit>` and of the exact base SHA | engine clone | the scan runs |

No git runs in any tree a container has written (the rule `clean_checkout()` already keeps). So nothing the checks
or holdouts write into their `/work` reaches preview, scans, mutation or any record.

**Launcher change: a `tree` field.** `plan()` today hard-codes `/work` per role, so a `checks` run cannot be pointed
at a mutant copy. Requests gain one optional field, `tree`, from a fixed set: `work` (default, today's behaviour),
`holdout`, `preview`, `mutant`, `scan`. The launcher maps it to `runs/<job>/gate/<tree>` (and only for the roles that
may use it: `checks` with `work`, `holdout` or `mutant`; `preview` and its dev server with `preview`; `scan` with
`scan`). Any other value or role pairing is refused. The launcher's result says whether it refused the request or
started a container (`started: true|false`), so a refusal is never read as a container exit code. Slice 4a.

**Gate lock and budget.** The gate takes a per-job lock (`runs/<job>/gate.lock`, `O_CREAT|O_EXCL`, holding run id and
start time) before `clean_checkout()` and drops it in `finally`. A second gate on the same job refuses with exit 2
while the lock is held and younger than the run lease; so a run that reclaims an expired lease cannot remove
`runs/<job>/gate` under a gate still running. The whole gate also has a budget of `3 × stage_timeout_minutes`, which is
below the run lease (`4 × stage_timeout + 1200 s`). Each step takes from what is left; a step that would run past it
counts as exit 124 and the gate FAILs. Mutation has its own cap inside that budget (5.1).

**`gate --merge`.** Every enabled step runs in the merge gate too, on the synced merge commit. Records are named with
the `merge-` prefix, as `merge-checks.md` is today: `merge-preview.md`, `merge-scans.md`, `merge-mutation.md`,
`merge-mutation.json`. The diff base for mutation and scans is the `origin/<base>` SHA the merge synced to (recorded
in the record as `BASE`), so the touched lines and new findings are the job's own changes on top of the latest base.

### 5.1 Differential mutation testing (G1)

**New module** `factory/bin/mutate.py` (stdlib, pure functions, no I/O beyond what it is given):

- `touched_lines(diff_text) -> {path: [line, ...]}`: added or changed lines on the candidate side of
  `git diff --unified=0 <base-sha>...<commit>`, read by the gate from the engine's clone, never from a container-written
  tree. `<base-sha>` is resolved once per gate and recorded.
- `eligible(path, extensions, exclude, default_excludes) -> bool`: extension in `extensions` and no exclude pattern
  matches. Default excludes match whole path segments or file names, not substrings: a `tests/`, `test/` or
  `__tests__/` segment, and file names `test_*.py`, `*_test.*`, `*.test.*`, `*.spec.*`. So `attestation.py`,
  `latest.ts` and `contest/` stay eligible. The project's `exclude` patterns are added to the defaults, not put in
  their place; `default_excludes: false` turns the defaults off.
- `mutants(path, text, lines, operators) -> [Mutant]`: on each touched line, outside an obvious comment, **one mutant
  per occurrence** of each operator's pattern. A line with two comparisons gives two `cmp-ord` mutants.
  `Mutant = {id, path, line, operator, occurrence, before, after}`, `occurrence` counting from 0 left to right. `id`
  is `sha256(commit + path + line + operator + occurrence)[:12]`.
- `select(mutants, n)`: sort by `id`, take the first `n`. Same commit, same mutants: deterministic and reproducible.
- `score(results) -> {killed, survived, score}`.

Operators (type-preserving, so most mutants still build):

| Operator | Swap |
|---|---|
| `cmp-eq` | `==` with `!=`, `===` with `!==` |
| `cmp-ord` | `<` with `>=`, `>` with `<=` (and back) |
| `bool-op` | `&&` with `\|\|`, ` and ` with ` or ` |
| `bool-lit` | `true`/`false`, `True`/`False` |
| `arith` | ` + ` with ` - ` (spaced only) |
| `neg-cond` | `if (x)` / `if x:` to the negation |

**Running mutants** (new module `factory/bin/mutation_step.py`, called by `gate`; it takes a `run(tree, timeout)`
callable so it is tested with a stand-in launcher):

1. **Baseline.** Before any mutant, the gate copies `pristine` to `gate/mutant` and runs the project's `mutation.sh`
   (private config folder, beside `checks.sh`; `checks.sh` when there is none) once, unmutated, with role `checks`,
   `tree: "mutant"`, `NO_CACHE`, and the same test services as the gate's own run. It must exit 0; anything else is
   `MUTATION: FAIL` ("mutation.sh fails on the unmutated tree"). Its wall time is the baseline time.
2. **Per mutant.** Delete `gate/mutant`, copy `pristine` to it again, and write the mutated file with Python into the
   copy, after checking that the resolved path is inside the copy and is not a link (the check `proc._read_no_links`
   already makes for outputs). The original bytes come from `git show <commit>:<path>` in the engine's clone, not from
   the copy. Then run `mutation.sh` exactly as the baseline. The environment is identical: no variable says a mutant
   is in place.
3. **Classification** of each run:

   | Outcome | Counts as |
   |---|---|
   | exit 0 | `survived` |
   | exit 124 (the per-mutant timeout) | `killed` |
   | launcher result `started: false` (refused) | step error: `MUTATION: FAIL` ("launcher refused a mutant run") |
   | exit 125, 126 or 127 (Docker could not start the container or the command) | step error: `MUTATION: FAIL` ("docker error") |
   | any other non-zero exit | `killed` |

   `mutation.sh` must report test failures with an exit code outside 124–127; `reference/config.md` says so.
4. A stop file ends the step with exit 2 and no verdict, as `finish()` does today. `gate/mutant` is deleted in
   `finally`.

**Timeout and cap.** Per-mutant timeout: `mutation.timeout_seconds`, or by default 3 times the baseline time, never
more than `stage_timeout_minutes`. The whole mutation step, baseline included, has a budget of
`stage_timeout_minutes`. Before running mutants the gate computes how many fit: `n = min(max_mutants, selected,
floor(budget / timeout) - 1)`. If `n` is below the selection, the record says `REDUCED_FROM: <k>`; if `n < 5` and more
mutants were available, `MUTATION: FAIL` ("mutation.sh too slow for the budget; add a faster mutation.sh or raise
stage_timeout_minutes"). `assurance_problem` refuses an explicit `timeout_seconds × (max_mutants + 1)` above the step
budget. So mutation never pushes the gate past its total budget or the run lease.

**Record:** `round-N/mutation.md`:

```
MUTATION: PASS | FAIL | NO_MUTANTS | NOT_APPLICABLE
COMMIT: <40-hex>
BASE: <40-hex>
SCORE: 0.85
KILLED: 17
SURVIVED: 3
TIMEOUTS: 2
MIN_SCORE: 0.6
BASELINE_SECONDS: 41
REDUCED_FROM: (only when the budget cut the selection)
MUTANTS_SHA256: <sha256 of mutation.json>
```

followed by a table of survived mutants (path, line, operator, occurrence, before, after). `round-N/mutation.json`
holds the full list: `{"version": 1, "commit", "base", "operators", "selected": [Mutant + "result"], "skipped": n}`.
When every run mutant timed out, `mutation.md` also flags "all timeouts".

**Verdict:**

- `NOT_APPLICABLE` when the diff touches **no eligible file** (a docs-only diff, say). It passes and says so.
- `NO_MUTANTS` when the diff touches eligible files but no operator matches any touched line. This is not a pass:
  with `mutation.on_no_mutants: "fail"` (the default) the gate FAILs; with `"report"` the gate goes on, the record and
  PR comment say `NO_MUTANTS`, and the trace gives no mutation evidence. So a builder cannot dodge mutation by writing
  code without the six operators.
- `FAIL` when `score < min_score`, or on any step error above.

Survived mutants go to the builder in the next round as `round-N/mutation.md` (it contains only the engine's own
mutants of the candidate's own lines, nothing unseen).

### 5.2 Ephemeral preview verification (G2)

**New script role** `preview` in `launcher` (`SCRIPTS`), added to `proc.SERVICE_ROLES` but **not** to
`proc.DEV_SERVER_ROLES`: membership there would put the run on the shared `factory-<project>-<job>-pages` network and
mount `worktrees/<job>` into the dev server. Instead `plan()` gets a separate `preview` branch:

1. Gate copies `pristine` to `runs/<job>/gate/preview` (no git, as above).
2. Launcher creates a private `--internal` network named after the run (never `-pages`), starts the test services and
   the project's `dev_server` command on it. The dev server's `/work` is `runs/<job>/gate/preview`, **writable** (it
   is a throwaway copy; dev servers write caches and build output). It is reachable as `proc.DEV_SERVER` on
   `proc.port(config, job, 2)` inside that network only.
3. Launcher starts the preview container on the same network with `FACTORY_PREVIEW_URL=http://<dev>:<port>` in its
   values, `/work` read-only (the same copy), `/job` holding only `preview.sh`, `/out` empty.
4. **Egress.** `preview.egress` defaults to `false`: neither the preview container nor its dev server joins the job
   network, so neither can reach the registry allowlist. `true` puts both on the job network (as `checks` is today).
   No `-p` is ever passed; nothing is published on the Docker host.
5. `preview.sh` (private config folder) waits for the URL (bounded by `preview.ready_seconds`, default 120), then
   runs the project's HTTP or Playwright checks and writes artifacts to `/out`.
6. The gate reads the container's exit code and collects `/out/preview.json` with `proc.collect()` and
   `/out/artifacts/` with a new `proc.collect_dir()`: one level only, regular files only (no links, no folders, no
   special files, checked with `lstat` on each entry), names matching `[A-Za-z0-9._-]{1,100}` and not starting with
   `.`, at most 50 files, each at most `OUTPUT_LIMIT`, at most 20 MB in total. If any rule fails, nothing from the
   folder is collected and the record says why; the verdict still comes from the exit code.
7. Launcher removes the dev server, services and network when the run ends, as for any service run.

The image is the job image unless `preview.image` names one from the central `images` list (a Playwright image, for
example). The operator looks at the artifacts, not the live server.

`preview.json` (optional, untrusted; see section 6): `{"version": 1, "checks": [{"id", "ac": ["AC-2"], "result":
"pass"|"fail", "artifact"}]}`. It is used only for the trace matrix, never for the verdict. The verdict is the
exit code alone.

**Record:** `round-N/preview.md` with `PREVIEW: PASS | FAIL`, `COMMIT`, `PREVIEW_SHA256` (of `preview.sh`), exit code
and timing. The log tail (last 80 lines), `preview.json` and artifacts go to the engine-only folder
`JOBS/<job>/assurance/round-N/preview/` (section 6.3).

### 5.3 Unseen holdouts, remaining work (G3)

Folders: `JOBS/<job>/holdouts/checks/` holds the per-check scripts `H-<n>.sh` (5.3.3); `JOBS/<job>/holdouts/logs/`
holds `round-N.log`, `merge-round-N.log` and `round-N.json`. `holdouts/` joins `proc.ENGINE_RECORDS`.

1. **Hash binding.** When the holdout stage's output is collected, `job` (the only writer of job state) records in
   `job.json` either `holdouts_sha256` (single `holdouts.sh`) or `holdouts_manifest`, a map from each `H-<n>.sh` name
   to its sha256. The gate refuses a file whose hash differs, a file missing from the manifest, or a file present but
   not in it (gate FAIL, "holdouts changed after they were written"). The bundle gets the hash or the manifest's
   sha256. The recorded value is written only on collection of the holdout stage; `job retry` that reruns the holdout
   stage re-records it on that path, and no other path ever does.
2. **Output kept from the builder.** `holdouts.log` and `merge-holdouts.log` move out of the round folder to
   `holdouts/logs/`. `checks.md` says only "Holdouts: failed with exit N" (single script), or with per-check runs
   (slice 8) "<k> of <m> checks failed: H-3, H-5" (IDs, no messages). The operator reads the log on the host.
3. **Per-check runs.** A new format alongside the current one: the holdout stage may write files `H-<n>.sh` (each
   starting with a line `# proves: AC-<k>[, AC-<j>]`), which `run` collects into `holdouts/checks/` with
   `proc.collect_dir()` rules (regular files, names `H-[0-9]{1,3}.sh`, at most 50, size-capped). The gate runs each
   file in its own container (role `checks`, `tree: "holdout"`, a fresh copy of `pristine` per check) and records each
   exit code. A single `holdouts.sh` keeps working on `gate/work` and counts as one unmapped check. The `proves` line
   is read by the engine from the file the holdout stage wrote, never from container output, so the mapping cannot
   be forged by branch code. The gate writes the engine-only `holdouts/logs/round-N.json`:
   `{"version": 1, "commit", "checks": [{"id": "H-2", "proves": ["AC-1"], "exit": 0}]}` (passing checks too). This
   is what `trace.py` reads.
4. **Lab record.** The bundle's holdout entry carries `author_lab` and `builder_lab` (both `claude` until RM-088).
   When RM-089 lands, `run` refuses to start the holdout stage on the builder's lab; this spec only adds the fields.
5. **Local mode.** With `runner` other than `docker`, the entry says `"unseen": false`, the PR evidence comment says
   so, and the trace matrix gives those checks status `seen`, which does not satisfy `require_proof` (5.5).

### 5.4 Deterministic secret, dependency and SAST scans (G4)

**Trees.** Scans never read `gate/work` or any tree a container wrote, and never a `.git` a container could have
touched. The gate extracts, from its own clone, `git archive <commit>` into `gate/scan/candidate` and
`git archive <base-sha>` into `gate/scan/base` (the exact base SHA used for the diff; in `gate --merge`, the SHA the
merge synced to). It also writes `gate/scan/range.patch`: `git log -p --no-ext-diff --no-textconv
<base-sha>..<commit>` from its own clone, which no container has used. The `setup-base` copy is not used: it exists
only while `trusted_setup()` runs and may be a different commit.

**Suppression files.** Before scanning, the gate deletes from both extracted trees, at any depth, `.gitleaks.toml`,
`.gitleaksignore`, `.semgrepignore` and `osv-scanner.toml`, and passes the engine's own configuration with explicit
flags (below). A diff that adds or changes one of those files, or adds a line containing `gitleaks:allow` (gitleaks
has no flag to ignore that marker), FAILs the scans step ("scanner suppression added"). `nosemgrep` comments are
disabled with `--disable-nosem`. The engine's config files live in `factory/scan/` (engine-owned, mounted read-only
at `/engine`).

**New script role** `scan`, `tree: "scan"`, mounted read-only, in the image named by the central setting
`scanner_image` (on the central `images` list). The run gets no network at all (no egress), which is stricter than
`checks`. The engine passes a fixed command, not a project script, once for `candidate` and once for `base` (unless
cached):

| Kind | Tool | Command (fixed by the engine) |
|---|---|---|
| secrets | gitleaks | `gitleaks detect --no-git --no-banner --redact --exit-code 3 --config /engine/gitleaks.toml --gitleaks-ignore-path /engine/empty --source /work/<tree> --report-format json --report-path /out/secrets.json`, and for the candidate also the same on `/work/range.patch` into `/out/secrets-range.json` |
| deps | osv-scanner | `osv-scanner scan source --offline-vulnerabilities --config /engine/osv-scanner.toml --format json --recursive /work/<tree> > /out/deps.json`, database mounted read-only from the versioned folder resolved for this gate (below) |
| sast | semgrep | `semgrep scan --metrics=off --disable-nosem --config /rules --json --output /out/sast.json /work/<tree>` |

`/rules` is the project's `semgrep/` folder from the private config, read-only.

**Exit codes** (in `scan.py`, pinned to the versions in the scanner image and tested against canned outputs). JSON is
parsed only on a "clean" or "findings" code; anything else is a tool error and the step FAILs:

| Tool | Clean | Findings | Error (FAIL) |
|---|---|---|---|
| gitleaks | 0 | 3 (set by `--exit-code 3`) | any other |
| osv-scanner | 0, or 128 ("no packages found", treated as an empty result) | 1 | any other |
| semgrep (no `--error`) | 0 (findings are in the JSON) | — | any other, or an entry in the JSON `errors` list with level `error` |

**Differential.** Each finding gets a fingerprint:

- secrets and sast: `rule id + path + sha256 of the normalised line`, the line read by the engine from its own
  extracted tree at the reported path and line (gitleaks' own match is redacted).
- deps: `ecosystem + package + vuln id + manifest path` (a deps finding has no line).

Base and candidate results are compared as **multisets**: for each fingerprint, `new = max(0, candidate count − base
count)`. A second copy of a line that already has a finding in base is new. Every finding in `secrets-range.json` on
an added (`+`) line is new (it catches a secret added and removed again inside the range). Only new findings can
block.

**Base cache.** Parsed base results (fingerprint counts with severities, never raw tool output) are cached under
`caches/scan/<key>/`, where `key = sha256(base SHA, scanner image digest, osv database version, sha256 of the
project's semgrep/ folder, sha256 of factory/scan/)`. Only the engine writes it, after parsing: it writes a temp file
in the same folder and renames it into place, so concurrent jobs see either nothing or a whole result; two jobs racing
write the same content. The cache is never mounted into a container. 5.7's `finally` does not delete `caches/scan`.

**Scan database.** `factory scan-db refresh` (run in `control` by the operator or the loop, never by a job container)
downloads into a new folder `caches/osv/<version>/` and then switches `caches/osv/current` (a one-line pointer file,
written to a temp name and renamed). The gate reads the pointer once, mounts that versioned folder, and records the
version in `scans.md`. Refresh keeps the current and the previous version and deletes older ones only when they are
older than the gate budget, so a running scan never has its database swapped or removed.

**Policy** per kind: `"block"` (any new finding fails), `{"block_at": "<severity>"}` (deps: `high`, `critical`; sast:
`error`), `"report"`, or `"off"`. Defaults are in 5.6.

**Record:** `round-N/scans.md` with `SCANS: PASS | FAIL`, `COMMIT`, `BASE`, `DB_VERSION`, a count per kind and
severity (new and pre-existing), and for **new blocking findings only**: kind, rule id, path, line, severity (secrets
redacted), so the builder can fix them. The raw tool JSON and every pre-existing finding go to the engine-only
`JOBS/<job>/assurance/round-N/scans/` (collected with `proc.collect()`, capped).

### 5.5 Criteria-to-proof traceability (G5)

**New module** `factory/bin/trace.py` (stdlib, pure): `matrix(spec_md, holdout_results, preview_json, preview_exit,
reviews) -> dict`. `holdout_results` is `holdouts/logs/round-N.json`. Written by `job` after the reviews, before
`write_evidence()`, as `round-N/trace.json`:

```json
{"version": 1, "commit": "<40-hex>",
 "criteria": {"AC-1": {"text_sha256": "...", "status": "proven",
                       "proofs": [{"kind": "holdout", "id": "H-2", "result": "pass", "unseen": true},
                                  {"kind": "review", "reviewer": "code", "verdict": "PASS"}]},
              "AC-2": {"text_sha256": "...", "status": "reviewed-only", "proofs": [...]}}}
```

Status, the first that applies:

1. `failed`: any proof failed.
2. `proven`: at least one passing `unseen` holdout check proves it.
3. `self-reported`: at least one passing preview entry, and the whole preview run exited 0.
4. `seen`: at least one passing local-mode holdout check.
5. `reviewed-only`: only review PASS.
6. `unproven`: nothing.

Sources and how much each is trusted:

- holdout proofs: the `# proves:` line (engine-read from the holdout stage's file) and the exit code (engine-observed).
  Trusted when unseen.
- preview proofs: `preview.json` is written inside a container that runs branch code, so it is untrusted. An entry
  counts only if the whole preview run exited 0 (engine-observed), and then only as `self-reported`, never `proven`.
- review proofs: `acceptance.verdicts()` on `review-code.md`, as today.

**Rule (opt-in):** `assurance.trace.require_proof: true` makes any criterion whose status is not accepted an
always-stop reason in `job` (next to the tier 2 always-stop of RM-013): the job stops for the operator with the list.
Accepted is `proven`, plus `self-reported` only when `preview_counts: true`. It never turns a stop into a merge.
Default is report only.

**Evidence:** `write_evidence()` in `job` adds entries `holdouts`, `preview`, `scans`, `mutation` and `trace`, each
with `commit`, the record's path relative to the job folder and its sha256. `evidence.verify()` and `factory evidence
verify` re-hash every file an entry names: a changed file is reported as `changed`, a missing one as `missing`, and
either makes verify fail.

### 5.6 Configuration

One new block in the project's `config.json` (private factory home), validated by `proc.assurance_problem(block,
config)` in the style of `proc.risk_tiers_problem`. An invalid block stops the gate with exit 2 and `factory run`
refuses to start, so a typo cannot turn a check off.

```json
"assurance": {
  "mutation": {"min_score": 0.6, "max_mutants": 20, "extensions": [".py", ".ts"], "exclude": ["vendor/"],
               "default_excludes": true, "on_no_mutants": "fail", "timeout_seconds": null},
  "preview":  {"ready_seconds": 120, "image": null, "egress": false},
  "scans":    {"secrets": "block", "deps": {"block_at": "high"}, "sast": "report", "db_max_age_days": 7},
  "trace":    {"require_proof": false, "preview_counts": false}
}
```

Sub-blocks: a missing key or `null` is off. `{}` is on with every default below. `false`, `true`, a string or any
other non-object value **fails validation** (it does not mean off; only missing or `null` does). `holdouts` stays a
top-level key (RM-070), where `false` means off, for compatibility.

| Key | Default | Rule |
|---|---|---|
| `mutation.min_score` | 0.6 | number in [0, 1] |
| `mutation.max_mutants` | 20 | integer 1–100 |
| `mutation.extensions` | none | **required**, non-empty list of `.ext` strings (no default, so nothing is silently ineligible) |
| `mutation.exclude` | `[]` | list of patterns, added to the defaults |
| `mutation.default_excludes` | `true` | boolean |
| `mutation.on_no_mutants` | `"fail"` | `"fail"` or `"report"` |
| `mutation.timeout_seconds` | `null` (3 × baseline, at most `stage_timeout_minutes`) | positive integer; `× (max_mutants + 1)` must fit the step budget |
| `preview.ready_seconds` | 120 | integer 1–`stage_timeout_minutes × 60` |
| `preview.image` | `null` (job image) | a name on the central `images` list |
| `preview.egress` | `false` | boolean |
| `scans.secrets` | `"block"` | policy (5.4) |
| `scans.deps` | `{"block_at": "high"}` | policy |
| `scans.sast` | `"off"` when missing (it needs the project's rules) | policy; anything but `"off"` requires a `semgrep/` folder |
| `scans.db_max_age_days` | 7 | integer 1–30 |
| `trace.require_proof` | `false` | boolean |
| `trace.preview_counts` | `false` | boolean |

Cross-checks in `assurance_problem`: `preview`, `scans` and `mutation` require `runner: "docker"` (local mode has no
launcher, clean copies or networks, so they are refused rather than skipped or run unisolated); `preview` requires the
project's `dev_server`; `scans` requires the central `scanner_image`. Unknown keys fail.

### 5.7 Control flow

```
gate(job) [--merge]:
  gate lock ─ protected_changes ─ resolve base SHA ─ clean_checkout ─ setup.sh ─ copy → pristine
  checks.sh on gate/work (retry once)
     │ fail → FAIL
  holdouts (if on): hash/manifest check → holdouts.sh on gate/work, or one fresh pristine copy + container per H-<n>.sh
     │ any fail / hash mismatch / missing → FAIL; logs and round-N.json to holdouts/logs/
  preview (if on): pristine copy → private network: services + dev server + preview.sh
     │ exit != 0 / not ready in time → FAIL
  scans (if on): git archive candidate + base, range.patch → strip suppression files
     │ base scan (cache key hit or run) + candidate scan → multiset diff vs policy
     │ suppression added / blocking finding / tool error / unparseable output → FAIL
  mutation (if on): touched lines → select → baseline on a pristine copy (must exit 0)
     │ one fresh pristine copy + container per mutant, within the step budget
     │ score < min_score / baseline fails / refused or docker error / NO_MUTANTS with "fail" → FAIL
  write [merge-]checks.md (one Summary line per step) + per-step records
  finally: delete gate/work, gate/pristine, gate/holdout, gate/preview, gate/mutant, gate/scan; drop the gate lock
           (caches/scan and caches/osv are kept)
job sync/advance (after reviews):
  trace.json → (require_proof and a criterion not accepted) → always-stop
  write_evidence + post_evidence (counts only, see 6.3)
```

### 5.8 Failure modes

Every case below ends in FAIL (or exit 2 with no verdict for a stop or a refused config), never in a silent pass.

| Failure | Result |
|---|---|
| `assurance` block invalid, or preview/scans/mutation with `runner` not `docker`, or preview without `dev_server` | gate exit 2, `factory run` refuses |
| Another gate holds the job's gate lock | exit 2, no verdict; nothing deleted |
| `mutation.sh`/`preview.sh`/`semgrep/` configured but missing | FAIL with the missing name |
| `mutation.sh` fails on the unmutated tree (baseline) | FAIL ("mutation.sh fails on the unmutated tree") |
| Launcher refuses a mutant or baseline run, or Docker exits 125/126/127 | FAIL (step error), never counted as killed |
| Mutant file path resolves outside the copy, or is a link | that mutant is recorded `refused`; any refused mutant fails the step |
| Diff cannot be read, or `git show` fails | FAIL ("could not read touched lines") |
| Eligible files touched but no mutant | `NO_MUTANTS`: FAIL by default (`on_no_mutants`) |
| Every run mutant times out | they count as killed (standard); `mutation.md` flags "all timeouts" |
| Fewer than 5 mutants fit the budget | FAIL ("mutation.sh too slow for the budget") |
| Dev server never answers within `ready_seconds` | FAIL (`preview.sh` exits non-zero; the gate also fails on its own timeout) |
| Preview artifacts break a `collect_dir()` rule | not collected; the verdict still uses the exit code; trace gets no preview proofs |
| Diff adds or changes a scanner suppression file, or adds `gitleaks:allow` | FAIL ("scanner suppression added") |
| Scanner exits with an error code (5.4 table), or its JSON does not parse | FAIL ("scan could not be read"), not "no findings" |
| osv database pointer missing, or the version older than `scans.db_max_age_days` | FAIL with "refresh the scan database" |
| Base scan fails | FAIL: without a base, every finding would be new or none would be; neither is safe |
| Holdout hash or manifest differs | FAIL |
| Stop file during any step | exit 2, no verdict, job stays in its stage (as today) |
| A step runs past its budget, or the gate past its total budget | that run counts as exit 124; the step fails (a mutant that times out on its own per-mutant timeout: killed) |
| `trace.json` cannot be written | always-stop when `require_proof` is on; otherwise the bundle records `trace: null` |
| An evidence record file is changed or missing after signing | `factory evidence verify` fails and names it |

## 6. Security and trust boundaries

### 6.1 Who holds what

| Container | Holds | Runs |
|---|---|---|
| `control` | GitHub token, `$FACTORY_HOME` including `evidence.key` (outside `work/`), project config (`checks.sh`, `mutation.sh`, `preview.sh`, `semgrep/`), the osv database and scan cache | `gate`, `mutate.py`, `mutation_step.py`, `scan.py`, `trace.py`, all parsing, `scan-db refresh`; no project or branch code |
| `launcher` | Docker socket | Starts containers from fixed plans (`plan()`); refuses unknown roles, unknown `tree` values or pairings, and env values for script roles |
| `egress-model` | The model login | Injects it for agent stages only; `checks`, `preview`, `scan` roles are not on the model network |
| `egress-jobs` | No credentials | Registry allowlist. `preview` and its dev server join the job network only with `preview.egress: true` (default `false`); `scan` never does |
| Job containers (`checks`, `preview`, `scan`, dev server, services) | Nothing secret. No GitHub token, no model login, no evidence key | Branch code, project scripts, scanners |

### 6.2 Untrusted inputs

- **Branch code** runs in every check container. It can print anything, write anything under `/work` and `/out`, and
  detect it is under test. So: verdicts use only container exit codes observed by the engine (and the launcher's
  `started` flag); files from `/out` are collected by name with `proc.collect()` or by `proc.collect_dir()`'s rules,
  and parsed with strict schemas; nothing collected is executed or interpreted as a command. No later step reads a
  tree an earlier container wrote (section 5, Trees).
- **Branch `.git`.** Setup and checks containers can write `gate/work/.git`. The engine never runs git there and no
  scanner reads it; scans use `git archive` output and a patch from the engine's own clone.
- **Scanner suppressions in the branch** are removed or refused (5.4), so a builder cannot commit an ignore file to
  hide a new finding.
- **Mutation gaming.** Branch code could detect a mutant (by hashing its own source) and fail on purpose, raising the
  score. This is an adversarial builder, not a lazy one; the mutation score is evidence against hollow tests, not
  proof against a hostile builder. The red-team pass (RM-089) and the holdouts cover that case. Stated in
  `mutation.md` and the PR comment. Dodging mutants by avoiding operators gives `NO_MUTANTS`, which fails by default.
- **Spec text** comes from an issue and drives the holdout stage. The holdout stage writes only `holdouts.sh` or
  `H-<n>.sh` files (collected by name or by listing rules). Its `# proves:` lines are checked against the spec's AC
  IDs; an unknown ID is ignored and listed.
- **Diff paths** are read by the engine from its own clone and checked against the copy before any write.
- **Scanner database** is fetched by `control` from the configured source into a new versioned folder and mounted
  read-only; a job container cannot change it, and refresh never changes a folder a scan is using.

### 6.3 Public disclosure

The PR evidence comment on a public repo gets counts only for scans (new findings per kind and severity), the
mutation score and survived-mutant count, the preview and holdout pass/fail, and the trace status per AC.

What each stage can see:

- `JOBS/<job>/assurance/` (raw scan JSON, pre-existing findings, preview log tail, `preview.json`, artifacts) and
  `JOBS/<job>/holdouts/` are in `proc.ENGINE_RECORDS`, so `stage_folders()` copies them to no stage. The operator reads
  them on the host.
- The round folder holds `scans.md` (counts, plus the location of new blocking findings so the builder can fix them;
  secrets redacted), `preview.md` (status and exit code), `mutation.md` and `mutation.json` (the engine's mutants of the
  candidate's own lines, which are in the public diff anyway), and `trace.json`.
- Reviewers therefore see at most the new blocking findings' locations. `post_evidence` scrubs any line of a
  reviewer's Summary or Evidence that contains the `path:line` of a recorded scan finding, replacing it with
  "[finding detail withheld]", before posting. The checks log tail it posts today comes from `checks.sh` only, which
  runs on `gate/work` before any assurance step.

This matches RM-085's reason for keeping scan details off public repos.

## 7. How the operator stays in control

- Every step is off until the operator turns it on in the project's private config. Turning a step on only adds
  ways to fail.
- Thresholds (`min_score`, `block_at`, `on_no_mutants`, `require_proof`) are the operator's. The factory never
  changes them, and no stage can reach the config folder. Each change is a policy revision named in events and
  bundles (`proc.record_policy`).
- A FAIL from any step is a gate FAIL: the job goes back to the builder inside the three-round cap, then to the
  operator. Rule 6 holds: a branch that fails the gate does not merge in any mode.
- `require_proof` adds an always-stop; it can only stop a merge, never cause one. A high mutation score or a clean
  scan never raises autonomy (rule 7).
- The operator merges, as today. These checks add evidence to the PR; they do not replace the reviewers (rule 1).

## 8. Slice plan

Each slice is one stacked PR into `sprint/weekend` (then `main`), within about 5 files and 150 changed lines, with
`bash scripts/test.sh` run before each push. Tests are plain `test_*.py` scripts with stand-ins for `gh`, `claude`
and the launcher, as in `factory/test_run.py`.

| # | Slice (RM) | Files (approx.) | Acceptance criteria | Proving test |
|---|---|---|---|---|
| 1 | Holdout output kept from the builder; hash binding (RM-070) | `factory/bin/gate`, `factory/bin/proc.py` (`ENGINE_RECORDS`), `factory/bin/job`, `reference/config.md`, `factory/test_holdouts.py` | Holdout logs live in `JOBS/<job>/holdouts/logs/`, not in the round folder; the builder's `/job` copy has no holdout log; a changed `holdouts.sh` fails the gate; `checks.md` says only "Holdouts: failed with exit N"; `job retry` of the holdout stage re-records the hash, nothing else does | `test_holdouts.py`: a builder `stage_folders()` copy after a failing holdout run holds no holdout output (fails before the change); editing `holdouts.sh` after collection gives `GATE: FAIL` |
| 2 | `mutate.py` pure functions (RM-090) | `factory/bin/mutate.py`, `factory/test_mutate.py` | `touched_lines`, `eligible`, `mutants`, `select`, `score` as in 5.1; one mutant per occurrence; same input, same selection; no mutant on an unchanged line or excluded path; default excludes match by segment | `test_mutate.py`: fixed diffs and sources give exact mutant lists; a line with two comparisons gives two mutants with distinct ids; `tests/x.py` and `a.test.ts` excluded, `attestation.py`, `latest.ts`, `contest/a.py` eligible; `exclude` adds to defaults |
| 3 | `assurance` config validation (RM-011) | `factory/bin/proc.py` (`assurance_problem`), `factory/bin/gate`, `factory/bin/run`, `reference/config.md`, `factory/test_assurance_config.py` | Every default and rule in 5.6; invalid block stops the gate with exit 2 and `factory run` refuses; missing or `null` is off; `{}` is on with defaults; `false` is invalid; local mode refuses preview/scans/mutation; preview without `dev_server` refused | `test_assurance_config.py`: table of valid and invalid blocks (including `false`, missing `extensions`, local runner); gate exit code 2 on an invalid one |
| 4a | Gate trees, launcher `tree` field, gate lock and budget (RM-090) | `factory/bin/launcher`, `factory/bin/gate`, `factory/test_gate_trees.py` | `pristine` copy made after setup, before checks; `tree` maps to `runs/<job>/gate/<tree>` for allowed pairings only, others refused; launcher result has `started`; gate lock refuses a second gate; gate budget below the lease | `test_gate_trees.py`: `plan()` for `checks` with `tree: "mutant"` mounts only `runs/<job>/gate/mutant` at `/work` and nothing of `gate/work`; an unknown tree is refused with `started: false`; a second gate on a locked job exits 2 and deletes nothing |
| 4b | Mutation runner and records (RM-090) | `factory/bin/mutation_step.py`, `factory/test_mutation_step.py` | Baseline must exit 0; classification table in 5.1; refused and 125–127 are step errors; timeout from the baseline time; budget cap and `REDUCED_FROM`; `NO_MUTANTS`/`NOT_APPLICABLE` verdicts; `mutation.md`/`.json` written; link or escaping path refused | `test_mutation_step.py` with a stand-in `run`: a `mutation.sh` that always exits 1 gives `MUTATION: FAIL` (baseline); a refusal on one mutant gives FAIL, not a kill; eligible files with no operators give `NO_MUTANTS` and FAIL by default |
| 4c | Mutation step wired into the gate (RM-090) | `factory/bin/gate`, `factory/test_mutation_gate.py`, `README.md` | Runs after holdouts on pristine copies, also in `gate --merge` with `merge-mutation.md` and the synced base; nothing a holdout run wrote reaches the round folder | `test_mutation_gate.py` with a stand-in project whose test is hollow (asserts nothing): `MUTATION: FAIL`; with a real assertion: `PASS`; a holdout that writes a marker file into `/work`: no file under `round-N/` contains the marker; `gate --merge` writes `merge-mutation.md` |
| 5a | Preview launcher plan (RM-090) | `factory/bin/launcher`, `factory/bin/proc.py` (`SERVICE_ROLES`), `factory/test_preview_plan.py`, `deploy/README.md` | `preview` is its own `plan()` branch, not in `DEV_SERVER_ROLES`; private per-run network; dev server on a writable `gate/preview`; preview `/work` read-only; no job network unless `egress: true`; no host port | `test_preview_plan.py`: the dev server mounts `runs/<job>/gate/preview` (not `worktrees/<job>`); the network is not `-pages`; no `-p`; no job network with the default |
| 5b | Preview step in the gate (RM-090) | `factory/bin/gate`, `factory/bin/proc.py` (`collect_dir`), `factory/test_preview.py` | Verdict from exit code; `collect_dir()` rules; `preview.md` in the round, log and artifacts in `assurance/`; runs in `gate --merge` | `test_preview.py`: a stand-in `preview.sh` exiting 1 gives `GATE: FAIL`; an artifacts folder with a link or 51 files collects nothing and the verdict is unchanged |
| 6a | `scan.py` parse and diff (RM-011) | `factory/bin/scan.py`, `factory/test_scan.py` | Exit-code table per tool; strict JSON parse; fingerprints as 5.4 (deps: ecosystem + package + vuln id + manifest path); multiset diff; range findings on added lines new; policy per kind | `test_scan.py`: canned gitleaks/osv/semgrep JSON for base and candidate give the expected new set; a duplicated vulnerable line is new; gitleaks exit 1 is a tool error, exit 3 is findings; malformed JSON gives FAIL |
| 6b | Scan launcher role (RM-011) | `factory/bin/launcher`, `factory/scan/` (engine configs), `factory/test_scan_plan.py` | Fixed commands only; `tree: "scan"` read-only; no network; `/engine` and `/rules` read-only; versioned database folder mounted read-only | `test_scan_plan.py`: `plan()` for `scan` has no network, read-only mounts, and refuses a request whose command is not one of the fixed ones |
| 6c | Scan step in the gate (RM-011) | `factory/bin/gate`, `factory/test_scan_gate.py` | Engine `git archive` trees and patch; suppression files stripped, adding one FAILs; keyed base cache written by temp-and-rename, never mounted, kept by `finally`; `scans.md` in the round, raw JSON in `assurance/`; runs in `gate --merge` against the synced base | `test_scan_gate.py`: a candidate adding `.gitleaksignore` and a new secret gets `SCANS: FAIL`; a branch that rewrites `gate/work/.git` refs does not change the result; a changed image digest misses the cache |
| 7 | Scan database refresh (RM-011) | `factory/bin/factory` (`scan-db refresh`), `factory/bin/proc.py`, `deploy/README.md`, `factory/test_scan_db.py` | Refresh runs in `control` only, into a new versioned folder with an atomic pointer switch; the gate records the version; age check fails a stale database | `test_scan_db.py`: database older than the limit gives FAIL; refreshed one passes; a refresh during a scan leaves the scan's folder in place |
| 8a | Per-check holdout collection (RM-070) | `factory/bin/run`, `factory/bin/job`, `.claude/agents/holdout.md`, `factory/test_holdouts.py` | `H-<n>.sh` collected into `holdouts/checks/` by listing rules; `holdouts_manifest` (name → sha256) recorded on collection only | `test_holdouts.py`: a link or 51 files are refused; the manifest matches the files |
| 8b | Per-check holdout runs (RM-070) | `factory/bin/gate`, `factory/test_holdouts.py` | Each `H-<n>.sh` in its own container on its own pristine copy; manifest checked; `proves` read from the file; `holdouts/logs/round-N.json` written with every check; `checks.md` lists failing IDs; single `holdouts.sh` still works | `test_holdouts.py`: two checks, one failing, give per-ID results in `round-N.json`; a branch printing a fake PASS line changes nothing; an extra unlisted `H-9.sh` fails the gate |
| 9 | `trace.py` and the always-stop (RM-011) | `factory/bin/trace.py`, `factory/bin/job`, `factory/test_trace.py` | Matrix and statuses as 5.5 from `round-N.json`; `self-reported` accepted only with `preview_counts`; a non-accepted AC with `require_proof` is an always-stop | `test_trace.py`: fixtures for each status; `job advance approve` refused with the stop reason |
| 10 | Evidence entries, verify and PR comment (RM-091, RM-011) | `factory/bin/job` (`write_evidence`, `post_evidence`), `factory/bin/evidence.py` (`verify`), `factory/bin/factory` (`verify_evidence`), `factory/test_evidence.py`, `reference/build-plan.md` | Bundle gets `holdouts`, `preview`, `scans`, `mutation`, `trace` entries with record paths and hashes; verify re-hashes them and reports `changed` or `missing`; PR comment has counts, no finding details; reviewer text quoting a finding is scrubbed | `test_evidence.py`: altering `mutation.md` after signing makes verify report the entry; deleting it reports `missing`; a review whose Evidence quotes a finding's `path:line` is posted with "[finding detail withheld]" |

Order: 1, 2 and 6a have no dependencies; 3 before 4a, 5a, 6b, 9; 4a before 4b, 5b, 6c, 8b; 4b before 4c; 5a before
5b; 6a and 6b before 6c; 6c before 7; 8a before 8b; 8b before 9; 10 last. Each slice updates the build plan status
column and `CHANGELOG.md` `[Unreleased]` for its RM number.

## 9. Open questions for the operator

1. **Local-mode holdouts:** mark them `unseen: false` (this spec), or refuse `holdouts` unless `runner` is `docker`?
   Refusing is stricter but stops local-mode projects that use holdouts today. (Preview, scans and mutation are
   refused in local mode either way.)
2. **Mutation default threshold:** this spec makes `{}` mean `min_score: 0.6`. Should the first runs instead be
   report-only (`min_score: 0`) to measure on real jobs before blocking?
3. **`on_no_mutants` default:** `"fail"` closes the dodge but bounces a job whose only source change is, say, an
   import line. Keep `"fail"`, or default to `"report"`?
4. **Mutation cost:** 20 mutants times a full `checks.sh` can take long on a large project; the budget cap fails a
   gate where fewer than 5 fit. Require a project `mutation.sh` (a faster unit-test command) before mutation can be
   turned on?
5. **Scanner image:** build a pinned scanner image in `deploy/` (gitleaks, osv-scanner, semgrep at fixed versions
   and digests), or ask the operator to list an existing one on the central `images` list? The exit-code table in 5.4
   is pinned to those versions.
6. **semgrep licence and rules:** the semgrep CLI is LGPL; registry rules have their own terms. Ship only
   project-local rules, or allow a vendored public ruleset?
7. **osv database source:** fetched by `control` from the public OSV export (needs a host on `control`'s allowlist),
   or copied in by the operator?
8. **Preview port:** should the operator be able to open the live preview on the host for a supervised job (a
   published port, loosening isolation), or artifacts only (this spec)?
9. **Blocking findings visible to reviewers:** this spec lists new blocking findings in `scans.md` so the builder can
   fix them, which also shows them to reviewers (their posted text is scrubbed). A per-stage filter that gives them to
   the builder only would be tighter but needs a `stage_folders()` change.
10. **`require_proof` default once measured:** after 20 measured jobs, should `require_proof` become the default for
    projects with holdouts on? That is a separate policy decision under rule 7.
