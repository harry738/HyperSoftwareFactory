### Added

- The signed evidence bundle carries a `policy-hash` entry, and with `evidence_gate` on the merge stop refuses a bundle signed under another policy than the one in force at merge, or with no policy hash (RM-012).
