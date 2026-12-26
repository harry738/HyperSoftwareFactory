### Added

- `RM-100` (slice 5): the assurance-pack contract, version 1, in `factory/bin/packs.py`: checks for a pack's `pack.json`, a project's inputs and a judge's `result.json` that name the field they refuse, the folder digest an operator pins (`python factory/bin/packs.py digest <folder>`), and a pack copy that refuses links and special files and returns the digest of the copy. Nothing runs a pack yet, and no config key selects one.
