# journal rows.jsonl row contract

Contract: journal v1 (`RM-110`). Checked by `factory/test_contracts.py`, which reads the table below.

- Path: `work/<project>/journal/rows.jsonl`, one JSON object per line. It is append-only and written under `journal/rows.lock`.
- Writer: only `kaizen.append_journal_rows`, which `job` `save()` calls when a job's stage changes to merged, rejected or needs-human. The rows come from `kaizen.job_journal_rows`, which reads only the job's stage-change rows in `events.jsonl` and its `usage.jsonl`.
- Readers: none in the engine today. Next, `kaizen.ratchet_gaps` (`RM-111`).
- Dedupe key, as `_journal_key` builds it: (`job`, `heading`, `text`) for `worked` and `didnt_work` rows; (`job`, `do_better`, `kind`, `detail.class`) for `do_better` rows. A row whose key is already in the file is not written again.
- Serialisation: `json.dumps` with `sort_keys`, compact separators (`,` and `:`), UTF-8 (`ensure_ascii=False`), one `\n` per row.

Types are as in [events-v1.md](events-v1.md). A row has no keys beyond the table.

## Kind `journal-row`

| Field | Type | Required | Meaning |
|---|---|---|---|
| `v` | integer | yes | row format version, always `1` |
| `day` | string/null | yes | UTC day of the source row, `YYYY-MM-DD`; null when a usage row has no valid `day` |
| `at` | string/null | yes | `at` of the source event row; null on usage-derived rows (`stage-failed`, `repeat-class`) |
| `job` | string | yes | job id |
| `issue` | integer/null | yes | issue number; see the differences below |
| `closed_to` | string | yes | the job's latest stage, which made the rows: `merged`, `rejected`, `needs-human` |
| `heading` | string | yes | journal section: `worked`, `didnt_work`, `do_better` |
| `kind` | string | yes | what the row records: `merged`, `stage-failed`, `rejected`, `needs-human`, `repeat-class`, `multi-round`; reserved, no writer yet: `flaky-check`, `escape`, `work-loss` |
| `text` | string | yes | one line, at most 200 characters (`TEXT_MAX`) |
| `detail` | object | yes | numbers behind `text`: `rounds`, `minutes`, `cost_usd` for `merged`; `stage`, `round`, `class` for `didnt_work`; `class`, `count` for `repeat-class`; `rounds` for `multi-round` |
| `source` | string | yes | the file the row came from: `events`, `usage`; reserved, no writer yet: `flakes`, `operator` |
| `source_key` | object | yes | where in the source: `at` and `to` for `events` rows; `agent`, `round`, `run` and `line` (1-based) for a `stage-failed` row; `class` for a `repeat-class` row |
| `ref` | string | no | reserved for operator incident rows (design 5.5); no writer yet |

## Differences from design 5.1

- A usage `source_key` always has `line`, and `run` may be null. Design 5.1 has `line` only when the row has no `run`.
- A `repeat-class` row has source `usage` and `source_key` `{class}`. Design 5.1 does not define it.
- `issue` on `merged` and `didnt_work` rows is copied from the event row unchecked (`last.get("issue")`, `r.get("issue")`). Its integer/null type rests on the events contract, not on the writer.
