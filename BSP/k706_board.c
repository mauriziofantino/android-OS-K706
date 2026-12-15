// SPDX-License-Identifier: GPL-2.0-only
/* K706 static DT acceptance checks. No hardware access or Linux runtime imports.
 * Input: big-endian flattened tree. The diagnostic and a later BSP preflight can
 * link the same translation unit. Properties are compared, never dereferenced
 * as MMIO, and no boot arguments or serial numbers are used.
 */
typedef unsigned char u8;
typedef unsigned int u32;

struct prop {
    const u8 *data;
    u32 size;
};

static u32 be(const u8 *p)
{
    return ((u32)p[0] << 24) | ((u32)p[1] << 16) | ((u32)p[2] << 8) | p[3];
}

static int equal(const char *left, const char *right)
{
    while (*left && *left == *right) {
        ++left;
        ++right;
    }
    return *left == *right;
}

static int contains(struct prop p, const char *name)
{
    if (!p.data || !p.size || p.data[p.size - 1])
        return 0;
    for (u32 n = 0; n < p.size; ++n)
        if ((!n || !p.data[n - 1]) && equal((const char *)p.data + n, name))
            return 1;
    return 0;
}

static u32 cell(struct prop p, u32 index)
{
    if (!p.data || index >= p.size / 4)
        return ~0U;
    return be(p.data + index * 4);
}

static const struct prop missing = {0, 0};

static struct prop lookup(const u8 *dt, u32 size, const char *node, const char *name)
{
    char path[384];
    u32 levels[32], n = 0, depth = 0;
    if (size < 40 || size > 1048576 || be(dt) != 0xd00dfeed || be(dt + 4) != size)
        return missing;
    u32 off = be(dt + 8), strings = be(dt + 12);
    u32 ns = be(dt + 32), structure = be(dt + 36);
    if (off > size || strings > size || structure > size - off || ns > size - strings)
        return missing;
    u32 end = off + structure;
    path[0] = 0;
    while (off + 4 <= end) {
        u32 tag = be(dt + off);
        off += 4;
        if (tag == 1) {
            if (depth == 32 || n >= sizeof(path) - 2)
                return missing;
            levels[depth] = n;
            if (depth++)
                path[n++] = '/';
            while (off < end && dt[off]) {
                if (n >= sizeof(path) - 1)
                    return missing;
                path[n++] = (char)dt[off++];
            }
            if (off >= end)
                return missing;
            path[n] = 0;
            off = (off + 4) & ~3U;
        } else if (tag == 2) {
            if (!depth)
                return missing;
            n = levels[--depth];
            path[n] = 0;
        } else if (tag == 3) {
            if (off + 8 > end)
                return missing;
            u32 len = be(dt + off), key = be(dt + off + 4);
            off += 8;
            if (len > end - off || key >= ns)
                return missing;
            u32 k = key;
            while (k < ns && dt[strings + k])
                ++k;
            if (k == ns)
                return missing;
            if (equal(node, path) && equal(name, (const char *)dt + strings + key))
                return (struct prop){dt + off, len};
            off = (off + len + 3) & ~3U;
        } else if (tag != 4) {
            break;
        }
    }
    return missing;
}

#define GET(path, key) lookup(dt, size, path, key)
#define IS(path, key, value) contains(GET(path, key), value)
#define CELL(path, key, idx) cell(GET(path, key), idx)
#define COMP(path, value) IS(path, "compatible", value)
#define AP "/soc/ap-apb/"
#define U0 AP "serial@70000000"
#define U1 AP "serial@70100000"
#define SD AP "sdio@71400000"
#define ADI "/soc/aon/spi@32100000"
#define PM ADI "/pmic@0"
#define REG PM "/power-controller@1800"
#define GIC "/interrupt-controller@12000000"
#define GPU "/soc/mm/gpu@60000000"
#define DPU "/soc/ap-ahb/dpu@20300000"
#define VAU "/soc/ap-ahb/iommu@20300000"
#define DSI "/soc/ap-ahb/dsi@20400000"
#define PANEL "/lcds/hx8279_sl101pm32d1720_b06_wuxga"
#define TIMING PANEL "/display-timings/timing0"

static int linked(struct prop from, struct prop target)
{
    return from.size == 4 && target.size == 4 && be(from.data) &&
           be(from.data) != ~0U && be(from.data) == be(target.data);
}

/* Read-only parser for the K706 panel format, not a DSI transmitter. The delay
 * field is retained as an opaque byte until validated on this board. Do not
 * tolerate padding except for the single observed init-table terminator. */
static int panel_sequence(struct prop p, u32 wanted, int initial)
{
    u32 offset = 0, n = 0;
    if (!p.data)
        return 0;
    while (offset < p.size) {
        u32 remaining = p.size - offset;
        if (remaining == 1 && initial && !p.data[offset]) {
            offset++;
            break;
        }
        if (remaining < 4)
            return 0;
        const u8 *header = p.data + offset;
        u32 length = (u32)header[2] << 8 | header[3];
        if (length > remaining - 4 || header[0] != (initial ? 0x23 : 0x13) ||
            length != (initial ? 2u : 1u))
            return 0;
        if (initial && header[1] != (n == 203 ? 200 : n == 204 ? 50 : 0))
            return 0;
        ++n;
        offset += 4 + length;
    }
    return offset == p.size && n == wanted;
}

