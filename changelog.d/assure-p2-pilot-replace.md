### Changed

- `RM-077`: the worked example a project's `checks.sh` and `config.json` follow is now a synthetic project in `reference/example-pilot/` (invented name, paths and a sample job report); the first pilot project's own files are no longer in this repo, and the docs call it "the pilot project". `scripts/test_example_pilot.py` checks the example against the template and that the old name appears nowhere in the tracked tree (the last Windows-patch comment using it is now `# Windows:`).
