### Security

- `RM-005`: pin the supply chain. Workflow actions are pinned to full commit SHAs, `deploy/Dockerfile` bases by digest (a build at another python or node version clears the digest, and fails if it does not), Claude Code to an explicit apt version, and `requirements.txt` to an exact version with hashes, installed with `--require-hashes` in the image and CI. `.github/dependabot.yml` proposes weekly grouped updates for pip, docker and GitHub Actions.
