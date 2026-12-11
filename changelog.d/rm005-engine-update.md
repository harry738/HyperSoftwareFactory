### Added

- `RM-005`: `python deploy/update.py [--wait <seconds>]` moves the docker-mode engine to the newest `main` in one step: it refuses a dirty tree, a branch other than `main`, a non-fast-forward or a stopped `control`; holds every project's `run.lock` inside `control` so runs in progress finish and none start, giving up after `--wait` seconds (default 3600) with nothing built; then fast-forwards, builds with `HSF_VERSION` and `HSF_REVISION`, recreates the services and checks `factory --version` reports the new commit.
