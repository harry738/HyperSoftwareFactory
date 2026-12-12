### Changed

- `RM-006`: before it decides the CI override, the gate waits for CI still running on the PR's exact head commit, reading it again about every minute up to `ci_override_wait_minutes` (default 45; 0, or anything not a finite number from 0 to 240, turns the wait off); a moved head, a failed or cancelled check, or the bound reached refuses the override with its reason in checks.md, and the stop file ends the wait with no verdict. `gh pr checks`' JSON is now read when it exits 8 (pending) or 1 (failed), so checks.md names the check (#481).
