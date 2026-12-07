# changelog.d

One changelog fragment per PR, instead of editing `CHANGELOG.md` directly.

## Format

Add a new `.md` file named after your branch or RM number (for example, `i305-changelog-d.md` or `rm-108-fragments.md`).

Use one or more [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) category headings (`### Added`, `### Changed`, `### Deprecated`, `### Removed`, `### Fixed`, `### Security`) followed by `- ` bullet entries. Every entry must cite an `RM-NNN` number.

```markdown
### Added

- `RM-108`: short description of the change.
```

## Commands

- Validate all fragments (also run by `factory/test_version.py` in CI):
  ```bash
  python factory/bin/version.py check
  ```
- Fold all fragments into `CHANGELOG.md`'s `## [Unreleased]` section and delete them (idempotent):
  ```bash
  python factory/bin/version.py fold
  ```
