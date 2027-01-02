### Fixed

- `RM-014`: on Windows, `factory/bin/job` waits up to 2 seconds to replace a `job.json` another process holds open, instead of failing the stage change at once. A file that stays held still raises the error, and the old `job.json` is kept whole.
