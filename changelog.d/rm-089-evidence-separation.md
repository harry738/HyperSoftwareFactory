### Added

- `run` stamps `SESSION: <id>` under `COMMIT:` in each review file, the session of that reviewer's latest finished run that round; a rerun replaces the stamp (RM-089).
- `proc.separation_result()`, the one copy of the `required` separation check, which `route`'s `separate()` now calls (RM-089).
- Each `review` entry of the evidence bundle records the reviewer's `lab`, `family` and `session` (RM-089).
- Under `shadow` or `required` separation with a `labs` block, the evidence bundle records one `separation` entry: the builder's family, the reviewers' and holdout's families, and whether `required` passes (RM-089).
