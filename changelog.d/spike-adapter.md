### Added

- `RM-016` (slice 10): `factory/bin/adapter_github.py`, the `github-actions` deploy adapter, part 1. `deploy` dispatches the project's own workflow with `gh`, and `status` finds that run by its release id: `pending` until the run is listed, `failure` for every conclusion but `success`, and an `AdapterError` for two runs with one id, a `gh` call over 60 seconds or an answer it cannot read. Nothing calls it yet.
