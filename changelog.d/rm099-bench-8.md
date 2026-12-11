### Fixed

- `RM-099`: each bench task deletes the trusted package cache and its stamp, so a task's setup never reuses files built from an earlier task's newer base; a missing or broken bench origin or clone is made anew.
- `RM-099`: a loop smoke run that starts no task (engine busy, not docker) leaves the build unclaimed, so the next restart tries again.
- `RM-099`: bench scoring also puts back `pytest.toml`, `.pytest.toml`, `.pytest.ini` and `*.dist-info`/`*.egg-info` files, turns off pytest plugin autoload, and never writes a harness file through a link on the PR branch (unresolved instead).
- `RM-099`: bench import drops a change whose fix edits test-harness files outside the test globs (`fix changes test harness`).
- `RM-099`: hidden tests that print nothing or time out on the PR branch count as unresolved (`tests did not run`), not as an error; docker failing to start the scoring container is an error.
- `RM-099`: `bench run` refuses to start a task unless the factory's runner is `docker`, and docker scoring opens the checkout to the container's uid on Linux.
