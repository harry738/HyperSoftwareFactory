# Product demonstration capture plan

The current factory-floor images and animation are conceptual illustrations. Real recordings are outstanding; do not simulate proof.

| Recording | Capture | Acceptance criteria |
|---|---|---|
| Issue to PR | Onboard, label issue, run one job, show checks/reviews and PR | Visible operator decision, actual commands and redacted evidence |
| Control room | Start local dashboard, show tabs, jobs, PRs | Actual dashboard; no invented metrics |
| Failure and recovery | Seed a failing check in a disposable project, show rework or escalation | Genuine gate failure, bounded recovery and no policy bypass |

Use a fictional/disposable project and approved model spend. Record source run date, revision, environment and evidence type. Save concise GIFs/screenshots under docs/assets/ when available; provide static alternatives and alt text. Use the [brand standard](brand/brand-system.md). Until then, link to the [example job report](../reference/example-pilot/pilot-report.md) (synthetic) and test commands.

## Control room on a test-drive

For a dashboard demo with no model spend and no GitHub, use `factory test-drive`:

1. Unset `FACTORY_HOME`, then run `python factory/bin/factory test-drive --pace 5`. Each stand-in stage then waits 5 seconds.
2. When it prints `to watch it, start the dashboard on this home`, run the printed command in a second bash terminal and open `http://localhost:8020/`. Start the dashboard only with that command: without its env it reads `~/factory-home`, your real home, and the real `gh` and `claude`.
3. The board shows a TEST DRIVE banner: GitHub and Claude are stand-ins, and the issue and PR links point at `example.test`, so they do not open.
4. The quota row in Settings reads "no reading yet": only the model proxy (the docker runner) measures quota. On a test-drive home the dashboard runs the readiness check in the background, so Settings opens at once after its first few seconds. The board shows only the test drive's project, not those in `config/projects.yaml`.
5. Test-drive never merges, so DONE stays empty: a person merges the PR. Say so when you show the NEEDS HUMAN column.
