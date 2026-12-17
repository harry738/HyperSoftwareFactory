### Security

- `RM-012`, `RM-091`: the evidence merge stop (`evidence_stop`) and `factory evidence verify` pass the bundle's job folder to `evidence.verify`, so they re-hash the holdouts log and the mutation-lines file the bundle's proof entries name. A file changed, missing or unreadable since the bundle was signed is now an `evidence bundle:` always-stop reason and a failing `factory evidence verify`.
