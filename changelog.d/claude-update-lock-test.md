### Fixed

- `RM-005`: `scripts/test_deploy_update_locks.py` waits for the first update's own docker version call before it counts calls, so a late one is no longer blamed on the second update and CI no longer goes red at random. `deploy/update.py` is unchanged.
