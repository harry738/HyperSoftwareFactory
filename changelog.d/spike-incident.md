### Added

- `RM-073`: the incident loop's rules as pure functions, `factory/bin/incident.py` (slice 1): the summary validator, alert normaliser, fingerprint, dedup table, severity and rollback rules (which can read only the source, its configured environment and the computed severity), the path matcher and the issue body. Nothing calls it yet; `factory/bin/intake` is unchanged.
