### Fixed

- `RM-004`: `scripts/test_test_timeout.py` no longer fails at random with "the stand-in's children never ran". Its stand-in children now append to their tick files, so a kill in the middle of a write cannot leave an empty file.
