### Fixed

- `RM-063` (#324): `factory grade` uses GitHub `mergedAt` for eligibility, search bound, window, and `merged_at`; ignores cross-repo citations; requires `0 <= elapsed <= WINDOW` for fixes; and serializes read/query/append under `jobs/grade.lock`.
