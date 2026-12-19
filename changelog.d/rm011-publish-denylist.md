### Added

- `RM-011`: a publish denylist. When `$FACTORY_HOME/denylist.txt` exists, every PR and issue create, comment, edit or review and every `gh api` write the factory makes is refused before `gh` runs if its text holds a listed term (any case). The error and the `publish-guard.jsonl` row name the term's line and length, never the term. Without the file nothing is checked, and one warning row is logged. See `reference/config.md`.
