/*
 * K706 NEXT - isolated graphics tests for the STOCK configuration (W-33, Phase 2).
 *
 * Runs inside the original Android 10 guest and uses only the original platform libraries:
 * AHardwareBuffer (libnativewindow -> mapper/allocator HALs -> original Mali gralloc), EGL/GLES (libEGL ->
 * whichever driver the graphics profile selects), AImageReader (libmediandk, an in-process BufferQueue).
 * It renders into memory only; presentation through SurfaceFlinger, the UNISOC HWC and the DPU is checked
 * separately at system level. Every line is "TEST <name> PASS|FAIL|INFO|SKIP <details>".
 *
 * Built freestanding (no NDK): clang --target=aarch64-linux-android29, linked with ld.lld against the
 * K706 system libraries (see Emulation/graphics/gfxtest.py). Declarations below follow the public NDK
 * headers (android/hardware_buffer.h, media/NdkImageReader.h, EGL/egl.h, GLES2/gl2.h).
 */
#include <stdint.h>
#include <stddef.h>

/* ---- bionic ------------------------------------------------------------------------------------------- */
typedef struct {
    void (**preinit_array)(void);
    void (**init_array)(void);
    void (**fini_array)(void);
} structors_array_t;
extern void __libc_init(void *raw_args, void (*onexit)(void), int (*slingshot)(int, char **, char **),
                        structors_array_t const *const structors) __attribute__((noreturn));
extern int dprintf(int fd, const char *format, ...);
extern int usleep(unsigned int usec);
extern int close(int fd);
extern int sync_wait(int fd, int timeout);
extern void *memset(void *s, int c, size_t n);

int main(int argc, char **argv, char **envp);

__attribute__((used, noreturn)) void k706_start_c(void *raw_args)
{
    static structors_array_t structors = {0, 0, 0};
    __libc_init(raw_args, 0, &main, &structors);
}

__asm__(".text\n"
        ".globl _start\n"
        ".type _start, %function\n"
        "_start:\n"
        "    mov x29, #0\n"
        "    mov x30, #0\n"
        "    mov x0, sp\n"
        "    b k706_start_c\n");

/* ---- AHardwareBuffer (API 26/29) ---------------------------------------------------------------------- */
typedef struct AHardwareBuffer AHardwareBuffer;
typedef struct {
    uint32_t width, height, layers, format;
    uint64_t usage;
    uint32_t stride, rfu0;
    uint64_t rfu1;
} AHardwareBuffer_Desc;
typedef struct { int32_t left, top, right, bottom; } ARect;
extern int AHardwareBuffer_allocate(const AHardwareBuffer_Desc *desc, AHardwareBuffer **out);
extern void AHardwareBuffer_release(AHardwareBuffer *buffer);
extern void AHardwareBuffer_describe(const AHardwareBuffer *buffer, AHardwareBuffer_Desc *out);
extern int AHardwareBuffer_lock(AHardwareBuffer *buffer, uint64_t usage, int32_t fence, const ARect *rect,
                                void **address);
extern int AHardwareBuffer_unlock(AHardwareBuffer *buffer, int32_t *fence);
extern int AHardwareBuffer_isSupported(const AHardwareBuffer_Desc *desc);

enum {
    FMT_RGBA8888 = 1, FMT_RGBX8888 = 2, FMT_RGB565 = 4,
};
#define USAGE_CPU_READ_OFTEN 3ULL
#define USAGE_CPU_WRITE_OFTEN 0x30ULL
#define USAGE_GPU_SAMPLED 0x100ULL
#define USAGE_GPU_COLOR_OUTPUT 0x200ULL
#define USAGE_COMPOSER_OVERLAY 0x800ULL

/* ---- AImageReader (API 26) ---------------------------------------------------------------------------- */
typedef struct AImageReader AImageReader;
typedef struct AImage AImage;
typedef struct ANativeWindow ANativeWindow;
extern int AImageReader_newWithUsage(int32_t width, int32_t height, int32_t format, uint64_t usage,
                                     int32_t max_images, AImageReader **reader);
