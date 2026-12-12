### Added

- `RM-099`: with `bench.smoke_after_engine_change` on in a bench project's config, `factory loop` runs that suite's smoke list once after it restarts on a new engine and logs the verdict against the last smoke run; it never stops live work, and a partial, mostly-error or other-suite run logs `not compared` and the reason.
- `RM-099`: the operator guide's Replay benchmark section; the build plan marks RM-099 in progress with the replay benchmark stand-in tested.
