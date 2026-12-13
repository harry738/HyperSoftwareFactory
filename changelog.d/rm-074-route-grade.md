### Added

- `RM-074`: with `grades` in the central config, `route` records the builder (and optional holdout) for intake's `GRADE:`, bounded by risk (`high` is always `hard`, `medium` raises `easy` to `medium`, a missing or invalid grade is `hard`), writes version 2 `agents` and appends one `route` row to `jobs/events.jsonl` with the grade, its source and per-lab headroom (recorded, not used to choose; null for a lab whose ledger cannot be read). The row is built before `agents` are saved. `run` does not build with the recorded builder or holdout yet (slice 7c part 2). Without `grades`, `route` is unchanged.
- `RM-074`: `proc.labs_problem()` validates `grades` (exactly `easy`, `medium`, `hard`, each a served `builder` and optional `holdout` ref); a project may only name the same or a stronger model of the same lab, judged by a fixed claude order or the central lab's `ladder`, never the project's `model_ladder`.

### Changed

- `RM-074`: the intake agent writes a fifth header line, `GRADE: easy | medium | hard`, rating the build's size and difficulty, never its risk.
