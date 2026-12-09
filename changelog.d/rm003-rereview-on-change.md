### Changed

- `RM-003`: `job merge` records the head the reviews passed and, when the branch head moved past it by more than a clean base merge or `changelog.d/` fragments, sends the job back to review in a new round instead of merging; the event row says why.