extern int AImageReader_getWindow(AImageReader *reader, ANativeWindow **window);
extern int AImageReader_acquireNextImage(AImageReader *reader, AImage **image);
extern int AImage_getHardwareBuffer(const AImage *image, AHardwareBuffer **buffer);
extern void AImage_delete(AImage *image);
extern void AImageReader_delete(AImageReader *reader);
#define AIMAGE_FORMAT_RGBA_8888 1

/* ---- EGL 1.4 + extensions ----------------------------------------------------------------------------- */
typedef void *EGLDisplay, *EGLConfig, *EGLSurface, *EGLContext, *EGLImageKHR, *EGLSyncKHR, *EGLClientBuffer;
typedef int32_t EGLint;
typedef unsigned int EGLBoolean, EGLenum;
extern EGLDisplay eglGetDisplay(void *native_display);
extern EGLBoolean eglInitialize(EGLDisplay display, EGLint *major, EGLint *minor);
extern EGLBoolean eglTerminate(EGLDisplay display);
extern const char *eglQueryString(EGLDisplay display, EGLint name);
extern EGLBoolean eglChooseConfig(EGLDisplay display, const EGLint *attributes, EGLConfig *configs, EGLint size,
                                  EGLint *count);
extern EGLSurface eglCreatePbufferSurface(EGLDisplay display, EGLConfig config, const EGLint *attributes);
extern EGLSurface eglCreateWindowSurface(EGLDisplay display, EGLConfig config, ANativeWindow *window,
                                         const EGLint *attributes);
extern EGLContext eglCreateContext(EGLDisplay display, EGLConfig config, EGLContext share, const EGLint *attributes);
extern EGLBoolean eglMakeCurrent(EGLDisplay display, EGLSurface draw, EGLSurface read, EGLContext context);
extern EGLBoolean eglSwapBuffers(EGLDisplay display, EGLSurface surface);
extern EGLBoolean eglDestroySurface(EGLDisplay display, EGLSurface surface);
extern EGLBoolean eglDestroyContext(EGLDisplay display, EGLContext context);
extern EGLint eglGetError(void);
extern void *eglGetProcAddress(const char *name);
extern EGLBoolean eglReleaseThread(void);

#define EGL_SUCCESS 0x3000
#define EGL_ALPHA_SIZE 0x3021
#define EGL_BLUE_SIZE 0x3022
#define EGL_GREEN_SIZE 0x3023
#define EGL_RED_SIZE 0x3024
#define EGL_SURFACE_TYPE 0x3033
#define EGL_NONE 0x3038
#define EGL_RENDERABLE_TYPE 0x3040
#define EGL_VENDOR 0x3053
#define EGL_VERSION 0x3054
#define EGL_EXTENSIONS 0x3055
#define EGL_HEIGHT 0x3056
#define EGL_WIDTH 0x3057
#define EGL_CLIENT_APIS 0x308D
#define EGL_CONTEXT_CLIENT_VERSION 0x3098
#define EGL_PBUFFER_BIT 0x0001
#define EGL_WINDOW_BIT 0x0004
#define EGL_OPENGL_ES2_BIT 0x0004
#define EGL_IMAGE_PRESERVED_KHR 0x30D2
#define EGL_NATIVE_BUFFER_ANDROID 0x3140
#define EGL_SYNC_NATIVE_FENCE_ANDROID 0x3144

typedef EGLClientBuffer (*PFN_GET_NATIVE_CLIENT_BUFFER)(const AHardwareBuffer *buffer);
typedef EGLImageKHR (*PFN_CREATE_IMAGE)(EGLDisplay, EGLContext, EGLenum, EGLClientBuffer, const EGLint *);
typedef EGLBoolean (*PFN_DESTROY_IMAGE)(EGLDisplay, EGLImageKHR);
typedef void (*PFN_IMAGE_TARGET_TEXTURE)(unsigned int target, void *image);
typedef EGLSyncKHR (*PFN_CREATE_SYNC)(EGLDisplay, EGLenum, const EGLint *);
typedef EGLBoolean (*PFN_DESTROY_SYNC)(EGLDisplay, EGLSyncKHR);
typedef EGLint (*PFN_DUP_FENCE)(EGLDisplay, EGLSyncKHR);

