### Added

- `RM-065`: the `learner` agent (`.claude/agents/learner.md`, `Read` and `Write` only) and `draft()` in `factory/bin/learnings`, which gives it one week's sources and the current learnings file in its own folder, `work/<project>/learner/<week>/`, outside the jobs. A draft that `validate_learnings` takes waits for the operator in `learnings/proposed.json`; one it refuses is a `learnings` row in `events.jsonl` with the reason, and the current file stays as it was. A draft may spend `learnings.budget_usd` (default 1), never more than a job's budget. The model is a function the caller gives: no command and no loop runs the learner yet.

### Changed

- `RM-065`: `validate_learnings` refuses an entry addressed to an agent that gets no learnings (`holdout`, `approver`, `council-seat`, `learner`), not only one to an agent that does not exist.
