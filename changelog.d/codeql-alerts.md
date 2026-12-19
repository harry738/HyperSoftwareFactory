### Fixed

- `deploy/verify.py` pins TLS 1.2 as the minimum for its proxy handshake check, the dashboard checks a job id without a backtracking regex, and the dashboard page tests read inline scripts with `html.parser`; clears the four open CodeQL alerts (RM-005).
