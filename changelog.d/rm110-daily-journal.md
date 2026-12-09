### Added

- `RM-110`: `factory kaizen <project> --day [YYYY-MM-DD] --write` writes the daily engineering journal to `work/<project>/journal/YYYY-MM-DD.md` with the headings What Worked, What Didn't Work and What To Do Better Next Time. Each line names its job and issue; the file is built only from `events.jsonl`, usage, flake and job records, is the same bytes for the same inputs, and a re-run replaces only that day's file (#365).
