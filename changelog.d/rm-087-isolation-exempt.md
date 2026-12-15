### Fixed

- The isolation check no longer fails every job of a project that commits fake key fixtures: a token match in a checkout file is exempt, and reported as a note, only when the file is byte-identical to its blob at the job's base commit, as listed from the engine's own clone (RM-087).
- A failed isolation check prints every `FAIL` line, not only the last 10 lines, and a passed one keeps every note (RM-087).
