### Security

- In local mode the gate runs `checks.sh`, the holdouts, the mutation command and the property checks in a new checkout of the job's commit, as docker mode does, and no longer in the job's worktree (RM-011).
- Every `gh` call the engine makes for a project asks the `repo` in its `config.json`, not the repository the clone's remotes name (RM-011).
- Docker mode also refuses a branch that has two merge bases with the base branch. In both modes such a job now goes to a person, with the steps that clear it; in local mode it stayed in its stage. `gate` and `job` exit 3 for a refusal that only a person can clear (RM-011).

### Changed

- In local mode the project's `setup.sh` runs once more for each gate, in that checkout, and a failing one fails the gate. A project whose `checks.sh` needs installed packages or other ignored files needs a `setup.sh` that makes them: what the builder left in the worktree is not there. The checkout has the job's branch and `origin/<base>`, and no tags, local base branch or other branches; `origin` is the project's address, so `setup.sh` can fetch them. Git LFS files come from the engine's clone, checked against their hash; the commit's `.lfsconfig` cannot name a server for them or have them skipped. With `mutation` or `property_ledger` on, a file that `setup.sh` leaves must be one git ignores (RM-011).
- `repo` in a project's `config.json` must name its GitHub repository, as `owner/name` or an address on github.com (or on `GH_HOST`). A project onboarded from a local path, or through an ssh host alias, needs it set by hand. `factory onboard` now stores a local path in full (RM-011).
