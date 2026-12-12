### Changed

- `RM-006`: when the gate's checks.sh fails only in test files the branch does not change, and every required CI check on the PR's exact head commit concluded success, the gate passes and records `LOCAL_FAIL_OVERRIDDEN_BY_CI` (failing files, CI run ids) in checks.md and the evidence bundle's gate entry; an unnamed or touched failing file, pending, red, cancelled or missing CI, a moved head or failed holdouts refuse it (#472).
- `RM-006`: test `git()` helpers that run git in temp repos now show git's stderr when a call fails.
