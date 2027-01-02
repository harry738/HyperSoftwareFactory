#!/usr/bin/env bash
# The test files of one suite, stopping at the first failure. CI and the project's checks.sh run this.
#   all (the default)      every test file
#   engine                 factory/test_run.py alone, the longest file
#   engine-ordered         the ordered prefix of factory/test_run.py
#   engine-shard <k>/<N>   one parallel shard of factory/test_run.py (N defaults to 4)
#   others                 every file but factory/test_run.py, FACTORY_TEST_JOBS files at a time
#                          (default: half the CPUs; 1 runs them one by one)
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
# ponytail: a SIGKILL of the caller's process group stops the test's own process group; what the test moved to
# another session or group lives on.
limiter='
import os, signal, subprocess, sys, time
if os.name == "nt":
    # Windows: taskkill /T misses a child started mid-kill, and that child keeps the caller pipes open, so the
    # caller hangs. A kill-on-close job (as proc._kill_children_with_this_process) takes every descendant with us.
    import ctypes
    from ctypes import wintypes as w
    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", w.DWORD), ("c", ctypes.c_size_t),
                    ("d", ctypes.c_size_t), ("e", w.DWORD), ("f", ctypes.c_size_t), ("g", w.DWORD), ("h", w.DWORD)]
    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("io", ctypes.c_ulonglong * 6), ("m", ctypes.c_size_t * 4)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.GetCurrentProcess.restype = w.HANDLE
    job, info = k.CreateJobObjectW(None, None), Extended()
    info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (job and k.SetInformationJobObject(w.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
            and k.AssignProcessToJobObject(w.HANDLE(job), w.HANDLE(k.GetCurrentProcess()))):
        print(f"test.sh: warning: no job object (Windows error {ctypes.get_last_error()}); "
              "a straggler child may outlive the time limit", file=sys.stderr)
tell = None
if os.name != "nt":
    # A SIGKILL of our process group (a stopped gate) misses the test, which has its own. This shell outlives it, in a
    # session of its own: it reads the group id, which the test process writes before it execs, and kills that group if
    # the pipe then closes with no "done". We keep the read end open too, so a write never fails.
    fds = os.pipe()
    watcher = subprocess.Popen(["/bin/sh", "-c", "read g && { read d || kill -s KILL -- -$g; }"],
                               start_new_session=True, stdin=fds[0], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    tell = lambda: os.write(fds[1], b"%d\n" % os.getpid())
p = subprocess.Popen(sys.argv[2:], start_new_session=os.name != "nt", preexec_fn=tell)
def kill():
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # we are on the way out: a second Ctrl+C must not cut that short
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
finally:
    if tell:
        os.write(fds[1], b"done\n")
        watcher.wait()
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
  # Every worker runs under the same limiter and deadline as the serial loop: at the limit each kills its own file's
  # tree, no new file starts, and the TIMEOUT line names every file that was still running.
  # ponytail: biggest file first as a stand-in for longest; a timings file if the tail of the run idles.
  # ponytail: polls once a second instead of `wait -n`, which cannot say which file ended.
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  want=(); for t in "${files[@]}"; do [[ $t == factory/test_run.py ]] || want+=("$t"); done
  mapfile -t todo < <(ls -S -- "${want[@]}")
  # fail closed: a file ls could not list (an unmatched glob) must not shrink the run to a pass
  (( ${#todo[@]} == ${#want[@]} )) || { echo "test.sh: listed ${#todo[@]} of ${#want[@]} test files" >&2; exit 2; }
  running=() timed=() cut=() failed= frc=0 passed=0
  while (( ${#todo[@]} || ${#running[@]} )); do
    printf -v now '%(%s)T' -1
    if [[ -z $failed ]] && (( ! ${#timed[@]} && ! (deadline && now >= deadline) )); then
      left=()
      for t in "${todo[@]}"; do
        busy=; for r in "${running[@]}"; do [[ $r == *_docker.py ]] && busy=1; done
        if (( ${#running[@]} < jobs )) && ! [[ $t == *_docker.py && -n $busy ]]; then
          log="$tmp/${t//\//_}"
          ( rc=0; "$py" -I -c "$limiter" "$deadline" "$py" "$t" >"$log" 2>&1 || rc=$?; echo "$rc" >"$log.rc" ) &
          running+=("$t")
        else
          left+=("$t")
        fi
      done
      todo=("${left[@]}")
    else
      cut+=("${todo[@]}") todo=()  # these will not run, so the run cannot pass
    fi
    sleep 1
    still=()
    for t in "${running[@]}"; do
      log="$tmp/${t//\//_}"
      if [[ -s $log.rc ]]; then
        rc=$(<"$log.rc")
        printf -v now '%(%s)T' -1
        if (( rc == 124 && deadline && now >= deadline )); then
          timed+=("$t"); echo "== $t"; cat "$log"; continue
        fi
        if (( rc )) && [[ -z $failed ]]; then failed=$t frc=$rc; continue; fi
        echo "== $t"; cat "$log"
        if (( rc )); then echo "test.sh: also failed $t (exit $rc)"; else passed=$((passed + 1)); fi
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
  (( ${#timed[@]} )) || timed=("${cut[@]}")  # the limit came between files: name the ones it kept from starting
  if (( ${#timed[@]} )); then
    names=$(printf '%s\n' "${timed[@]}" | sort | paste -sd' ')
    echo "test.sh: TIMEOUT after $limit min (FACTORY_TEST_TIMEOUT_MINUTES) while running $names" >&2
    exit 124
  fi
  # fail closed: a pass means every listed file ran and passed
  (( passed == ${#want[@]} )) || { echo "test.sh: only $passed of ${#want[@]} test files passed" >&2; exit 1; }
  echo "all test files passed ($suite)"
  exit 0
fi

for t in "${files[@]}"; do
  [[ $suite == others && $t == factory/test_run.py ]] && continue
  echo "== $t"
  # the gate reads this last line to name the failing file and its exit code (#472): after the file's own output
  limited "$t" "$py" "$t" || { rc=$?; echo "test.sh: FAILED $t (exit $rc)" >&2; exit "$rc"; }
done
echo "all test files passed ($suite)"
