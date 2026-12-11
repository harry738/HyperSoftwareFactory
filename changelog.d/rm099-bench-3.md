### Added

- `RM-099`: `factory bench setup` onboards a bench project from its suite with the offline `gh` (merge off, budgets capped at $15 a job and $100 a day), and `factory bench run` replays each task through `factory run`, scores the hidden tests on the PR branch, appends one row per task to `results.jsonl`, keeps each job branch as a bundle, stops at the daily cap, and continues with `--resume`.
