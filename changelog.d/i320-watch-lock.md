### Fixed

- `RM-062`: serialize each pending watch in `cmd_watch()` under a per-job `watch.lock` and reload job state after acquiring the lock so overlapping runs open at most one revert PR.
