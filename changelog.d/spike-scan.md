### Added

- `RM-011`: `factory/bin/scan.py` reads the exit codes and JSON reports of gitleaks, osv-scanner and semgrep and finds what is new in a candidate against its base (assurance design slice 6a): a fingerprint per finding, a multiset difference, secrets added anywhere in the commit range, and a policy per kind (`block`, `block_at`, `report`, `off`). An unknown exit code, a report that is not strict JSON, a missing base result or a severity it does not know never reads as clean. Nothing calls it yet: the scanner container and the gate step are later slices.
