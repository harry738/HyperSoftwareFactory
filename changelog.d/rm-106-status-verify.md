### Added

- `RM-106`: `factory status <project> <issue>` gains `evidence_check`, the result of the evidence-bundle verify that `factory evidence verify` and the dashboard badge use: `{"status": "verified" | "failed" | "absent", "reason"}`. An error while verifying is `failed`, never `verified`; a bundle from an earlier round is `absent` (slice 2).
