#!/usr/bin/env bash
# Exits 0 when every path given may skip the test suite on a pull request, 1 otherwise.
# .github/workflows/tests.yml calls it once per changed path. Fail closed: only the
# root README.md, Markdown under docs/ and image files skip. Everything else runs
# the suite, including AGENTS.md, CHANGELOG.md, LICENSE, .claude/, Brand/ and reference/.
# Tested by scripts/test_ci_is_docs.py.
[ "$#" -gt 0 ] || exit 1
for p in "$@"; do
  case "$p" in
    README.md|docs/*.md|*.png|*.jpg|*.jpeg|*.gif|*.svg|*.webp) ;;
    *) exit 1 ;;
  esac
done
