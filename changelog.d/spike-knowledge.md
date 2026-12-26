### Added

- `RM-018`: `factory/bin/knowledge.py` reads a project's knowledge nodes from `knowledge/nodes/<ID>.md` in its config folder, with the limits in `knowledge/knowledge.json`, and refuses a store with any problem, naming every one: a bad header, id, kind, status, role, path or link, a node or store over its limit, an unknown `knowledge.json` key or version, a `supersedes` cycle, or a superseded node still marked accepted (slices 1a and 1b). No stage reads it yet.
