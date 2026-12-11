### Added

- `RM-088`: `harness.parse_event()` reads one line of the Claude stream (`init`, `turn`, `tool`, `result` or `other`, never raising), and `harness.result()` gives one attempt's `lab`, `family`, `model`, `contract`, `cli_version`, `cost_usd`, `cost_status` and `session`. `factory run`'s `watch()` reads the stream through `parse_event()`; each new `usage.jsonl` row gains `at`, `lab`, `family`, `contract`, `cli_version` and `cost_status`, and each reservation gains `lab`.

### Changed

- `RM-088`: a stage resumes only a session from its own lab: `last_session()` and the quota-cut resume skip rows from another lab (a row without `lab` is claude's).
