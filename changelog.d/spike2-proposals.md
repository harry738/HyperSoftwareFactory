### Added

- `RM-025`: `factory/bin/autopilot_propose.py` `collect`, the first intake step of the roadmap autopilot. It reads trusted signals (issues by the operator or a trusted login, reviewer follow-ups, failed jobs, CI records, reverted or hot-fixed merges), logs each once in `autopilot/signals.jsonl`, and writes nothing when a read is incomplete. Nothing calls it yet.
