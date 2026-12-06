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
- G4. Deterministic secret, dependency and SAST scans run by the engine in a fixed scanner container, reported per
  finding, blocking only on findings new against the base commit.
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
- Rule 3 (complexity above 50% blocks) is not designed here; RM-011 lists it, and it gets its own spec.

## 4. What exists today

| Piece | Where | What it does |
|---|---|---|
| Gate | `factory/bin/gate`, `gate()` | Reads the commit from the engine's clone (docker mode), `protected_changes()`, makes a clean checkout with `clean_checkout()` under `runs/<job>/gate/work`, runs `setup.sh` (`run_setup`, role `setup-gate`) then `checks.sh` (`run_checks`, role `checks`), retries once for flakes, then `run_holdouts()`. Writes `round-N/checks.md` with `GATE`, `COMMIT`, `CHECKS_SHA256`. Deletes the checkout in `finally`. Stop file and `stage_timeout_minutes` handled in `finish()`. |
| Holdouts (RM-070 slice 1) | `factory/bin/run` (holdout stage before round 1, refuses when `n > 1`), `factory/bin/gate` `run_holdouts()`, `proc.holdouts_on()`, `.claude/agents/holdout.md` | `holdouts.sh` written from `spec.md` only; missing or failing fails the gate. `proc.ENGINE_RECORDS` keeps `holdouts.sh` out of every stage's `/job` copy. The holdout stage has its own session folder (`holdout-sessions/<job>`, launcher). |
| Holdout output gap | `proc.stage_folders()` copies the whole job folder except `ENGINE_RECORDS` at the top level | `round-N/holdouts.log` is inside the round folder, so a later builder round is given it. Its content can reveal the unseen checks. Fixed in slice 1 below. |
| Spec contract | `factory/bin/acceptance.py`: `issue_criteria`, `spec_entries`, `problems`, `verdicts`, `verdict_problems` | Stable `AC-N` IDs; a spec that drops one is refused; `reviewer-code` must PASS every ID (RM-079). |
| Evidence bundle (RM-091 slice 1) | `factory/bin/evidence.py` (`write`, `verify`, HMAC with `$FACTORY_HOME/evidence.key`), `factory/bin/job` `write_evidence()` | Hash chain of entries `commit`, `spec`, `gate`, `review`, `usage`, `policy`. The key is outside `work/`, so no job container can sign. |
| Container roles | `factory/bin/launcher` `plan()`, `SCRIPTS`, `WRITES_WORK`; `proc.SERVICE_ROLES`, `proc.DEV_SERVER_ROLES`, `proc.run_hosts()` | Script roles get no model network and no env values; test services and the dev server run on a private `--internal` network per run; page reviewers share one per job. |
| Output collection | `proc.collect()`, `proc.OUTPUT_LIMIT` (1 MB) | Copies only named files, no links, size-capped, from a run's `/out`. |
| Scan examples | `factory/checks.sh` (RM-077) | Commented `gitleaks`, `osv-scanner`, `lizard` lines; `factory/test_checks_template.py`. |
| Policy record | `proc.record_policy()`, `policy_entries()` in `job` | Each event and bundle names the config revision it ran under. |

## 5. Design

All four checks are steps of the existing gate, after `checks.sh` passes, in this order: holdouts, preview, scans,
mutation (cheapest and most decisive first; mutation last because it runs the most containers). A step runs only when
every earlier step passed. Each step is off unless the project's config turns it on, and each writes its own record
in the round folder. The gate's verdict is `PASS` only when every step that is on passed.

### 5.1 Differential mutation testing (G1)

**New module** `factory/bin/mutate.py` (stdlib, pure functions, no I/O beyond what it is given):

- `touched_lines(diff_text) -> {path: [line, ...]}`: added or changed lines on the candidate side of
  `git diff --unified=0 origin/<base>...<commit>`, read by the gate from the engine's clone (docker) or the worktree
  (local), never from a container-written tree.
- `mutants(path, text, lines, operators) -> [Mutant]`: for each touched line, each operator whose pattern matches
  once outside an obvious comment, one mutant. `Mutant = {id, path, line, operator, before, after}`. `id` is
  `sha256(commit + path + line + operator)[:12]`.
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

Files are eligible when their extension is in the project's `extensions` list and the path matches no
`exclude` pattern (tests are excluded by default patterns such as `*test*`).

