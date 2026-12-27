### Added

- `RM-025`: `factory/bin/autopilot_propose.py` `collect`, the first intake step of the roadmap autopilot. It reads trusted signals (issues by the operator or a trusted login, reviewer follow-ups, failed jobs, CI records, reverted or hot-fixed merges), logs each once in `autopilot/signals.jsonl`, and writes nothing when a read is incomplete. Nothing calls it yet.
- `RM-025`: `propose` and the `roadmap-intake` agent. At most once a UTC day, one read-only model stage turns the signals into new items, cautious rewrites and superseded items, and the script drops every entry that breaks a rule. It changes no roadmap, and nothing calls it yet.
