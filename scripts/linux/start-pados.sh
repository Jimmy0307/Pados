#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Start, stop or inspect the local PADOS stack (pados serve + the web Control Center) from a Linux checkout.
#
#   scripts/linux/start-pados.sh [start|stop|status|check] [--api-port N] [--web-port N] [--no-web]
#
# The counterpart of scripts/windows/Start-PADOS.ps1. It checks the checkout and prints the fix for each problem, starts
# both programs on 127.0.0.1, and waits until /health/ready answers with a PADOS readiness report. It never runs
# `pados init`, never edits .env, never touches a database, and stops only the process groups it started: each is
# recorded with its start time, so a reused PID is never signalled. An installed PADOS uses `pados up` instead.
set -u
umask 077

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
logs=$root/runtime/logs state=$root/runtime/local/pados-launcher.linux
python=$root/.venv/bin/python
action=start api=${PADOS_API_PORT:-8088} web=5173 with_web=1 wait_seconds=${PADOS_LAUNCHER_WAIT_SECONDS:-60}

say() { printf '[%s] %s\n' "$1" "$2"; }
die() { say FAIL "$1"; exit 1; }
port() { [[ $1 =~ ^[0-9]{1,5}$ ]] && ((10#$1 > 0 && 10#$1 < 65536)) || die "Not a port number: $1"; echo "$((10#$1))"; }

while (($#)); do
  case $1 in
    start|stop|status|check) action=$1 ;;
    --api-port) api=$(port "${2:-}") || { echo "$api"; exit 1; }; shift ;;
    --web-port) web=$(port "${2:-}") || { echo "$web"; exit 1; }; shift ;;
    --no-web) with_web=0 ;;
    *) die "Unknown option: $1. Use start, stop, status or check, with --api-port N, --web-port N or --no-web." ;;
  esac
  shift
done

started_at() { sed 's/^.*) //' "/proc/$1/stat" 2>/dev/null | cut -d' ' -f20; }  # ticks since boot; empty if gone
alive() { [[ -n $2 && $(started_at "$1") == "$2" ]]; }
busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

each_recorded() {  # calls "$1 role pid start port" for every recorded process
  [[ -f $state ]] || return 0
  local role pid start on
  while read -r role pid start on; do
    [[ $role =~ ^(api|web)$ && $pid =~ ^[0-9]+$ && $start =~ ^[0-9]+$ ]] && "$1" "$role" "$pid" "$start" "$on"
  done <"$state"
}

running=0
count() { ! alive "$2" "$3" || running=$((running + 1)); }
describe() { if alive "$2" "$3"; then say " OK " "$1 is running (PID $2, port $4)"; else say INFO "$1 is not running"; fi; }
end() {
  alive "$2" "$3" || return 0
  kill -TERM -- "-$2" 2>/dev/null
  gone "$2" || kill -KILL -- "-$2" 2>/dev/null
  if gone "$2"; then say " OK " "$1 stopped (PID $2)"; else say WARN "$1 (process group $2) is still ending"; fi
}
gone() {  # waits up to 5 s until no program of the group runs; one that ended but was not collected (Z) does not run
  for _ in {1..50}; do
    [[ -z $(ps -eo pgid=,stat= | awk -v g="$1" '$1 == g && $2 !~ /^Z/') ]] && return 0
    sleep 0.1
  done
  return 1
}
stop_all() { each_recorded end; rm -f -- "$state"; }

ready() {  # prints the status of a PADOS readiness report; anything else on the port is not PADOS
  "$python" -I - "$api" <<'PY' 2>/dev/null
import json, re, sys, urllib.error, urllib.request
try:
    answer = urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/health/ready", timeout=3)
except urllib.error.HTTPError as error:
    answer = error
report = json.loads(answer.read(1_000_000))
status = str(report.get("status"))
if report.get("schema_version") != "pados.health.v1" or report.get("kind") != "readiness" or not re.fullmatch("[a-zA-Z_]{1,20}", status):
    sys.exit(1)
print(status)
sys.exit(0 if answer.status == 200 else 3)
PY
}

problems=0
need() { if eval "$2"; then say " OK " "$1"; else say FAIL "$1"; echo "       Fix: $3"; problems=$((problems + 1)); fi; }
check_all() {
  need "Python environment .venv" '[[ -x $python ]] && "$python" -I -c "import pados"' "python3.12 -m venv .venv && .venv/bin/python -m pip install -c requirements.lock -e ."
  need "Settings file .env" '[[ -f $root/.env ]]' ".venv/bin/python -m pados.cli.main init (once; asks before it changes anything)"
  need "API port $api is free" '! busy "$api"' "stop the program that uses it, or choose --api-port N"
  ((with_web)) || return 0
  need "npm on PATH" 'command -v npm >/dev/null' "install Node.js LTS"
  need "Web dependencies web/node_modules" '[[ -d $root/web/node_modules ]]' "cd web && npm ci"
  need "Web port $web is free" '! busy "$web"' "stop the program that uses it, or choose --web-port N"
}

launch() {  # role port directory command...: its own process group, so that stop reaches every child
  local role=$1 on=$2 directory=$3
  shift 3
  (cd -- "$directory" && exec setsid -- "$@") >"$logs/pados-$role.linux.log" 2>&1 </dev/null &
  local pid=$! start
  start=$(started_at "$pid")
  [[ -n $start ]] || return 1
  printf '%s %s %s %s\n' "$role" "$pid" "$start" "$on" >>"$state"
}

start_all() {
  each_recorded count
  ((running == 0)) || die "PADOS is already running. Use: scripts/linux/start-pados.sh status"
  check_all
  ((problems == 0)) || die "$problems problem(s) above; nothing was started."
  mkdir -p -- "$logs" "$(dirname -- "$state")" && : >"$state" || die "Cannot write below runtime/."
  trap 'say INFO "Interrupted: stopping what was started."; stop_all; exit 130' INT TERM
  PADOS_API_HOST=127.0.0.1 PADOS_API_PORT=$api launch api "$api" "$root" "$python" -m pados.cli.main serve
  if ((with_web)); then
    PADOS_WEB_BACKEND_URL=http://127.0.0.1:$api launch web "$web" "$root/web" npm run dev -- --host 127.0.0.1 --port "$web" --strictPort
  fi
  local wanted=$((1 + with_web)) status="" until=$((SECONDS + wait_seconds))
  while ((SECONDS < until)); do
    running=0
    each_recorded count
    ((running == wanted)) || { stop_all; die "A program ended while starting. See runtime/logs/pados-api.linux.log and pados-web.linux.log."; }
    if status=$(ready) && { ((!with_web)) || busy "$web"; }; then
      say " OK " "API ready ($status): http://127.0.0.1:$api"
      ((!with_web)) || say " OK " "Control Center: http://127.0.0.1:$web/operator.html"
      say INFO "Pair this browser (needs PADOS_IDENTITY_SESSIONS_ENABLED=true in .env): .venv/bin/pados device pair --base-url http://127.0.0.1:$api"
      return 0
    fi
    sleep 0.5
  done
  stop_all
  die "Not ready after $wait_seconds s (last answer: ${status:-none}). See runtime/logs/pados-api.linux.log."
}

case $action in
  start) start_all ;;
  stop) stop_all; say " OK " "Nothing started by this launcher is running." ;;
  check) check_all; ((problems == 0)) ;;
  status) each_recorded describe; if status=$(ready); then say " OK " "API ready ($status)"; else say INFO "API not ready (${status:-no PADOS answer on port $api})"; fi ;;
esac
