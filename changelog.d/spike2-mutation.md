### Added

- `RM-090`: the engine's own mutants, as pure functions in `factory/bin/mutate.py`: `eligible()` picks the files, `mutants()` gives one mutant per occurrence of six textual operators on the touched lines, `apply()` puts one in the file, `select()` takes the same ones every time for a commit, and `score()` counts them. Nothing calls them yet: the gate still runs the project's `mutation` command. `factory/test_mutate.py` proves them.
