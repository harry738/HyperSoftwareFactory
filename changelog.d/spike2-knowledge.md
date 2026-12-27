### Added

- `RM-018`: `python factory/bin/knowledge.py check <project>` prints a project's knowledge state and every problem in its store, and exits 1 on any. `knowledge.readiness()` gives the same as a row for `factory check`, `knowledge.enabled()` refuses knowledge that is on while the central `runner` is not `docker`, and a limit in `knowledge.json`, or the default for one it leaves out, above the cap in the central `config.json` `knowledge` block is refused (slice 2). `factory check` and `factory run` do not call them yet.