/* ---- GLES 2.0 ----------------------------------------------------------------------------------------- */
extern void glClearColor(float r, float g, float b, float a);
extern void glClear(unsigned int mask);
extern void glEnable(unsigned int cap);
extern void glDisable(unsigned int cap);
extern void glScissor(int x, int y, int width, int height);
extern void glViewport(int x, int y, int width, int height);
extern void glReadPixels(int x, int y, int width, int height, unsigned int format, unsigned int type, void *pixels);
extern const unsigned char *glGetString(unsigned int name);
extern unsigned int glGetError(void);
extern void glFinish(void);
extern void glFlush(void);
extern void glGenTextures(int n, unsigned int *textures);
extern void glBindTexture(unsigned int target, unsigned int texture);
extern void glTexParameteri(unsigned int target, unsigned int name, int value);
extern void glDeleteTextures(int n, const unsigned int *textures);
extern void glGenFramebuffers(int n, unsigned int *framebuffers);
extern void glBindFramebuffer(unsigned int target, unsigned int framebuffer);
extern void glFramebufferTexture2D(unsigned int target, unsigned int attachment, unsigned int textarget,
                                   unsigned int texture, int level);
extern unsigned int glCheckFramebufferStatus(unsigned int target);
extern void glDeleteFramebuffers(int n, const unsigned int *framebuffers);

#define GL_COLOR_BUFFER_BIT 0x4000
#define GL_SCISSOR_TEST 0x0C11
#define GL_RGBA 0x1908
#define GL_UNSIGNED_BYTE 0x1401
#define GL_VENDOR 0x1F00
#define GL_RENDERER 0x1F01
#define GL_VERSION 0x1F02
#define GL_TEXTURE_2D 0x0DE1
#define GL_TEXTURE_MAG_FILTER 0x2800
#define GL_TEXTURE_MIN_FILTER 0x2801
#define GL_NEAREST 0x2600
#define GL_FRAMEBUFFER 0x8D40
#define GL_COLOR_ATTACHMENT0 0x8CE0
#define GL_FRAMEBUFFER_COMPLETE 0x8CD5

/* ---- reporting ---------------------------------------------------------------------------------------- */
static int passed, failed, skipped;

static void report(const char *name, const char *verdict, const char *details)
{
    dprintf(1, "TEST %s %s %s\n", name, verdict, details ? details : "");
    if (verdict[0] == 'P')
        passed++;
    else if (verdict[0] == 'F')
        failed++;
    else if (verdict[0] == 'S')
        skipped++;
}

static int contains(const char *haystack, const char *needle)
{
    if (!haystack)
        return 0;
    for (; *haystack; haystack++) {
        const char *a = haystack, *b = needle;
        while (*a && *b && *a == *b) {
            a++;
            b++;
        }
        if (!*b && (*a == ' ' || *a == 0))
            return 1;
    }
    return 0;
}

static uint32_t pattern(uint32_t x, uint32_t y) { return (x & 0xFF) | (y & 0xFF) << 8 | 0x5A0000u | 0xFF000000u; }

