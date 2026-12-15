// SPDX-License-Identifier: Apache-2.0
/* Test-only AArch64 Linux PID 1. No libc, no ADB or network, no disk. */
typedef unsigned int u32;
typedef unsigned char u8;
typedef unsigned long u64;
extern u32 k706_preflight(const u8 *, u32);

static long call(long number, long a, long b, long c, long d)
{
    register long x0 __asm__("x0") = a;
    register long x1 __asm__("x1") = b;
    register long x2 __asm__("x2") = c;
    register long x3 __asm__("x3") = d;
    register long x8 __asm__("x8") = number;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x3), "r"(x8) : "memory", "cc");
    return x0;
}

static long fd(const char *path, long flags)
{
    return call(56, -100, (long)path, flags, 0);
}

static int tty;
static void logline(const char *message)
{
    u32 n = 0;
    while (message[n])
        ++n;
    call(64, tty, (long)message, n, 0);
}

static __attribute__((noreturn)) void finish(const char *message)
{
    logline(message);
    call(142, 0xfee1dead, 0x28121969, 0x4321fedc, 0);
    for (;;)
        __asm__ volatile("wfe");
}

static void show_mask(u32 value)
{
    char text[10];
    for (int i = 0; i < 8; ++i)
        text[i] = "0123456789abcdef"[(value >> (28 - i * 4)) & 15];
    text[8] = '\n';
    text[9] = 0;
    logline(text);
}

static u32 validate(const char *path)
{
    static u8 tree[131072];
    long file = fd(path, 0);
    if (file < 0)
        return ~0u;
    long count = call(63, file, (long)tree, sizeof(tree), 0);
    call(57, file, 0, 0, 0);
    if (count < 0)
        return ~0u;
    return k706_preflight(tree, (u32)count);
}

/* Linux arm64 UAPI termios. */
struct termios {
    u32 iflag, oflag, cflag, lflag;
    u8 line, cc[19];
};

static int read_full(long port, u8 *data, u32 n)
{
    while (n) {
        long amount = call(63, port, (long)data, n, 0);
        if (amount <= 0 || amount > n)
            return -1;
        data += amount;
        n -= (u32)amount;
    }
    return 0;
}

static int receive(long port, u8 *body)
{
    u8 prefix[4];
    if (read_full(port, prefix, 4) || prefix[0] != 255 || prefix[1] != 254 || prefix[2] != 253)
        return -1;
    u32 length = prefix[3];
    if (length < 2 || length > 127 || read_full(port, body, length + 2))
        return -1;
    u8 check = 0;
    for (u32 n = 0; n < length; ++n)
        check ^= body[n];
    return check == body[length] && body[length + 1] == 255 ? (int)length : -1;
}

static void request(long port, u8 cid, u8 value)
{
    u8 frame[9];
    frame[0] = 255;
    frame[1] = 253;
    frame[2] = 254;
    frame[3] = 3;
    frame[4] = 1;
    frame[5] = cid;
    frame[6] = value;
    frame[7] = 1 ^ cid ^ value;
    frame[8] = 255;
    if (call(64, port, (long)frame, 9, 0) != 9)
        finish("K706:TX-FAIL\n");
}

void __attribute__((noreturn)) _start(void)
{
    tty = (int)fd("/dev/ttyAMA0", 2 | 256);
    u32 mask = validate("/stock.dtb");
    logline("K706:STOCK-MASK=");
    show_mask(mask);
    if (mask)
        finish("K706:CONTRACT-FAIL\n");
    mask = validate("/swapped.dtb");
    logline("K706:SWAPPED-MASK=");
    show_mask(mask);
    if (mask != 8)
        finish("K706:NEGATIVE-FAIL\n");
    mask = validate("/badpanel.dtb");
    logline("K706:BADPANEL-MASK=");
    show_mask(mask);
    if (mask != 8192)
        finish("K706:PANEL-NEGATIVE-FAIL\n");
    logline("K706:BOARD-CONTRACT-OK\n");
    long port = fd("/dev/ttyAMA1", 2 | 256);
    if (port < 0)
        finish("K706:SERIAL-OPEN-FAIL\n");
    struct termios t;
    if (call(29, port, 0x5401, (long)&t, 0) < 0)
        finish("K706:TCGETS-FAIL\n");
    t.iflag = 0;
    t.oflag = 0;
    t.lflag = 0;
    t.cflag = 0x1002 | 0x30 | 0x80 | 0x800;
    t.cc[5] = 100;
    t.cc[6] = 0;
    if (call(29, port, 0x5402, (long)&t, 0) < 0)
        finish("K706:TCSETS-FAIL\n");
    logline("K706:PL011-1-READY\n");
    request(port, 0x10, 0);
    u8 body[132];
    int ack = 0, version = 0;
    for (int i = 0; i < 4; ++i) {
        int length = receive(port, body);
        if (length < 0)
            finish("K706:BAD-FRAME\n");
        if (length == 3 && body[0] == 2 && body[1] == 0x10 && body[2] == 0)
            ack = 1;
        if (length == 29 && body[0] == 1 && body[1] == 0x25 && body[2] == 'Q' && body[3] == 'F') {
            version = 1;
            logline("K706:MCU-VERSION=");
            call(64, tty, (long)&body[2], length - 2, 0);
            logline("\n");
        }
    }
    if (!ack || !version)
        finish("K706:BOOT-ACK-FAIL\n");
    logline("K706:BOOT-ACK-OK\n");
    request(port, 0x83, 12);
    if (receive(port, body) != 3 || body[0] != 2 || body[1] != 0x83 || body[2] != 12)
        finish("K706:VOLUME-REPLY-FAIL\n");
    finish("K706:SERIAL-EXCHANGE-OK\n");
}
