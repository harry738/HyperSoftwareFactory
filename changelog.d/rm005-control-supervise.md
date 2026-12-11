### Added

- `RM-005`: `factory supervise` starts one `factory loop` per project in `FACTORY_LOOP_PROJECTS` (every `FACTORY_LOOP_EVERY` seconds, default 600), appends each loop's output to `work/<project>/loop.log`, restarts a loop that exits non-zero with a doubling wait capped at 900 seconds, gives up after 5 unclean exits in a row, honours the stop file and idles when no project is listed.

### Changed

- `RM-005`: `control` in `deploy/compose.yaml` runs `factory supervise` instead of `sleep infinity`, and passes `FACTORY_LOOP_PROJECTS` and `FACTORY_LOOP_EVERY` through from `deploy/.env`; listed projects' loops start again whenever `control` starts.
