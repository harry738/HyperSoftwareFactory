### Added

- `RM-007`: `pr.rules` actions `update` (brings a BEHIND trusted same-repo PR up to its base once per head commit, never a job's branch) and `merge` (runs `job merge` for a factory PR in merging, only when `unattended_merge` is the JSON true; refuses held and needs-human jobs).
