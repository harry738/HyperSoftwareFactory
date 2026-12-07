#!/usr/bin/env bash
# The test files of one suite, stopping at the first failure. CI and the project's checks.sh run this.
#   all (the default)      every test file
#   engine                 factory/test_run.py alone, the longest file
#   engine-ordered         the ordered prefix of factory/test_run.py
#   engine-shard <k>/<N>   one parallel shard of factory/test_run.py (N defaults to 4)
#   others                 every file but factory/test_run.py
set -euo pipefail
cd "$(dirname "$0")/.."
py=$(command -v python || command -v python3)
DEFAULT_ENGINE_SHARDS=4
suite=${1:-all}

if [[ $# -eq 0 && -n ${FACTORY_TEST_PART:-} ]]; then
  echo "== factory/test_run.py ($FACTORY_TEST_PART${FACTORY_TEST_SHARD:+ $FACTORY_TEST_SHARD/${FACTORY_TEST_SHARDS:-$DEFAULT_ENGINE_SHARDS}})"
  "$py" factory/test_run.py
  echo "all test files passed ($FACTORY_TEST_PART)"
  exit 0
fi

case $suite in
  all|others)
    if [[ $# -gt 1 ]]; then
      echo "unexpected arguments for $suite: ${*:2}" >&2
      exit 2
    fi
    if [[ -n ${FACTORY_TEST_PART:-} ]]; then
      echo "cannot combine $suite with FACTORY_TEST_PART=$FACTORY_TEST_PART" >&2
      exit 2
    fi
    files=(scripts/test_*.py factory/test_*.py)
    ;;
  engine)
    if [[ $# -gt 1 ]]; then
      echo "unexpected arguments for engine: ${*:2}" >&2
      exit 2
    fi
    files=(factory/test_run.py)
    ;;
  engine-ordered)
    if [[ $# -gt 1 ]]; then
      echo "unexpected arguments for engine-ordered: ${*:2}" >&2
      exit 2
    fi
    echo "== factory/test_run.py (ordered)"
    "$py" factory/test_run.py --ordered
    echo "all test files passed (engine-ordered)"
    exit 0
    ;;
  engine-shard)
    if [[ $# -ne 2 ]]; then
      echo "usage: scripts/test.sh engine-shard <k>/<N>" >&2
      exit 2
    fi
    spec=$2
    if [[ $spec =~ ^[1-9][0-9]*$ ]]; then
      spec="${spec}/${FACTORY_TEST_SHARDS:-$DEFAULT_ENGINE_SHARDS}"
    fi
    echo "== factory/test_run.py (shard $spec)"
    "$py" factory/test_run.py --shard "$spec"
    echo "all test files passed (engine-shard $spec)"
    exit 0
    ;;
  *)
    echo "unknown suite: $suite (all, engine, engine-ordered, engine-shard <k>/<N>, or others)" >&2
    exit 2
    ;;
esac

for t in "${files[@]}"; do
  [[ $suite == others && $t == factory/test_run.py ]] && continue
  # factory/test_factory.py covers the Windows patches and exits 1 on any other system.
  if [[ $t == factory/test_factory.py && ! $(uname -s) =~ ^(MINGW|MSYS|CYGWIN) ]]; then
    echo "== $t skipped: Windows only"
    continue
  fi
  echo "== $t"
  "$py" "$t"
done
echo "all test files passed ($suite)"
