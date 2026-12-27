### Added

- `RM-065`: the `learner` agent (`.claude/agents/learner.md`, `Read` and `Write` only) and `draft()` in `factory/bin/learnings`, which gives it one week's sources and the current learnings file in its own folder, `work/<project>/learner/<week>/`, outside the jobs. A draft that `validate_learnings` takes waits for the operator in `learnings/proposed.json`; one it refuses is a `learnings` row in `events.jsonl` with the reason, and the current file stays as it was. A draft may spend `learnings.budget_usd` (default 1), never more than a job's budget. The model is a function the caller gives: no command and no loop runs the learner yet.
- `RM-065`: `factory/bin/learnings show`, `accept <sha256>`, `reject <sha256>` and `restore <rev>`. `show` prints the waiting draft as a diff against the project's `learnings.md` in the factory home. `accept` takes only the full hash of that draft, checks the draft, its sources and the current file again under `policy-revisions.lock`, and records the new file as a row of `policy-revisions.jsonl`; `reject` keeps the draft with the reason from stdin; `restore` gives back the exact bytes from before a revision, or removes the file when there was none. `factory config history` lists the rows, and `factory config rollback` still takes a `config.json` only.

### Changed

- `RM-065`: `validate_learnings` refuses an entry addressed to an agent that gets no learnings (`holdout`, `approver`, `council-seat`, `learner`), not only one to an agent that does not exist.
