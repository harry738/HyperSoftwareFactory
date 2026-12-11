# usage.jsonl row contract

Contract: usage v1 (`RM-100`). Checked by `factory/test_contracts.py`, which reads the table below.

`work/<project>/jobs/<job>/usage.jsonl` holds one JSON object per line, one per headless agent stage that ended, written by `factory/bin/run`. Types and `hsf` are as in [events-v1.md](events-v1.md). A row has no keys beyond the table.

## Kind `usage`

| Field | Type | Required | Meaning |
|---|---|---|---|
| `agent` | string | yes | agent stage, such as `builder` or `reviewer-code` |
| `model` | string | yes | model it ran on |
| `mcp` | array | yes | MCP servers it was given |
| `round` | integer | yes | job round |
| `ok` | boolean | yes | whether the stage finished |
| `how` | string | yes | how the process ended |
| `class` | string | yes | why it ended: `ok`, `quota`, `transient`, `timeout`, `stall`, `failed`, ... (`RM-101`) |
| `cost_usd` | number | yes | API-equivalent cost; the stage's cap when it reported none |
| `estimated` | boolean | no | present and true when `cost_usd` is the cap |
| `why` | string | no | why a quota hold became `failed` |
| `retry_not_before` | string/null | no | UTC time, `YYYY-MM-DDTHH:MM:SSZ`, the CLI reported for the usage limit's reset when its result was the usage limit, else null; the row may end `transient` or `failed` after reclassification, and only a `quota` row holds; older rows lack it (`RM-088`) |
| `session` | string/null | yes | model session id, used to resume |
| `seconds` | integer | yes | wall time |
| `day` | string | yes | UTC day it ran, `YYYY-MM-DD` |
| `policy_id` | string | yes | config snapshot id |
| `hsf` | string | yes | build identity (`RM-108`) |
| `run` | string | yes | start time of the run that wrote it |
| `context_sha256` | string/null | yes | hash of the project context pack the stage was given, null when there is none (`RM-018`) |
| `agent_sha256` | string | yes | hash of the agent definition used |
| `at` | string | no | UTC time the stage ended, `YYYY-MM-DDTHH:MM:SSZ`; older rows lack it (`RM-088`) |
| `lab` | string | no | harness lab that ran the stage, such as `claude`; a row without it is claude's (`RM-088`) |
| `family` | string/null | no | model family of the lab, such as `anthropic`; older rows lack it (`RM-088`) |
| `contract` | string | no | harness result contract version; older rows lack it (`RM-088`) |
| `cli_version` | string/null | no | CLI version from the stream's init event, null when it gave none; older rows lack it (`RM-088`) |
| `cost_status` | string | no | `reported` when the CLI gave a cost, else `estimated`; older rows lack it (`RM-088`) |
