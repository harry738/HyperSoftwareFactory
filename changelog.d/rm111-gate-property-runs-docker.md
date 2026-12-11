### Added

- `RM-111`: property runs at the gate in docker mode (slice 5b, advisory). Once checks.sh passed, each property's check runs at the head in a checks container on the gate's clean checkout, before it is deleted. Each revert run then gets its own fresh checkout at `runs/<job>/gate/work`, built as the gate's is, with the revert applied by host git before its checks container starts; the checkout is deleted after it, and no host git runs in it again. The verdict is unchanged. `factory/test_gate_properties_docker.py` proves it.
