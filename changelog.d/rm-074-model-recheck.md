### Fixed

- `factory run` checks a version 2 job's recorded agents again before the builder or holdout stage starts, so a hand-edited model the lab does not list stops the job instead of running (RM-074, #503).
  Behaviour change: a version 2 job that was routed while the home had a `labs` block, and whose `labs` block (and grades) was removed before its build, used to build on `main`; it now stops as `needs-human` with "agents.builder: lab claude is not in the central labs". Homes that never had a `labs` block are unaffected.
- The claude-only council seat refusals quote the seat's model ref, so control characters in it show escaped (RM-066, #492).
