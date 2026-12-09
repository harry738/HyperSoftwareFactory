### Added

- `RM-111`: a new project config.json key, `property_ledger` (off by default), makes `always_stop` in `factory/bin/job` refuse approve -> merging and `job merge` while the job's property ledger has a stale, unproven or failing property, a spec AC id with no property row, or cannot be read. `factory/test_property_gate.py` proves it.
