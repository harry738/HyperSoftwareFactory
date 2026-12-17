### Added

- `RM-099`: `factory bench import` writes two optional fields on each task row: `title` (the linked issue's title, else the PR's) and `tags` (an empty list the operator may edit before freezing); the job never sees them, and rows without them load and run unchanged.