/* Bits describe failed CONTRACT GROUPS, not probe status. Group 3 is aliases. */
u32 k706_preflight(const u8 *dt, u32 size)
{
    static const char *const cpus[] = {
        "/cpus/cpu@0", "/cpus/cpu@100", "/cpus/cpu@200", "/cpus/cpu@300",
        "/cpus/cpu@400", "/cpus/cpu@500", "/cpus/cpu@600", "/cpus/cpu@700"
    };
    u32 failure = 0;
    if (!COMP("", "sprd,ums512") || !COMP("/psci", "arm,psci-0.2") ||
        !IS("/psci", "method", "smc"))
        failure |= 1u;
    for (u32 i = 0; i < 8; ++i) {
        if (!COMP(cpus[i], i < 6 ? "arm,cortex-a55" : "arm,cortex-a75") ||
            CELL(cpus[i], "reg", 1) != (i << 8))
            failure |= 2u;
    }
    if (!COMP(GIC, "arm,gic-v3") || CELL(GIC, "reg", 1) != 0x12000000 ||
        CELL(GIC, "reg", 5) != 0x12040000 || !COMP("/timer", "arm,armv8-timer") ||
        GET("/timer", "interrupts").size != 48)
        failure |= 4u;
    if (!IS("/aliases", "serial0", U0) || !IS("/aliases", "serial1", U1))
        failure |= 8u;
    if (!COMP(U0, "sprd,sc9836-uart") || !COMP(U1, "sprd,sc9836-uart") ||
        !IS(U0, "status", "okay") || !IS(U1, "status", "okay") ||
        CELL(U0, "reg", 1) != 0x70000000 || CELL(U1, "reg", 1) != 0x70100000 ||
        CELL(U0, "interrupts", 1) != 2 || CELL(U1, "interrupts", 1) != 3 ||
        !IS(U0, "clock-names", "uart") || !IS(U0, "clock-names", "enable"))
        failure |= 16u;
    if (!COMP("/soc/clock-controller@20200000", "sprd,sharkl5pro-ap-clk") ||
        !COMP("/soc/clock-controller@32080000", "sprd,sharkl5pro-aonapb-clk") ||
        !COMP("/soc/pmu-gate", "sprd,sharkl5pro-pmu-gate"))
        failure |= 32u;
    if (!COMP(ADI, "sprd,sharkl5pro-adi") || !COMP(PM, "sprd,sc2730") ||
        !COMP(REG, "sprd,sc2730-regulator") ||
        !COMP(PM "/hw_reset@1bc0", "sprd,sc2730-7sreset"))
        failure |= 64u;
    if (CELL("/memory", "reg", 1) != 0x80000000 || CELL("/memory", "reg", 2) != 1 ||
        CELL("/memory", "reg", 3) != 0x7ffff000)
        failure |= 128u;
    if (!COMP(SD, "sprd,sdhc-r11p1") || CELL(SD, "reg", 1) != 0x71400000 ||
        CELL(SD, "bus-width", 0) != 8 || !GET(SD, "non-removable").data ||
        !linked(GET(SD, "vmmc-supply"), GET(REG "/LDO_VDDEMMCCORE", "phandle")))
        failure |= 256u;
    if (!COMP(VAU, "sprd,iommuvaul5p-dispc") || CELL(VAU, "iova-base", 0) != 0x30000000 ||
        CELL(VAU, "iova-size", 0) != 0x10000000 ||
        !linked(GET(DPU, "iommus"), GET(VAU, "phandle")))
        failure |= 512u;
    if (!IS(DPU, "sprd,ip", "dpu-r4p0") || !IS(DSI, "sprd,ip", "r3p1") ||
        CELL(PANEL, "sprd,dsi-lane-number", 0) != 4 || CELL(TIMING, "hactive", 0) != 720 ||
        CELL(TIMING, "vactive", 0) != 1280 || CELL(TIMING, "clock-frequency", 0) != 76800000)
        failure |= 1024u;
    if (!COMP(GPU, "sprd,mali-gondul") ||
        !linked(GET(GPU, "gpu-supply"), GET(REG "/DCDC_GPU", "phandle")))
        failure |= 2048u;
    if (!COMP("/audio-sipc", "sprd,audio_sipc") ||
        !COMP("/soc/agcp/vbc@33480000", "sprd,sharkl5pro-vbc") ||
        !COMP("/sound@0", "sprd,vbc-v4-codec-sc2730"))
        failure |= 4096u;
    if (!panel_sequence(GET(PANEL, "sprd,initial-command"), 205, 1) ||
        !panel_sequence(GET(PANEL, "sprd,sleep-in-command"), 2, 0) ||
        !panel_sequence(GET(PANEL, "sprd,sleep-out-command"), 2, 0))
        failure |= 8192u;
    return failure;
}
