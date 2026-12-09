### Added

- `RM-004`: `factory/test_gate_cancel_docker.py` proves a stopped or timed-out gate in docker mode kills its checks container through the launcher (`docker kill`, then `docker rm -f`), writes no verdict, and removes its clean checkout and setup cache.
