### Changed

- `RM-003`: CI feedback for a build round names each failed check, the failing test file (from `scripts/test.sh`'s `test.sh: FAILED <file>` line) and the last 40 lines of its failed-step log, not only a link. When every failing test file is one the branch does not touch, `job pr-feedback` re-runs the failed jobs once per head (`gh run rerun <id> --failed`) instead of starting a round, and logs a `ci-rerun` row in `events.jsonl`; a second failure on the same head, a touched file or an unnamed one goes to build as before. It decides only once no check is pending; a failed summary gate that names no file follows the leg in its run; a re-run GitHub refuses is tried again next tick instead of starting a round.

### Fixed

- `RM-003`: `factory/test_launcher_docker.py` and `factory/test_services_docker.py` remove every container they started (named with the run's tag, or started by its launcher) when they fail as well as when they pass, including on SIGTERM.
