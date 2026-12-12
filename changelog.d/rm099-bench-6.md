### Added

- `RM-099`: bench gains `reset_project`, which makes the bench origin and the engine's clone anew from only a task's base commit, so no later commit, fix or hidden test reaches a job's checkout or git objects, and keeps earlier job branches as a bundle (used by `bench run`, later in the stack).
