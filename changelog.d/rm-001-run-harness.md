### Changed

- `RM-001`: `factory/test_run.py`'s shared harness (stand-ins for `gh` and `claude`, the bare origin, the docker stand-in and the helpers) moved as is into `factory/run_harness.py`, which another test file can import for its own temp folder; `factory/test_run_harness.py` onboards a project on it. Same 110 tests in the same order, prefix and shards.
