### Added

- `RM-112`: `factory roadmap <project> add`, `set`, `pin`, `unpin`, `block`, `unblock`, `close`, `reopen` and `evidence` edit `roadmap.json`. Each edit holds `roadmap.lock`, runs `check` on the result before it writes, refuses a superseded close with no reason, and appends one line to `roadmap.edits.jsonl`; a refusal exits 1 with nothing written.
