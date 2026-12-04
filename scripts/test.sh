#!/usr/bin/env bash
# Every test file, stopping at the first failure. CI and the project's checks.sh run this.
# A local run sets nothing and runs every file in this process, in order.
# CI sets FACTORY_TEST_PART=ordered or parallel to run one piece of factory/test_run.py,
# or FACTORY_SKIP_TEST_RUN=1 to run every file except that one. The two are not combined.
set -euo pipefail
cd "$(dirname "$0")/.."
py=$(command -v python || command -v python3)

if [[ -n ${FACTORY_TEST_PART:-} ]]; then
  echo "== factory/test_run.py ($FACTORY_TEST_PART${FACTORY_TEST_SHARD:+ $FACTORY_TEST_SHARD/$FACTORY_TEST_SHARDS})"
  "$py" factory/test_run.py
  echo "all test files passed"
  exit 0
fi

for t in scripts/test_*.py factory/test_*.py; do
  # factory/test_factory.py covers the Windows patches and exits 1 on any other system.
  if [[ $t == factory/test_factory.py && ! $(uname -s) =~ ^(MINGW|MSYS|CYGWIN) ]]; then
    echo "== $t skipped: Windows only"
    continue
  fi
  if [[ $t == factory/test_run.py && -n ${FACTORY_SKIP_TEST_RUN:-} ]]; then
    echo "== $t skipped: FACTORY_SKIP_TEST_RUN"
    continue
  fi
  echo "== $t"
  "$py" "$t"
done
echo "all test files passed"
