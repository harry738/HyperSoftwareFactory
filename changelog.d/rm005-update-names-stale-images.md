### Changed

- `RM-005`: after an update, `deploy/update.py` names each project image in the central `containers.images` that was not built from the new commit, or that is missing or cannot be inspected, and prints a rebuild command to complete. It is a warning: the update still exits 0 and rebuilds only the base image.
- `RM-005`: when `control` is running but cannot report its version, `deploy/update.py` still refuses and changes nothing, but says so instead of `control is not running`, and points to the new manual update steps in `deploy/README.md`.
