# Example pilot project (synthetic)

A worked example of the files a project gives the factory, for an invented Next.js app, "Tidewater Bookings" (a
booking site for a fictional chain of harbour cafes). Nothing here comes from a real project or a real run: the
names, paths and numbers are made up.

| File | What it shows |
|---|---|
| [`config.json`](config.json) | A project config: the same keys as the template [`factory/config.json`](../../factory/config.json), with the project's protected and sensitive paths, reviewer routing and dev-server ports |
| [`checks.sh`](checks.sh) | A project's checks: lint, typecheck, unit tests, build and a Playwright walkthrough on a port per job |
| [`pilot-report.md`](pilot-report.md) | The shape of a job report: outcome, timeline, rounds, cost and problems |

`scripts/test_example_pilot.py` checks that `config.json` uses only keys the template has and that the template
`factory/checks.sh` points here.
