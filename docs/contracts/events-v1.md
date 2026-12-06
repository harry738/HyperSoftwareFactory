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

## Kind `cleanup`

A merged job's working copy was refused or failed to delete (`factory/bin/cleanup.py`). Carries no `hsf` or `policy_id`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `at` | string | yes | when it was written |
| `job` | string/null | yes | job id |
| `issue` | integer/null | yes | issue number |
| `type` | string | yes | `cleanup` |
| `result` | string | yes | what happened |
| `path` | string | yes | the path concerned |
| `why` | string | yes | reason |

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
