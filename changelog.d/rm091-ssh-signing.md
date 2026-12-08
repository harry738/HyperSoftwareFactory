### Security

- `RM-091`: evidence bundles are now version 3, signed with an ed25519 SSH key (`ssh-keygen -Y sign`) and checked against `$FACTORY_HOME/evidence.allowed_signers`, so verifying needs only the public key. Version 2 (HMAC) bundles still verify, read-only. The control image installs `openssh-client`.
