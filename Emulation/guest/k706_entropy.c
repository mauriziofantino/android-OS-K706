/*
 * K706 NEXT A10_EMU_KVM_GICV3 early entropy shim - testbench only, NOT part of the original firmware.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * The original K706 kernel has no hardware RNG driver (CONFIG_HW_RANDOM is not set), no rng-seed support and
 * no random.trust_cpu; it credits entropy only from device interrupts. On the virtual machine the CRNG was
 * initialised after about 220 s and every early getrandom() caller waited for it, e2fsck of userdata first.
 *
 * As the kernel's first process (rdinit=/k706-entropy) this program reads K706_BYTES bytes from the testbench
 * entropy UART (ttyS4: QEMU sprd-uart "entropy-source", bytes of the host's random generator at the line rate)
 * and adds them to the kernel's input pool with RNDADDENTROPY, crediting K706_BITS_PER_BYTE bits per byte
 * (half of what they carry). It writes one line to the kernel log and executes the next first process
 * (/k706-sockbuf, else /init) with the same arguments and environment. The bytes go only to the input pool:
 * the buffers are cleared, the private sysfs mount and device nodes are removed. Any failure is logged and
 * the boot goes on without credit (the kernel then waits for interrupt entropy as before).
 *
 * The original kernel has no devtmpfs: the device numbers of ttyS4 come from a private sysfs mount, the
 * fixed ones (random 1:8, kmsg 1:11) are known.
 *
 * Freestanding AArch64 Linux code: raw system calls, no C library.
 */
#ifndef K706_BYTES
#define K706_BYTES 128
#endif
#ifndef K706_BITS_PER_BYTE
#define K706_BITS_PER_BYTE 4
#endif

typedef unsigned long size_t;

#define SYS_ioctl 29
#define SYS_mknodat 33
#define SYS_mkdirat 34
#define SYS_unlinkat 35
#define SYS_umount2 39
#define SYS_mount 40
#define SYS_openat 56
#define SYS_close 57
#define SYS_read 63
#define SYS_write 64
#define SYS_exit 93
#define SYS_execve 221

#define AT_FDCWD (-100)
#define AT_REMOVEDIR 0x200
#define O_RDONLY 0
#define O_WRONLY 1
#define O_RDWR 2
#define O_NOCTTY 0400
#define O_CLOEXEC 0x80000
#define S_IFCHR 0020000

#define TCGETS 0x5401
#define TCSETS 0x5402
#define TCFLSH 0x540b
#define TCIFLUSH 0
#define CSIZE 0000060
#define CS8 0000060
#define CSTOPB 0000100
#define CREAD 0000200
#define PARENB 0000400
#define CLOCAL 0004000
#define VTIME 5
#define VMIN 6

#define RNDGETENTCNT 0x80045200      /* _IOR('R', 0x00, int) */
#define RNDADDENTROPY 0x40085203     /* _IOW('R', 0x03, int[2]) */

struct termios_k {
    unsigned int c_iflag;
    unsigned int c_oflag;
    unsigned int c_cflag;
    unsigned int c_lflag;
    unsigned char c_line;
    unsigned char c_cc[19];
};

struct pool_info {
    int entropy_count;
    int buf_size;
    unsigned char buf[K706_BYTES];
};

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

/* Clear secrets with stores the compiler cannot drop. */
static void wipe(void *memory, size_t size)
{
    volatile unsigned char *bytes = (volatile unsigned char *)memory;
    while (size--) {
        *bytes++ = 0;
    }
}

/* The mknodat device argument: the kernel's new_decode_dev() encoding. */
static long encode_dev(long major, long minor)
{
    return (minor & 0xff) | (major << 8) | ((minor & ~0xffL) << 12);
}

static long private_node(const char *path, long major, long minor)
{
    syscall6(SYS_unlinkat, AT_FDCWD, (long)path, 0, 0, 0, 0);
    return syscall6(SYS_mknodat, AT_FDCWD, (long)path, S_IFCHR | 0600, encode_dev(major, minor), 0, 0);
}

