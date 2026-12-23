### Fixed

- `reuse.yml` pins its actions by commit SHA and installs `reuse` from a hashed lockfile (`.github/reuse-requirements.txt`), so the supply-chain pin check passes on `main` again (RM-005).
