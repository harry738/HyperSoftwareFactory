### Added

- `RM-062`: post-merge watch, slice 2: an opt-in project config.json `deploy.health_url` (validated with the other profile blocks). Once base CI is green on a factory merge commit, `job watch` runs `factory/bin/health.py` on it once; an unhealthy deploy opens the same revert PR for the operator as red CI, never merged by the factory. Only a merge commit that is still the base's newest commit is probed, so a failing deploy is never blamed on an older merge, and the probe gets a 180 s overall limit (no answer counts as unhealthy). Without the setting nothing changes.
