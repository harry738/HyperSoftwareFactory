### Added

- `RM-111`: `scripts/check_pr_fragment.py` fails the CI `changes` job when a pull request changes code but adds no `changelog.d/` fragment, or when an added fragment cites an RM id (such as `RM-TBD`) that the build plan does not list.