/* ---- gralloc through AHardwareBuffer ------------------------------------------------------------------ */
static void cpu_round_trip(const char *name, uint32_t format, uint32_t width, uint32_t height)
{
    char details[192];
    AHardwareBuffer_Desc desc = {width, height, 1, format,
                                 USAGE_CPU_READ_OFTEN | USAGE_CPU_WRITE_OFTEN | USAGE_GPU_SAMPLED, 0, 0, 0};
    AHardwareBuffer *buffer = 0;
    int rc = AHardwareBuffer_allocate(&desc, &buffer);
    if (rc || !buffer) {
        dprintf(1, "INFO %s allocate rc=%d\n", name, rc);
        report(name, "FAIL", "AHardwareBuffer_allocate failed");
        return;
    }
    AHardwareBuffer_Desc actual;
    AHardwareBuffer_describe(buffer, &actual);
    void *address = 0;
    rc = AHardwareBuffer_lock(buffer, USAGE_CPU_WRITE_OFTEN, -1, 0, &address);
    if (rc || !address) {
        dprintf(1, "INFO %s lock-write rc=%d\n", name, rc);
        report(name, "FAIL", "lock for writing failed");
        AHardwareBuffer_release(buffer);
        return;
    }
    for (uint32_t y = 0; y < height; y++)
        for (uint32_t x = 0; x < width; x++)
            ((uint32_t *)address)[y * actual.stride + x] = pattern(x, y);
    int32_t fence = -2;
    rc = AHardwareBuffer_unlock(buffer, &fence);
    int fence_wait = fence >= 0 ? sync_wait(fence, 1000) : 0;
    if (fence >= 0)
        close(fence);
    address = 0;
    int rc2 = AHardwareBuffer_lock(buffer, USAGE_CPU_READ_OFTEN, -1, 0, &address);
    uint32_t mismatches = 0;
    if (!rc2 && address) {
        for (uint32_t y = 0; y < height; y++)
            for (uint32_t x = 0; x < width; x++)
                if (((uint32_t *)address)[y * actual.stride + x] != pattern(x, y))
                    mismatches++;
        int32_t fence2 = -2;
        AHardwareBuffer_unlock(buffer, &fence2);
        if (fence2 >= 0)
            close(fence2);
    }
    AHardwareBuffer_release(buffer);
    dprintf(1, "INFO %s %ux%u format=%u stride=%u usage=%#llx unlock_rc=%d unlock_fence=%d fence_wait=%d\n", name,
            actual.width, actual.height, actual.format, actual.stride, (unsigned long long)actual.usage, rc, fence,
            fence_wait);
    if (rc || rc2 || mismatches) {
        report(name, "FAIL", "pattern did not survive the unlock/lock round trip");
        dprintf(1, "INFO %s read_rc=%d mismatches=%u\n", name, rc2, mismatches);
        return;
    }
    if (actual.stride < width) {
        report(name, "FAIL", "stride smaller than width");
        return;
    }
    __builtin_snprintf(details, sizeof details, "stride=%u pixels, %ux%u pattern verified", actual.stride, width,
                       height);
    report(name, "PASS", details);
}

static void stride_survey(void)
{
    static const uint32_t widths[] = {1, 7, 64, 100, 720, 1280};
    for (unsigned i = 0; i < sizeof widths / sizeof widths[0]; i++) {
        AHardwareBuffer_Desc desc = {widths[i], 16, 1, FMT_RGBA8888, USAGE_CPU_READ_OFTEN | USAGE_CPU_WRITE_OFTEN,
                                     0, 0, 0};
        AHardwareBuffer *buffer = 0;
        int rc = AHardwareBuffer_allocate(&desc, &buffer);
        AHardwareBuffer_Desc actual = {0};
        if (!rc && buffer) {
            AHardwareBuffer_describe(buffer, &actual);
            AHardwareBuffer_release(buffer);
        }
        dprintf(1, "INFO stride width=%u rc=%d stride=%u\n", widths[i], rc, actual.stride);
    }
}

static void gpu_only_lock(void)
{
    /* Diagnostic: a buffer without CPU usage may be AFBC-compressed by Mali gralloc; record what a CPU lock does. */
    AHardwareBuffer_Desc desc = {256, 256, 1, FMT_RGBA8888,
                                 USAGE_GPU_SAMPLED | USAGE_GPU_COLOR_OUTPUT | USAGE_COMPOSER_OVERLAY, 0, 0, 0};
    AHardwareBuffer *buffer = 0;
    int rc = AHardwareBuffer_allocate(&desc, &buffer);
    if (rc || !buffer) {
        dprintf(1, "INFO gpu_only allocate rc=%d\n", rc);
        report("gralloc_gpu_only_buffer", "INFO", "allocation refused");
        return;
    }
    void *address = 0;
    int lock_rc = AHardwareBuffer_lock(buffer, USAGE_CPU_READ_OFTEN, -1, 0, &address);
    if (!lock_rc) {
        int32_t fence = -2;
        AHardwareBuffer_unlock(buffer, &fence);
        if (fence >= 0)
            close(fence);
    }
    AHardwareBuffer_Desc actual;
    AHardwareBuffer_describe(buffer, &actual);
    AHardwareBuffer_release(buffer);
    dprintf(1, "INFO gpu_only stride=%u cpu_lock_rc=%d address=%s\n", actual.stride, lock_rc, address ? "set" : "null");
    report("gralloc_gpu_only_buffer", "INFO", lock_rc ? "CPU lock refused (no CPU usage)" : "CPU lock accepted");
}

