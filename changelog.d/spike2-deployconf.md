### Added

- `RM-062`: `factory/bin/deploy_config.py`, the check of a project's `watch` block (`required_checks`, `ci_minutes`) and of the central `deploy_limits.max_ci_minutes`, which a project's value may only tighten. Pure functions for `proc.py` to call later; nothing calls them yet, so no config is accepted or refused differently.
