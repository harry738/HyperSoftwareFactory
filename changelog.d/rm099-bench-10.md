### Added

- `RM-099`: bench replays one task through the engine's run script while holding the engine's run lock, refuses to start a task without the docker runner, sets aside what an earlier attempt left, and records outcome, stage minutes and cost; an engine run that stops before any job is an `error` row. Its end-to-end tests arrive with `bench run` (stack 12).