static void supported_survey(void)
{
    static const uint32_t formats[] = {FMT_RGBA8888, FMT_RGBX8888, FMT_RGB565};
    for (unsigned i = 0; i < 3; i++) {
        AHardwareBuffer_Desc desc = {64, 64, 1, formats[i],
                                     USAGE_CPU_READ_OFTEN | USAGE_CPU_WRITE_OFTEN | USAGE_GPU_SAMPLED |
                                         USAGE_GPU_COLOR_OUTPUT,
                                     0, 0, 0};
        dprintf(1, "INFO isSupported format=%u cpu+gpu=%d\n", formats[i], AHardwareBuffer_isSupported(&desc));
    }
}

/* ---- EGL / GLES --------------------------------------------------------------------------------------- */
static EGLDisplay display;
static EGLConfig pbuffer_config, window_config;
static int egl_ready;

static void egl_init(void)
{
    EGLint major = 0, minor = 0;
    char details[160];
    display = eglGetDisplay(0);
    if (!display || !eglInitialize(display, &major, &minor)) {
        __builtin_snprintf(details, sizeof details, "eglInitialize failed, eglGetError=%#x", eglGetError());
        report("egl_initialize", "FAIL", details);
        return;
    }
    const char *extensions = eglQueryString(display, EGL_EXTENSIONS);
    dprintf(1, "INFO egl version=%d.%d vendor=\"%s\" version_string=\"%s\" apis=\"%s\"\n", major, minor,
            eglQueryString(display, EGL_VENDOR), eglQueryString(display, EGL_VERSION),
            eglQueryString(display, EGL_CLIENT_APIS));
    dprintf(1, "INFO egl extensions=\"%s\"\n", extensions ? extensions : "");
    static const char *wanted[] = {"EGL_ANDROID_image_native_buffer", "EGL_ANDROID_get_native_client_buffer",
                                   "EGL_KHR_image_base", "EGL_ANDROID_native_fence_sync", "EGL_KHR_fence_sync",
                                   "EGL_ANDROID_framebuffer_target", "EGL_ANDROID_recordable"};
    for (unsigned i = 0; i < sizeof wanted / sizeof wanted[0]; i++)
        dprintf(1, "INFO egl_extension %s %s\n", wanted[i], contains(extensions, wanted[i]) ? "yes" : "no");
    EGLint pbuffer_attributes[] = {EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
                                   EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT, EGL_NONE};
    EGLint window_attributes[] = {EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
                                  EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT, EGL_NONE};
    EGLint count = 0;
    int have_pbuffer = eglChooseConfig(display, pbuffer_attributes, &pbuffer_config, 1, &count) && count > 0;
    int pbuffer_count = count;
    count = 0;
    int have_window = eglChooseConfig(display, window_attributes, &window_config, 1, &count) && count > 0;
    __builtin_snprintf(details, sizeof details, "EGL %d.%d, RGBA8888 configs: pbuffer=%d window=%d", major, minor,
                       pbuffer_count, count);
    report("egl_initialize", have_pbuffer ? "PASS" : "FAIL", details);
    egl_ready = have_pbuffer;
    if (!have_window)
        window_config = 0;
}

static int pixel_is(const uint8_t *p, int r, int g, int b, int a)
{
    int d0 = p[0] - r, d1 = p[1] - g, d2 = p[2] - b, d3 = p[3] - a;
    return d0 * d0 <= 4 && d1 * d1 <= 4 && d2 * d2 <= 4 && d3 * d3 <= 4;
}

static EGLContext make_context(EGLConfig config)
{
    EGLint attributes[] = {EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE};
    return eglCreateContext(display, config, 0, attributes);
}

