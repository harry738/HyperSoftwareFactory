### Fixed

- `scripts/test.sh` on Windows: the time limit now also stops a child that a test started while it was being killed. The limiter joins a kill-on-close job object, so no survivor keeps the caller's pipes open and hangs the run (RM-004).
