### Added

- `RM-110`: design note `reference/design/rm110-111-journal-ratchet.md` fixing the engineering journal row schema (`journal/rows.jsonl`, a structured companion to the daily journal file) and its writer.
- `RM-111`: the same note fixes the per-job property ledger (`properties.jsonl`, exact coverage hash, stale, missing and must-fail-once rules), the advisory-then-deterministic stale/missing-check gate, the prove-it record, and the `factory kaizen` unguarded-escape flag with its `jobs/ratchet.jsonl` link record.
