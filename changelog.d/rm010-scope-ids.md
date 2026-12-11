### Added

- `RM-010`: explicit scope constraints. Items under an issue's `Out of scope` heading get stable IDs `OOS-1`, `OOS-2`, ...; the spec gate refuses a spec that does not carry each word for word, and the code review's PASS becomes CHANGES when it gives `VIOLATED` or no verdict for an OOS ID under `## Scope`. Issues without the heading are unaffected.
