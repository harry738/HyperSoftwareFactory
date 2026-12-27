### Added

- `RM-088`: `labs.separation_problem()` says before a run starts whether `separation: required` could be met, naming the missing piece: no `labs` or `grades` block, or a tier, surface or grade whose code reviewer, red-team reviewer or holdout author would be of the builder's family. It asks `route`'s own rule, and refuses a family name that is not in lowercase, because `Anthropic` would pass as another family than `anthropic`. Nothing calls it yet, and no other lab is switched on.
