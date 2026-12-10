### Added

- `RM-088`: `harness.test_environment(lab)` returns read-only pass/warn/fail rows; for `claude` it checks the CLI is on PATH, its version is readable and `ANTHROPIC_API_KEY` is not set, and `factory check` shows these rows with a `status` key and a `warn` marker.
