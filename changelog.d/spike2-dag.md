### Added

- `RM-092`: `factory/bin/dagplan.py` checks a DAG plan (`plan.json`): node ids, one contract node first, at most one integrate node last, no cycles, a path grammar, and file ownership no two nodes share on a case-blind disk. Every reason names the node and the field. Nothing calls it yet.
- `RM-092`: the plan check refuses a protected file, marks folders that hold protected or sensitive paths, and needs every acceptance criterion of the parent issue in exactly one node. The central `config.json` keys `dag_enabled` (default off), `dag_max_nodes` (8) and `dag_budget_factor` (3) are read; a project may only lower the last two.
