### Added

- `RM-074`: `job sync` reads intake's `GRADE:` header into `intake.grade` (`easy`, `medium` or `hard`, else null).

### Changed

- `RM-074`: `job agents` validates its JSON through `proc.agents_problem()` and saves only a version 1 object (`reviewers` of bare Claude model names) or a version 2 object (`version`, `builder`, `holdout`, `reviewers`, `grade`, `grade_source`, every ref served by its lab). It now refuses input it used to store, such as JSON that does not parse or extra keys, exiting 1 with the field named and `job.json` unchanged.
