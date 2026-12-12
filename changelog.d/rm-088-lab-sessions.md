### Added

- `RM-088`: each lab's container route (`proc.LAB_ROUTES`) names its `home`, the config folder its CLI reads in the job container; `claude`'s is `/home/factory/.claude` (design slice 4b).
- `RM-088`: a non-Claude agent stage mounts its own session folder, `sessions/<lab>/<job>`, writable at its route's `home`, and never Claude's. The holdout stage gets a separate one, `holdout-<lab>-sessions/<job>`. Claude stages keep their folders, mount and arguments unchanged.
- `RM-088`: `proc.stage_folders()` takes a `lab` argument; for a lab other than `claude` it also makes that lab's two session folders, and it raises `ValueError` for a `lab` that is not a lab name before touching anything.

### Security

- `RM-088`: the launcher refuses a non-Claude stage whose route's `home` is missing, not a string, not a plain path under `/home/factory/` (a comma, a space or `..` included), or at or inside `/home/factory/.claude`.
