### Added

- `RM-109`: archive manifest v2. Each new archive's `manifest.json` has `"version": 2`, a `verdict` (`dirty`, `unmerged` or `superseded`) and a `files` map of sha256 digests, and the archive holds a byte copy of `job.json`. Bundles pass `git bundle verify` before they are stored (in the engine's clone in docker mode). Version 1 archives stay valid.
- `RM-109`: `job summary` (and so `factory status`) prints a `cleanup refused: <job> <why>` line for each job whose latest cleanup was refused and whose copy is still there, and an `archives: <n> jobs, <size> MB` line for the project.

### Changed

- `RM-109`: a branch whose commits all landed by rebase (`git cherry` finds each patch on the base) is no longer archived; a squash-merged job with a PR is archived as `superseded`.
- `RM-109`: a second archive of a job never overwrites the first. An identical one (same head, bundle refs and file hashes) leaves the archive alone; a different one moves the old entries to `archive/previous/<stamp>/` first. Each archive holds `jobs/<job>/archive.lock` for the whole write.
- `RM-109`: the archiver refuses to store a likely secret (the `SECRET` pattern, or a set `SECRET_ENV` value, in `changes.patch` or an untracked file). The reject or sweep is refused with `archive holds a likely secret`, logged as a `cleanup`/`refused` row and shown by `factory status`; nothing is deleted. Way out: remove the secret from the copy (delete the untracked file, or rewrite the commits that hold it), then retry the reject or let the next sweep run. To discard the work instead, delete the copy and its branch by hand and record why.
