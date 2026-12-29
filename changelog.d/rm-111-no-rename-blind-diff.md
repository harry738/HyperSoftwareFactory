### Added

- `RM-111`: `factory/test_no_rename_blind_diff.py` fails when a `git diff` or `git log` call in `factory/bin/`, `scripts/` or the workflows lists paths with `--name-only` or `--name-status` but no `--no-renames`; a reader that handles renames on purpose carries a `# rename-ok: <reason>` marker.
