### Added

- `RM-018`: `factory/bin/knowledge.py` reads a project's knowledge nodes from `knowledge/nodes/<ID>.md` in its config folder and refuses a store with a bad header, id, kind, status, role, path or link, naming every problem. Slice 1a: no stage reads it yet.