**Running mutants** (in `gate`, docker mode):

1. After `checks.sh` passed, the gate's checkout `runs/<job>/gate/work` holds the post-setup tree. The gate copies it
   to `runs/<job>/gate/mutant` with `shutil.copytree(symlinks=True)` once per mutant. It runs no git in it (the same
   rule `clean_checkout()` keeps: no git in a tree a container has written).
2. It writes the mutated file with Python into the copy, after checking that the resolved path is inside the copy
   and is not a link (the check `proc._read_no_links` already makes for outputs). The original bytes come from
   `git show <commit>:<path>` in the engine's clone, not from the copy.
3. It runs the project's `mutation.sh` (in the private config folder, beside `checks.sh`; `checks.sh` when there is
   none) with role `checks`, the same values as the gate's own run (`NO_CACHE`), and the same test services.
   The environment is identical to the real run: no variable says a mutant is in place.
4. Exit 0 is `survived`; any other exit, including `124` (timeout), is `killed`.
5. The copy is deleted before the next mutant. A stop file ends the step with exit 2 and no verdict, as `finish()`
   does today.

Per-mutant timeout: `mutation.timeout_seconds` (default: the measured `checks.sh` time times 3, at most
`stage_timeout_minutes`). Total: `max_mutants` (default 20, at most 100) times that.

**Record:** `round-N/mutation.md`:

```
MUTATION: PASS | FAIL | NOT_APPLICABLE
COMMIT: <40-hex>
SCORE: 0.85
KILLED: 17
SURVIVED: 3
MIN_SCORE: 0.6
MUTANTS_SHA256: <sha256 of mutation.json>
```

followed by a table of survived mutants (path, line, operator, before, after). `round-N/mutation.json` holds the
full list: `{"version": 1, "commit", "operators", "selected": [Mutant + "result"], "skipped": n}`.

