# events.jsonl row contract

Contract: events v1 (`RM-100`). Checked by `factory/test_contracts.py`, which reads the tables below.

`work/<project>/jobs/events.jsonl` holds one JSON object per line, appended and never rewritten. A row's kind is its `type`; a row with no `type` is an `approval` row when it has an `approval` key, and a `stage` row otherwise. Types: `string`, `integer`, `number` (integer or decimal), `boolean`, `array`, `object`, `null`; `a/b` means either. `hsf` is the build identity (`RM-108`), `<version>+<commit>`; `policy_id` is the id of the config snapshot the writer decided with (`RM-102`). Times are UTC, `YYYY-MM-DDTHH:MM:SSZ`. A row has no keys beyond its table.

## Kind `stage`

A job moved stage or round (`factory/bin/job`, `log_event`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was written |
| `job` | string | yes | job id |
| `issue` | integer/null | yes | issue number |
| `from` | string/null | yes | stage before; null for a new job |
| `to` | string | yes | stage after |
| `round` | integer | yes | round after |
| `cost_usd` | number/null | yes | job cost so far |
| `minutes` | integer/null | yes | minutes since the job started |
| `risk` | string/null | yes | risk tier from intake |
| `always_stop` | array/null | yes | reasons the job always stops for a person |
| `gate` | string/null | yes | last gate result |
| `reviews` | object/null | yes | verdict per reviewer |
| `reviewed_head` | string/null | yes | head SHA the approval covers (`RM-003`); null when not approved or unreadable |
| `review_commits` | object/null | yes | commit each reviewer's verdict was stamped on, per reviewer (`RM-003`) |
| `why` | string/null | yes | reason for the move, such as the files changed since review |
| `pr` | integer/null | yes | PR number |
| `decision` | string/null | yes | first line of `decision.md` |
| `stopped_in` | string/null | yes | stage a stopped job stopped in |
| `ci_class` | string/null | yes | CI failure class, when CI moved it |
| `policy_id` | string | yes | config snapshot id |
| `hsf` | string | yes | build identity |

## Kind `approval`

An operator approval was checked (`factory/bin/proc.py`, `approved`), whether or not it matched (`RM-103`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was checked |
| `approval` | string | yes | action, such as `retry` or `fix` |
| `target` | string | yes | what the action is on |
| `hash` | string | yes | the hash given |
| `ok` | boolean | yes | whether it matched what is shown now |
| `hsf` | string | yes | build identity |

## Kind `archive-rm`

The operator removed a job's archive with `factory archive <project> rm <job> <approval>` (`factory/bin/archive.py`, `RM-109`). Written after the delete, under `events.lock`; a refusal writes none.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was written |
| `job` | string | yes | job id |
| `issue` | integer/null | yes | issue number from `job.json`, null when unreadable |
| `type` | string | yes | `archive-rm` |
| `result` | string | yes | `removed`, or `failed` when `archive/` is still there |
| `path` | string | yes | the `archive/` folder |
| `bytes` | integer | yes | total size of the files shown and approved |
| `verdicts` | object | yes | each copy (`.` or `previous/<stamp>`) to its manifest's verdict, null when missing |
| `hash` | string | yes | the approval hash given |
| `policy_id` | string/null | yes | config snapshot id |
| `hsf` | string | yes | build identity |

## Kind `cleanup`

A merged job's working copy was refused or failed to delete (`factory/bin/cleanup.py`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was written |
| `job` | string/null | yes | job id |
| `issue` | integer/null | yes | issue number |
| `type` | string | yes | `cleanup` |
| `result` | string | yes | what happened |
| `path` | string | yes | the path concerned |
| `why` | string | yes | reason |
| `policy_id` | string/null | yes | config snapshot id |
| `hsf` | string | yes | build identity |

## Kind `disposition`

Where a rejected job's work went, written after its archive and before any GitHub call (`factory/bin/job`, `RM-109`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was written |
| `job` | string | yes | job id |
| `issue` | integer/null | yes | issue number |
| `pr` | integer/null | yes | PR number, null for a job with no PR |
| `type` | string | yes | `disposition` |
| `disposition` | string | yes | `ported`, `harvested` or `archived` |
| `sha` | string | yes | full commit that carries the work; the archive's `head_sha` for `archived` |
| `by` | string | yes | operator's login, or `factory` for the automatic row of a job with no PR |
| `why` | string | yes | first 500 characters of the rejection reason |
| `policy_id` | string | yes | config snapshot id |
| `hsf` | string | yes | build identity |

## Kind `pr-policy`

A PR policy rule acted or was refused (`factory/bin/policy`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was written |
| `type` | string | yes | `pr-policy` |
| `pr` | integer | yes | PR number |
| `rule` | string | yes | rule name |
| `action` | string | yes | what the rule does |
| `outcome` | string | yes | `done`, `refused` or `failed` |
| `why` | string | yes | reason or output |
| `policy_id` | string | yes | config snapshot id |
| `hsf` | string | yes | build identity |

## Kind `mcp`

An MCP server offered new tools, or a stage's grant changed (`factory/bin/run`, `RM-105`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was written |
| `job` | string | yes | job id |
| `issue` | integer/null | yes | issue number |
| `type` | string | yes | `mcp` |
| `stage` | string | yes | agent stage |
| `mcp` | string | yes | server name |
| `quarantined` | array | yes | tools held until listed |
| `new` | array | no | tools seen for the first time |
| `allowed` | array | no | allow rules granted to the stage |
| `policy_id` | string | yes | config snapshot id |
| `hsf` | string | yes | build identity |

## Kind `acceptance`

A reviewer's answers to the spec's acceptance criteria (`factory/bin/run`, `RM-010`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was written |
| `job` | string | yes | job id |
| `issue` | integer/null | yes | issue number |
| `type` | string | yes | `acceptance` |
| `round` | integer | yes | round reviewed |
| `reviewer` | string | yes | reviewer name |
| `commit` | string | yes | commit the verdict is for |
| `verdicts` | object | yes | verdict per AC ID |
| `missing` | array | yes | AC IDs not answered |
| `policy_id` | string | yes | config snapshot id |
| `hsf` | string | yes | build identity |

## Kind `pr-max-open`

A new job was held because open factory PRs reached `pr.max_open` or GitHub could not be read (`factory/bin/capacity.py`, `RM-015`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was written |
| `job` | string/null | yes | job id (null before job creation) |
| `issue` | integer/null | yes | issue number |
| `type` | string | yes | `pr-max-open` |
| `why` | string | yes | reason new job was held |
| `policy_id` | string/null | yes | config snapshot id |
| `hsf` | string | yes | build identity |

## Kind `claim-reclaimed`

An expired or dead-owner job claim was taken over by another run (`factory/bin/claim.py`, `RM-014`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was reclaimed |
| `job` | string | yes | job id |
| `type` | string | yes | `claim-reclaimed` |
| `expired_owner` | string | yes | previous claim owner |
| `expired_at` | number | yes | previous claim expiry epoch seconds |
| `owner` | string | yes | new claim owner |
| `reason` | string | yes | `owner process gone` or `lease expired` |
| `policy_id` | string/null | yes | config snapshot id |
| `hsf` | string | yes | build identity |

## Kind `claim-recovered`

A run startup dropped an expired claim left by a dead run (`factory/bin/claim.py`, `RM-014`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was recovered |
| `job` | string | yes | job id |
| `type` | string | yes | `claim-recovered` |
| `stage` | string/null | yes | job stage at recovery |
| `expired_owner` | string | yes | previous claim owner |
| `expired_at` | number | yes | previous claim expiry epoch seconds |
| `owner` | string | yes | recovering run owner |

## Kind `post-merge-red`

Base CI failed after a factory merge and a revert PR was opened or refused (`factory/bin/job`, `RM-062`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was written |
| `job` | string | yes | job id |
| `issue` | integer/null | yes | issue number |
| `pr` | integer | yes | merged PR number |
| `type` | string | yes | `post-merge-red` |
| `merge_sha` | string | yes | merge commit on base |
| `red` | array | yes | failing check names |
| `revert_pr` | string/null | yes | revert PR URL, or null if refused |
| `policy_id` | string | yes | config snapshot id |
| `hsf` | string | yes | build identity |
