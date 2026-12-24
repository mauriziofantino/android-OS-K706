/* K706 CarOS virtual GPU: no optional HIDL mapper 4 on a gralloc1 device.
 * SwiftShader 4.1.0.7 first asks for that optional service. An empty sp<>
 * selects its own supported gralloc1 implementation. The supplied Mali shim
 * instead returns an incomplete mapper and aborts on importBuffer().
 * No Binder service is started; the actual allocator/mapper HALs are kept.
 */
#define MAPPER_LOOKUP "_ZN7android8hardware8graphics6mapper4V4_07IMapper10getServiceE" \
                      "RKNSt3__112basic_stringIcNS5_11char_traitsIcEENS5_9allocatorIcEEEEb"

#if defined(__aarch64__) && defined(__cplusplus)
/* A non-trivial single-pointer object uses the caller's result slot (x8). */
struct MapperRef {
    void *value;
    ~MapperRef() {}
};

MapperRef mapper4_get_service(const void *, bool) __asm__(MAPPER_LOOKUP);

MapperRef mapper4_get_service(const void *, bool)
{
    return {nullptr};
}
#elif defined(__arm__) && !defined(__cplusplus)
/* Only the C cross compiler is required. AAPCS32 passes the result slot in r0. */
void mapper4_get_service(void **result, const void *instance, _Bool stub) __asm__(MAPPER_LOOKUP);

void mapper4_get_service(void **result, const void *instance, _Bool stub)
{
    (void)instance;
    (void)stub;
    *result = 0;
}
#else
#error Build as C for AAPCS32, C++ for AAPCS64.
#endif
