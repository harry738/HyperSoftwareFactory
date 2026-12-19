### Security

- `RM-002`: unattended merge is refused unless the central runner is `docker` and the project evidence gate is on; the reason is logged (job refusal, run log line, policy row).
- `RM-002`: the PR policy's `merge` action no longer runs `job merge`: with unattended merge needing the docker runner, which merges in `run`, it only writes a refused row naming why.
