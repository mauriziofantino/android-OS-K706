extern bool v3d_compose(const uint8_t *data, void *out, uint32_t ctrl,
                        uint32_t alpha, uint32_t bg);

static bool v3d_scanout(SPRDDPUState *s, DisplaySurface *surface)
{
    static uint8_t *buf;
    static uint64_t drawn, cpu;
    int i, layer = -1;
    uint32_t ctrl, rot, pitch, crop, w, h, src, y;
    int64_t started;

    if (s->console_rotation != 90 || surface_width(surface) != 1280 ||
        surface_height(surface) != 720 || surface_stride(surface) != 5120) {
        return false;
    }
    for (i = 0; i < SPRD_DPU_LAYERS; i++) {
        if (LAYER(s, i, SPRD_LAYER_CTRL) & 1) {
            if (layer >= 0) {
                goto fallback;
            }
            layer = i;
        }
    }
    if (layer == -1) {
        return false;
    }
    i = layer;
    ctrl = LAYER(s, i, SPRD_LAYER_CTRL);
    rot = extract32(ctrl, 20, 3);
    w = rot ? 1280 : 720;
    h = rot ? 720 : 1280;
    if (extract32(ctrl, 4, 4) != 3 || (ctrl & (1U << 13)) ||
        (rot && rot != 3) || LAYER(s, i, SPRD_LAYER_POS) ||
        LAYER(s, i, SPRD_LAYER_SIZE) != (w | (h << 16))) {
        goto fallback;
    }
    started = g_get_monotonic_time();
    if (!buf) {
        buf = g_malloc(1280 * 720 * 4);
    }
    pitch = LAYER(s, i, SPRD_LAYER_PITCH) & 0xffff;
    crop = LAYER(s, i, SPRD_LAYER_CROP_START);
    src = LAYER(s, i, SPRD_LAYER_ADDR0) +
          ((crop >> 16) * pitch + (crop & 65535)) * 4;
    if (pitch == w) {
        sprd_dpu_fetch(s, src, buf, w * h * 4);
    } else {
        for (y = 0; y < h; y++) {
            sprd_dpu_fetch(s, src + y * pitch * 4, buf + y * w * 4, w * 4);
        }
    }
    if (!v3d_compose(buf, surface_data(surface), ctrl,
                     LAYER(s, i, SPRD_LAYER_ALPHA) & 255,
                     REG(s, SPRD_DPU_BG_COLOR))) {
        goto fallback;
    }
    drawn++;
    if (drawn <= 3 || drawn % 60 == 0) {
        fprintf(stderr, "V3D gpu=%lu fallback=%lu src=%ux%u ctrl=%x us=%ld\n",
                drawn, cpu, w, h, ctrl, g_get_monotonic_time() - started);
    }
    return true;
fallback:
    cpu++;
    if (cpu <= 3 || cpu % 120 == 0) {
        fprintf(stderr, "DPU CPU fallback=%lu gpu=%lu\n", cpu, drawn);
        for (i = 0; i < SPRD_DPU_LAYERS; i++) {
            if (LAYER(s, i, SPRD_LAYER_CTRL) & 1) {
                fprintf(stderr, "layer %d ctrl=%x size=%x pos=%x\n", i,
                        LAYER(s, i, SPRD_LAYER_CTRL), LAYER(s, i, SPRD_LAYER_SIZE),
                        LAYER(s, i, SPRD_LAYER_POS));
            }
        }
    }
    return false;
}
