### Added

- `RM-109`: `factory archive <project> rm <job> [<approval>] [--lost-work]` removes a job's `archive/` folder. Without an approval it previews each copy's verdict, the size and an RM-103 approval hash over every file and verdict; with it, it removes the folder under `archive.lock` only if nothing changed, and writes an `archive-rm` row to `events.jsonl`. A copy whose verdict is not `superseded` also needs `--lost-work`; an archive holding a link is refused.
