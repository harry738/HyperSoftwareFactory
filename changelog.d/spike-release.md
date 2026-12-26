### Added

- `RM-062`: release records, slice 2 of the release design: `factory/bin/release` writes one record per commit that lands on the base branch, with a fixed table of state changes and a row in `releases.jsonl` for each. `release open <sha>` and `release status` are run by hand; nothing in the engine calls them yet, and `job watch` works as before.
- `RM-062`: the revert pull request of a release, slice 6 of the release design: `open_revert` in `factory/bin/release` undoes a merge, squash or rebase merge in a temporary worktree and opens the pull request for a person. A revert that conflicts, or whose commits can't be confirmed, is recorded for a person to make instead. Not called by the engine yet.
