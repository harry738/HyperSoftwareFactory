### Added

- `RM-088`: the launcher protocol takes an optional `lab` field (design slice 4a). A request without it is `claude`'s and runs exactly as before. Any other lab is refused for script and git roles, and for agent stages unless the central and project configs the launcher reads itself let it serve the role and project (`proc.lab_serves()`) and this version has its container route (`proc.LAB_ROUTES`, only `claude` for now). Such a stage joins `<FACTORY_MODEL_NETWORK>-<lab>`, gets only that lab's route environment and no session folder. `proc.launch_request()` names a lab only when it is not `claude`.

### Security

- `RM-088`: a project test service named `egress-model-<anything>` is refused, as `egress-model` is.
