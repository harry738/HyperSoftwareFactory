### Added

- `RM-073`: the incident loop's files, `factory/bin/incidents.py` (slices 2 and 5): the `incidents` config block (a project may only tighten the central one), `drop` into an inbox no job container can mount, `ingest` under the run lock, `incidents.json`, the dedup table, the daily and open caps, and filing one GitHub issue per new fault. The summariser, its isolation check and `gh` are functions the caller passes in. Nothing calls it yet, and it is off until both config files turn it on.
