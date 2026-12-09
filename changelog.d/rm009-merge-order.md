### Changed

- `RM-009`: merges follow the PR policy's rule order. `factory/bin/policy` writes `jobs/policy-order.json` (each open PR's first matched rule, or null), and `job queue` puts running jobs in `merging` first, by (rule, PR number); without that file the order is unchanged.
- `RM-009`: before each merge cycle syncs with the base, `job merge` asks GitHub for the PR's base and mergeability (again while it is `UNKNOWN`, up to 3 asks). A PR re-targeted at another base, or one GitHub calls `CONFLICTING`, goes to needs-human before any gate runs.
