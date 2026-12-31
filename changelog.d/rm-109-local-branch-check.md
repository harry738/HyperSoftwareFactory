### Fixed

- `RM-109`: in local mode, cleanup and `job reject` refuse a working copy whose HEAD lacks commits that are on the job's branch and have not landed, and say how to keep both. Before, only HEAD was archived and the branch was deleted, so those commits were lost. A branch whose copy is already gone is also archived when a tag has the same name.
