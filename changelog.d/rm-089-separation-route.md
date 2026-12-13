### Added

- `RM-089`: `route` applies `separation` when a `labs` block is set. Under `required` it refuses (exit 1, nothing saved) a code reviewer or (with holdouts on) holdout of the builder's family or `unverified`, and adds a `redteam` reviewer from another family at every risk, refusing when no lab serves one. Under `shadow` it adds a `redteam` reviewer at medium and high risk and refuses nothing new. New `proc.pick_ref()`, `proc.effective_separation()` and `proc.separate()`. `off`, or no `labs` block, saves today's agents.
