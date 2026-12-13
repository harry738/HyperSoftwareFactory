### Added

- `RM-089`: `.claude/agents/reviewer-redteam.md`, a read-only red-team reviewer with the code reviewer's tool profile. It hunts spec loopholes, auth and tenant bypasses, boundary inputs and policy regressions, and writes `round-<N>/review-redteam.md` in the verdict format `job sync` parses; a `BLOCKED` verdict carries a `## Blocked` section for the human hand-off. A lab may now list `reviewer-redteam` in its `roles`; nothing routes it yet.
