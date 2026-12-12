### Added

- `RM-099`: bench gains the scrub a checkout gets before scoring (used by scoring, next in the stack): it puts back the original fix's test-harness files (`conftest.py`, `pytest.ini`, `pyproject.toml`, `*.pth`, and files in `*.dist-info`/`*.egg-info` folders), never writing through a link or onto a folder, deletes `.pyc` files, and makes folders the code under test locked writable again so cleanup cannot fail.
