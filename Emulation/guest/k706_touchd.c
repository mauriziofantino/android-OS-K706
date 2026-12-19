/*
 * K706 NEXT A10_EMU touch bridge daemon - testbench only, NOT part of the original firmware.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * The original K706 reads its touchscreen through an I2C touch controller, which the testbench does not
 * model. For the interactive demo the K706 QEMU machine (-machine k706,touch-bridge=on) adds a testbench
 * UART whose model turns the mouse and keyboard of the QEMU window into 8-byte packets
 * (Emulation/QEMU/src/hw/char/sprd_uart.c, "input bridge"):
 *   0 0xa5   1 type (1 pointer, 2 key)   2 pointer: bit 0 touching / key: 1 down, 0 up
 *   3-4 x or Linux key code (big endian)   5-6 y (big endian)   7 (sum of bytes 1..6) & 0xff
 * with x and y in 0..32767 across the console as the user sees it. This program creates two uinput devices
 * - a direct multi-touch screen (protocol B, one contact) and a key device - and replays the packets on
 * them, so Android's InputReader sees an ordinary touchscreen and keyboard.
 *
 *   k706-touchd [TTY [WIDTH HEIGHT [ROTATION]]]
 *     TTY       testbench UART (default /dev/ttyS3)
 *     WIDTH     touch range in x (default 1280), HEIGHT in y (default 720): the logical display
 *     ROTATION  0, 90, 180 or 270: how the console picture is turned against the touch axes (default 0)
 *
 * Keys pass through, except Esc -> KEY_BACK, F1 -> KEY_HOMEPAGE, F2 -> KEY_APPSELECT, PageUp/PageDown ->
 * KEY_VOLUMEUP/KEY_VOLUMEDOWN; the right mouse button arrives as KEY_BACK.
 *
 * Freestanding AArch64 Linux code: raw system calls, no C library.
 */
typedef unsigned long size_t;
typedef unsigned short u16;
typedef unsigned int u32;
typedef int s32;

#define SYS_ioctl 29
#define SYS_openat 56
#define SYS_close 57
#define SYS_read 63
#define SYS_write 64
#define SYS_exit 93
#define SYS_nanosleep 101

#define AT_FDCWD (-100)
#define O_RDWR 2
#define O_WRONLY 1
#define O_NOCTTY 0400
#define O_CLOEXEC 02000000

#define TCGETS 0x5401
#define TCSETS 0x5402
#define UI_DEV_CREATE 0x5501
#define UI_SET_EVBIT 0x40045564
#define UI_SET_KEYBIT 0x40045565
#define UI_SET_ABSBIT 0x40045567
#define UI_SET_PROPBIT 0x4004556e

#define EV_SYN 0
#define EV_KEY 1
#define EV_ABS 3
#define SYN_REPORT 0
#define BTN_TOOL_FINGER 0x145
#define BTN_TOUCH 0x14a
#define ABS_X 0x00
#define ABS_Y 0x01
#define ABS_MT_SLOT 0x2f
#define ABS_MT_POSITION_X 0x35
#define ABS_MT_POSITION_Y 0x36
#define ABS_MT_TRACKING_ID 0x39
#define INPUT_PROP_DIRECT 1
#define BUS_VIRTUAL 6

#define KEY_ESC 1
#define KEY_F1 59
#define KEY_F2 60
#define KEY_PAGEUP 104
#define KEY_PAGEDOWN 109
#define KEY_VOLUMEDOWN 114
#define KEY_VOLUMEUP 115
#define KEY_BACK 158
#define KEY_HOMEPAGE 172
#define KEY_APPSELECT 580
#define KEY_LIMIT 584

struct termios_k {
    u32 c_iflag, c_oflag, c_cflag, c_lflag;
    unsigned char c_line;
    unsigned char c_cc[19];
};

struct input_event_k {
    long tv_sec;
    long tv_usec;
    u16 type;
    u16 code;
    s32 value;
};

