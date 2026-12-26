### Added

- `RM-014`: `factory/bin/scheduler`, the durable scheduler's state in `work/.scheduler/`: one scheduler per factory home, `workers.json`, `pauses.json`, `backoff.json` and `events.jsonl`, and the operator's `status` and `resume [<project>]`. It refuses to start while the `stop` file is there or when a state file cannot be read, naming it. There is no dispatch loop yet, so it starts no jobs (slice 4b).
