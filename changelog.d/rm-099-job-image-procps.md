### Fixed

- `RM-099`: the job image installs `procps`, so project test suites that call `ps` (for example, to signal a process group) run the same way in the gate as in CI.
