### Fixed

- `RM-014`: treat a claim with an overflowing integer `expires_at` as unreadable so the job stays held instead of crashing.
