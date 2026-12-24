#!/usr/bin/env bash
# Headless start from SSH, full-screen viewer on the CM3588 monitor. No SSH forwarding required.
set -euo pipefail
umask 077
SOURCE=$(cd "$(dirname "$(realpath "$0")")/.." && pwd -P)
ROOT=$SOURCE
# A source-only install next to an older, qualified A10 checkout does not change that checkout.
if [[ "$SOURCE" == */Local/caros/app ]]; then
  ROOT=$(cd "$SOURCE/../../.." && pwd -P)
fi
cd "$ROOT"
C="$ROOT/Local/caros"
PY="$ROOT/Local/venv/bin/python"
MAIN="$SOURCE/Emulation/caros.py"
LOCK="$ROOT/Local/cm3588/lock"
export TMPDIR="$ROOT/Local/tmp" PYTHONPATH="$ROOT:$ROOT/Local/py" PYTHONDONTWRITEBYTECODE=1
export K706_QEMU_IMG="$ROOT/Local/k706-qemu/bin-kvm3/qemu-img"

die() {
  echo "$*" >&2
  exit 1
}

[[ $(uname -sm) == 'Linux aarch64' ]] || die 'Serve la CM3588 Linux ARM64.'
[[ -e /dev/kvm && -x "$PY" && -x "$K706_QEMU_IMG" && -f k706-bundle.json ]] || die 'Manca il banco KVM K706.'
[[ ! -L Local && ! -L "$C" && ! -L Local/k706-qemu ]] || die 'Percorsi condivisi non ammessi.'
mkdir -p "$C" Local/cm3588 "$TMPDIR"

running() {
  local pid
  [[ -s "$C/session.pid" ]] || return 1
  read -r pid < "$C/session.pid" || return 1
  [[ $pid =~ ^[0-9]+$ && -r /proc/$pid/cmdline ]] || return 1
  grep -azFxq "$MAIN" "/proc/$pid/cmdline" && grep -azFxq run "/proc/$pid/cmdline"
}

viewer() {
  running || die 'carOS non è avviato.'
  if /usr/bin/python3 -B Scripts/cm3588_viewer.py --launch --screen-only --log "$C/console.log" \
      > "$C/viewer.log" 2>&1; then
    echo 'carOS sul monitor della CM3588. F11: schermo intero. Q: chiudi solo il visore.'
  else
    die "VM attiva, errore nel visore: $C/viewer.log"
  fi
}

start_vm() {
  if running; then
    echo 'carOS è già in esecuzione.'
    viewer
    return
  fi
  [[ -s "$C/release/qemu-k706-system-aarch64.sha256" ]] || die 'Esegui prima prepare.'
  flock -n "$LOCK" true || die 'Banco occupato: arresta prima la sessione K706 in corso.'
  # Hold the same exclusive lock as A10. Never start another VM or close an A10 viewer on contention.
  setsid nohup flock -n -F "$LOCK" "$PY" -B "$MAIN" run </dev/null > "$C/session.out" 2>&1 8>&- &
  local child=$!
  for _ in $(seq 1 90); do
    sleep 1
    if running && grep -q '"qemu":' "$C/session.json"; then
      echo 'carOS: avvio a freddo, dati conservati. Puoi disconnettere SSH.'
      viewer
      return
    fi
    if ! kill -0 "$child" 2>/dev/null && ! running; then
      die "Avvio non riuscito. Vedi $C/session.out"
    fi
  done
  die 'Avvio ancora non confermato: controlla status.'
}

stop_vm() {
  if ! running; then
    echo 'carOS già spento.'
    return
  fi
  : > "$C/stop"
  for _ in $(seq 1 90); do
    if ! running; then
      if flock -n "$LOCK" true; then
        /usr/bin/python3 -B Scripts/cm3588_viewer.py --stop >/dev/null || true
      fi
      if grep -q 'shutdown-timeout' "$C/session.json"; then
        echo 'VM chiusa, Android non ha confermato lo spegnimento.' >&2
      else
        echo 'carOS spento.'
      fi
      return
    fi
    sleep 1
  done
  die 'Spegnimento non confermato: controlla status.'
}

if [[ "${1:-status}" == status ]]; then
  if running; then
    "$PY" -B "$MAIN" status
  elif flock -n "$LOCK" true; then
    echo 'carOS spento.'
  else
    echo 'Banco K706 occupato da una prova o da un’altra sessione.'
  fi
  exit 0
fi
exec 8>"$C/control.lock"
flock -n 8 || die 'Altro comando carOS in corso.'
case "$1" in
  prepare|check)
    flock -n -E 73 "$LOCK" "$PY" -B "$MAIN" "$1" || {
      rc=$?
      if [[ $rc == 73 ]]; then
        die 'Banco K706 occupato.'
      fi
      exit "$rc"
    }
    ;;
  start) start_vm ;;
  viewer) viewer ;;
  stop) stop_vm ;;
  restart)
    stop_vm
    start_vm
    ;;
  *) die 'Uso: caros.sh {prepare|check|start|stop|restart|status|viewer}' ;;
esac
