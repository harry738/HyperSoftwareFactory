### Fixed

- `RM-099`: `factory bench import` classifies non-ASCII and renamed test paths correctly, so their changes reach the hidden test patch.
- `RM-099`: a bench hidden-test run on the host (import validation) points `HOME`, `USERPROFILE` (and `XDG_CONFIG_HOME`, `APPDATA`, `LOCALAPPDATA` when set) at an empty temp folder; the operator guide says what that host run does and does not isolate.
- `RM-099`: `factory bench setup` takes the project's bench lock; `factory bench compare` refuses a malformed `run.json` with a clean error; a smoke marker's run that is not a plain name is ignored.
