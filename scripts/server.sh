#!/system/bin/sh
# Coordinated ADS-B manager + RTL-TCP proxy lifecycle.
set -u

PROJECT_DIR="/data/data/com.termux/files/home/x96-rtl-sdr-server"
RTL_HOME="/data/data/com.termux/files/home/rtl-sdr"
RTL_TCP="$RTL_HOME/build/src/rtl_tcp"
PROXY="$RTL_HOME/build/src/sdr_proxy"
LIB_DIR="$RTL_HOME/build/src"
PREFIX="/data/data/com.termux/files/usr"
PYTHON="$PREFIX/bin/python"
MANAGER="$PROJECT_DIR/src/adsb_manager.py"
CONFIG="/data/local/tmp/x96-rtl-sdr/adsb-manager.json"
STATE_DIR="/data/local/tmp/x96-rtl-sdr"
PROXY_PID_FILE="$STATE_DIR/proxy.pid"
MANAGER_PID_FILE="$STATE_DIR/manager.pid"
PROXY_LOG="$STATE_DIR/proxy.log"
MANAGER_LOG="$STATE_DIR/manager.log"
PORT="1234"
BACKEND_PORT="1235"

mkdir -p "$STATE_DIR" || exit 1

is_running() {
  FILE="$1"
  [ -f "$FILE" ] || return 1
  PID="$(cat "$FILE" 2>/dev/null)"
  case "$PID" in ''|*[!0-9]*) return 1 ;; esac
  kill -0 "$PID" 2>/dev/null
}

manager_healthy() {
  "$PYTHON" -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8765/health", timeout=1).read()' >/dev/null 2>&1
}

start_manager() {
  if manager_healthy; then
    echo "ADS-B manager already healthy."
    return 0
  fi
  if is_running "$MANAGER_PID_FILE"; then
    echo "ERROR: manager PID is alive but health check failed. Inspect $MANAGER_LOG"
    return 1
  fi
  rm -f "$MANAGER_PID_FILE"
  if [ ! -x "$PYTHON" ] || [ ! -f "$MANAGER" ]; then
    echo "ERROR: Termux Python or ADS-B manager script not found."
    return 1
  fi
  if [ ! -f "$CONFIG" ]; then
    echo "ERROR: manager config missing: $CONFIG"
    echo "Create it from config/adsb-manager.example.json and set api_token."
    return 1
  fi

  export PYTHONPATH="$("$PYTHON" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
  export X96_ADSB_CONFIG="$CONFIG"
  export X96_SDR_STATE_DIR="$STATE_DIR"
  export X96_SDR_SOCKET="$STATE_DIR/control.sock"
  nohup "$PYTHON" "$MANAGER" >> "$MANAGER_LOG" 2>&1 </dev/null &
  PID=$!
  echo "$PID" > "$MANAGER_PID_FILE"

  COUNT=0
  while [ "$COUNT" -lt 15 ]; do
    if manager_healthy; then
      echo "ADS-B manager ready. PID=$PID"
      return 0
    fi
    if ! kill -0 "$PID" 2>/dev/null; then
      break
    fi
    sleep 1
    COUNT=$((COUNT + 1))
  done

  echo "ERROR: ADS-B manager did not become healthy. Log:"
  tail -n 50 "$MANAGER_LOG" 2>/dev/null
  if kill -0 "$PID" 2>/dev/null; then kill -TERM "$PID" 2>/dev/null; fi
  rm -f "$MANAGER_PID_FILE"
  return 1
}

start_proxy() {
  if is_running "$PROXY_PID_FILE"; then
    echo "ERROR: proxy PID $(cat "$PROXY_PID_FILE") is already running."
    echo "Stop the existing proxy before starting the coordinated manager/proxy pair."
    return 1
  fi
  rm -f "$PROXY_PID_FILE"
  if [ ! -x "$RTL_TCP" ] || [ ! -x "$PROXY" ]; then
    echo "ERROR: rtl_tcp or sdr_proxy binary not found."
    return 1
  fi
  export LD_LIBRARY_PATH="$LIB_DIR:$PREFIX/lib:${LD_LIBRARY_PATH:-}"
  nohup "$PROXY" "$RTL_TCP" "$PORT" "$BACKEND_PORT" "$STATE_DIR/control.sock" >> "$PROXY_LOG" 2>&1 </dev/null &
  PID=$!
  echo "$PID" > "$PROXY_PID_FILE"
  sleep 1
  if kill -0 "$PID" 2>/dev/null; then
    echo "On-demand proxy started. PID=$PID"
    echo "Client endpoint: X96_IP:$PORT"
    echo "Manager handoff is required before rtl_tcp can access the dongle."
    echo "Log: $PROXY_LOG"
    return 0
  fi
  rm -f "$PROXY_PID_FILE"
  echo "ERROR: proxy failed to start. Last log lines:"
  tail -n 50 "$PROXY_LOG" 2>/dev/null
  return 1
}

stop_one() {
  FILE="$1"
  LABEL="$2"
  if ! is_running "$FILE"; then
    rm -f "$FILE"
    echo "$LABEL is not running."
    return 0
  fi
  PID="$(cat "$FILE")"
  kill -TERM "$PID" 2>/dev/null
  COUNT=0
  while [ "$COUNT" -lt 10 ] && kill -0 "$PID" 2>/dev/null; do
    sleep 1
    COUNT=$((COUNT + 1))
  done
  if kill -0 "$PID" 2>/dev/null; then
    echo "ERROR: $LABEL did not stop; PID file retained."
    return 1
  fi
  rm -f "$FILE"
  echo "$LABEL stopped."
  return 0
}

start_server() {
  if ! start_manager; then return 1; fi
  if ! start_proxy; then
    echo "Proxy did not start. Manager remains running for diagnosis."
    return 1
  fi
}

stop_server() {
  # Stop the TCP acceptor first so no new SDR++ leases can be created.
  if ! stop_one "$PROXY_PID_FILE" "Proxy"; then return 1; fi
  # Manager is stopped only after proxy has released its active lease.
  stop_one "$MANAGER_PID_FILE" "ADS-B manager"
}

status_server() {
  if manager_healthy; then echo "MANAGER: HEALTHY (127.0.0.1:8765)"
  else echo "MANAGER: NOT HEALTHY"; fi
  if is_running "$PROXY_PID_FILE"; then
    echo "PROXY: RUNNING (PID $(cat "$PROXY_PID_FILE")), TCP $PORT"
  else
    echo "PROXY: STOPPED"
  fi
}

if [ "$(id -u)" != "0" ]; then
  echo 'Run as root: su -c "sh /path/to/server.sh status"'
  exit 1
fi

case "${1:-}" in
  start) start_server ;;
  stop) stop_server ;;
  restart) stop_server && start_server ;;
  status) status_server ;;
  log) tail -n 100 "$PROXY_LOG" 2>/dev/null ;;
  manager-log) tail -n 100 "$MANAGER_LOG" 2>/dev/null ;;
  *) echo "Usage: $0 {start|stop|restart|status|log|manager-log}"; exit 2 ;;
esac
