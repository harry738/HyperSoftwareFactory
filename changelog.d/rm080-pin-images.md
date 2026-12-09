### Added

- `RM-080`: `deploy/Dockerfile` takes `PYTHON_VERSION` and `NODE_VERSION` build args (defaults unchanged), `pins.build_args` turns a project's exact CI pins into them, and `factory check` gains a `ci-pins` row that names the build command when the pins differ from the versions jobs run.