**Verdict:** `NOT_APPLICABLE` when no eligible touched line has a matching operator (a docs-only diff, say); it passes
and says so. `FAIL` when `score < min_score`. Survived mutants go to the builder in the next round as
`round-N/mutation.md` (it contains only the engine's own mutants, nothing unseen).

### 5.2 Ephemeral preview verification (G2)

**New script role** `preview` in `launcher` (`SCRIPTS`), added to `proc.SERVICE_ROLES` and `proc.DEV_SERVER_ROLES`.
Unlike the page reviewers, a preview run gets its own private network named after the run (not the shared
`factory-<project>-<job>-pages`), and its dev server runs on the gate's clean checkout, not the job's working copy:

1. Gate copies the post-setup checkout to `runs/<job>/gate/preview` (no git, as 5.1).
2. Launcher starts the test services and the project's `dev_server` command on that copy, on the run's network,
   reachable as `proc.DEV_SERVER` on `proc.port(config, job, 2)`.
3. Launcher starts the preview container on the same network with `FACTORY_PREVIEW_URL=http://<dev>:<port>` in its
   values, `/work` read-only (the copy), `/job` holding only `preview.sh`, `/out` empty.
4. `preview.sh` (private config folder) waits for the URL (bounded by `preview.ready_seconds`, default 120), then
   runs the project's HTTP or Playwright checks and writes artifacts to `/out`.
5. The gate reads the container's exit code and collects `/out/preview.json` and `/out/artifacts/*` with
   `proc.collect()` (size cap, no links) into `round-N/preview/`.
6. Launcher removes the dev server, services and network when the run ends, as for any service run.

The image is the job image unless `preview.image` names one from the central `images` list (a Playwright image, for
example). Nothing is published on the Docker host; the operator looks at the artifacts, not the live server.

`preview.json` (optional, untrusted; see section 6): `{"version": 1, "checks": [{"id", "ac": ["AC-2"], "result":
"pass"|"fail", "artifact"}]}`. It is used only for the trace matrix, never for the verdict. The verdict is the
exit code alone.

**Record:** `round-N/preview.md` with `PREVIEW: PASS | FAIL`, `COMMIT`, `PREVIEW_SHA256` (of `preview.sh`),
exit code, timing, and the last 80 log lines.

### 5.3 Unseen holdouts, remaining work (G3)

1. **Hash binding.** When the holdout stage's `holdouts.sh` is collected, `job` (the only writer of job state)
   records `holdouts_sha256` in `job.json`. `run_holdouts()` refuses a file whose hash differs (gate FAIL, "holdouts.sh
   changed after it was written"). The bundle gets the hash.
2. **Output kept from the builder.** `holdouts.log` and `merge-holdouts.log` move out of the round folder to
   `JOBS/<job>/holdouts/round-N.log`, and `holdouts/` joins `proc.ENGINE_RECORDS`. `checks.md` says only "Holdouts:
   failed with exit N; <k> of <m> checks failed: H-3, H-5" (IDs, no messages). The operator reads the log on the host.
3. **Per-check runs.** A new format alongside the current one: the holdout stage may write `holdouts/` containing
   files `H-<n>.sh`, each starting with a line `# proves: AC-<k>[, AC-<j>]`. The gate runs each file in its own
   container (role `checks`, same checkout copy) and records each exit code. A single `holdouts.sh` keeps working
   and counts as one unmapped check. The `proves` line is read by the engine from the file the holdout stage wrote,
   never from container output, so the mapping cannot be forged by branch code.
4. **Lab record.** The bundle's holdout entry carries `author_lab` and `builder_lab` (both `claude` until RM-088).
   When RM-089 lands, `run` refuses to start the holdout stage on the builder's lab; this spec only adds the fields.
5. **Local mode.** With `runner` other than `docker`, the entry says `"unseen": false`, the PR evidence comment says
   so, and the trace matrix counts those checks as `seen` proofs, which do not satisfy `require_proof` (5.5).

### 5.4 Deterministic secret, dependency and SAST scans (G4)

**New script role** `scan`, run by the gate on the clean checkout copy (read-only), in the image named by the central
setting `scanner_image` (on the central `images` list). The engine passes a fixed command, not a project script:

| Kind | Tool | Command (fixed by the engine) | Network |
|---|---|---|---|
| secrets | gitleaks | `gitleaks detect --no-banner --redact --log-opts=origin/<base>..<commit> --report-format json --report-path /out/secrets.json` | none |
| deps | osv-scanner | `osv-scanner scan source --offline-vulnerabilities --format json --recursive /work > /out/deps.json` | none; database mounted read-only from `caches/osv` |
| sast | semgrep | `semgrep scan --metrics=off --config /rules --json --output /out/sast.json /work` | none |

`/rules` is the project's `semgrep/` folder from the private config, read-only. The run gets no job network at all
(no egress), which is stricter than `checks`. The osv database is refreshed by `control` (a new `factory scan-db
refresh`, run by the operator or the loop), never by a job container.

**Differential:** the same scan runs on `origin/<base>` (the `setup-base` copy) and is cached by base commit in
`caches/scan/<base-sha>/`. A finding is new when its fingerprint (`rule id + path + sha256 of the normalised matching
line`) is absent from the base result. Only new findings can block.

**Policy** per kind: `"block"` (any new finding fails), `"block_at": "<severity>"` (deps: `high`, `critical`; sast:
`error`), or `"report"`. Secrets default to `"block"` when scans are on.

**Record:** `round-N/scans.md` with `SCANS: PASS | FAIL`, `COMMIT`, a count per kind and severity (new and
pre-existing), and `round-N/scans/{secrets,deps,sast}.json` as written by the tools (collected, capped). Secret
findings are already redacted by `--redact`.

### 5.5 Criteria-to-proof traceability (G5)

**New module** `factory/bin/trace.py` (stdlib, pure): `matrix(spec_md, holdout_results, preview_json, reviews) ->
dict`. Written by `job` after the reviews, before `write_evidence()`, as `round-N/trace.json`:

```json
{"version": 1, "commit": "<40-hex>",
 "criteria": {"AC-1": {"text_sha256": "...", "status": "proven",
                       "proofs": [{"kind": "holdout", "id": "H-2", "result": "pass", "unseen": true},
                                  {"kind": "review", "reviewer": "code", "verdict": "PASS"}]},
              "AC-2": {"text_sha256": "...", "status": "reviewed-only", "proofs": [...]}}}
```

Status: `failed` (any proof failed), `proven` (at least one passing deterministic proof that is `unseen` holdout, or a
preview check, and no failure), `reviewed-only` (only review PASS), `unproven` (nothing).

Sources and how much each is trusted:

- holdout proofs: the `# proves:` line (engine-read from the holdout stage's file) and the exit code (engine-observed).
  Trusted.
- preview proofs: `preview.json` is written inside a container that runs branch code, so it is untrusted. It can
  only add `reviewed-only`-grade information: a preview entry counts toward `proven` only if the whole preview run
  exited 0 (engine-observed), and it is marked `"self_reported": true`. `require_proof` ignores self-reported proofs
  unless the operator sets `preview_counts: true`.
- review proofs: `acceptance.verdicts()` on `review-code.md`, as today.

**Rule (opt-in):** `assurance.trace.require_proof: true` makes any criterion that is not `proven` an always-stop
reason in `job` (next to the tier 2 always-stop of RM-013): the job stops for the operator with the list. It never
turns a stop into a merge. Default is report only.

**Evidence:** `write_evidence()` in `job` adds entries `holdouts`, `preview`, `scans`, `mutation` and `trace`, each
with `commit` and the sha256 of its record file, so `factory evidence verify` covers them.

### 5.6 Configuration

One new block in the project's `config.json` (private factory home), validated by `proc.assurance_problem(block)`
in the style of `proc.risk_tiers_problem`. An invalid block stops the gate with exit 2 and `factory run` refuses to
start, so a typo cannot turn a check off.

```json
"assurance": {
  "mutation": {"min_score": 0.6, "max_mutants": 20, "extensions": [".py", ".ts"], "exclude": ["*test*"]},
  "preview":  {"ready_seconds": 120, "image": null},
  "scans":    {"secrets": "block", "deps": {"block_at": "high"}, "sast": "report"},
  "trace":    {"require_proof": false, "preview_counts": false}
}
```

A missing key or `null` sub-block is off. Any other present value of a sub-block that is not a valid object fails
validation (it does not silently mean off). `holdouts` stays a top-level key (RM-070) for compatibility.

### 5.7 Control flow

```
gate(job):
  protected_changes ─ clean_checkout ─ setup.sh ─ checks.sh (retry once)
     │ fail → FAIL
  holdouts (if on): hash check → one container per H-<n>.sh (or holdouts.sh)
     │ any fail / hash mismatch / missing → FAIL
  preview (if on): copy → services + dev server + preview.sh on a private network
     │ exit != 0 / not ready in time → FAIL
  scans (if on): base scan (cached) + candidate scan → new findings vs policy
     │ blocking finding / tool error / unparseable output → FAIL
  mutation (if on): touched lines → select → one copy + container per mutant
     │ score < min_score / error → FAIL
  write checks.md (one Summary line per step) + per-step records
  finally: delete gate/work, gate/mutant, gate/preview, gate caches
job sync/advance (after reviews):
  trace.json → (require_proof and not all proven) → always-stop
  write_evidence + post_evidence (counts only, see 6.3)
```

### 5.8 Failure modes

Every case below ends in FAIL (or exit 2 with no verdict for a stop), never in a silent pass.

| Failure | Result |
|---|---|
| `assurance` block invalid | gate exit 2, `factory run` refuses |
| `mutation.sh`/`preview.sh`/`semgrep/` configured but missing | FAIL with the missing name |
| Mutant file path resolves outside the copy, or is a link | that mutant is recorded `refused`; any refused mutant fails the step |
| Diff cannot be read, or `git show` fails | FAIL ("could not read touched lines") |
| Every selected mutant times out | they count as killed (standard); `mutation.md` flags "all timeouts" so the operator sees a likely broken `mutation.sh` |
| Dev server never answers within `ready_seconds` | FAIL (`preview.sh` exits non-zero; the gate also fails on its own timeout) |
| Preview output over the size cap or a link | not collected; the verdict still uses the exit code; trace gets no preview proofs |
| Scanner exits non-zero for a tool error, or its JSON does not parse | FAIL ("scan could not be read"), not "no findings" |
| osv database missing or older than `scans.db_max_age_days` (default 7) | FAIL with "refresh the scan database" |
| Base scan fails | FAIL: without a base, every finding would be new or none would be; neither is safe |
| `holdouts.sh` hash differs | FAIL |
| Stop file during any step | exit 2, no verdict, job stays in its stage (as today) |
| Step runs past its budget | that run counts as exit 124; the step fails (mutants: killed) |
| `trace.json` cannot be written | always-stop when `require_proof` is on; otherwise the bundle records `trace: null` |

## 6. Security and trust boundaries

### 6.1 Who holds what

| Container | Holds | Runs |
|---|---|---|
| `control` | GitHub token, `$FACTORY_HOME` including `evidence.key` (outside `work/`), project config (`checks.sh`, `mutation.sh`, `preview.sh`, `semgrep/`) | `gate`, `mutate.py`, `trace.py`, all parsing; no project or branch code |
| `launcher` | Docker socket | Starts containers from fixed plans (`plan()`); refuses unknown roles and env values for script roles |
| `egress-model` | The model login | Injects it for agent stages only; `checks`, `preview`, `scan` roles are not on the model network |
| `egress-jobs` | No credentials | Registry allowlist; `preview` uses it only if the project's dev server needs it; `scan` gets no job network |
| Job containers (`checks`, `preview`, `scan`, dev server, services) | Nothing secret. No GitHub token, no model login, no evidence key | Branch code, project scripts, scanners |

### 6.2 Untrusted inputs

- **Branch code** runs in every check container. It can print anything, write anything under `/work` and `/out`, and
  detect it is under test. So: verdicts use only container exit codes observed by the engine; files from `/out` are
  collected by name with `proc.collect()` (no links, 1 MB cap) and parsed with strict schemas; nothing collected is
  executed or interpreted as a command.
- **Mutation gaming.** Branch code could detect a mutant (by hashing its own source) and fail on purpose, raising the
  score. This is an adversarial builder, not a lazy one; the mutation score is evidence against hollow tests, not
  proof against a hostile builder. The red-team pass (RM-089) and the holdouts cover that case. Stated in
  `mutation.md` and the PR comment.
- **Spec text** comes from an issue and drives the holdout stage. The holdout stage writes only `holdouts.sh` or
  `holdouts/` (collected by name). Its `# proves:` lines are checked against the spec's AC IDs; an unknown ID is
  ignored and listed.
- **Diff paths** are read by the engine from its own clone and checked against the copy before any write.
- **Scanner database** is fetched by `control` from the configured source and mounted read-only; a job container
  cannot change it.

### 6.3 Public disclosure

The PR evidence comment on a public repo gets counts only for scans (new findings per kind and severity), the
mutation score and survived-mutant count, the preview and holdout pass/fail, and the trace status per AC. Finding
details, holdout logs and preview artifacts stay in the job folder on the host. This matches RM-085's reason for
keeping scan details off public repos.

## 7. How the operator stays in control

- Every step is off until the operator turns it on in the project's private config. Turning a step on only adds
  ways to fail.
- Thresholds (`min_score`, `block_at`, `require_proof`) are the operator's. The factory never changes them, and no
  stage can reach the config folder. Each change is a policy revision named in events and bundles
  (`proc.record_policy`).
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
| 1 | Holdout output kept from the builder; hash binding (RM-070) | `factory/bin/gate`, `factory/bin/proc.py` (`ENGINE_RECORDS`), `factory/bin/job`, `reference/config.md`, `factory/test_holdouts.py` | Holdout logs live in `JOBS/<job>/holdouts/`, not in the round folder; the builder's `/job` copy has no holdout log; a changed `holdouts.sh` fails the gate; `checks.md` names failing check IDs only | `test_holdouts.py`: a builder `stage_folders()` copy after a failing holdout run holds no holdout output (fails before the change); editing `holdouts.sh` after collection gives `GATE: FAIL` |
| 2 | `mutate.py` pure functions (RM-090) | `factory/bin/mutate.py`, `factory/test_mutate.py` | `touched_lines`, `mutants`, `select`, `score` as in 5.1; same input, same selection; no mutant on an unchanged line or excluded path | `test_mutate.py`: fixed diffs and sources give exact mutant lists; selection is stable across runs; a test file is excluded |
| 3 | `assurance` config validation (RM-011) | `factory/bin/proc.py` (`assurance_problem`), `factory/bin/gate`, `factory/bin/run`, `reference/config.md`, `factory/test_assurance_config.py` | Invalid block stops the gate with exit 2 and `factory run` refuses; missing or `null` is off; wrong types fail | `test_assurance_config.py`: table of valid and invalid blocks; gate exit code 2 on an invalid one |
| 4 | Mutation step in the gate (RM-090) | `factory/bin/gate`, `factory/bin/proc.py`, `factory/test_mutation_gate.py`, `README.md` | Runs after holdouts; one copy and one `checks`-role run per mutant; `mutation.md`/`.json` written; FAIL below `min_score`; `NOT_APPLICABLE` passes; no git run in a copy; link or escaping path refused | `test_mutation_gate.py` with a stand-in project whose test is hollow (asserts nothing): `MUTATION: FAIL`; with a real assertion: `PASS` |
| 5 | Preview role and step (RM-090) | `factory/bin/launcher`, `factory/bin/proc.py`, `factory/bin/gate`, `factory/test_preview.py`, `deploy/README.md` | `preview` role on its own private network with the dev server on the clean copy; verdict from exit code; artifacts collected with caps; resources removed when it ends | `test_preview.py`: launcher `plan()` for `preview` has no model network, no host port, its own network; a stand-in `preview.sh` exiting 1 gives `GATE: FAIL` |
| 6 | Scan role, fixed commands, differential (RM-011) | `factory/bin/launcher`, `factory/bin/scan.py` (parse, fingerprint, diff), `factory/bin/gate`, `factory/test_scan.py` | Fixed commands only; no network; base scan cached by base SHA; only new findings block; parse error or tool error fails | `test_scan.py`: canned gitleaks/osv/semgrep JSON for base and candidate give the expected new set; malformed JSON gives FAIL |
| 7 | Scan database refresh (RM-011) | `factory/bin/factory` (`scan-db refresh`), `factory/bin/proc.py`, `deploy/README.md`, `factory/test_scan_db.py` | Refresh runs in `control` only; age check fails a stale database | `test_scan_db.py`: database older than the limit gives FAIL; refreshed one passes |
| 8 | Per-check holdouts with `# proves:` (RM-070) | `factory/bin/gate`, `.claude/agents/holdout.md`, `factory/bin/run`, `factory/test_holdouts.py` | `holdouts/H-<n>.sh` each in its own container; `proves` read from the file; single `holdouts.sh` still works | `test_holdouts.py`: two checks, one failing, give per-ID results; a branch printing a fake PASS line changes nothing |
| 9 | `trace.py` and the always-stop (RM-011) | `factory/bin/trace.py`, `factory/bin/job`, `factory/test_trace.py` | Matrix as 5.5; self-reported preview proofs do not satisfy `require_proof`; unproven AC with `require_proof` is an always-stop | `test_trace.py`: fixtures for each status; `job advance approve` refused with the stop reason |
| 10 | Evidence entries and PR comment counts (RM-091, RM-011) | `factory/bin/job` (`write_evidence`, `post_evidence`), `factory/test_evidence.py`, `reference/build-plan.md` | Bundle gets `holdouts`, `preview`, `scans`, `mutation`, `trace` entries with record hashes; `factory evidence verify` fails when a record file changes after signing; PR comment has counts, no finding details | `test_evidence.py`: altering `mutation.md` after signing makes verify report the entry; the comment text contains no finding path |

Order: 1 and 2 have no dependencies; 3 before 4, 5, 6, 9; 6 before 7; 8 before 9; 10 last. Each slice updates the
build plan status column and `CHANGELOG.md` `[Unreleased]` for its RM number.

## 9. Open questions for the operator

1. **Local-mode holdouts:** mark them `unseen: false` (this spec), or refuse `holdouts` unless `runner` is `docker`?
   Refusing is stricter but stops local-mode projects that use holdouts today.
2. **Mutation default threshold:** is 0.6 a reasonable starting `min_score`, or should the first runs be
   report-only (`min_score: 0`) to measure on real jobs before blocking?
3. **Mutation cost:** 20 mutants times a full `checks.sh` can take long on a large project. Require a project
   `mutation.sh` (a faster unit-test command) before mutation can be turned on?
4. **Scanner image:** build a pinned scanner image in `deploy/` (gitleaks, osv-scanner, semgrep at fixed versions
   and digests), or ask the operator to list an existing one on the central `images` list?
5. **semgrep licence and rules:** the semgrep CLI is LGPL; registry rules have their own terms. Ship only
   project-local rules, or allow a vendored public ruleset?
6. **osv database source:** fetched by `control` from the public OSV export (needs a host on `control`'s allowlist),
   or copied in by the operator?
7. **Preview port:** should the operator be able to open the live preview on the host for a supervised job (a
   published port, loosening isolation), or artifacts only (this spec)?
8. **`require_proof` default once measured:** after 20 measured jobs, should `require_proof` become the default for
   projects with holdouts on? That is a separate policy decision under rule 7.
