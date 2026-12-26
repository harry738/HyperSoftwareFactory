### Added

- `RM-021`: `factory/bin/autonomy.py` computes the autonomy level a project has earned (L1, L2 and the first half of L3) from its own logs, with the count and the jobs behind each criterion. A project counts only with `"autonomy": {"counts": true}` in its `config.json`; a line that does not parse makes the level L0 and is named. Report only: nothing calls it, it writes nothing, and no merge behaviour changes.
