### Fixed

- `RM-070`: require a completed `holdout` stage (`holdouts/ready`) before `holdouts.sh` counts as generated, so failed or quota-halted attempts do not leave a partial script for later builds or the gate (#322).
