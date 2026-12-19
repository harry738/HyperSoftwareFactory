### Changed

- `RM-004`: `scripts/test.sh others` runs its test files in parallel, `FACTORY_TEST_JOBS` at a time (default half the CPUs, `1` for the old one-by-one run). The `*_docker.py` files still run one at a time. A failure starts no new file, and the failed file's output and the `test.sh: FAILED <file> (exit <rc>)` line still come last, so the gate and CI read the same pass or fail as before.
