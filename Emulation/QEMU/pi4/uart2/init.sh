#!/bin/sh
/bin/busybox --install -s /bin
export PATH=/bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
if test -e /sys/class/tty/ttyS2/dev; then
    pair=$(cat /sys/class/tty/ttyS2/dev)
    mknod /dev/ttyS2 c "${pair%:*}" "${pair#*:}"
    exec 3<>/dev/ttyS2
    stty raw -echo 115200 min 1 time 0 <&3
    printf 'K706-UART2' >&3
    dd bs=1 count=256 <&3 >/sample 2>/dev/null
    cat /sample >&3
    echo UART2_COUNT=$(wc -c </sample)
    grep ttyS2 /proc/interrupts
    sleep 1
fi
echo UART2_END
poweroff -f
sleep 90
