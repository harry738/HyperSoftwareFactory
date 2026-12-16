### Added

- `RM-106`: `factory status <project> <issue>` gains `evidence_check`, the result of the evidence-bundle verify that `factory evidence verify` and the dashboard badge use, re-hashing the proof files the bundle names as the badge does: `{"status": "verified" | "failed" | "absent", "reason"}`. An error while verifying is `failed`, never `verified`, and so is a changed or missing proof file; a bundle from an earlier round is `absent` (slice 2).
