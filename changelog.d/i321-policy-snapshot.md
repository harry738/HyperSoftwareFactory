### Fixed

- `RM-060`: record `policy-none` when a review round starts with no `policy.md` and drop prior verdicts if a `policy.md` appears on resume, and catch `OSError`/`PermissionError` on unreadable `policy.md` in `review` and `factory check` (#321).
