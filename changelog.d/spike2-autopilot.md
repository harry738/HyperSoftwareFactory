### Added

- `RM-024`: `factory/bin/autopilot` holds the roadmap autopilot's configuration rules: an optional `autopilot` block in the project's `config.json`, off by default, that a central block caps and that needs the central `allowed: true`, the docker runner and a project daily budget before any mode but `off`. `autopilot check` prints the mode and caps, or the setting that is wrong. Nothing in the engine calls the script yet.
