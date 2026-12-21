#!/usr/bin/env bash
# EXPERIMENTAL: A10_EMU on a Raspberry Pi 4 with KVM and the GICv2 variant of the k706 machine
# (branch experimental/pi4-kvm-gicv2, Documentation/PI4_KVM_GICV2.md). Never used for STOCK.
#
# usage: Scripts/pi4_kvm.sh PHASE [extra stock.py options]
#   preflight   host checks only (KVM, GIC, AArch32 EL0, memory, disk, staged QEMU, refusals)
#   p1          kernel boot only: 240 s, no console commands (GIC, timers, PSCI, 4 CPUs)
#   p3          Android init: 1200 s with the AArch32 probe and service states on the console
#   p4          framework boot: up to 14400 s, demo-free, screendumps, VNC on 127.0.0.1:5900
# env: K706_STATE (default a10emu-start-a2d954a5), K706_SMP (4), K706_MEM (2048), K706_DPU_HZ (10),
#      K706_STAGE (bin-gicv2)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DEV="$(cd "$HERE/.." && pwd)"
PHASE="${1:-preflight}"
shift || true
STATE="${K706_STATE:-a10emu-start-a2d954a5}"
SMP="${K706_SMP:-4}"
MEM="${K706_MEM:-2048}"
DPU_HZ="${K706_DPU_HZ:-10}"
STAGE="${K706_STAGE:-bin-gicv2}"
QEMU="$DEV/Local/k706-qemu/$STAGE/qemu-k706-system-aarch64"
LOG="$DEV/Local/pi4-logs"
mkdir -p "$LOG"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

preflight() {
  echo "== host"; uname -a; nproc; free -m; df -h "$DEV" | tail -1
  echo "== KVM"; ls -l /dev/kvm; [ -r /dev/kvm ] && [ -w /dev/kvm ] || { echo "FAIL: /dev/kvm not accessible" >&2; exit 1; }
  echo "== AArch32 EL0 (host)"; dmesg 2>/dev/null | grep -i '32-bit EL0' || echo "(dmesg not readable: check with sudo)"
  echo "== GIC (host)"; grep -i gic /proc/interrupts | head -3 || true
  echo "== thermal"; cat /sys/class/thermal/thermal_zone0/temp; vcgencmd get_throttled 2>/dev/null || true
  echo "== staged QEMU"; [ -x "$QEMU" ] || { echo "FAIL: $QEMU missing (Emulation/QEMU/build-unix.sh $STAGE)" >&2; exit 1; }
  "$QEMU" -accel help | tr '\n' ' '; echo
  "$QEMU" -machine k706,help | grep -E 'gic-version|el3' || { echo "FAIL: k706 without gic-version" >&2; exit 1; }
  echo "== refusals (each must be refused at once; exit 124 would mean the machine started)"
  for machine in k706,gic-version=3,el3=off k706,gic-version=2 k706,el3=off,gic-version=4; do
    rc=0
    timeout 15 "$QEMU" -machine "$machine" -accel kvm -cpu host -smp 1 -m 128M -nodefaults -display none -S \
      -monitor none </dev/null >"$LOG/refusal.txt" 2>&1 || rc=$?
    echo "$machine: exit $rc: $(tail -1 "$LOG/refusal.txt")"
  done
  echo "== GICv2 machine under KVM (paused, then quit)"
  timeout 20 "$QEMU" -machine k706,el3=off,gic-version=2 -accel kvm -cpu host -smp "$SMP" -m 256M -nodefaults \
    -display none -S -monitor stdio <<<'info kvm
info mtree -f
quit' | grep -E 'kvm support|gic|12000000|12010000' | head -12
  python3 "$DEV/Scripts/k706_bundle.py" verify --bundle "$DEV" >/dev/null && echo "bundle: verified" \
    || echo "bundle: NOT verified (see Scripts/k706_bundle.py verify)"
}

run_stock() {
  local seconds="$1"; shift
  python3 -B "$DEV/Emulation/stock.py" --profile k706 --from-state "$STATE" --mcu firmware --accel kvm \
    --gic-version 2 --smp "$SMP" --mem "$MEM" --display dpu --dpu-refresh-hz "$DPU_HZ" --qemu-stage "$STAGE" \
    --seconds "$seconds" --run-overlay "pi4-$PHASE.qcow2" "$@" 2>&1 | tee "$LOG/$PHASE-$STAMP.log"
}

monitor() {     # host load, memory, temperature and throttling every 30 s while a phase runs
  while sleep 30; do
    echo "$(date -u +%T) load=$(cut -d' ' -f1-3 /proc/loadavg) mem_avail_mib=$(( $(awk '/MemAvailable/ {print $2}' /proc/meminfo) / 1024 )) \
swap_used_mib=$(free -m | awk '/Swap/ {print $3}') temp_mC=$(cat /sys/class/thermal/thermal_zone0/temp) \
throttled=$(vcgencmd get_throttled 2>/dev/null | cut -d= -f2)"
  done >> "$LOG/$PHASE-$STAMP.host.log"
}

case "$PHASE" in
  preflight) preflight ;;
  p1) monitor & MON=$!; trap 'kill $MON' EXIT; run_stock 240 "$@" ;;
  p3) monitor & MON=$!; trap 'kill $MON' EXIT
      run_stock 1200 --console-cmd "o=\$(/system/bin/dhcpcd --version 2>&1); echo K706-AARCH32 rc=\$? \$o | head -c 120; \
dmesg | grep -c '32-bit EL0'; getprop | grep -E 'init.svc.(zygote|zygote_secondary|surfaceflinger|vendor.audio-hal-2-0|media|cameraserver|gocsdk_zj)'" "$@" ;;
  p4) monitor & MON=$!; trap 'kill $MON' EXIT
      run_stock 14400 --vnc 127.0.0.1:0 --screendump-at 600 --screendump-at 1800 --screendump-at 3600 "$@" ;;
  *) echo "unknown phase $PHASE (preflight, p1, p3, p4)" >&2; exit 2 ;;
esac
