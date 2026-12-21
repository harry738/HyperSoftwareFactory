### Changed

- `RM-005`: `deploy/update.py` also takes the `run.lock` of every project in the host's `FACTORY_HOME` (when it is set and exists) before it moves the checkout, within the same `--wait`, so a loop run on the host finishes first; and it takes a single-instance lock in the checkout's git directory, so a second update refuses at once naming the first one's PID. Every lock is released on every way out.
