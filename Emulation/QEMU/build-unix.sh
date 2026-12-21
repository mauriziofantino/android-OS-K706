#!/usr/bin/env bash
# Build the customised K706 QEMU on macOS (Apple Silicon) or Linux (ARM64 or x86-64).
#
# The same pinned source as the Windows build (Emulation/QEMU/toolchain.lock.json: QEMU 11.1.4, SHA-256 checked),
# the same new device files (Emulation/QEMU/src) and the same patch series (Emulation/QEMU/patches), except the
# two patches that only concern the MSYS2/Windows build (0000, 0003). Accelerators: HVF on macOS, KVM on Linux,
# TCG everywhere. Unlike the Windows build, qemu-img is built too (the project scripts need it on these hosts).
#
# usage: Emulation/QEMU/build-unix.sh [STAGE]        (default stage: bin)
#   output: Local/k706-qemu/STAGE/qemu-k706-system-aarch64 and qemu-img, plus build-receipt.json
#   env:    K706_JOBS (parallel jobs; default: all CPUs, at most 2 on hosts with less than 6 GiB of RAM such as a
#           4 GB Raspberry Pi 4), K706_QEMU_TARBALL (an already downloaded qemu-11.1.4.tar.xz),
#           K706_VNC=1 (VNC server for a headless host, reached through an SSH tunnel),
#           K706_SDL=0 (no SDL window: headless hosts including embedded ARM64 Linux)
#
# Dependencies
#   macOS (Homebrew): brew install ninja meson pkg-config glib pixman dtc sdl2 python@3.12
#   Debian/Ubuntu:    sudo apt install build-essential ninja-build meson pkg-config libglib2.0-dev \
#                       libpixman-1-dev libfdt-dev libsdl2-dev python3-venv xz-utils curl
#   Debian/Ubuntu (headless, K706_SDL=0 K706_VNC=1): sudo apt install build-essential ninja-build \
#                       pkg-config libglib2.0-dev libpixman-1-dev libfdt-dev zlib1g-dev python3-venv xz-utils curl patch
#
# No step needs administrator rights; nothing outside the project folder is changed.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DEV="$(cd "$HERE/../.." && pwd)"
LOCAL="$DEV/Local"
STAGE="${1:-bin}"
if ! [[ "$STAGE" =~ ^bin(-[a-zA-Z0-9_-]+)?$ ]]; then
  echo "invalid stage" >&2
  exit 2
fi

VERSION="11.1.4"
SHA256="2ec793f6eb71425797906837e05f7539df2ba580810d5bcfcbb06f2dc9b07458"
URL="https://download.qemu.org/qemu-${VERSION}.tar.xz"
WINDOWS_ONLY_PATCHES="0000-configure-msys2-short-venv-path.patch 0003-scripts-symlink-install-tree-windows-fallback.patch"
WORK="$LOCAL/k706-qemu-unix"
if [ "$STAGE" = bin-kvm3 ]; then
  WORK="$LOCAL/k706-qemu-unix-kvm3"
fi
TREE="$WORK/src/qemu-${VERSION}"
BUILD="$WORK/build"
OUT="$LOCAL/k706-qemu/$STAGE"
OS="$(uname -s)"
ARCH="$(uname -m)"

if command -v sha256sum >/dev/null 2>&1; then
  sha() { sha256sum "$1" | cut -d' ' -f1; }
else
  sha() { shasum -a 256 "$1" | cut -d' ' -f1; }
fi
if [ -z "${K706_JOBS:-}" ]; then
  if [ "$OS" = "Darwin" ]; then K706_JOBS="$(sysctl -n hw.ncpu)"; else K706_JOBS="$(nproc)"; fi
  if [ "$OS" = "Linux" ] && [ "$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)" -lt 6291456 ] \
     && [ "$K706_JOBS" -gt 2 ]; then
    K706_JOBS=2          # each compiler job of QEMU can take several hundred MiB; avoid swapping on small hosts
  fi
fi

if ! [[ "$K706_JOBS" =~ ^[1-9][0-9]*$ ]]; then
  echo "K706_JOBS must be a positive integer" >&2
  exit 2
fi
mkdir -p "$WORK/src" "$OUT" "$LOCAL/tmp"
TARBALL="${K706_QEMU_TARBALL:-$WORK/qemu-${VERSION}.tar.xz}"
if [ ! -f "$TARBALL" ]; then
  echo "downloading $URL"
  curl -fL --retry 3 -o "$TARBALL.part" "$URL"
  mv "$TARBALL.part" "$TARBALL"
fi
if [ "$(sha "$TARBALL")" != "$SHA256" ]; then
  echo "SHA-256 of $TARBALL does not match the pinned $SHA256" >&2
  exit 1
fi

