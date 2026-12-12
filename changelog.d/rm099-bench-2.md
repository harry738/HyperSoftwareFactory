### Added

- `RM-099`: bench extracts a merged change's hidden test patch (non-ASCII test paths included), drops a change that is not both tests and code or whose fix edits test-harness files, and puts the hidden tests into a checkout of the base commit.
