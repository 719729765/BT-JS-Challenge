#!/bin/bash
set -euo pipefail
NAME=btjschallenge
ROOT=/www/server/btjschallenge
PLUGIN=/www/server/panel/plugin/${NAME}
PIDFILE=${ROOT}/run/daemon.pid
LOG=${ROOT}/logs/daemon.log
PYFILE=${ROOT}/python.path

find_panel_python() {
  local candidate saved name
  if [ -r "$PYFILE" ]; then
    saved="$(head -n 1 "$PYFILE" 2>/dev/null || true)"
    if [ -n "$saved" ] && [ -x "$saved" ] && "$saved" -c 'import sys,sqlite3,http.server,ipaddress; assert sys.version_info >= (3,7)' >/dev/null 2>&1; then echo "$saved"; return 0; fi
  fi
  local candidates=(/www/server/panel/pyenv/bin/python3 /www/server/panel/pyenv/bin/python /usr/bin/python3 /usr/local/bin/python3 /usr/bin/python3.13 /usr/bin/python3.12 /usr/bin/python3.11 /usr/bin/python3.10 /usr/bin/python3.9 /usr/bin/python3.8 /usr/bin/python3.7)
  for candidate in "${candidates[@]}"; do
    if [ -x "$candidate" ] && "$candidate" -c 'import sys,sqlite3,http.server,ipaddress; assert sys.version_info >= (3,7)' >/dev/null 2>&1; then echo "$candidate"; return 0; fi
  done
  for name in python3.13 python3.12 python3.11 python3.10 python3.9 python3.8 python3.7 python3; do
    candidate="$(command -v "$name" 2>/dev/null || true)"
    if [ -n "$candidate" ] && "$candidate" -c 'import sys,sqlite3,http.server,ipaddress; assert sys.version_info >= (3,7)' >/dev/null 2>&1; then echo "$candidate"; return 0; fi
  done
  return 1
}
is_running() {
  [ -f "$PIDFILE" ] || return 1
  local p
  p="$(cat "$PIDFILE" 2>/dev/null || true)"
  [[ "$p" =~ ^[0-9]+$ ]] || return 1
  kill -0 "$p" 2>/dev/null || return 1
  tr '\\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -Fq "${PLUGIN}/daemon.py"
}
case "${1:-status}" in
 start)
  mkdir -p "$ROOT/run" "$ROOT/logs"
  if is_running; then echo "BT JS Challenge daemon already running"; exit 0; fi
  rm -f "$PIDFILE"
  [ -f "$ROOT/config.json" ] || { echo "Missing $ROOT/config.json" >&2; exit 1; }
  PY="$(find_panel_python || true)"
  [ -n "$PY" ] || { echo "No usable Python 3.7+ in Baota/Python environment." >&2; exit 1; }
  printf '%s\\n' "$PY" > "$PYFILE"
  touch "$LOG"
  "$PY" "${PLUGIN}/daemon.py" --config "${ROOT}/config.json" >> "$LOG" 2>&1 &
  echo $! > "$PIDFILE"
  sleep 1
  if is_running; then echo "BT JS Challenge daemon started with $PY (Baota generic mode)"; else echo "Daemon failed; inspect $LOG" >&2; exit 1; fi
  ;;
 stop)
  if is_running; then
   p="$(cat "$PIDFILE")"; kill "$p" 2>/dev/null || true
   for _ in $(seq 1 20); do kill -0 "$p" 2>/dev/null || break; sleep 0.2; done
  fi
  rm -f "$PIDFILE"
  echo "BT JS Challenge daemon stopped"
  ;;
 restart) /bin/bash "$0" stop; /bin/bash "$0" start ;;
 status) if is_running; then echo "running (pid $(cat "$PIDFILE"))"; exit 0; fi; echo "stopped"; exit 1 ;;
 *) echo "Usage: $0 {start|stop|restart|status}" >&2; exit 2 ;;
esac
