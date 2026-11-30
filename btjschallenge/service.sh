#!/bin/bash
set -euo pipefail
NAME=btjschallenge
ROOT=/www/server/btjschallenge
PLUGIN=/www/server/panel/plugin/${NAME}
PIDFILE=${ROOT}/run/daemon.pid
LOG=${ROOT}/logs/daemon.log

find_python() {
  if [ -x /www/server/panel/pyenv/bin/python3 ]; then echo /www/server/panel/pyenv/bin/python3
  elif [ -x /www/server/panel/pyenv/bin/python ]; then echo /www/server/panel/pyenv/bin/python
  elif command -v python3 >/dev/null 2>&1; then command -v python3
  else command -v python
  fi
}
PY="$(find_python)"

is_running() {
  [ -f "$PIDFILE" ] || return 1
  local p
  p="$(cat "$PIDFILE" 2>/dev/null || true)"
  [[ "$p" =~ ^[0-9]+$ ]] || return 1
  kill -0 "$p" 2>/dev/null || return 1
  tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -Fq "${PLUGIN}/daemon.py"
}

case "${1:-status}" in
  start)
    mkdir -p "${ROOT}/run" "${ROOT}/logs"
    if is_running; then echo "BT JS Challenge daemon already running"; exit 0; fi
    rm -f "$PIDFILE"
    if [ ! -f "${ROOT}/config.json" ]; then echo "Missing ${ROOT}/config.json" >&2; exit 1; fi
    if id btjschallenge >/dev/null 2>&1 && command -v runuser >/dev/null 2>&1; then
      touch "$LOG"; chown btjschallenge:btjschallenge "$LOG"
      runuser -u btjschallenge -- "$PY" "${PLUGIN}/daemon.py" --config "${ROOT}/config.json" >> "$LOG" 2>&1 &
    else
      echo "Dedicated btjschallenge service user is required; reinstall plugin as root." >&2
      exit 1
    fi
    echo $! > "$PIDFILE"
    chown root:btjschallenge "$PIDFILE"; chmod 0640 "$PIDFILE"
    sleep 1
    if is_running; then echo "BT JS Challenge daemon started"; else echo "Daemon failed to start; inspect ${LOG}" >&2; exit 1; fi
    ;;
  stop)
    if is_running; then
      p="$(cat "$PIDFILE")"; kill "$p" 2>/dev/null || true
      for _ in $(seq 1 20); do kill -0 "$p" 2>/dev/null || break; sleep 0.2; done
    fi
    rm -f "$PIDFILE"
    echo "BT JS Challenge daemon stopped"
    ;;
  restart)
    "$0" stop
    "$0" start
    ;;
  status)
    if is_running; then echo "running (pid $(cat "$PIDFILE"))"; exit 0; fi
    echo "stopped"; exit 1
    ;;
  *) echo "Usage: $0 {start|stop|restart|status}" >&2; exit 2 ;;
esac
