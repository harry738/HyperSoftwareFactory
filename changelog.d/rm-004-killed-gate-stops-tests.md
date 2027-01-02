### Fixed

- `RM-004`: on Linux and macOS, a SIGKILL of the process group that runs `scripts/test.sh` (how the gate stops a local `checks.sh`) now also kills every running test file and its process group. Before, the test kept running with no deadline. Tested in `scripts/test_test_timeout.py`.
