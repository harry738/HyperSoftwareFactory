### Added

- `RM-090`: the gate gives the mutation command the lines the job touched: `factory/bin/mutate.py` `touched_lines()` reads them from the diff against the base, the gate writes them to `round-N/checks-mutation-lines.json` and sets `FACTORY_MUTATION_LINES` to its path, and `checks.md` gets `MUTATION_LINES` and `MUTATION_LINES_SHA256` lines.
