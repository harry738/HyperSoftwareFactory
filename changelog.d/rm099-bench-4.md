### Added

- `RM-099`: each bench run writes `summary.md` (resolve rate, errors apart, median and p90 minutes, gate minutes, rounds, cost per resolved task, escalation rate), and `factory bench compare <project> <run-a> <run-b>` prints both with a `better`, `worse` or `no clear change` verdict: worse on a drop of 2 resolved tasks (1 on smoke runs) or a 25% rise in median minutes or cost per resolved task.
