### Changed

- `RM-066`: a central `council.mode` of `shadow` now needs valid `seats` (Claude-only bare model names, listed by `labs.claude.models` when there is a `labs` block), `max_jobs_per_day`, `daily_budget_usd`, `seat_budget_usd` and `decision_days`, or every run is refused naming the setting.
