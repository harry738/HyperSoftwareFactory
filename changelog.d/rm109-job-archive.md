### Added

- `RM-109`: add `factory/bin/archive.py` (`archive_unmerged`) and hook it into `remove_worktree()` in `factory/bin/job` so unmerged commits and dirty worktree changes are atomically saved as a git bundle, patch, and `manifest.json` under `<job_dir>/archive/` before removal.
