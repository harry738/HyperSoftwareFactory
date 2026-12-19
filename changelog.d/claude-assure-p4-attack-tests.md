### Fixed

- The gate's protected paths match case-insensitively, read `\` as `/`, collapse `.` and `..`, and count a symlink or file at a protected folder's own path, so a branch can no longer change a protected file through a case change, a folder symlink or a crafted tree (RM-011).

### Added

- Attack tests for evidence substitution, protected paths, the launcher and the egress proxies, and `docs/assurance/adversarial-cases.md` mapping them and the live pilot checklist to the OWASP Agentic Top 10 2026 (RM-011).
