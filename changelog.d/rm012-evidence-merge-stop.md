### Added

- `RM-012`: with the new config key `evidence_gate` on (`proc.evidence_gate_on()`: any value but a missing key, null or false, so a typo tightens), `always_stop` holds the merge unless `evidence-bundle.json` verifies and is this round's bundle for the reviewed head, with a gate entry that passed that head. A missing, tampered, stale-round or wrong-commit bundle sends the job to needs-human; nothing is merged. Off by default.

### Changed

- `RM-012`: review -> approve writes and posts the round's evidence bundle before it computes `always_stop`, so the stop reads this round's bundle and not the build -> gate one.
