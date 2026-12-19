# Contributing

Thanks for helping. Read [AGENTS.md](AGENTS.md) first: it holds the code rules, the test rules and the build rules every change follows, whether a person or an agent writes it.

## Propose a change

1. Open an issue first (bug report or feature request) so the change has a spec before code.
2. Fork the repo, branch from `main`, and keep the pull request small: about 5 files or 150 changed lines, one concern per commit.
3. Every engineering change ships with a test that fails without it.
4. Run the tests and paste the command and result in the pull request template:

   ```bash
   bash scripts/test.sh          # everything
   bash scripts/test.sh others   # all but the long engine suite
   python scripts/test_<name>.py # one file
   ```

   It needs Python 3 (`pip install -r requirements.txt`), git and bash. It makes no network or model calls.

## How issues get built

The factory builds issues the operator labels `factory`; an issue spec'd for it carries `ready-for-agent` until its blockers close.

## Sign your commits (DCO)

Every commit carries a `Signed-off-by:` line, added with `git commit -s`. It certifies the Developer Certificate of Origin below.

```text
Developer Certificate of Origin
Version 1.1

Copyright (C) 2004, 2006 The Linux Foundation and its contributors.

Everyone is permitted to copy and distribute verbatim copies of this
license document, but changing it is not allowed.


Developer's Certificate of Origin 1.1

By making a contribution to this project, I certify that:

(a) The contribution was created in whole or in part by me and I
    have the right to submit it under the open source license
    indicated in the file; or

(b) The contribution is based upon previous work that, to the best
    of my knowledge, is covered under an appropriate open source
    license and I have the right under that license to submit that
    work with modifications, whether created in whole or in part
    by me, under the same open source license (unless I am
    permitted to submit under a different license), as indicated
    in the file; or

(c) The contribution was provided directly to me by some other
    person who certified (a), (b) or (c) and I have not modified
    it.

(d) I understand and agree that this project and the contribution
    are public and that a record of the contribution (including all
    personal information I submit with it, including my sign-off) is
    maintained indefinitely and may be redistributed consistent with
    this project or the open source license(s) involved.
```

## Security issues

Do not open a public issue for a vulnerability. Report it through [GitHub private vulnerability reporting](https://github.com/harry738/HyperSoftwareFactory/security/advisories/new). See [SECURITY.md](SECURITY.md).

## Review and merge

Reviewers comment; the operator merges. Changes to protected paths (`factory/bin`, `deploy`, `.claude`, `.github`, `AGENTS.md`) carry the `human-merge` label.

## Conduct

This project follows the [Code of Conduct](CODE_OF_CONDUCT.md).
