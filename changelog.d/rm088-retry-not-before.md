### Added

- `RM-088`: a usage-limit stop records `retry_not_before`, the reset time the CLI reported (a `|<epoch>` suffix or an ISO-8601 UTC time, at most 7 days ahead, else null): `harness.execute` returns it with the new `quota` exit class, `run` writes it on every usage row, and a later run does not restart that stage before it.
