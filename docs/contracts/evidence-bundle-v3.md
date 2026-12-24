# evidence-bundle.json contract

Contract: evidence v3 (`RM-100`, bundle from `RM-091`). Checked by `factory/test_contracts.py`, which reads the tables below. The `v3` is the bundle's own `version` field.

- Path: `work/<project>/jobs/<job>/evidence-bundle.json`, one JSON object, rewritten whole (temp file, then replace) each time it is written.
- Writer: only `evidence.write`, called by `job` `write_evidence()`: after a push that opens or updates the PR (build to gate), and when a round reaches approve, before the merge stop reads it. `job` builds the entries; `evidence.write` adds `prev`, the digest and the signature.
- Readers: `evidence.verify` (via `job` `evidence_stop` under `evidence_gate`, `factory evidence verify`, `factory evidence deploy-check`, `factory status <project> <issue>`, and the dashboard badge).
- Serialisation: `json.dumps` with `indent=2`, UTF-8 (`ensure_ascii=False`), one trailing `\n`. Key order is not significant.
- Chain: an entry's hash is the sha256 of `json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)` in UTF-8, `prev` included. The first entry's `prev` is 64 zeros; each later one's is the hash of the entry before it. `digest` is the hash of the last entry.
- Signature: `ssh-keygen -Y sign` of the digest with `$FACTORY_HOME/evidence-signing-key` (ed25519), namespace and principal `hsf-evidence`; checked with `ssh-keygen -Y verify` against `$FACTORY_HOME/evidence.allowed_signers`.

Types are as in [events-v1.md](events-v1.md). A bundle and an entry have no keys beyond their tables. Every entry has the `entry` fields as well as its own kind's. Entries come in the order of the kinds below; a kind marked "zero or more" or "optional" may be absent.

## Kind `bundle`

The top-level object.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `version` | integer | yes | always `3` from the writer; `verify` also accepts `2` (HMAC-SHA256 with `evidence.key`, read-only, never written), which `evidence_stop` refuses |
| `entries` | array | yes | the chained entries, at least one |
| `digest` | string | yes | sha256 hex of the last entry |
| `signature` | string | yes | the armored `-----BEGIN SSH SIGNATURE-----` block of the digest, without its trailing newline |

## Kind `entry`

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | string | yes | one of the kinds below |
| `prev` | string | yes | sha256 hex of the entry before; 64 zeros for the first |

## Kind `commit`

Exactly one, first.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `job` | string | yes | job id |
| `issue` | integer | yes | issue number |
| `branch` | string | yes | job branch |
| `pr` | integer/null | yes | PR number; null before the PR is opened |
| `round` | integer | yes | the job's round when written |
| `commit` | string | yes | full SHA of the job branch head |
| `base` | string/null | yes | full SHA of the merge-base of `origin/<base_branch>` and `commit`, the base its reviews compared with (`RM-012`); null when git finds none. A bundle written before this field existed has none: only `factory evidence deploy-check` reads it, and refuses both |

## Kind `spec`

Exactly one.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `acceptance_criteria` | string/null | yes | body of spec.md's `## Acceptance criteria`; null when spec.md or the section is missing |

## Kind `gate`

