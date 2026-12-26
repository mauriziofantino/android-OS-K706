umask 077
lab=$HOME/k706-pi4-lab
stage=$lab/Local/caros-pi-stage
q=$lab/Local/k706-qemu-unix
bin=$lab/Local/k706-qemu/bin-gicv2
new=$HOME/caros-pi4-cm
export PATH=$PATH:/usr/sbin
cd "$new"
export PYTHONPATH=$stage:$stage/Emulation
export K706_QEMU_IMG=$bin/qemu-img
export PYTHONDONTWRITEBYTECODE=1
export PATH=$new/env/bin:$bin:$PATH
export PYTHONPATH=$new:$PYTHONPATH
work="$new/gl140"
src="$q/src/qemu-11.1.4"
export LD_LIBRARY_PATH="$work/deps/usr/lib/aarch64-linux-gnu:$new/K13-gpu/runtime/usr/lib/aarch64-linux-gnu"
export PKG_CONFIG_PATH="$work/deps/usr/lib/aarch64-linux-gnu/pkgconfig"
export XDG_RUNTIME_DIR="$work"
export MESA_SHADER_CACHE_DIR="$work/cache"
set -eu
run=$1
base=$2
if ss -Hlnt 'sport = :5902' | grep -q 5902; then
    echo 'VNC port busy'
    exit 1
fi
if [ "${K706_VEHICLE:-0}" = 1 ]; then
    vehicle_root=${K706_VEHICLE_ROOT:-$new/vehicle}
    : "${K706_QF05_V08:?Indicare il percorso assoluto del firmware V08 sulla Pi}"
    test -f "$vehicle_root/Testbench/vehicle.py"
    test -f "$vehicle_root/Testbench/vehicle.html"
    if ss -Hlnt 'sport = :8707' | grep -q 8707; then
        echo 'Porta cruscotto occupata'
        exit 1
    fi
    (cd "$vehicle_root" && python3 -B -c 'from MCU.qf05 import firmware; firmware("caros")')
fi
python3 -u uart2/setup.py "$run" "$base"
if [ "${K706_VEHICLE:-0}" = 1 ]; then
    # The overlay has its own UART0 endpoint. Never run a second MCU relay.
    nohup python3 -u "$vehicle_root/Testbench/vehicle.py" "$run" </dev/null >"$run/qemu.log" 2>&1 &
    vehicle_pid=$!
    for attempt in $(seq 1 180); do
        if grep -qs 'connected' "$run/mcu.json"; then
            break
        fi
        kill -0 "$vehicle_pid" || { echo "Avvio non riuscito: $run/qemu.log"; exit 1; }
        sleep 1
    done
else
    nohup nice -n 5 python3 -u relay140.py "$run" </dev/null >"$run/relay.log" 2>&1 &
    relay=$!
    for attempt in $(seq 1 120); do
        if test -s "$run/mcu.json"; then
            break
        fi
        kill -0 "$relay"
        sleep 1
    done
    grep -q 'ready' "$run/mcu.json"
    nohup python3 run-caros.py "$run" </dev/null >"$run/qemu.log" 2>&1 &
fi
for attempt in $(seq 1 20); do
    if grep -qE 'connected|running' "$run/mcu.json"; then
        break
    fi
    sleep 1
done
grep -qE 'connected|running' "$run/mcu.json"
for retry in $(seq 1 25); do
    if test -S "$run/qmp.sock"; then
        break
    fi
    sleep 1
done
python3 qmp.py "$run" start query-vnc
nohup python3 space-caros.py "$run" </dev/null >"$run/space.log" 2>&1 &
nohup python3 -u uart2/recover.py "$run" </dev/null >"$run/input-recovery.log" 2>&1 &
