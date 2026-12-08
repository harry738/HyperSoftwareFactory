### Added

- `RM-111`: per-job property ledger, `factory/bin/ledger.py`. `jobs/<job>/properties.jsonl` records each check with a hash of the git objects it covers, and `status` reports each property as stale, unproven (must fail once), failing or fresh. Slice 1: nothing in a job writes it yet.
