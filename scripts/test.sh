#!/usr/bin/env bash
# The test files of one suite, stopping at the first failure. CI and the project's checks.sh run this.
#   all (the default)  every test file
#   engine             factory/test_run.py alone, the longest file
#   others             every file but factory/test_run.py
#   dashboard          the files that exercise the dashboard, plus the docs check
#   docs               the docs check alone
set -euo pipefail
cd "$(dirname "$0")/.."
py=$(command -v python || command -v python3)
suite=${1:-all}

case $suite in
  all|others) files=(scripts/test_*.py factory/test_*.py) ;;
  engine) files=(factory/test_run.py) ;;
  dashboard) files=(scripts/test_factory_dashboard.py scripts/test_dashboard_browser.py factory/test_test_drive.py factory/test_config_doc.py) ;;
  docs) files=(factory/test_config_doc.py) ;;
  *) echo "unknown suite: $suite (all, engine, others, dashboard or docs)" >&2; exit 2 ;;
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
