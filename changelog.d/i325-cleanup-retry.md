### Fixed

- `RM-083`: log a `failed` cleanup event when `git worktree prune` or `git branch -D` fails in `cleanup.sweep()`, and retry remaining worktree/branch cleanup on subsequent sweeps after the working copy is gone.
