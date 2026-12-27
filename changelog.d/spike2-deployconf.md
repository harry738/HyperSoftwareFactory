### Added

- `RM-062`: `factory/bin/deploy_config.py`, the check of a project's `watch` block (`required_checks`, `ci_minutes`) and of the central `deploy_limits.max_ci_minutes`, which a project's value may only tighten. Pure functions for `proc.py` to call later; nothing calls them yet, so no config is accepted or refused differently.
- `RM-071`: the same for the `deploy` block: staging and then at most a canary, on names that the central `deploy_environments` lists for the project and that do not look like production; a deploy workflow, `.github/actions/*` and deploy scripts that `protected_paths` covers; and numbers inside the central `deploy_limits`. `enabled: true` is refused until the rehearsed rollback is built. Today's `deploy.health_url` stays valid.
