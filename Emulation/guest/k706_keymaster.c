/*
 * K706 NEXT A10_EMU_KVM_GICV3: software Keymaster 4.0 HAL service - testbench only, NOT part of the original firmware.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * The original HAL service (vendor.unisoc.keymaster-4-0, /vendor/bin/hw/android.hardware.keymaster@4.0-unisoc.service)
 * needs the Trusty TEE (/dev/trusty-ipc-dev0), which the k706 machine does not model: it aborts with "Could not
 * initialize TrustyKeymaster (-2)" and A10_EMU keeps it stopped (quiet-services, W-39 B). keystore then waits in
 * getService for ever, android.security.keystore never appears, and under KVM system_server reaches boot phase 600
 * within seconds and dies in TrustManagerService on the null keystore, again and again.
 *
 * This service registers, as android.hardware.keymaster@4.0::IKeymasterDevice/default (declared by the original
 * vendor manifest), the software Keymaster 4.0 that the original vendor partition already carries:
 * keymaster::V4_0::ng::CreateKeymasterDevice() of /vendor/lib64/libkeymaster4.so (AOSP AndroidKeymaster4Device with
 * its pure software context), with security level SOFTWARE. keystore takes it as its default device ("insecure
 * Keymaster HAL"): keys exist but are not hardware-backed, and attestation is a software one. This is the main() of
 * AOSP's android.hardware.keymaster@4.0-service written without the AOSP headers: the functions are looked up with
 * dlsym under their C++ ABI names and the std::string argument is built by libc++'s own exported __init.
 *
 * A dynamic bionic executable built without a C library: the dynamic linker (/system/bin/linker64) loads libc.so
 * and libdl.so, _start hands over to __libc_init, which calls main. One line goes to the kernel log.
 */
typedef unsigned long size_t;

extern void __libc_init(void *raw_args, void (*onexit)(void), int (*slingshot)(int, char **, char **),
                        const void *structors);
extern void *dlopen(const char *filename, int flags);
extern void *dlsym(void *handle, const char *symbol);
extern char *dlerror(void);
extern int open(const char *path, int flags, ...);
extern long write(int fd, const void *buffer, size_t count);
extern int close(int fd);

#define RTLD_NOW 2
#define O_WRONLY 1
#define O_CLOEXEC 02000000
#define SECURITY_LEVEL_SOFTWARE 0u      /* android::hardware::keymaster::V4_0::SecurityLevel::SOFTWARE */

typedef void (*configure_fn)(size_t max_threads, int caller_will_join);
typedef void (*join_fn)(void);
typedef void *(*create_fn)(unsigned int security_level);
typedef int (*register_fn)(void *device, const void *name);
typedef void (*string_init_fn)(void *string, const char *text, size_t length);

static const char CONFIGURE[] = "_ZN7android8hardware22configureRpcThreadpoolEmb";
static const char JOIN[] = "_ZN7android8hardware17joinRpcThreadpoolEv";
static const char CREATE[] =
    "_ZN9keymaster4V4_02ng21CreateKeymasterDeviceEN7android8hardware9keymaster4V4_013SecurityLevelE";
static const char REGISTER[] =
    "_ZN7android8hardware9keymaster4V4_016IKeymasterDevice17registerAsServiceERKNSt3__112basic_stringIcNS4_11"
    "char_traitsIcEENS4_9allocatorIcEEEE";
static const char STRING_INIT[] = "_ZNSt3__112basic_stringIcNS_11char_traitsIcEENS_9allocatorIcEEE6__initEPKcm";

static void put(char *line, size_t *used, size_t capacity, const char *text)
{
    while (text && *text && *used + 1 < capacity) {
        line[(*used)++] = *text++;
    }
    line[*used] = 0;
}

static void kernel_log(const char *what, const char *detail)
{
    char line[512];
    size_t used = 0;
    int fd;

    put(line, &used, sizeof(line), "<6>k706-keymaster (A10_EMU_KVM_GICV3, testbench): ");
    put(line, &used, sizeof(line), what);
    put(line, &used, sizeof(line), " ");
    put(line, &used, sizeof(line), detail);
    put(line, &used, sizeof(line), "\n");
    fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (fd >= 0) {
        write(fd, line, used);
        close(fd);
    }
}

static void *symbol(const char *library, const char *name)
{
    void *handle = dlopen(library, RTLD_NOW);
    void *address = handle ? dlsym(handle, name) : 0;

    if (!address) {
        const char *error = dlerror();
        kernel_log("cannot resolve", error ? error : name);
    }
    return address;
}

int main(int argc, char **argv, char **envp)
{
    configure_fn configure = (configure_fn)symbol("libhidlbase.so", CONFIGURE);
    join_fn join = (join_fn)symbol("libhidlbase.so", JOIN);
    create_fn create = (create_fn)symbol("libkeymaster4.so", CREATE);
    register_fn register_service = (register_fn)symbol("android.hardware.keymaster@4.0.so", REGISTER);
    string_init_fn string_init = (string_init_fn)symbol("libc++.so", STRING_INIT);
    unsigned long name[4] = {0, 0, 0, 0};       /* storage of one libc++ std::string (24 bytes) */
    void *device;
    int status;

    (void)argc;
    (void)argv;
    (void)envp;
    if (!configure || !join || !create || !register_service || !string_init) {
        return 1;
    }
    configure(1, 1);
    device = create(SECURITY_LEVEL_SOFTWARE);
    if (!device) {
        kernel_log("CreateKeymasterDevice returned no device", "");
        return 1;
    }
    string_init(name, "default", 7);
    status = register_service(device, name);
    if (status != 0) {
        kernel_log("registerAsService failed for", "android.hardware.keymaster@4.0::IKeymasterDevice/default");
        return 1;
    }
    kernel_log("registered android.hardware.keymaster@4.0::IKeymasterDevice/default:",
               "software Keymaster 4.0 of /vendor/lib64/libkeymaster4.so, SecurityLevel::SOFTWARE");
    join();
    kernel_log("thread pool returned", "");
    return 1;
}

void k706_start_main(void *raw_args)
{
    static void *const structors[3] = {0, 0, 0};    /* preinit, init and fini arrays: none */

    __libc_init(raw_args, 0, main, structors);
}

__asm__(".text\n"
        ".global _start\n"
        ".type _start, %function\n"
        "_start:\n"
        "    mov x29, #0\n"
        "    mov x30, #0\n"
        "    mov x0, sp\n"
        "    b k706_start_main\n");
