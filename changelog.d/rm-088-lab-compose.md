### Added

- `RM-088`: opt-in model proxies for other labs in `deploy/compose.yaml`, `egress-model-codex` and `egress-model-gemini`, each started only with its profile (`--profile lab-<lab>`) and on its own internal network `software-factory-model-<lab>` (design slice 5b). The image takes `CODEX_CLI_VERSION`/`CODEX_CLI_INTEGRITY` and `GEMINI_CLI_VERSION`/`GEMINI_CLI_INTEGRITY` build args: empty installs nothing, and a version installs only when the npm tarball's sha512 matches the integrity.

### Security

- `RM-088`: a lab's credential, `FACTORY_LAB_<LAB>_TOKEN`, is passed only to that lab's proxy, never to `control`, `launcher`, the other proxies, `console` or a job container, and the lab proxies mount no volume.
