### Added

- `RM-099`: bench can run the project's `setup.sh` (launcher role `setup-gate`) and the hidden tests (`checks`) in launcher job containers of the project's image, with the gate's checks values (`gate_env` included); a container that never ran its script or lost the launcher is a bench error, never the branch's.
