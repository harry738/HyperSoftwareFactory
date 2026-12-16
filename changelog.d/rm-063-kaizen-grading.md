### Added

- `RM-063`: the weekly `factory kaizen` report reads `jobs/grading.jsonl` and adds a report-only "Post-merge grading" section (and a `grading` key in `--json`): graded merges, reverted and hot-fixed counts, broken down by verdict (first word of the merge decision) and by risk; one row per PR, unknown or unsafe values show as `unknown`. Without the file it says no grades yet. No allowance or merge behaviour changes.
