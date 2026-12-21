### Fixed

- `RM-005`: `factory/test_launcher_docker.py` prints the egress proxy's log when `deploy/verify.py` fails, and reruns it once only when every failure is a live upstream "the proxy allows" check, so one slow internet handshake no longer fails a whole local gate. A failed refusal or process check still fails at once, and `deploy/verify.py` itself is unchanged.
