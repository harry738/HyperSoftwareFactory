### Fixed

- RM-089: a builder whose lab is no longer in the effective labs block no longer raises a `KeyError`. The move to review stops the job cleanly (needs-human), and the evidence bundle is still written with the builder's family `null` and a separation result of `refuse`. A review entry's lab and family now come only from this round's usage rows. With `evidence_gate` on, a bundle whose separation builder family is `null` stops the merge, as the missing bundle did before.