static void pbuffer_render(void)
{
    char details[192];
    if (!egl_ready) {
        report("egl_pbuffer_render", "SKIP", "EGL not initialised");
        return;
    }
    EGLint surface_attributes[] = {EGL_WIDTH, 64, EGL_HEIGHT, 64, EGL_NONE};
    EGLSurface surface = eglCreatePbufferSurface(display, pbuffer_config, surface_attributes);
    EGLContext context = make_context(pbuffer_config);
    if (!surface || !context || !eglMakeCurrent(display, surface, surface, context)) {
        __builtin_snprintf(details, sizeof details, "surface/context/makeCurrent failed, eglGetError=%#x",
                           eglGetError());
        report("egl_pbuffer_render", "FAIL", details);
        return;
    }
    dprintf(1, "INFO gl vendor=\"%s\" renderer=\"%s\" version=\"%s\"\n", glGetString(GL_VENDOR),
            glGetString(GL_RENDERER), glGetString(GL_VERSION));
    glViewport(0, 0, 64, 64);
    glClearColor(0.25f, 0.5f, 0.75f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    glEnable(GL_SCISSOR_TEST);
    glScissor(0, 0, 32, 32);
    glClearColor(1.0f, 0.0f, 0.0f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    glDisable(GL_SCISSOR_TEST);
    static uint8_t pixels[64 * 64 * 4];
    glReadPixels(0, 0, 64, 64, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    unsigned int error = glGetError();
    int inside = pixel_is(&pixels[(8 * 64 + 8) * 4], 255, 0, 0, 255);
    int outside = pixel_is(&pixels[(48 * 64 + 48) * 4], 64, 128, 191, 255);
    __builtin_snprintf(details, sizeof details, "glReadPixels: scissor (%u,%u,%u,%u) clear (%u,%u,%u,%u) glError=%#x",
                       pixels[(8 * 64 + 8) * 4], pixels[(8 * 64 + 8) * 4 + 1], pixels[(8 * 64 + 8) * 4 + 2],
                       pixels[(8 * 64 + 8) * 4 + 3], pixels[(48 * 64 + 48) * 4], pixels[(48 * 64 + 48) * 4 + 1],
                       pixels[(48 * 64 + 48) * 4 + 2], pixels[(48 * 64 + 48) * 4 + 3], error);
    report("egl_pbuffer_render", inside && outside && !error ? "PASS" : "FAIL", details);
    eglMakeCurrent(display, 0, 0, 0);
    eglDestroyContext(display, context);
    eglDestroySurface(display, surface);
}

static void image_on_gralloc_buffer(void)
{
    char details[192];
    if (!egl_ready) {
        report("egl_image_gralloc_render", "SKIP", "EGL not initialised");
        return;
    }
    PFN_GET_NATIVE_CLIENT_BUFFER get_client_buffer =
        (PFN_GET_NATIVE_CLIENT_BUFFER)eglGetProcAddress("eglGetNativeClientBufferANDROID");
    PFN_CREATE_IMAGE create_image = (PFN_CREATE_IMAGE)eglGetProcAddress("eglCreateImageKHR");
    PFN_DESTROY_IMAGE destroy_image = (PFN_DESTROY_IMAGE)eglGetProcAddress("eglDestroyImageKHR");
    PFN_IMAGE_TARGET_TEXTURE target_texture =
        (PFN_IMAGE_TARGET_TEXTURE)eglGetProcAddress("glEGLImageTargetTexture2DOES");
    if (!get_client_buffer || !create_image || !destroy_image || !target_texture) {
        report("egl_image_gralloc_render", "FAIL", "EGLImage entry points missing");
        return;
    }
    EGLint surface_attributes[] = {EGL_WIDTH, 1, EGL_HEIGHT, 1, EGL_NONE};
    EGLSurface surface = eglCreatePbufferSurface(display, pbuffer_config, surface_attributes);
    EGLContext context = make_context(pbuffer_config);
    if (!surface || !context || !eglMakeCurrent(display, surface, surface, context)) {
        report("egl_image_gralloc_render", "FAIL", "context setup failed");
        return;
    }
    AHardwareBuffer_Desc desc = {64, 64, 1, FMT_RGBA8888,
                                 USAGE_GPU_COLOR_OUTPUT | USAGE_GPU_SAMPLED | USAGE_CPU_READ_OFTEN, 0, 0, 0};
    AHardwareBuffer *buffer = 0;
    if (AHardwareBuffer_allocate(&desc, &buffer) || !buffer) {
        report("egl_image_gralloc_render", "FAIL", "allocation failed");
        return;
    }
    EGLint image_attributes[] = {EGL_IMAGE_PRESERVED_KHR, 1, EGL_NONE};
    EGLImageKHR image = create_image(display, 0, EGL_NATIVE_BUFFER_ANDROID, get_client_buffer(buffer),
                                     image_attributes);
    if (!image) {
        __builtin_snprintf(details, sizeof details, "eglCreateImageKHR failed, eglGetError=%#x", eglGetError());
        report("egl_image_gralloc_render", "FAIL", details);
        AHardwareBuffer_release(buffer);
        return;
    }
    unsigned int texture = 0, framebuffer = 0;
    glGenTextures(1, &texture);
    glBindTexture(GL_TEXTURE_2D, texture);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    target_texture(GL_TEXTURE_2D, image);
    glGenFramebuffers(1, &framebuffer);
    glBindFramebuffer(GL_FRAMEBUFFER, framebuffer);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, texture, 0);
    unsigned int status = glCheckFramebufferStatus(GL_FRAMEBUFFER);
    glViewport(0, 0, 64, 64);
    glClearColor(0.0f, 1.0f, 0.0f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    glFinish();
    void *address = 0;
    int rc = AHardwareBuffer_lock(buffer, USAGE_CPU_READ_OFTEN, -1, 0, &address);
    AHardwareBuffer_Desc actual;
    AHardwareBuffer_describe(buffer, &actual);
    int good = 0;
    uint8_t sample[4] = {0, 0, 0, 0};
    if (!rc && address) {
        const uint8_t *p = (const uint8_t *)address + (32 * actual.stride + 32) * 4;
        for (int i = 0; i < 4; i++)
            sample[i] = p[i];
        good = pixel_is(p, 0, 255, 0, 255);
        int32_t fence = -2;
        AHardwareBuffer_unlock(buffer, &fence);
        if (fence >= 0)
            close(fence);
    }
    __builtin_snprintf(details, sizeof details, "fbo_status=%#x cpu_lock_rc=%d pixel=(%u,%u,%u,%u) stride=%u", status,
                       rc, sample[0], sample[1], sample[2], sample[3], actual.stride);
    report("egl_image_gralloc_render", status == GL_FRAMEBUFFER_COMPLETE && good ? "PASS" : "FAIL", details);
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    glDeleteFramebuffers(1, &framebuffer);
    glDeleteTextures(1, &texture);
    destroy_image(display, image);
    AHardwareBuffer_release(buffer);
    eglMakeCurrent(display, 0, 0, 0);
    eglDestroyContext(display, context);
    eglDestroySurface(display, surface);
}

static void window_surface(void)
{
    char details[224];
    if (!egl_ready || !window_config) {
        report("egl_window_surface_bufferqueue", "SKIP", "no EGL window config");
        return;
    }
    AImageReader *reader = 0;
    ANativeWindow *window = 0;
    int rc = AImageReader_newWithUsage(64, 64, AIMAGE_FORMAT_RGBA_8888, USAGE_CPU_READ_OFTEN, 2, &reader);
    if (rc || !reader || AImageReader_getWindow(reader, &window) || !window) {
        __builtin_snprintf(details, sizeof details, "AImageReader setup failed rc=%d", rc);
        report("egl_window_surface_bufferqueue", "FAIL", details);
        return;
    }
    EGLSurface surface = eglCreateWindowSurface(display, window_config, window, 0);
    EGLContext context = make_context(window_config);
    if (!surface || !context || !eglMakeCurrent(display, surface, surface, context)) {
        __builtin_snprintf(details, sizeof details, "window surface/context failed, eglGetError=%#x", eglGetError());
        report("egl_window_surface_bufferqueue", "FAIL", details);
        AImageReader_delete(reader);
        return;
    }
    glViewport(0, 0, 64, 64);
    glClearColor(0.0f, 0.0f, 1.0f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    EGLBoolean swapped = eglSwapBuffers(display, surface);
    AImage *image = 0;
    int acquire_rc = -1;
    for (int attempt = 0; attempt < 100 && acquire_rc; attempt++) {
        acquire_rc = AImageReader_acquireNextImage(reader, &image);
        if (acquire_rc)
            usleep(20000);
    }
    int good = 0, lock_rc = -1;
    uint8_t sample[4] = {0, 0, 0, 0};
    AHardwareBuffer_Desc actual = {0};
    if (!acquire_rc && image) {
        AHardwareBuffer *buffer = 0;
        if (!AImage_getHardwareBuffer(image, &buffer) && buffer) {
            AHardwareBuffer_describe(buffer, &actual);
            void *address = 0;
            lock_rc = AHardwareBuffer_lock(buffer, USAGE_CPU_READ_OFTEN, -1, 0, &address);
            if (!lock_rc && address) {
                const uint8_t *p = (const uint8_t *)address + (10 * actual.stride + 10) * 4;
                for (int i = 0; i < 4; i++)
                    sample[i] = p[i];
                good = pixel_is(p, 0, 0, 255, 255);
                int32_t fence = -2;
                AHardwareBuffer_unlock(buffer, &fence);
                if (fence >= 0)
                    close(fence);
            }
        }
        AImage_delete(image);
    }
    __builtin_snprintf(details, sizeof details,
                       "swap=%u acquire_rc=%d lock_rc=%d pixel=(%u,%u,%u,%u) stride=%u usage=%#llx", swapped, acquire_rc,
                       lock_rc, sample[0], sample[1], sample[2], sample[3], actual.stride,
                       (unsigned long long)actual.usage);
    report("egl_window_surface_bufferqueue", swapped && good ? "PASS" : "FAIL", details);
    eglMakeCurrent(display, 0, 0, 0);
    eglDestroyContext(display, context);
    eglDestroySurface(display, surface);
    AImageReader_delete(reader);
}

static void native_fence(void)
{
    char details[160];
    if (!egl_ready) {
        report("egl_native_fence_sync", "SKIP", "EGL not initialised");
        return;
    }
    if (!contains(eglQueryString(display, EGL_EXTENSIONS), "EGL_ANDROID_native_fence_sync")) {
        report("egl_native_fence_sync", "SKIP", "EGL_ANDROID_native_fence_sync not exposed by this driver");
        return;
    }
    PFN_CREATE_SYNC create_sync = (PFN_CREATE_SYNC)eglGetProcAddress("eglCreateSyncKHR");
    PFN_DESTROY_SYNC destroy_sync = (PFN_DESTROY_SYNC)eglGetProcAddress("eglDestroySyncKHR");
    PFN_DUP_FENCE dup_fence = (PFN_DUP_FENCE)eglGetProcAddress("eglDupNativeFenceFDANDROID");
    EGLint surface_attributes[] = {EGL_WIDTH, 1, EGL_HEIGHT, 1, EGL_NONE};
    EGLSurface surface = eglCreatePbufferSurface(display, pbuffer_config, surface_attributes);
    EGLContext context = make_context(pbuffer_config);
    eglMakeCurrent(display, surface, surface, context);
    glClear(GL_COLOR_BUFFER_BIT);
    EGLSyncKHR sync = create_sync ? create_sync(display, EGL_SYNC_NATIVE_FENCE_ANDROID, 0) : 0;
    glFlush();
    int fd = sync && dup_fence ? dup_fence(display, sync) : -1;
    int wait = fd >= 0 ? sync_wait(fd, 1000) : -1;
    if (fd >= 0)
        close(fd);
    if (sync)
        destroy_sync(display, sync);
    __builtin_snprintf(details, sizeof details, "sync=%s fence_fd=%d sync_wait=%d", sync ? "created" : "null", fd, wait);
    report("egl_native_fence_sync", fd >= 0 && wait == 0 ? "PASS" : "FAIL", details);
    eglMakeCurrent(display, 0, 0, 0);
    eglDestroyContext(display, context);
    eglDestroySurface(display, surface);
}

int main(int argc, char **argv, char **envp)
{
    (void)argc;
    (void)argv;
    (void)envp;
    dprintf(1, "K706-GFXTEST-BEGIN version=1\n");
    supported_survey();
    cpu_round_trip("gralloc_rgba8888_cpu_round_trip", FMT_RGBA8888, 256, 128);
    cpu_round_trip("gralloc_rgbx8888_cpu_round_trip", FMT_RGBX8888, 256, 128);
    cpu_round_trip("gralloc_rgba8888_720x1280", FMT_RGBA8888, 720, 1280);
    stride_survey();
    gpu_only_lock();
    egl_init();
    pbuffer_render();
    image_on_gralloc_buffer();
    window_surface();
    native_fence();
    if (display)
        eglTerminate(display);
    eglReleaseThread();
    dprintf(1, "K706-GFXTEST-DONE pass=%d fail=%d skip=%d\n", passed, failed, skipped);
    return failed ? 1 : 0;
}
