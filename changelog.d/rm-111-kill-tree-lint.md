### Fixed

- `RM-111`: `deploy/verify.py`'s Claude Code login check now stops claude and every process it started when it times out, not only claude. A new test, `factory/test_kill_tree_lint.py`, fails when a timeout handler under `factory/bin`, `deploy` or `scripts` stops a child with a bare `.kill()` or `.terminate()` and no `kill_tree`.
