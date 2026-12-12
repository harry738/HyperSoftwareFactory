### Added

- `RM-099`: `factory bench run <project> <suite> [--tasks id,...] [--smoke] [--draft] [--resume <run-id>]` replays a suite's tasks, appends one row per task to `results.jsonl`, writes `summary.md`, stops at the bench project's daily cap, holds `bench/run.lock`, and on a stop after paid tasks names the `--resume` command.
