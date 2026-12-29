### Added

- `RM-002`: the `verify-human-hold` skill, a bounded exhaustive check that a job handed to a person is never merged before that person answers. It runs the real `job` and `run` code with stand-ins for GitHub, git and the agents.
