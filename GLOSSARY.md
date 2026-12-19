# Glossary

Words this repo uses with one meaning. What the product is and its hard rules are in [CONTEXT.md](CONTEXT.md).

## Round records

| Term | Meaning | Avoid |
|---|---|---|
| **Round record** | A file in a job's round that ties a result to one commit. | round file |
| **Gate record** | The round record the gate writes: the result of the checks for one commit. | checks file |
| **Review record** | The round record a reviewer writes: its verdict, under the engine's stamp. | review file |
| **Stamp** | The commit and the session that the engine writes into a review record. A reviewer cannot write it. | |
