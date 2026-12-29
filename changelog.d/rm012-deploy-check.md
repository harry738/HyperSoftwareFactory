### Added

- `RM-012`, `RM-091`: `factory evidence deploy-check <project> <commit>` exits 0 only when a signed, passing evidence bundle covers that merged commit, that is the commit is on the base branch's first-parent line and adds exactly the bundle's reviewed head to a first parent that has the base the review compared with. The bundle's `commit` entry now names that `base`; a bundle without it is refused. It reads the clone and the job folders only, and vouches for that commit's own change, not older commits.
