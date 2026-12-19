/*
 * K706 NEXT A10_EMU init-sockbuf (W-39 option C) - testbench only, NOT part of the original firmware.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * The original Android 10 init of the K706 carries an Android-11-style property service: a property-service
 * thread sends every property change to init's main thread over an AF_UNIX SOCK_SEQPACKET socket pair that
 * StartPropertyService() creates. When a burst of changes fills that socket's send buffer while the main
 * thread itself waits for the reply to a property_set of its own, the two threads wait for each other for
 * ever (KNOWN_ISSUES 53, E-S3-INIT-DEADLOCK). The send buffer of a new AF_UNIX socket is the kernel default
 * net.core.wmem_default.
 *
 * As the kernel's first process (rdinit=/k706-sockbuf) this program raises net.core.wmem_default, measures
 * the effect on a SOCK_SEQPACKET socket pair before and after (SO_SNDBUF and the number of 128-byte messages
 * that fit before EAGAIN), writes one line to the kernel log, and executes the original /init with the same
 * arguments and environment. An `on early-init` action of the A10_EMU vendor layer restores the kernel
 * default, so only the sockets init creates before that action keep the larger buffer.
 *
 *   k706-sockbuf            as PID 1 from the ramdisk: raise, measure, log, exec /init
 *   k706-sockbuf probe      measure the current default only and print it (no change)
 *
 * Freestanding AArch64 Linux code: raw system calls, no C library.
 */
#ifndef K706_WMEM
#define K706_WMEM 8388608
#endif

typedef unsigned long size_t;

#define SYS_mkdirat 34
#define SYS_unlinkat 35
#define SYS_mknodat 33
#define SYS_umount2 39
#define SYS_mount 40
#define SYS_openat 56
#define SYS_close 57
#define SYS_read 63
#define SYS_write 64
#define SYS_exit 93
#define SYS_socketpair 199
#define SYS_sendto 206
#define SYS_getsockopt 209
#define SYS_execve 221

#define AT_FDCWD (-100)
#define O_RDONLY 0
#define O_WRONLY 1
#define O_CLOEXEC 0x80000
#define AF_UNIX 1
#define SOCK_SEQPACKET 5
#define SOL_SOCKET 1
#define SO_SNDBUF 7
#define MSG_DONTWAIT 0x40
#define S_IFCHR 0020000

static long syscall6(long n, long a, long b, long c, long d, long e, long f)
{
    register long x8 __asm__("x8") = n;
    register long x0 __asm__("x0") = a;
    register long x1 __asm__("x1") = b;
    register long x2 __asm__("x2") = c;
    register long x3 __asm__("x3") = d;
    register long x4 __asm__("x4") = e;
    register long x5 __asm__("x5") = f;
    __asm__ volatile("svc #0"
                     : "+r"(x0)
                     : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5)
                     : "memory", "cc");
    return x0;
}

static size_t length(const char *text)
{
    size_t n = 0;
    while (text[n]) {
        n++;
    }
    return n;
}

static int same(const char *a, const char *b)
{
    while (*a && *a == *b) {
        a++;
        b++;
    }
    return *a == *b;
}

/* Append text to a fixed buffer, always leaving room for the terminating zero. */
static void put(char *buffer, size_t *used, size_t capacity, const char *text)
{
    while (*text && *used + 1 < capacity) {
        buffer[(*used)++] = *text++;
    }
    buffer[*used] = 0;
}

static void put_number(char *buffer, size_t *used, size_t capacity, long value)
{
    char digits[24];
    int count = 0;
    unsigned long magnitude = value < 0 ? (unsigned long)(-value) : (unsigned long)value;
    if (value < 0) {
        put(buffer, used, capacity, "-");
    }
    do {
        digits[count++] = (char)('0' + magnitude % 10);
        magnitude /= 10;
    } while (magnitude && count < 23);
    while (count) {
        char one[2] = {digits[--count], 0};
        put(buffer, used, capacity, one);
    }
}

static long read_number(const char *path)
{
    char text[32];
    long fd = syscall6(SYS_openat, AT_FDCWD, (long)path, O_RDONLY | O_CLOEXEC, 0, 0, 0);
    long value = 0;
    long count;
    if (fd < 0) {
        return fd;
    }
    count = syscall6(SYS_read, fd, (long)text, sizeof(text) - 1, 0, 0, 0);
    syscall6(SYS_close, fd, 0, 0, 0, 0, 0);
    if (count <= 0) {
        return -1;
    }
    for (long i = 0; i < count && text[i] >= '0' && text[i] <= '9'; i++) {
        value = value * 10 + (text[i] - '0');
    }
    return value;
}

static long write_text(const char *path, const char *text)
{
    long fd = syscall6(SYS_openat, AT_FDCWD, (long)path, O_WRONLY | O_CLOEXEC, 0, 0, 0);
    long result;
    if (fd < 0) {
        return fd;
    }
    result = syscall6(SYS_write, fd, (long)text, (long)length(text), 0, 0, 0);
    syscall6(SYS_close, fd, 0, 0, 0, 0, 0);
    return result;
}

/* A fresh SOCK_SEQPACKET pair, as init's StartPropertyService creates it: its SO_SNDBUF and the number of
 * 128-byte messages the sender can queue before EAGAIN (nothing is read on the other end). */
