### Added

- `RM-013`: `factory check` gains an informational `deps` row. It lists the project's dependency manifests and lockfiles (Python, npm, Go, Rust, Ruby and PHP) and names any that config.json `sensitive_paths` does not cover, with one suggested pattern per file name. Covering them makes a dependency change high risk, an always-stop, and brings in the security reviewer. The default `sensitive_paths` covers only npm files, so the approver's "on by default" claim for manifests holds only for npm until a project adds the others.
