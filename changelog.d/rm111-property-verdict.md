### Added

- `RM-111`: with the project key `property_ledger` on (off by default), the gate fails when a property is stale, unproven, failing or did not run, when a spec AC id has no property row, when the spec has no AC ids, or when the ledger or spec cannot be read; `checks.md` says `PROPERTIES: FAIL <id> <state>, ...`. `gate --merge` applies the same rule. With the key off nothing changes. `factory/test_property_verdict.py` proves it.
