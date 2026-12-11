### Added

- `RM-111`: `factory ratchet <project> incident` records an operator `work-loss` or `escape` as one journal row (its time is the operator's `--at`, never the clock), and `factory ratchet <project> link` appends the incident's guard, test and commit to `jobs/ratchet.jsonl`, clearing its ratchet gap. Both only append, refuse repeats, ambiguous or unsafe input, and write nothing on a refusal.
