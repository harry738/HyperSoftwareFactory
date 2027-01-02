### Fixed

- `RM-009`: when the merge gate dies before it writes `merge-checks.md`, `job merge` says so and names `round-N/merge-gate-stderr.log`, which keeps the end of the gate's stderr, instead of pointing at a report that is missing or left from an earlier merge cycle. The traceback is not posted on the pull request, and nothing is merged, as before.
