### Changed

- `RM-006`: when the gate's checks.sh and its retry each fail in a different test file that the branch does not change, and every required and every GitHub Actions CI check on the PR's exact head commit concluded success, the gate passes and records `LOCAL_FAIL_OVERRIDDEN_BY_CI` (failing files, CI run ids) in checks.md and the evidence bundle's gate entry; an unnamed, repeated or touched failing file, a changed scripts/test.sh, pending, red, cancelled, skipped or missing CI, a moved head or failed holdouts refuse it. scripts/test.sh now ends a failed run with `test.sh: FAILED <file>` (#472).
- `RM-006`: test `git()` helpers that run git in temp repos now show git's stderr when a call fails.
