### Fixed

- `RM-099`: each bench task makes its origin and the engine's clone anew from only the task's base commit, so no later commit, fix or hidden test reaches the job's checkout or git objects.
- `RM-099`: a bench task holds the engine's run lock for the bench project, and an engine run that stops before any job is an `error` row, out of the resolve rate.
- `RM-099`: bench scoring puts back the fix's test-harness files (`conftest.py`, `pytest.ini`, `pyproject.toml` and the like) before the hidden tests run, and its container runs locked down like a job container; the operator guide names the remaining output-forging limit.
- `RM-099`: an unreadable bench project budget of any shape stops tasks from starting.
