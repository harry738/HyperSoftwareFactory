### Fixed

- `RM-074`: `factory/bin/labs.py` treats a ledger row whose `at` is `NaN` or `Infinity` as a garbage line that holds a slot, instead of one that holds none, and `lab_reserve()`/`lab_headroom()` refuse a lab whose `quota_5h_pct` or `quota_7d_pct` is not a finite number instead of raising `TypeError` or skipping the gate, and refuse a quota reading whose utilization is `NaN`, `Infinity` or `-Infinity` before its reset.