struct uinput_user_dev_k {
    char name[80];
    u16 bustype, vendor, product, version;
    u32 ff_effects_max;
    s32 absmax[64];
    s32 absmin[64];
    s32 absfuzz[64];
    s32 absflat[64];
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

static void zero(void *buffer, size_t size)
{
    volatile unsigned char *p = buffer;
    while (size--) {
        *p++ = 0;
    }
}

static void copy(char *to, const char *from, size_t capacity)
{
    size_t i = 0;
    while (from[i] && i + 1 < capacity) {
        to[i] = from[i];
        i++;
    }
    to[i] = 0;
}

static long parse_number(const char *text, long fallback)
{
    long value = 0;
    if (!text || !*text) {
        return fallback;
    }
    for (; *text; text++) {
        if (*text < '0' || *text > '9') {
            return fallback;
        }
        value = value * 10 + (*text - '0');
    }
    return value;
}

static void say(const char *text)
{
    syscall6(SYS_write, 2, (long)text, (long)length(text), 0, 0, 0);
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

static void fail(const char *what, long error)
{
    char line[160];
    size_t used = 0;
    put(line, &used, sizeof(line), "k706-touchd: ");
    put(line, &used, sizeof(line), what);
    put(line, &used, sizeof(line), " failed: ");
    put_number(line, &used, sizeof(line), error);
    put(line, &used, sizeof(line), "\n");
    say(line);
    syscall6(SYS_exit, 1, 0, 0, 0, 0, 0);
}

static void check(long result, const char *what)
{
    if (result < 0) {
        fail(what, result);
    }
}

static void emit(int fd, u16 type, u16 code, s32 value)
{
    struct input_event_k event;
    zero(&event, sizeof(event));
    event.type = type;
    event.code = code;
    event.value = value;
    syscall6(SYS_write, fd, (long)&event, sizeof(event), 0, 0, 0);
}

static void set_bit(int fd, unsigned long request, int bit, const char *what)
{
    check(syscall6(SYS_ioctl, fd, (long)request, bit, 0, 0, 0), what);
}

static int open_uinput(void)
{
    long fd = syscall6(SYS_openat, AT_FDCWD, (long)"/dev/uinput", O_WRONLY | O_CLOEXEC, 0, 0, 0);
    check(fd, "open /dev/uinput");
    return (int)fd;
}

static void create(int fd, struct uinput_user_dev_k *setup, const char *name, u16 product)
{
    copy(setup->name, name, sizeof(setup->name));
    setup->bustype = BUS_VIRTUAL;
    setup->vendor = 0x4b37;                 /* "K7": K706 NEXT testbench */
    setup->product = product;
    setup->version = 1;
    check(syscall6(SYS_write, fd, (long)setup, sizeof(*setup), 0, 0, 0), "uinput setup");
    check(syscall6(SYS_ioctl, fd, UI_DEV_CREATE, 0, 0, 0, 0), "UI_DEV_CREATE");
}

static int touch_device(int width, int height)
{
    static struct uinput_user_dev_k setup;
    int fd = open_uinput();
    zero(&setup, sizeof(setup));
    set_bit(fd, UI_SET_EVBIT, EV_SYN, "UI_SET_EVBIT");
    set_bit(fd, UI_SET_EVBIT, EV_KEY, "UI_SET_EVBIT");
    set_bit(fd, UI_SET_EVBIT, EV_ABS, "UI_SET_EVBIT");
    set_bit(fd, UI_SET_KEYBIT, BTN_TOUCH, "UI_SET_KEYBIT");
    set_bit(fd, UI_SET_KEYBIT, BTN_TOOL_FINGER, "UI_SET_KEYBIT");
    set_bit(fd, UI_SET_PROPBIT, INPUT_PROP_DIRECT, "UI_SET_PROPBIT");
    set_bit(fd, UI_SET_ABSBIT, ABS_X, "UI_SET_ABSBIT");
    set_bit(fd, UI_SET_ABSBIT, ABS_Y, "UI_SET_ABSBIT");
    set_bit(fd, UI_SET_ABSBIT, ABS_MT_SLOT, "UI_SET_ABSBIT");
    set_bit(fd, UI_SET_ABSBIT, ABS_MT_TRACKING_ID, "UI_SET_ABSBIT");
    set_bit(fd, UI_SET_ABSBIT, ABS_MT_POSITION_X, "UI_SET_ABSBIT");
    set_bit(fd, UI_SET_ABSBIT, ABS_MT_POSITION_Y, "UI_SET_ABSBIT");
    setup.absmax[ABS_X] = width - 1;
    setup.absmax[ABS_Y] = height - 1;
    setup.absmax[ABS_MT_SLOT] = 0;
    setup.absmax[ABS_MT_TRACKING_ID] = 65535;
    setup.absmax[ABS_MT_POSITION_X] = width - 1;
    setup.absmax[ABS_MT_POSITION_Y] = height - 1;
    create(fd, &setup, "k706-testbench-touch", 0x0706);
    return fd;
}

static int key_device(void)
{
    static struct uinput_user_dev_k setup;
    int fd = open_uinput();
    int code;
    zero(&setup, sizeof(setup));
    set_bit(fd, UI_SET_EVBIT, EV_SYN, "UI_SET_EVBIT");
    set_bit(fd, UI_SET_EVBIT, EV_KEY, "UI_SET_EVBIT");
    for (code = 1; code < 256; code++) {
        set_bit(fd, UI_SET_KEYBIT, code, "UI_SET_KEYBIT");
    }
    set_bit(fd, UI_SET_KEYBIT, KEY_APPSELECT, "UI_SET_KEYBIT");
    create(fd, &setup, "k706-testbench-keys", 0x0707);
    return fd;
}

static int key_map(int code)
{
    switch (code) {
    case KEY_ESC:
        return KEY_BACK;
    case KEY_F1:
        return KEY_HOMEPAGE;
    case KEY_F2:
        return KEY_APPSELECT;
    case KEY_PAGEUP:
        return KEY_VOLUMEUP;
    case KEY_PAGEDOWN:
        return KEY_VOLUMEDOWN;
    default:
        return code;
    }
}

static void raw_mode(int fd)
{
    struct termios_k t;
    check(syscall6(SYS_ioctl, fd, TCGETS, (long)&t, 0, 0, 0), "TCGETS");
    t.c_iflag &= ~(0000001u | 0000002u | 0000010u | 0000040u | 0000100u | 0000200u | 0000400u | 0002000u);
    t.c_oflag &= ~0000001u;
    t.c_lflag &= ~(0000010u | 0000100u | 0000002u | 0000001u | 0100000u);
    t.c_cflag &= ~(0000060u | 0000400u | 0010017u);
    t.c_cflag |= 0000060u | 0000200u | 0004000u | 0010002u;     /* CS8, CREAD, CLOCAL, B115200 */
    t.c_cc[6] = 1;                                              /* VMIN */
    t.c_cc[5] = 0;                                              /* VTIME */
    check(syscall6(SYS_ioctl, fd, TCSETS, (long)&t, 0, 0, 0), "TCSETS");
}

struct state {
    int touch_fd, key_fd;
    int width, height, rotation;
    int touching;
    int tracking_id;
    long packets, bad;
};

static void map_point(struct state *s, long x, long y, s32 *out_x, s32 *out_y)
{
    long u = x, v = y, t;                                       /* 0..32767 on the console */
    switch (s->rotation) {
    case 90:
        t = u;
        u = 32767 - v;
        v = t;
        break;
    case 180:
        u = 32767 - u;
        v = 32767 - v;
        break;
    case 270:
        t = u;
        u = v;
        v = 32767 - t;
        break;
    default:
        break;
    }
    *out_x = (s32)(u * (s->width - 1) / 32767);
    *out_y = (s32)(v * (s->height - 1) / 32767);
}

static void pointer(struct state *s, int touching, long x, long y)
{
    s32 px, py;
    map_point(s, x, y, &px, &py);
    if (touching && !s->touching) {
        emit(s->touch_fd, EV_ABS, ABS_MT_SLOT, 0);
        emit(s->touch_fd, EV_ABS, ABS_MT_TRACKING_ID, s->tracking_id);
        s->tracking_id = (s->tracking_id + 1) & 0xffff;
        emit(s->touch_fd, EV_ABS, ABS_MT_POSITION_X, px);
        emit(s->touch_fd, EV_ABS, ABS_MT_POSITION_Y, py);
        emit(s->touch_fd, EV_KEY, BTN_TOUCH, 1);
        emit(s->touch_fd, EV_KEY, BTN_TOOL_FINGER, 1);
        emit(s->touch_fd, EV_ABS, ABS_X, px);
        emit(s->touch_fd, EV_ABS, ABS_Y, py);
        emit(s->touch_fd, EV_SYN, SYN_REPORT, 0);
    } else if (touching) {
        emit(s->touch_fd, EV_ABS, ABS_MT_POSITION_X, px);
        emit(s->touch_fd, EV_ABS, ABS_MT_POSITION_Y, py);
        emit(s->touch_fd, EV_ABS, ABS_X, px);
        emit(s->touch_fd, EV_ABS, ABS_Y, py);
        emit(s->touch_fd, EV_SYN, SYN_REPORT, 0);
    } else if (s->touching) {
        emit(s->touch_fd, EV_ABS, ABS_MT_TRACKING_ID, -1);
        emit(s->touch_fd, EV_KEY, BTN_TOUCH, 0);
        emit(s->touch_fd, EV_KEY, BTN_TOOL_FINGER, 0);
        emit(s->touch_fd, EV_SYN, SYN_REPORT, 0);
    }
    s->touching = touching;
}

static void key(struct state *s, int down, int code)
{
    code = key_map(code);
    if (code <= 0 || code >= KEY_LIMIT || (code > 255 && code != KEY_APPSELECT)) {
        return;
    }
    emit(s->key_fd, EV_KEY, (u16)code, down ? 1 : 0);
    emit(s->key_fd, EV_SYN, SYN_REPORT, 0);
}

static void packet(struct state *s, const unsigned char *p)
{
    long a = (long)p[3] << 8 | p[4];
    long b = (long)p[5] << 8 | p[6];
    s->packets++;
    if (p[1] == 1) {
        pointer(s, p[2] & 1, a, b);
    } else if (p[1] == 2) {
        key(s, p[2] & 1, (int)a);
    }
}

void k706_main(long *stack)
{
    long argc = stack[0];
    char **argv = (char **)(stack + 1);
    const char *tty = argc > 1 ? argv[1] : "/dev/ttyS3";
    static struct state s;
    unsigned char buffer[256], frame[8];
    int have = 0;
    long fd = -1;
    char line[200];
    size_t used = 0;
    struct { long sec, nsec; } pause = {1, 0};
    int tries;

    s.width = (int)parse_number(argc > 2 ? argv[2] : 0, 1280);
    s.height = (int)parse_number(argc > 3 ? argv[3] : 0, 720);
    s.rotation = (int)parse_number(argc > 4 ? argv[4] : 0, 0);
    if (s.width < 2 || s.height < 2 || s.rotation % 90 || s.rotation > 270) {
        say("usage: k706-touchd [TTY [WIDTH HEIGHT [ROTATION]]]\n");
        syscall6(SYS_exit, 2, 0, 0, 0, 0, 0);
    }
    for (tries = 0; tries < 30; tries++) {
        fd = syscall6(SYS_openat, AT_FDCWD, (long)tty, O_RDWR | O_NOCTTY | O_CLOEXEC, 0, 0, 0);
        if (fd >= 0) {
            break;
        }
        syscall6(SYS_nanosleep, (long)&pause, 0, 0, 0, 0, 0);
    }
    check(fd, "open tty");
    raw_mode((int)fd);
    s.touch_fd = touch_device(s.width, s.height);
    s.key_fd = key_device();

    put(line, &used, sizeof(line), "k706-touchd: ");
    put(line, &used, sizeof(line), tty);
    put(line, &used, sizeof(line), " -> uinput k706-testbench-touch ");
    put_number(line, &used, sizeof(line), s.width);
    put(line, &used, sizeof(line), "x");
    put_number(line, &used, sizeof(line), s.height);
    put(line, &used, sizeof(line), " rotation ");
    put_number(line, &used, sizeof(line), s.rotation);
    put(line, &used, sizeof(line), " + k706-testbench-keys\n");
    say(line);

    for (;;) {
        long count = syscall6(SYS_read, fd, (long)buffer, sizeof(buffer), 0, 0, 0);
        long i;
        if (count <= 0) {
            if (count == -4) {                                  /* EINTR */
                continue;
            }
            fail("read tty", count);
        }
        for (i = 0; i < count; i++) {
            unsigned char byte = buffer[i];
            if (have == 0 && byte != 0xa5) {
                s.bad++;
                continue;
            }
            frame[have++] = byte;
            if (have == 8) {
                unsigned char sum = 0;
                int k;
                for (k = 1; k < 7; k++) {
                    sum = (unsigned char)(sum + frame[k]);
                }
                if (sum == frame[7] && (frame[1] == 1 || frame[1] == 2)) {
                    packet(&s, frame);
                    have = 0;
                } else {
                    /* resynchronise on the next 0xa5 inside the rejected frame */
                    int start = 0;
                    s.bad++;
                    for (k = 1; k < 8; k++) {
                        if (frame[k] == 0xa5) {
                            start = k;
                            break;
                        }
                    }
                    have = 0;
                    if (start) {
                        for (k = start; k < 8; k++) {
                            frame[have++] = frame[k];
                        }
                    }
                }
            }
        }
    }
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
