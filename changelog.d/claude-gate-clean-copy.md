### Security

- In local mode the gate, the merge checks and the reviewers read a job's change from a new copy of the repository, against the base commit the project's host names, and no longer from the `.git` folder the job's agent can write. This needs `repo` in the project's `config.json` (`owner/name`, a URL or a full path; `factory onboard` writes it) and a connection to the host. A branch that has two merge bases with the base branch is refused (RM-011).
- In local mode the gate fails, without running `checks.sh`, when the worktree is not the commit it judges, and the engine pushes a job's branch to that branch only, whatever the clone's git config maps it to (RM-011).
- A submodule change is listed even when `.gitmodules` or the git config says to ignore it (RM-011).

### Changed

- In local mode only `.gitignore`, `.gitattributes` and the user's own git config decide what counts as an uncommitted change. An exclude file, filter or line-ending setting kept only in a project's clone no longer does: move it to one of those (RM-011).
