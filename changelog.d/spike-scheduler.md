### Added

- `RM-014`: `factory/bin/scheduler`, the durable scheduler's state in `work/.scheduler/`: one scheduler per factory home, `workers.json`, `pauses.json`, `backoff.json` and `events.jsonl`, and the operator's `status` and `resume [<project>]`. It refuses to start while the `stop` file is there or when a state file cannot be read, naming it. There is no dispatch loop yet, so it starts no jobs (slice 4b).
- `RM-014`, `RM-049`: the scheduler's host capacity check: a job's footprint is `containers_per_job` containers at the project's limits, and a job whose footprint does not fit the declared `host_cpus` and `host_memory_mb` beside the running ones is refused. The launcher's per-job container cap is not part of this change (slice 5a, scheduler half).
