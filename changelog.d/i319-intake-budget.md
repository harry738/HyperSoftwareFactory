### Fixed

- `RM-073` (#319): reserve and settle alert intake's summariser cap under `jobs/budget.lock` and `jobs/reservations.json` so overlapping `factory run` stages and intake cannot exceed `daily_budget_usd`.
