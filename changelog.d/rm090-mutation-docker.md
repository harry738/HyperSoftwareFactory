### Changed

- `RM-090`: the gate runs the mutation command in docker mode instead of refusing it: on its clean checkout, as a generated `mutation.sh` launched as a `checks` run with the same values, limits and empty environment as `checks.sh`, with `FACTORY_MUTATION_LINES` pointing at a copy of the touched lines under the container's `/tmp`.
