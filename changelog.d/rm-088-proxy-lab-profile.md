### Added

- `RM-088`: the model proxy (`deploy/proxy.py`, `PROXY_MODE=model`) takes `MODEL_LAB` (default `claude`, which runs exactly as before) and, for any other lab, a `MODEL_PROFILE` JSON object with exactly the keys `paths`, `auth_header`, `auth_scheme`, `credential_env` and `models`, plus an explicit `MODEL_UPSTREAM_HOST` (design slice 5a). Such a lab forwards only `POST` to its paths, injects only its own credential under its own header, and writes no quota file.

### Security

- `RM-088`: a non-Claude lab's proxy fails closed. A missing or invalid profile is logged once (`BAD_MODEL_PROFILE`) and every request gets 503. The client's credential headers are stripped, a chunked or length-less body gets 411, and the whole body is read before any upstream connection: a body that is not strict UTF-8 JSON, or whose top-level object has no, a duplicate or an unlisted `model`, gets 403.
