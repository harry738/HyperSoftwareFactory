### Changed

- `RM-089`: at `gate -> review` and `merging -> review`, a risk raise or a sensitive path no longer overwrites the job's reviewers. A missing reviewer is added (picked with `proc.pick_ref()` when a `labs` block is set), an existing reviewer's model is only raised within its own lab's ladder and never moved to another lab, and a new reviewer with no allowed model stops the job (`needs-human`, exit 1) before its round, risk or reviewers change. A same-lab downgrade (existing `opus`, wanted `sonnet`) no longer happens. With no `labs` block the behaviour is as before.
