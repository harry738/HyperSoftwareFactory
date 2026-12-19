### Changed

- `RM-091`: `job` and `run` read a round's gate result and review stamp through `factory/bin/round_record.py`, so a `checks.md` or `merge-checks.md` header that repeats a key, or that does not read as text, now counts as `GATE: UNREADABLE` with no commit.

### Fixed

- `RM-091`: `run` stops a job whose `checks.md` names no commit before the reviewers start, instead of crashing.