echo "fresh source tree in $TREE"
rm -rf "$TREE" "$BUILD"
tar -xJf "$TARBALL" -C "$WORK/src"
(cd "$HERE/src" && find . -type f -print) | while read -r file; do
  mkdir -p "$TREE/$(dirname "$file")"
  cp "$HERE/src/$file" "$TREE/$file"
done
APPLIED=""
for patch in "$HERE"/patches/*.patch; do
  name="$(basename "$patch")"
  case " $WINDOWS_ONLY_PATCHES " in
    *" $name "*) echo "skip $name (Windows/MSYS2 build only)"; continue ;;
  esac
  echo "apply $name"
  patch -d "$TREE" -p1 --forward --quiet < "$patch"
  APPLIED="$APPLIED $name"
done

ACCEL=""
DISPLAY_OPTS="--enable-sdl --disable-sdl-image --disable-gtk"
if [ "${K706_SDL:-1}" = "0" ]; then DISPLAY_OPTS="--disable-sdl --disable-sdl-image --disable-gtk"; fi
VNC_OPTS="--disable-vnc"
if [ "${K706_VNC:-0}" = "1" ]; then VNC_OPTS="--enable-vnc --disable-vnc-sasl --disable-vnc-jpeg"; fi
if [ "$OS" = "Darwin" ]; then
  ACCEL="--enable-hvf"
  DISPLAY_OPTS="$DISPLAY_OPTS --enable-cocoa"
elif [ "$OS" = "Linux" ]; then
  ACCEL="--enable-kvm"
fi

mkdir -p "$BUILD"
cd "$BUILD"
echo "configure: jobs $K706_JOBS, display $DISPLAY_OPTS, $VNC_OPTS, $ACCEL"
# shellcheck disable=SC2086
"$TREE/configure" --target-list=aarch64-softmmu --disable-docs --disable-werror --disable-download \
  $DISPLAY_OPTS $ACCEL $VNC_OPTS --disable-curses --disable-spice --disable-opengl --disable-virglrenderer \
  --disable-slirp --enable-fdt=system --disable-guest-agent --enable-tools --disable-plugins
ninja -j "$K706_JOBS" qemu-system-aarch64 qemu-img

# qemu-system-aarch64 is signed by the build on macOS with the hypervisor entitlement HVF needs; cp keeps it.
cp -f qemu-system-aarch64 "$OUT/qemu-k706-system-aarch64"
cp -f qemu-img "$OUT/qemu-img"
# Without xkbcommon the VNC server reads QEMU's pre-generated keymaps; stock.py passes -L $OUT with --vnc.
KEYMAP=none
if [ "$K706_VNC" = 1 ]; then
  mkdir -p "$OUT/keymaps"
  cp -f "$TREE/pc-bios/keymaps/en-us" "$OUT/keymaps/en-us"
  KEYMAP="$(sha "$OUT/keymaps/en-us")"
fi
if [ "$OS" = "Darwin" ]; then
  codesign -d --entitlements - "$OUT/qemu-k706-system-aarch64" 2>/dev/null | grep -q hypervisor \
    || echo "warning: the staged binary has no com.apple.security.hypervisor entitlement (HVF will refuse)" >&2
fi

ACCELS="$("$OUT/qemu-k706-system-aarch64" -accel help | tr '\n' ' ')"
MACHINE="$("$OUT/qemu-k706-system-aarch64" -machine help | grep -E '^k706 ' || true)"
if [ "$STAGE" = bin-kvm3 ]; then
  test "$OS" = Linux && test "$ARCH" = aarch64 || { echo 'Linux aarch64 required' >&2; exit 1; }
  test -n "$MACHINE" || { echo 'missing machine k706' >&2; exit 1; }
  grep -qw kvm <<<"$ACCELS" || { echo 'KVM unavailable' >&2; exit 1; }
  "$OUT/qemu-k706-system-aarch64" -help | grep -E '^-vnc ' >/dev/null || { echo 'VNC missing' >&2; exit 1; }
fi
cat > "$OUT/build-receipt.json" <<EOF
{
 "host": {"os": "$OS", "arch": "$ARCH"},
 "qemu": {"version": "$VERSION", "tarball_sha256": "$SHA256"},
 "patches_applied": "$(echo $APPLIED)",
 "patches_skipped": "$WINDOWS_ONLY_PATCHES",
 "exe": "$OUT/qemu-k706-system-aarch64",
 "exe_sha256": "$(sha "$OUT/qemu-k706-system-aarch64")",
 "qemu_img_sha256": "$(sha "$OUT/qemu-img")",
 "keymap_en_us_sha256": "$KEYMAP",
 "accelerators": "$ACCELS",
 "options": "jobs=$K706_JOBS $DISPLAY_OPTS $VNC_OPTS",
 "machine": "$MACHINE",
 "utc": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
EOF
cat "$OUT/build-receipt.json"
