# Example job report: issue #12 (opening hours page), job `001-opening-hours-page`

Synthetic: an invented job on the invented project in this folder, to show what a job report covers. The numbers
are made up and are not evidence of anything.

**Outcome: `merged`.** PR #13 merged into `main` after one round, every verdict PASS.

## Outcome
| | |
|---|---|
| Final job stage | `merged` |
| PR | #13, base `main` |
| Merged by | `factory/bin/job merge`, after a passing merge gate |
| Issue #12 | Closed by the merge |

## Timeline
| Stage | Time | Notes |
|---|---|---|
| Intake | 1m | ACCEPT, risk low, surface `ui` |
| Spec | 4m | |
| Build round 1 | 15m | Includes the builder's own `checks.sh` runs |
| Gate round 1 | 5m | `checks.sh` PASS |
| Reviews (parallel) | 2m | code, ux, ui |
| Approve | 2m | APPROVE |
| Merge gate and merge | 5m | PASS |

## Rounds
| Round | Gate | code | ux | ui | Approver |
|---|---|---|---|---|---|
| 1 | PASS | PASS | PASS | PASS | APPROVE |

## Cost
```
job                    issue  stage   round  pr   cost   time
001-opening-hours-page #12    merged  1      #13  $3.00  34m
total $3.00 (API-equivalent, factory agents only)
```

## Problems
| # | What happened | Cost | Fix |
|---|---|---|---|
| 1 | The ux reviewer could not open the page on the job's port | One retry | The reviewers share one dev server per job |

## Not exercised
A gate failure, a CHANGES round, the security reviewer and an escalation.
