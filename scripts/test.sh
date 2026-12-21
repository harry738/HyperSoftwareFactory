#!/usr/bin/env bash
# The test files of one suite, stopping at the first failure. CI and the project's checks.sh run this.
#   all (the default)      every test file
#   engine                 factory/test_run.py alone, the longest file
#   engine-ordered         the ordered prefix of factory/test_run.py
#   engine-shard <k>/<N>   one parallel shard of factory/test_run.py (N defaults to 4)
#   others                 every file but factory/test_run.py, FACTORY_TEST_JOBS files at a time
#                          (default: half the CPUs; 1 runs them one by one as before)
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

jobs=1
if [[ $suite == others ]]; then
  jobs=${FACTORY_TEST_JOBS:-$(( $(nproc 2>/dev/null || echo 2) / 2 ))}
  [[ $jobs =~ ^[0-9]+$ ]] || { echo "FACTORY_TEST_JOBS must be a number: $jobs" >&2; exit 2; }
  (( jobs >= 1 )) || jobs=1
fi

if (( jobs > 1 )); then
  # Each file runs in its own process with its output kept apart, printed whole under its "== file" line when it
  # ends. Files that share host state (docker names and networks: *_docker.py) run one at a time. The first failure
  # starts no new file; the running ones finish, then the failed file's output and the FAILED line come last (#472).
  # ponytail: biggest file first as a stand-in for longest; a timings file if the tail of the run idles.
  # ponytail: polls once a second instead of `wait -n`, which cannot say which file ended.
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  want=(); for t in "${files[@]}"; do [[ $t == factory/test_run.py ]] || want+=("$t"); done
  mapfile -t todo < <(ls -S -- "${want[@]}")
  # fail closed: a file ls could not list (an unmatched glob) must not shrink the run to a pass
  (( ${#todo[@]} == ${#want[@]} )) || { echo "test.sh: listed ${#todo[@]} of ${#want[@]} test files" >&2; exit 2; }
  running=() failed= frc=0
  while (( ${#todo[@]} || ${#running[@]} )); do
    if [[ -z $failed ]]; then
      left=()
      for t in "${todo[@]}"; do
        busy=; for r in "${running[@]}"; do [[ $r == *_docker.py ]] && busy=1; done
        if (( ${#running[@]} < jobs )) && ! [[ $t == *_docker.py && -n $busy ]]; then
          log="$tmp/${t//\//_}"
          ( rc=0; "$py" "$t" >"$log" 2>&1 || rc=$?; echo "$rc" >"$log.rc" ) &
          running+=("$t")
        else
          left+=("$t")
        fi
      done
      todo=("${left[@]}")
    else
      todo=()
    fi
    sleep 1
    still=()
    for t in "${running[@]}"; do
      log="$tmp/${t//\//_}"
      if [[ -s $log.rc ]]; then
        rc=$(<"$log.rc")
        if (( rc )) && [[ -z $failed ]]; then failed=$t frc=$rc; continue; fi
        echo "== $t"; cat "$log"
        (( rc )) && echo "test.sh: also failed $t (exit $rc)"
      else
        still+=("$t")
      fi
    done
    running=("${still[@]}")
  done
  wait
  if [[ -n $failed ]]; then
    echo "== $failed"; cat "$tmp/${failed//\//_}"
    echo "test.sh: FAILED $failed (exit $frc)" >&2
    exit "$frc"
  fi
  echo "all test files passed ($suite)"
  exit 0
fi

for t in "${files[@]}"; do
  [[ $suite == others && $t == factory/test_run.py ]] && continue
  echo "== $t"
  # the gate reads this last line to name the failing file and its exit code (#472): after the file's own output
  "$py" "$t" || { rc=$?; echo "test.sh: FAILED $t (exit $rc)" >&2; exit "$rc"; }
done
echo "all test files passed ($suite)"
