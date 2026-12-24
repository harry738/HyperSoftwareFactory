### Fixed

- `RM-111`: `proc.finite_number` and `proc.whole_number` check config numbers and refuse bool, NaN, Infinity and strings; `_whole` uses them. The dashboard's `Content-Length`, `factory council-report --last`, `proc.port` and `proc.py stop-port` accept only ASCII digits, so a value such as `²` is refused instead of crashing. A test fails on any new `.isdigit()` without `.isascii()` in `factory/bin` or `scripts`.
