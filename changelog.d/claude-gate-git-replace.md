### Security

- The gate, the merge checks and the reviewers' diff ignore git replace refs, grafts files, and tags or branches named `origin/<base>` in the clone. Any of them could hide a change to a protected or sensitive path (RM-011).
