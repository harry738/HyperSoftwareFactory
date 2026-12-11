### Added

- `RM-099`: with `bench.smoke_after_engine_change` on in a bench project's config, `factory loop` runs that suite's smoke list once after it restarts on a new engine and logs the verdict against the last smoke run; it never stops live work.
- `RM-099`: one bench run per bench project at a time (`bench/run.lock`); a smoke run that is partial, mostly errors or of another suite logs `not compared` and the reason instead of a verdict.
