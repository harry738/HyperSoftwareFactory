### Added

- `RM-062`: release records, slice 2 of the release design: `factory/bin/release` writes one record per commit that lands on the base branch, with a fixed table of state changes and a row in `releases.jsonl` for each. `release open <sha>` and `release status` are run by hand; nothing in the engine calls them yet, and `job watch` works as before.
