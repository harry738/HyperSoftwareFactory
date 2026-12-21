# Licensing

This repo has two licences. [REUSE.toml](REUSE.toml) says which one covers each file, in the [REUSE 3.3](https://reuse.software/spec-3.3/) format; the full texts are in [LICENSES/](LICENSES/). CI runs `reuse lint` on every pull request, so a new file without licence information fails the check.

| Path | Licence | Copyright |
|---|---|---|
| Everything not listed below | `MIT` ([LICENSE](LICENSE)) | HyperSoftwareFactory contributors |
| `factory/`, `.claude/agents/` | `GPL-3.0-only` ([factory/LICENSE](factory/LICENSE)) | HyperSoftwareFactory contributors and the zazencodes-season-3 authors |
| `.claude/skills/*/` (vendored) | `MIT` (`.claude/skills/LICENSE-*`) | Matt Pocock; `deslop`: Cursor |
| `docs/assets/architecture-overview.svg`, `docs/assets/diagrams/*.svg` | `MIT AND Apache-2.0 AND OFL-1.1` | as above, plus Archify (Apache-2.0) and the JetBrains Mono font (OFL-1.1) embedded in each file |

## Why two licences

The engine in `factory/` and the stage agents in `.claude/agents/` started as zazencodes-season-3 `src/software-factory-claude-code-v2`, which is GPLv3 (see the README's "Origin and licence"). A derived work stays GPL, so those paths do too. Everything written for HSF outside them is MIT.

Upstream ships the plain GPLv3 text and says "GPLv3" without an "or any later version" grant, so this repo records it as `GPL-3.0-only`, the narrower reading.

## If you copy a file

- **From an MIT path:** keep the copyright line and the MIT notice ([LICENSE](LICENSE)) with it. Anything else is up to you.
- **From `factory/` or `.claude/agents/`:** your work that includes it must be released under GPL-3.0 as well, with its source, and keep the notices. Copying such a file into an MIT path does not make it MIT.
- **A vendored skill:** keep its upstream MIT notice from `.claude/skills/LICENSE-*`.
- **One of the Archify SVGs:** keep the notices in the file's `<metadata>` and `<style>` blocks; they carry the Apache-2.0 and OFL-1.1 terms.

To check a file: `pip install reuse`, then `reuse spdx` prints the licence and copyright of every file.

This page explains the layout; it is not legal advice.
