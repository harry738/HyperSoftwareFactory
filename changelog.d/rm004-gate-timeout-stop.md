### Changed

- `RM-004`: a gate whose only failure is `checks.sh` stopped at `stage_timeout_minutes` writes a `TIMEOUT:` header line in `checks.md`, and the job stops at needs-human, stopped in `gate`, instead of starting a build round; `job retry` runs the gate again at the same round.
