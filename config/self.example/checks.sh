#!/usr/bin/env bash
# The checks for this repo when the factory builds itself. An example: copy it to
# $FACTORY_HOME/projects/<project>/checks.sh, and merge the keys in
# config.overrides.json into the config.json that `factory onboard` wrote there.
#
# The gate runs it with the job's worktree as the working directory, so the tests
# run the branch's engine. Needs PyYAML (requirements.txt), and lsof on Linux.
set -euo pipefail

# Without these the tests would read the live project's config instead of their own.
unset FACTORY_HOME FACTORY_PROJECT

# The builder's checks command and its Stop hook run this without FACTORY_GATE=1: only the
# test files that cover what the branch changed (scripts/touched_tests.py), so the builder's own
# checks never use up its stage limit (#473). The gate sets FACTORY_GATE=1 and runs the rest.
if [ "${FACTORY_GATE:-}" != 1 ]; then
  exec "$(command -v python || command -v python3)" scripts/touched_tests.py
fi

# factory/test_run.py is left out: that file alone outruns the 120-minute stage limit
# (stage_timeout_minutes) in the job container. The required CI checks test (ubuntu-latest)
# and test (windows-latest) run it on every pull request before merge. Put it back, by
# running the full `bash scripts/test.sh`, once it fits inside the limit.
# ponytail: an engine regression in factory/test_run.py is caught by CI, not by the gate.
bash scripts/test.sh others
