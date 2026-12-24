### Fixed

- `RM-008`: a recorded red base is cleared only when every check on the newest commit has passed. A check that ended cancelled, stale, in a startup failure or waiting for an action used to clear it. `job line` now names that check and says to rerun it. Such a check still does not stop a line that was running.
