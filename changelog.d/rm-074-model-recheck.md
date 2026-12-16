### Fixed

- `factory run` checks a version 2 job's recorded agents again before the builder or holdout stage starts, so a hand-edited model the lab does not list stops the job instead of running (RM-074, #503).
- The claude-only council seat refusals quote the seat's model ref, so control characters in it show escaped (RM-066, #492).
