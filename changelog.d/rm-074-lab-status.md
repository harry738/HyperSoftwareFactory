### Added

- `RM-074`: `quota-status.json` gains a `labs` key, one entry per lab other than claude that serves the project, with its own reading, its ledger counts against `max_stages_5h`/`max_stages_7d` and its down marker (null where a reading or the ledger cannot be read); without such a lab the file is unchanged. The dashboard's quota rows show a `quota <lab>` line for each, with `DOWN since <at>: <reason>` while marked down. `factory lab-reset <lab>` removes a lab's down marker (multi-lab design slice 7b).
