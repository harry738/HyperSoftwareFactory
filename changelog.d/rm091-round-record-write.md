### Changed

- `gate` writes the header of `checks.md` and `merge-checks.md`, and `run` writes a review's stamp, through `factory/bin/round_record.py`, the module that reads them (`RM-091`). The files it writes are the same. A header field that holds a line break, which would read as a header line of its own, is now refused: the gate stops with an error and writes no record.
