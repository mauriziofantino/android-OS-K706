#!/usr/bin/env bash
# K706 KVM/GICv3. Native ARM64 Linux, no root, no host tuning and no deployment.
set -euo pipefail
umask 077
ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
cd "$ROOT"
VOLUME="${K706_VOLUME:-/mnt/nvme}"
PHASE="${1:-help}"
shift || true
case "$PHASE" in
  build|verify|preflight|p1|p2|p3|p4|watch|stop|report) ;;
  *) echo 'usage: bash Scripts/cm3588.sh {build|verify|preflight|p1|p2|p3|p4|watch|stop|report} [options]' >&2; exit 2 ;;
esac
mountpoint -q "$VOLUME" || { echo "$VOLUME is not mounted; stopping" >&2; exit 1; }
[[ "$ROOT" == "$(realpath "$VOLUME")/"* ]] || { echo "clone outside $VOLUME" >&2; exit 1; }
[[ "$(uname -sm)" = 'Linux aarch64' ]] || { echo 'Linux ARM64 required' >&2; exit 1; }
[[ "$(git branch --show-current)" = experimental/cm3588-kvm-gicv3 ]] || { echo 'wrong branch' >&2; exit 1; }
[[ -z "$(git status --porcelain --untracked-files=no)" ]] || { echo 'tracked files modified' >&2; exit 1; }
[[ ! -L Local && ! -L Local/k706-qemu && ! -L Local/k706-qemu-unix-kvm3 ]] || { echo 'shared tree refused' >&2; exit 1; }
export TMPDIR="$ROOT/Local/tmp"
export PIP_CACHE_DIR="$ROOT/Local/pip-cache"
export XDG_CACHE_HOME="$ROOT/Local/cache"
export PYTHONDONTWRITEBYTECODE=1
if [[ -d Local/py ]]; then export PYTHONPATH="$ROOT/Local/py"; fi
export K706_QEMU_IMG="$ROOT/Local/k706-qemu/bin-kvm3/qemu-img"
mkdir -p "$TMPDIR" Local/cm3588
if [[ "$PHASE" = stop ]]; then
  # Ends a running watch session as Ctrl+C in its terminal does: the guest is stopped and the receipt written.
  : > Local/cm3588/watch.stop
  echo 'stop requested: the watch session ends within a few seconds'
  exit 0
fi
# Mutating operations must not overlap. No changes to the system's other QEMU.
exec 9>Local/cm3588/lock
flock -n 9 || { echo 'a K706 phase is already running' >&2; exit 1; }
if [[ "$PHASE" = build ]]; then
  [[ $(df -Pk . | awk 'END {print $4}') -gt 16777216 ]] || { echo 'need 16 GiB free' >&2; exit 1; }
  export K706_SDL=0 K706_VNC=1 K706_JOBS="${K706_JOBS:-4}"
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  if [[ ! -x Local/venv/bin/python ]]; then python3 -m venv Local/venv; fi
  if ! Local/venv/bin/python -c 'import unicorn, capstone, elftools, brotli, lz4'; then
    Local/venv/bin/python -m pip install --only-binary=:all: unicorn==2.1.4 capstone==5.0.6 \
      pyelftools==0.32 brotli==1.2.0 lz4==4.4.5 2>&1 | tee "Local/cm3588/deps-$stamp.log"
  fi
  if [[ -z "${K706_QEMU_TARBALL:-}" && -f Local/k706-qemu-unix/qemu-11.1.4.tar.xz ]]; then
    export K706_QEMU_TARBALL="$ROOT/Local/k706-qemu-unix/qemu-11.1.4.tar.xz"
  fi
  bash Emulation/QEMU/build-unix.sh bin-kvm3 2>&1 | tee "Local/cm3588/build-$stamp.log"
  exit 0
fi
if [[ "$PHASE" = verify ]]; then
  exec python3 -B Scripts/cm3588.py verify "$@"
fi
[[ -x Local/venv/bin/python ]] || { echo 'run the build phase first' >&2; exit 1; }
exec Local/venv/bin/python -B Scripts/cm3588.py "$PHASE" "$@"
