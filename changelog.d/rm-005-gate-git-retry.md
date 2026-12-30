### Fixed

- `RM-005`: on Windows, the gate runs git again, up to five times in all, when git is refused an object file it has just written, such as while a virus scanner holds it, instead of stopping the job. A refusal that lasts and every other git error still stop the gate.
