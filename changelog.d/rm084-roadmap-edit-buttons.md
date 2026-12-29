### Added

- `RM-084`: the dashboard's Roadmap view has PIN / UNPIN, BLOCK / UNBLOCK and CLOSE (done, or superseded with a reason) on each row; POST `/<slug>/roadmap/edit` previews the exact `factory roadmap <project> <command> <id>`, binds its approval to `roadmap.json`'s bytes and the command, ID and reason, and on approval runs that command, which logs origin `dashboard` (`FACTORY_ROADMAP_ORIGIN`).
