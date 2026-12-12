### Changed

- The builder runs only the test files that cover what it changed; the gate and CI run the full suite. This repo's example `checks.sh` runs `scripts/touched_tests.py` when `FACTORY_GATE` is not set, so the builder's checks command and its Stop hook stay narrow, and the template `checks.sh` says to do the same (RM-033, #473).
- A builder that hits the stage time limit after writing `STATUS: READY` in build.md, with a clean tree and commits past the base, goes to the gate instead of to a person. A READY left in build.md from an earlier round or stop is cleared before each build, so it never counts (RM-033, #473).
- A stage that `job retry` put back and that stops again with the branch where it was says so in decision.md, and the next `job retry` preview says so too, so the operator can pick feedback, a new limit or a reject instead (RM-033, #473).
