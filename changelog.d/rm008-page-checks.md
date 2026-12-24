### Fixed

- `RM-008`: stop the line, slice 3: the checks on a commit are read past the first page (100 check runs, 30 commit statuses), so a failure on a later page stops the line and turns the post-merge watch (`RM-062`) red. Up to 10 pages of each are read. When a later page can't be read, the list changed or the branch moved to another commit between two pages, or there are more pages, what was read is kept and the rest counts as unfinished, so a recorded red base is not cleared and a watch is not marked green.
