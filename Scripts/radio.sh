#!/usr/bin/env bash
# K706 on the CM3588 for a person at its monitor: the manual KVM session (Scripts/cm3588.sh watch, gated by a
# passing p4) and the viewer showing only the radio's screen. Nothing here changes a run or its settings checks.
#
#   bash Scripts/radio.sh start [options of cm3588.sh watch]   VM in the background + radio screen on the monitor
#   bash Scripts/radio.sh stop                                 VM off (receipt written) and viewer closed
#   bash Scripts/radio.sh restart                              stop, then start from the unchanged disk state
#   bash Scripts/radio.sh status                               running or not, boot times of the session
#   bash Scripts/radio.sh viewer                               only (re)open the radio screen on the monitor
#
# Disk state: K706_STATE (default kvm3-clean-1, launcher after about one minute).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
cd "$ROOT"
STATE="${K706_STATE:-kvm3-clean-1}"
ACTION="${1:-status}"
shift || true
mkdir -p Local/cm3588

running() { pgrep -f 'Scripts/cm3588.py watch' > /dev/null; }
console_log() { ls -t Local/k706-qemu/runs/kvm3-*-watch.console.log 2>/dev/null | head -1; }
viewer() {
  # the launcher picks an interpreter with Tk and Pillow for the viewer (cm3588_viewer.viewer_python)
  python3 Scripts/cm3588_viewer.py --launch --screen-only > Local/cm3588/viewer-launch.out 2>&1 \
    && echo 'schermo della radio sul monitor del CM3588 (S: cruscotto, Q: chiudi)' \
    || { echo 'il visore non si è aperto: vedi Local/cm3588/viewer-launch.out' >&2; return 1; }
}

stop_vm() {
  if ! running; then
    echo 'nessuna sessione accesa'
    return 0
  fi
  bash Scripts/cm3588.sh stop > /dev/null
  for _ in $(seq 1 90); do
    running || break
    sleep 1
  done
  if running; then
    echo 'la sessione non si è fermata entro 90 s' >&2
    return 1
  fi
  echo "sessione fermata: $(grep -m1 -o '"ended_by": "[^"]*"' Local/cm3588/watch.out 2>/dev/null || echo 'vedi Local/cm3588/watch.out')"
}

start() {
  if running; then
    echo "la radio è già accesa ($(basename "$(console_log)" .console.log))"
    viewer
    return 0
  fi
  started=$(date +%s)
  setsid nohup bash Scripts/cm3588.sh watch --state "$STATE" "$@" > Local/cm3588/watch.out 2>&1 < /dev/null &
  viewer || true                          # on screen from the first second of the boot
  for _ in $(seq 1 30); do                # the gate and the state are checked before the VM starts
    sleep 1
    log=$(console_log)
    if [[ -n "$log" ]] && (( $(stat -c %Y "$log") >= started )) && running; then
      echo "radio in avvio ($STATE): launcher dopo circa un minuto · bash Scripts/radio.sh stop per spegnere"
      return 0
    fi
    if ! running; then
      echo 'avvio rifiutato:' >&2
      tail -3 Local/cm3588/watch.out >&2
      return 1
    fi
  done
  echo 'la sessione è partita ma la console non è ancora comparsa: bash Scripts/radio.sh status'
}

status() {
  if running; then
    log=$(console_log)
    echo "accesa: $(basename "$log" .console.log)"
    # only the answers (the console also echoes the typed probe, which starts with the same word)
    grep -aE '^K3_(BOOTDONE [0-9]|LAUNCHED [0-9]+ [0-9])' "$log" | sed 's/\r//; s/^K3_BOOTDONE \([0-9.]*\).*/  Android avviato a \1 s/; s/^K3_LAUNCHED [0-9]* \([0-9.]*\).*/  launcher a \1 s/' || true
  else
    echo 'spenta'
  fi
  pgrep -f 'cm3588_viewer.py' > /dev/null && echo 'visore aperto sul monitor' || echo 'visore chiuso'
}

case "$ACTION" in
  start) start "$@" ;;
  stop) stop_vm; python3 Scripts/cm3588_viewer.py --stop > /dev/null ;;
  restart) stop_vm; start "$@" ;;
  status) status ;;
  viewer) viewer ;;
  *) echo 'uso: bash Scripts/radio.sh {start|stop|restart|status|viewer}' >&2; exit 2 ;;
esac
