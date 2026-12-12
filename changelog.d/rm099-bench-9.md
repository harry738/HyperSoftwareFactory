### Added

- `RM-099`: bench can score a branch in a fresh checkout and calibrate a task by scoring the original fix the same way first (an environment that does not pass the fix is an error); in docker mode the checkout has its own git objects and host git runs in it only before any container has seen it. The task replay uses it from the next layer.
