### Added

- `RM-099`: `factory bench import <project> --from <owner/repo> --suite <name>` builds a replay suite from a project's merged PRs (SWE-bench task format), keeping only changes whose own tests fail before and pass after, in `$FACTORY_HOME/projects/<project>/bench/`. The host validation run drops the operator's tokens and points `HOME` and `USERPROFILE` (and `XDG_CONFIG_HOME`, `APPDATA`, `LOCALAPPDATA` when set) at an empty temp folder.
