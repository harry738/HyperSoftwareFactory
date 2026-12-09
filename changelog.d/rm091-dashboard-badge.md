### Added

- `RM-091`: the dashboard shows an `evidence` badge on each job card of a factory-home project, and the status (with the problem on a failure) in the job drawer. `scripts/factory-dashboard.py` serves it read-only at `/<slug>/evidence.json`: `pass` when `evidence.verify()` accepts the job's bundle and it was written for the job's current round, `fail` with the problem, or `missing`. The verify is cached per unchanged bundle, so the 2-second poll does not run `ssh-keygen` again.
