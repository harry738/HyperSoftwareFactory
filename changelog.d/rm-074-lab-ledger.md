### Added

- `RM-074`: `factory/bin/labs.py`, the central lab ledger as a library (multi-lab design slice 7a): `lab_reserve()` checks a lab's headroom (its down marker, its quota reading, and its `max_stages_5h`, `max_stages_7d` and `max_stages_per_job` across every project) and appends the reservation rows under one lock, `lab_use()`/`lab_release()` settle them, `mark_down()`/`down()`/`reset()` keep the lab-down marker and `counts()` reports the windows. Every doubtful case refuses. `run` does not use it yet.
