### Added

- `RM-092`: `factory/bin/dagplan.py` checks a DAG plan (`plan.json`): node ids, one contract node first, at most one integrate node last, no cycles, a path grammar, and file ownership no two nodes share on a case-blind disk. Every reason names the node and the field. Nothing calls it yet.
