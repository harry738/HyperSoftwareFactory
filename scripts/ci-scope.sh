#!/usr/bin/env bash
# Which test suite a change needs, from the files it changes (one path per line on stdin):
#   docs       only Markdown, outside .claude/ (agent prompts the engine reads) and reference/config.md
#   dashboard  only the dashboard and its tests, plus such Markdown
#   full       anything else, or no files
set -euo pipefail
scope=docs seen=0
while IFS= read -r f; do
  f=${f%$'\r'}  # a CRLF list, as Windows pipes may give
  [[ -z $f ]] && continue
  seen=1
  case $f in
    .claude/*|reference/config.md) scope=full ;;
    *.md) ;;
    scripts/factory-dashboard.py|factory/dashboard.html|factory/dashboard-pixel.html|scripts/test_factory_dashboard.py|scripts/test_dashboard_browser.py)
      [[ $scope == docs ]] && scope=dashboard ;;
    *) scope=full ;;
  esac
  [[ $scope == full ]] && break
done
(( seen )) || scope=full
echo "$scope"
