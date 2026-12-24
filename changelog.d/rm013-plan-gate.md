### Added

- `RM-013`: an optional plan gate. With `plan_gate` set in a project's `config.json` (`"high"`, `"medium"`, or any other value for every job), a job stops after its spec until a person approves that exact spec with the new `job plan <job> [<approval>]`; `job advance` refuses the build otherwise. Off by default.
