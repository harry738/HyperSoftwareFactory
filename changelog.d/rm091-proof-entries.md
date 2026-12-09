### Security

- `RM-091`: the signed evidence bundle now carries a `holdouts` entry and a `mutation` entry when those checks are on and the round's gate has run, bound to the gate's commit, and the `gate` entry lists them as `required`; `factory evidence verify` fails a bundle that leaves a required one out or binds it to another commit. The gate's `checks.md` gets a `HOLDOUTS:` header line when holdouts are on.
