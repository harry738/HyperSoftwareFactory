### Changed

- `RM-006`: every test's checked git call (clones, inits and setup in temp repos) now goes through one shared helper, `factory/testgit.py`, which raises with the command, exit code and git's stderr when git fails; `factory/test_testgit.py` fails if a checked git call bypasses it (#482).
