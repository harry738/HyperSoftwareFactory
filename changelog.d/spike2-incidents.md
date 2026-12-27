### Added

- `RM-073`: the incident loop's files, `factory/bin/incidents.py` (slice 2): the `incidents` config block (a project may only tighten the central one), `drop` into an inbox no job container can mount, `ingest` under the run lock, and `incidents.json`. Nothing calls it yet, and it is off until both config files turn it on.
