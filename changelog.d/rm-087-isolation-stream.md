### Fixed

- `RM-087`: the isolation check's list of files exempt at the base commit now reads `git cat-file --batch` one object at a time, so it holds at most one blob of 1,000,000 bytes or less in memory instead of every candidate at once. Which files are exempt is unchanged.
