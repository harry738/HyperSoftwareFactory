### Added

- `RM-021`: `factory/bin/merge_authority.py` judges the evidence a merge without a person needs (E1 to E12 of `reference/design/rm021-autonomy.md`) and names each item that is missing. A fact that is missing, unreadable or odd is an item missing. Holdouts (E11) and a verifier of another model family than the builder's (E12) are part of the list, so no job of a single-lab factory can pass it. Nothing calls it, and no merge behaviour changes.
