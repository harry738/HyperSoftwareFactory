### Added

- `RM-088`: `proc.labs_problem()` also checks the lab modes, tighten-only and even without a `labs` block: `separation` must be `off`, `shadow` or `required` (a project may only raise it, and `required` needs a `code` reviewer in every `routing` tier), a central `council.mode` must be `off` or `shadow`, a project `council.mode` may only be `off`, and `overflow.mode` must be `off` until `RM-092`. Anything else refuses the run, naming the setting.
