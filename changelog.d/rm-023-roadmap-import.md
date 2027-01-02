### Added

- `RM-023`: `factory roadmap <project> import <markdown file>` writes a project's first `roadmap.json` from the `## Feature register` table, once, through the edit commands' lock, `check` and edit log; it skips rows that have no RM number yet and refuses when `roadmap.json` exists.