Exactly one. Values come from the round's `checks.md` header; before the round's gate has run there is none, so `result` and `commit` are null and `required` is empty.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `round` | integer | yes | the job's round |
| `result` | string/null | yes | `GATE:` (`PASS`, `FAIL`, ...); `UNREADABLE` for a damaged header, with `commit` null |
| `commit` | string/null | yes | `COMMIT:`, the commit the gate checked |
| `required` | array | yes | sorted proof kinds this bundle carries (`holdouts`, `mutation`); `verify` needs exactly one entry of each, with `commit` equal to the `commit` entry's |
| `local_fail_overridden_by_ci` | object | no | `LOCAL_FAIL_OVERRIDDEN_BY_CI:` parsed: `commit`, `files`, `runs`, `checks` (#472); only on a gate PASS that CI overrode |

## Kind `review`

Zero or more, one per reviewer in the job's `reviews`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `reviewer` | string | yes | reviewer name, e.g. `code`, `redteam` |
| `verdict` | string | yes | the job's recorded verdict for it, e.g. `PASS`, `CHANGES`, `pending` |
| `commit` | string/null | yes | the review file's `COMMIT:` stamp, line 2, a full 40-character hash; null when there is none |
| `lab` | string/null | yes | lab of the latest usage row of that reviewer with `session` (`RM-089`) |
| `family` | string/null | yes | family of that row |
| `session` | string/null | yes | the review file's `SESSION:` stamp, line 3 |

## Kind `separation`

Optional: one under separation `shadow` or `required` with a central `labs` block (`RM-089`). A record only; nothing is refused on it.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `round` | integer | yes | the job's round |
| `mode` | string | yes | `shadow` or `required` |
| `builder` | object | yes | `ref` (string/null) and `family` of the builder |
| `reviewers` | array | yes | for `code` and `redteam`: `reviewer`, `families` (this round's usage rows) and `session` (the stamp) |
| `holdout` | object | no | with holdouts on: `ref` and `families` |
| `result` | string | yes | `pass` or `refuse`: what `proc.separation_result("required", ...)` gives |
| `reason` | string | yes | its reason |

## Kind `criteria`

Exactly one; `verify` fails a bundle without it.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `map` | object | yes | `acceptance.trace`: per `AC-n`, `criterion` and `reviews` (per reviewer, `verdict` and `proof`) |

## Kind `acceptance`

Exactly one.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `verdicts` | object | yes | per spec `AC-n`, the code review's `PASS`/`FAIL`, or null |
| `problems` | string | yes | `acceptance.verdict_problems`; `""` when every AC has a PASS |

## Kind `holdouts`

Optional: one when the project's holdouts are on and the round's gate has run (`RM-070`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `round` | integer | yes | the job's round |
| `commit` | string/null | yes | `COMMIT:` of `checks.md` |
| `result` | string/null | yes | `HOLDOUTS:` |
| `log_sha256` | string/null | yes | sha256 of `holdouts/round-<round>-holdouts.log`; null when there is none. With a folder, `verify` re-hashes it |

## Kind `mutation`

Optional: one when the project config has a `mutation` key and the round's gate has run.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `round` | integer | yes | the job's round |
| `commit` | string/null | yes | `COMMIT:` of `checks.md` |
| `result` | string/null | yes | `MUTATION:` |
| `score` | number/null | yes | the leading number of `result` |
| `min_score` | number/null | yes | config `mutation.min_score` |
| `lines_sha256` | string/null | yes | `MUTATION_LINES_SHA256:`, of `round-<round>/checks-mutation-lines.json`. With a folder, `verify` re-hashes it |

## Kind `properties`

Optional: one when the job has a `properties.jsonl` ledger (`RM-111`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `commit` | string | yes | the head SHA, as in the `commit` entry |
| `entries` | array/null | yes | `ledger.status` at that commit: per property `id`, `ac`, `command`, `covers`, `coverage_sha256`, `failed_once`, `passed_at`, `state`; null when the ledger cannot be read |

## Kind `usage`

Zero or more, one per row of the job's `usage.jsonl`, in file order.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `row` | object | yes | the row as written; see [usage-v1.md](usage-v1.md) |

## Kind `policy`

Zero or more, one per policy id seen in the job's usage rows, its events and the writer's own (`RM-102`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `policy_id` | string | yes | `<central>.<project>` config hash prefixes |
| `revisions` | array | yes | revision numbers in the policy log whose hashes the id names |

## Kind `policy-hash`

Exactly one, last (`RM-012`). Binds the bundle to the policy `job` enforced when it wrote it: `policy_snapshot()`, the effective `protected_paths`, `merge.mode`, `unattended_merge`, `evidence_gate`, central `runner`, `holdouts`, `mutation`, `property_ledger`, central and project `separation`, `sensitive_paths`, `risk_tiers`, the effective `labels.human_merge` (default `human-merge`), `base_branch`, `risk_paths`, `routing`, `sensitive_reviewers`, `surface_reviewers`, the effective `flaky_policy` (default `fail`) and the effective `ci_override_wait_minutes` (default 45). Required CI checks are GitHub's ruleset, not config, and `pr.rules` only starts `job merge`, which keeps its own checks; neither is hashed.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `sha256` | string | yes | sha256 hex of the policy's canonical JSON (sorted keys, no whitespace, UTF-8): `evidence.policy_hash` |
| `policy` | object | yes | the policy as hashed, so a refusal can name the keys that changed |

## What verify checks

- `version` is 2 or 3; `entries` is a non-empty list of objects with exactly one `criteria` entry whose `map` is an object.
- Each `prev` links, and `digest` is the last entry's hash; then the signature.
- For each `gate` entry with `required`: one entry of each named kind, bound to the `commit` entry's commit. Pass or fail of the proof is not checked.
- Only when given the job folder: the files `holdouts.log_sha256` and `mutation.lines_sha256` name are re-hashed. Every reader in the repo passes the folder: `evidence_stop`, `factory evidence verify`, `factory evidence deploy-check`, `factory status` and the dashboard badge. A caller of `evidence.verify` that does not pass it still checks the version, the criteria entry, the chain, the signature and the proofs; only the file re-hash is skipped.
- `verify` does not check entry fields beyond these; this contract is what the writer writes.
- `verify` does not read `policy-hash`. `evidence_stop` does: it refuses a bundle with no `policy-hash` entry or more than one, and one whose `sha256` is not the hash of the policy in force when the stop runs (at approve, and again in `job merge` before and after the CI wait). A bundle written before this entry existed has none and is refused, not grandfathered: bundles are per round and rewritten at each approve, so the next round's bundle carries it.
