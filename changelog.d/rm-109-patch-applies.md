### Fixed

- `RM-109`: git settings (an external diff, textconv, colour, prefixes, context lines) can no longer empty or break an archived `changes.patch`. A copy's uncommitted changes are archived only when the patch applies to the archived commit. If tracked files changed but the patch is empty, including a line-ending-only change or one staged and then undone, the archive is refused, nothing is deleted, and the error says what to do.
