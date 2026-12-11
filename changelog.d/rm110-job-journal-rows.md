### Added

- `RM-110`: when a job closes (merged, rejected or needs-human), `job` appends its Worked / Didn't work / Do better rows to `work/<project>/journal/rows.jsonl` under `rows.lock`, built by `kaizen.job_journal_rows` from the job's events and usage rows only. Appending is idempotent, and a journal that cannot be written gives one stderr warning while the stage change stands.
