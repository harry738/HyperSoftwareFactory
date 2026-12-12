### Added

- `RM-109`: each loop pass runs `job superseded`: a job waiting at needs-human or needs-info whose issue was closed elsewhere, with no open PR of its own, is rejected through the `job reject` path (archive first, the archive's disposition, one stage row and one issue comment naming the closing PR); a job with an open PR is kept and its `decision.md` gets a line saying the issue is closed (#480).
