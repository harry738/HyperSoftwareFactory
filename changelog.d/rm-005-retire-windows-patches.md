### Changed

- `RM-005` (slice 10): the factory's own repo now runs from the Docker `control` service, and the Windows loop's patches are retired. The `# binley:` tags are gone: fixes that apply everywhere are plain code, and the Windows code the tests and local mode still need is marked `# Windows:`. `factory/test_factory.py` is now `factory/test_engine_fixes.py` and runs on every system (only its child-process check is Windows only), so `scripts/test.sh` no longer skips it off Windows.
