### Added

- `RM-091`: `factory/bin/round_record.py`, one reader for a round's gate result and review stamp. It counts a `checks.md` header that repeats a key, or that does not read as text, as `GATE: UNREADABLE` with no commit, and only a line feed ends a line. Nothing calls it yet. `GLOSSARY.md` names the terms.