static void measure(long *sndbuf, long *messages)
{
    int fds[2];
    int value = 0;
    unsigned int size = sizeof(value);
    char message[128];
    long count = 0;
    for (int i = 0; i < 128; i++) {
        message[i] = (char)i;
    }
    *sndbuf = -1;
    *messages = -1;
    if (syscall6(SYS_socketpair, AF_UNIX, SOCK_SEQPACKET | O_CLOEXEC, 0, (long)fds, 0, 0) < 0) {
        return;
    }
    if (syscall6(SYS_getsockopt, fds[0], SOL_SOCKET, SO_SNDBUF, (long)&value, (long)&size, 0) == 0) {
        *sndbuf = value;
    }
    while (count < 1000000 &&
           syscall6(SYS_sendto, fds[0], (long)message, sizeof(message), MSG_DONTWAIT, 0, 0) == sizeof(message)) {
        count++;
    }
    *messages = count;
    syscall6(SYS_close, fds[0], 0, 0, 0, 0, 0);
    syscall6(SYS_close, fds[1], 0, 0, 0, 0, 0);
}

static void kernel_log(const char *line)
{
    /* No /dev yet: a private character node for /dev/kmsg (1, 11) in the ramdisk root, removed at once. */
    const char *node = "/k706-sockbuf-kmsg";
    long fd;
    syscall6(SYS_mknodat, AT_FDCWD, (long)node, S_IFCHR | 0600, (1 << 8) | 11, 0, 0);
    fd = syscall6(SYS_openat, AT_FDCWD, (long)node, O_WRONLY | O_CLOEXEC, 0, 0, 0);
    if (fd >= 0) {
        syscall6(SYS_write, fd, (long)line, (long)length(line), 0, 0, 0);
        syscall6(SYS_close, fd, 0, 0, 0, 0, 0);
    }
    syscall6(SYS_unlinkat, AT_FDCWD, (long)node, 0, 0, 0, 0);
}

static void report(char *line, size_t *used, size_t capacity, long wmem, long sndbuf, long messages)
{
    put(line, used, capacity, "wmem_default ");
    put_number(line, used, capacity, wmem);
    put(line, used, capacity, " SO_SNDBUF ");
    put_number(line, used, capacity, sndbuf);
    put(line, used, capacity, " messages128 ");
    put_number(line, used, capacity, messages);
}

static const char WMEM[] = "/proc/sys/net/core/wmem_default";

void k706_main(long *stack)
{
    long argc = stack[0];
    char **argv = (char **)(stack + 1);
    char **envp = argv + argc + 1;
    char line[512];
    size_t used = 0;
    long before, after, sndbuf_before, messages_before, sndbuf_after, messages_after, written;
    char target[24];
    size_t target_used = 0;

    if (argc > 1 && same(argv[1], "probe")) {
        long sndbuf, messages;
        measure(&sndbuf, &messages);
        put(line, &used, sizeof(line), "k706-sockbuf probe: ");
        report(line, &used, sizeof(line), read_number(WMEM), sndbuf, messages);
        put(line, &used, sizeof(line), "\n");
        syscall6(SYS_write, 1, (long)line, (long)used, 0, 0, 0);
        syscall6(SYS_exit, 0, 0, 0, 0, 0, 0);
    }

    syscall6(SYS_mkdirat, AT_FDCWD, (long)"/proc", 0555, 0, 0, 0);
    long mounted = syscall6(SYS_mount, (long)"proc", (long)"/proc", (long)"proc", 0, 0, 0) == 0;
    before = read_number(WMEM);
    measure(&sndbuf_before, &messages_before);
    put_number(target, &target_used, sizeof(target), K706_WMEM);
    put(target, &target_used, sizeof(target), "\n");
    written = write_text(WMEM, target);
    after = read_number(WMEM);
    measure(&sndbuf_after, &messages_after);

    put(line, &used, sizeof(line), "<6>k706-sockbuf (A10_EMU W-39 C, testbench): before: ");
    report(line, &used, sizeof(line), before, sndbuf_before, messages_before);
    put(line, &used, sizeof(line), "; after: ");
    report(line, &used, sizeof(line), after, sndbuf_after, messages_after);
    put(line, &used, sizeof(line), written > 0 && after == K706_WMEM ? "; applied" : "; NOT APPLIED");
    put(line, &used, sizeof(line), "; exec /init\n");
    if (mounted) {
        /* proc is mounted only to write the sysctl; first-stage init mounts it itself */
        syscall6(SYS_umount2, (long)"/proc", 0, 0, 0, 0, 0);
    }
    kernel_log(line);

    argv[0] = "/init";
    syscall6(SYS_execve, (long)"/init", (long)argv, (long)envp, 0, 0, 0);
    kernel_log("<3>k706-sockbuf: exec /init failed\n");
    syscall6(SYS_exit, 127, 0, 0, 0, 0, 0);
}

__asm__(".text\n"
        ".global _start\n"
        "_start:\n"
        "    mov x29, #0\n"
        "    mov x30, #0\n"
        "    mov x0, sp\n"
        "    and sp, x0, #-16\n"
        "    bl k706_main\n"
        "1:  b 1b\n");
