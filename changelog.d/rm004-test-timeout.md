### Added

- `RM-004`: `scripts/test.sh` has an overall time limit, `FACTORY_TEST_TIMEOUT_MINUTES` (default 180, `0` for none): past it the running test file and its whole process tree are killed, a `test.sh: TIMEOUT` line names the limit and the file, and the script exits 124. A value that is not a whole number of minutes exits 2. Tested in `scripts/test_test_timeout.py`.