static void kernel_log(const char *line)
{
    const char *node = "/k706-entropy-kmsg";
    long fd;
    if (private_node(node, 1, 11) == 0) {
        fd = syscall6(SYS_openat, AT_FDCWD, (long)node, O_WRONLY | O_CLOEXEC, 0, 0, 0);
        if (fd >= 0) {
            syscall6(SYS_write, fd, (long)line, (long)length(line), 0, 0, 0);
            syscall6(SYS_close, fd, 0, 0, 0, 0, 0);
        }
    }
    syscall6(SYS_unlinkat, AT_FDCWD, (long)node, 0, 0, 0, 0);
}

/* "MAJOR:MINOR" of /sys/class/tty/ttyS4/dev from a private sysfs mount; 0 on success. */
static long tty_numbers(long *major, long *minor)
{
    const char *mountpoint = "/k706-entropy-sys";
    char text[32];
    long fd, count, result = -1;
    syscall6(SYS_mkdirat, AT_FDCWD, (long)mountpoint, 0500, 0, 0, 0);
    if (syscall6(SYS_mount, (long)"sysfs", (long)mountpoint, (long)"sysfs", 0, 0, 0) != 0) {
        syscall6(SYS_unlinkat, AT_FDCWD, (long)mountpoint, AT_REMOVEDIR, 0, 0, 0);
        return -2;
    }
    fd = syscall6(SYS_openat, AT_FDCWD, (long)"/k706-entropy-sys/class/tty/ttyS4/dev", O_RDONLY | O_CLOEXEC, 0, 0, 0);
    if (fd >= 0) {
        count = syscall6(SYS_read, fd, (long)text, sizeof(text) - 1, 0, 0, 0);
        syscall6(SYS_close, fd, 0, 0, 0, 0, 0);
        if (count > 0) {
            long i = 0, value = 0;
            text[count] = 0;
            while (text[i] >= '0' && text[i] <= '9') {
                value = value * 10 + (text[i++] - '0');
            }
            if (text[i] == ':') {
                *major = value;
                value = 0;
                i++;
                while (text[i] >= '0' && text[i] <= '9') {
                    value = value * 10 + (text[i++] - '0');
                }
                *minor = value;
                result = 0;
            }
        }
    } else {
        result = -3;
    }
    syscall6(SYS_umount2, (long)mountpoint, 0, 0, 0, 0, 0);
    syscall6(SYS_unlinkat, AT_FDCWD, (long)mountpoint, AT_REMOVEDIR, 0, 0, 0);
    return result;
}

/* Read up to K706_BYTES raw bytes from the entropy UART; the number read, or a negative step code. */
static long read_line(unsigned char *buffer)
{
    const char *node = "/k706-entropy-tty";
    struct termios_k t;
    long major = 0, minor = 0, fd, got = 0, quiet = 0, n;
    long status = tty_numbers(&major, &minor);
    if (status != 0) {
        return status * 10;
    }
    if (private_node(node, major, minor) != 0) {
        return -40;
    }
    fd = syscall6(SYS_openat, AT_FDCWD, (long)node, O_RDWR | O_NOCTTY | O_CLOEXEC, 0, 0, 0);
    syscall6(SYS_unlinkat, AT_FDCWD, (long)node, 0, 0, 0, 0);
    if (fd < 0) {
        return -50;
    }
    if (syscall6(SYS_ioctl, fd, TCGETS, (long)&t, 0, 0, 0) != 0) {
        syscall6(SYS_close, fd, 0, 0, 0, 0, 0);
        return -60;
    }
    t.c_iflag = 0;                 /* no CR/NL mapping, no XON/XOFF, no stripping */
    t.c_oflag = 0;
    t.c_lflag = 0;                 /* no canonical mode, echo or signals */
    t.c_cflag = (t.c_cflag & ~(CSIZE | CSTOPB | PARENB)) | CS8 | CREAD | CLOCAL;
    t.c_cc[VMIN] = 0;
    t.c_cc[VTIME] = 5;             /* 0.5 s per read: never wait for ever */
    if (syscall6(SYS_ioctl, fd, TCSETS, (long)&t, 0, 0, 0) != 0) {
        syscall6(SYS_close, fd, 0, 0, 0, 0, 0);
        return -70;
    }
    /* Bytes taken before raw mode may have been altered by the line discipline: drop them. */
    syscall6(SYS_ioctl, fd, TCFLSH, TCIFLUSH, 0, 0, 0);
    while (got < K706_BYTES && quiet < 4) {
        n = syscall6(SYS_read, fd, (long)(buffer + got), K706_BYTES - got, 0, 0, 0);
        if (n > 0) {
            got += n;
            quiet = 0;
        } else {
            quiet++;
        }
    }
    syscall6(SYS_close, fd, 0, 0, 0, 0, 0);
    return got;
}

