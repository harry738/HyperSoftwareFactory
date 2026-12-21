#!/usr/bin/env bash
# The test files of one suite, stopping at the first failure. CI and the project's checks.sh run this.
#   all (the default)      every test file
#   engine                 factory/test_run.py alone, the longest file
#   engine-ordered         the ordered prefix of factory/test_run.py
#   engine-shard <k>/<N>   one parallel shard of factory/test_run.py (N defaults to 4)
#   others                 every file but factory/test_run.py
# The whole run has one time limit, FACTORY_TEST_TIMEOUT_MINUTES (default 180, 0 for none), counted from the start:
# when it passes, the running test file and everything it started are killed and the script exits 124.
set -euo pipefail
printf -v started '%(%s)T' -1
cd "$(dirname "$0")/.."
py=$(command -v python || command -v python3)
DEFAULT_ENGINE_SHARDS=4
suite=${1:-all}

limit=${FACTORY_TEST_TIMEOUT_MINUTES:-180}
if [[ ! $limit =~ ^[0-9]+$ ]]; then
  echo "FACTORY_TEST_TIMEOUT_MINUTES must be a whole number of minutes, or 0 for no limit, not: $limit" >&2
  exit 2
fi
limit=$((10#$limit))
deadline=$(( limit ? started + limit * 60 : 0 ))
# Runs a test command (argv[2:]) in its own process tree and kills that tree once the deadline (argv[1]) passes,
# exiting 124; the kill is proc.kill_tree's. Inline, so a copy of this script runs on its own.
# ponytail: a SIGKILL of the caller's process group does not reach the test's own group; TERM, HUP and Ctrl+C do.
limiter='
import os, signal, subprocess, sys, time
p = subprocess.Popen(sys.argv[2:], start_new_session=os.name != "nt")
def kill():
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, 9)
        except ProcessLookupError:
            pass
def stop(sig, frame):
    kill()
    sys.exit(128 + sig)
for name in ("SIGTERM", "SIGHUP"):
    if hasattr(signal, name):
        signal.signal(getattr(signal, name), stop)
deadline = int(sys.argv[1])
try:
    p.wait(max(deadline - time.time(), 0) if deadline else None)
except subprocess.TimeoutExpired:
    kill()
    p.wait()
    sys.exit(124)
except KeyboardInterrupt:
    kill()
    sys.exit(130)
sys.exit(128 - p.returncode if p.returncode < 0 else p.returncode)
'

# limited <file> <command...>: runs the command within what is left of the limit; past it, names <file> and exits 124
limited() {
  local name=$1 rc=0 now
  shift
  "$py" -I -c "$limiter" "$deadline" "$@" || rc=$?
  printf -v now '%(%s)T' -1
  if (( rc == 124 && deadline && now >= deadline )); then
    echo "test.sh: TIMEOUT after $limit min (FACTORY_TEST_TIMEOUT_MINUTES) while running $name" >&2
    exit 124
  fi
  return "$rc"
}

if [[ $# -eq 0 && -n ${FACTORY_TEST_PART:-} ]]; then
  echo "== factory/test_run.py ($FACTORY_TEST_PART${FACTORY_TEST_SHARD:+ $FACTORY_TEST_SHARD/${FACTORY_TEST_SHARDS:-$DEFAULT_ENGINE_SHARDS}})"
  limited factory/test_run.py "$py" factory/test_run.py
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
    limited factory/test_run.py "$py" factory/test_run.py --ordered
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
    limited factory/test_run.py "$py" factory/test_run.py --shard "$spec"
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
  echo "== $t"
  # the gate reads this last line to name the failing file and its exit code (#472): after the file's own output
  limited "$t" "$py" "$t" || { rc=$?; echo "test.sh: FAILED $t (exit $rc)" >&2; exit "$rc"; }
done
echo "all test files passed ($suite)"
