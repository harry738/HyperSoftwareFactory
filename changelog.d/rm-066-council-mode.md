### Changed

- `RM-066`: `job advance` enters the `council` stage only when the effective council mode is `shadow`: the central `council.mode` is `shadow` and the project does not set `council.mode` to `off` (`proc.council_mode`). A project `council` key alone no longer switches the stage on.
- `RM-066`: a job's `council` folder is an engine record (`proc.ENGINE_RECORDS`), so no stage's inputs contain it.