static long pool_bits(long fd)
{
    int bits = -1;
    if (syscall6(SYS_ioctl, fd, RNDGETENTCNT, (long)&bits, 0, 0, 0) != 0) {
        return -1;
    }
    return bits;
}

void k706_main(long *stack)
{
    long argc = stack[0];
    char **argv = (char **)(stack + 1);
    char **envp = argv + argc + 1;
    struct pool_info info;
    char line[256];
    size_t used = 0;
    long got, fd, before = -1, after = -1, credited = 0, status = 0;
    const char *random = "/k706-entropy-random";

    put(line, &used, sizeof(line), "<6>k706-entropy (A10_EMU_KVM_GICV3, testbench): ");
    got = read_line(info.buf);
    if (got > 0) {
        if (private_node(random, 1, 8) == 0) {
            fd = syscall6(SYS_openat, AT_FDCWD, (long)random, O_WRONLY | O_CLOEXEC, 0, 0, 0);
            syscall6(SYS_unlinkat, AT_FDCWD, (long)random, 0, 0, 0, 0);
            if (fd >= 0) {
                info.entropy_count = (int)(got * K706_BITS_PER_BYTE);
                info.buf_size = (int)got;
                before = pool_bits(fd);
                status = syscall6(SYS_ioctl, fd, RNDADDENTROPY, (long)&info, 0, 0, 0);
                after = pool_bits(fd);
                syscall6(SYS_close, fd, 0, 0, 0, 0, 0);
                credited = status == 0 ? got * K706_BITS_PER_BYTE : 0;
            } else {
                status = fd;
            }
        } else {
            status = -80;
        }
    }
    wipe(&info, sizeof(info));

    put(line, &used, sizeof(line), "ttyS4 ");
    put_number(line, &used, sizeof(line), got);
    put(line, &used, sizeof(line), " bytes, credited ");
    put_number(line, &used, sizeof(line), credited);
    put(line, &used, sizeof(line), " bits, input pool ");
    put_number(line, &used, sizeof(line), before);
    put(line, &used, sizeof(line), " -> ");
    put_number(line, &used, sizeof(line), after);
    put(line, &used, sizeof(line), " bits");
    if (got <= 0 || status != 0) {
        put(line, &used, sizeof(line), "; NOT CREDITED, step ");
        put_number(line, &used, sizeof(line), got <= 0 ? got : status);
    }
    put(line, &used, sizeof(line), "\n");
    kernel_log(line);

    syscall6(SYS_execve, (long)"/k706-sockbuf", (long)argv, (long)envp, 0, 0, 0);
    syscall6(SYS_execve, (long)"/init", (long)argv, (long)envp, 0, 0, 0);
    kernel_log("<3>k706-entropy: exec /k706-sockbuf and /init failed\n");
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
