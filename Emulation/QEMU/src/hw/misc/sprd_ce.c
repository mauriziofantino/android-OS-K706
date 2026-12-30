/*
 * UNISOC cryptographic engine (CE r2p0-lite, secure instance) of the UMS512.
 *
 * Functional model for the K706 NEXT boot-chain laboratory: the original
 * TrustOS and U-Boot verify signatures and derive keys with it, so results are
 * calculated, never assumed. Register map, FIFO commands, configuration words
 * and PKA instructions follow the public UNISOC boot loader driver
 * (drivers/crypto/sprd/r2p0lite) and were compared with the driver inside the
 * original TrustOS image.
 *
 *   0x500  FIFO of the hash and cipher unit; 0x504 words in use; 0x514 finished
 *          commands, cleared by reading (both drivers discard it when they open
 *          the engine and signal one completion per count in the interrupt)
 *   0x600  the same three registers for the public-key unit (0x604, 0x614)
 *
 * A command is either "write registers" (type 1) or "start" (type 2). Commands
 * finish at once: no engine timing. Supported: SHA-1, SHA-2, AES ECB, CBC, CTR,
 * XTS and CMAC, modular exponentiation and random numbers. Everything else is
 * logged and never reported as done.
 *
 * The state passed between two commands through memory ("dump") is opaque to the
 * drivers; its layout here is private to the model.
 *
 * AES can take its key from eFuse. That key is unique to each SoC, is burned from
 * the random generator without passing through software, and is in no backup. The
 * eFuse model supplies a laboratory value; without one the engine reports
 * use_efuse_err.
 *
 * Copyright (c) 2026 K706 NEXT Engineering
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "crypto/aes.h"
#include "exec/cpu-common.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/sysbus.h"
#include "hw/misc/sprd_efuse.h"
#include "migration/vmstate.h"
#include "qapi/error.h"
#include "qemu/bswap.h"
#include "qemu/guest-random.h"
#include "qemu/host-utils.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "qemu/units.h"
#include "system/address-spaces.h"

#define TYPE_SPRD_CE "sprd-ce"
OBJECT_DECLARE_SIMPLE_TYPE(SprdCE, SPRD_CE)

#define CE_MMIO_SIZE        0x1000
#define CE_REGS             (0x500 / 4)     /* plain registers below the FIFOs */
#define CE_FIFO_WORDS       0x6d

#define CE_INT_EN           0x01c
#define CE_INT_STATUS       0x020
#define CE_INT_CLEAR        0x024
#define CE_CLEAR            0x02c
#define CE_SRC_LEN          0x048
#define CE_DST_LEN          0x04c
#define CE_SRC_ADDR         0x050
#define CE_DST_ADDR         0x054
#define CE_TAG_LEN          0x068
#define CE_TAG_ADDR         0x06c
#define CE_IV0              0x070
#define CE_KEY1             0x080
#define CE_KEY2             0x0a0
#define CE_PKA_LEN01        0x0d0
#define CE_SEC_KEY_MODE     0x340
#define CE_FIFO_ENTRY       0x500
#define CE_FIFO_STATUS      0x504
#define CE_FINISH_COUNT     0x514
#define CE_PKA_OFFSET       0x100           /* same registers for the PKA unit */
#define CE_PKA_STORE_HI     0x60c
#define CE_PKA_LOAD_HI      0x610

#define INT_CMD_DONE        BIT(0)
#define INT_LEN_ERR         BIT(4)
#define INT_EFUSE_ERR       BIT(10)
#define INT_DIV_ZERO_ERR    BIT(11)
#define INT_PKA_DONE        BIT(13)
#define INT_PKA_LEN_ERR     BIT(14)

#define CFG_DONT_RCV        BIT(1)
#define CFG_DONT_DUMP       BIT(2)
#define CFG_STD_END         BIT(4)
#define CFG_KEY_IN_EFUSE    BIT(9)
#define CFG_ORDER_MASK      0x00f00000
#define CFG_ORDER_BYTES     0x00300000      /* memory holds a plain byte string */
/* link mode, AAD, key in DDR, session or IRAM: used by no known caller */
#define CFG_UNSUPPORTED     (BIT(0) | BIT(5) | BIT(6) | BIT(7) | BIT(8) | BIT(10) | BIT(11))

#define ALGO_AES            0
#define ALGO_HASH           2
#define ALGO_PKA            5

#define PKA_REG_BYTES       512
#define PKA_REG_COUNT       32
#define PKA_MAX_STEPS       64
#define LIMBS               (PKA_REG_BYTES / 4)
#define STATE_BYTES         128
#define HUK_BYTES           32
#define SEC_KEY_BURN_HUK    BIT(31)

typedef struct CEFifo {
    uint32_t header;
    uint32_t args[32];
    uint32_t need;
    uint32_t have;
    uint32_t finished;
} CEFifo;

struct SprdCE {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq irq;
    SprdSecEfuse *efuse;
    MemoryRegion *memory;
    AddressSpace dma;
    bool gate;
    bool in_reset;
    uint32_t regs[CE_REGS];
    uint32_t store_hi;
    uint32_t load_hi;
    uint32_t status;
    CEFifo fifo[2];                         /* 0 hash and cipher, 1 PKA */
    uint8_t pka[PKA_REG_COUNT][PKA_REG_BYTES]; /* little-endian numbers */
};

static void ce_update_irq(SprdCE *s)
{
    qemu_set_irq(s->irq, (s->status & s->regs[CE_INT_EN / 4]) != 0);
}

static void ce_reject(const char *what, uint32_t value)
{
    qemu_log_mask(LOG_UNIMP, "sprd-ce: %s 0x%x not supported, command not completed\n",
                  what, value);
}

/* ---------------------------------------------------------------- SHA-1 and SHA-2 */
typedef struct CEHash {
    uint64_t h[8];
    uint64_t bytes;
} CEHash;

static const uint32_t sha256_k[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
};

static const uint64_t sha512_k[80] = {
    0x428a2f98d728ae22ULL, 0x7137449123ef65cdULL, 0xb5c0fbcfec4d3b2fULL, 0xe9b5dba58189dbbcULL,
    0x3956c25bf348b538ULL, 0x59f111f1b605d019ULL, 0x923f82a4af194f9bULL, 0xab1c5ed5da6d8118ULL,
    0xd807aa98a3030242ULL, 0x12835b0145706fbeULL, 0x243185be4ee4b28cULL, 0x550c7dc3d5ffb4e2ULL,
    0x72be5d74f27b896fULL, 0x80deb1fe3b1696b1ULL, 0x9bdc06a725c71235ULL, 0xc19bf174cf692694ULL,
    0xe49b69c19ef14ad2ULL, 0xefbe4786384f25e3ULL, 0x0fc19dc68b8cd5b5ULL, 0x240ca1cc77ac9c65ULL,
    0x2de92c6f592b0275ULL, 0x4a7484aa6ea6e483ULL, 0x5cb0a9dcbd41fbd4ULL, 0x76f988da831153b5ULL,
    0x983e5152ee66dfabULL, 0xa831c66d2db43210ULL, 0xb00327c898fb213fULL, 0xbf597fc7beef0ee4ULL,
    0xc6e00bf33da88fc2ULL, 0xd5a79147930aa725ULL, 0x06ca6351e003826fULL, 0x142929670a0e6e70ULL,
    0x27b70a8546d22ffcULL, 0x2e1b21385c26c926ULL, 0x4d2c6dfc5ac42aedULL, 0x53380d139d95b3dfULL,
    0x650a73548baf63deULL, 0x766a0abb3c77b2a8ULL, 0x81c2c92e47edaee6ULL, 0x92722c851482353bULL,
    0xa2bfe8a14cf10364ULL, 0xa81a664bbc423001ULL, 0xc24b8b70d0f89791ULL, 0xc76c51a30654be30ULL,
    0xd192e819d6ef5218ULL, 0xd69906245565a910ULL, 0xf40e35855771202aULL, 0x106aa07032bbd1b8ULL,
    0x19a4c116b8d2d0c8ULL, 0x1e376c085141ab53ULL, 0x2748774cdf8eeb99ULL, 0x34b0bcb5e19b48a8ULL,
    0x391c0cb3c5c95a63ULL, 0x4ed8aa4ae3418acbULL, 0x5b9cca4f7763e373ULL, 0x682e6ff3d6b2b8a3ULL,
    0x748f82ee5defb2fcULL, 0x78a5636f43172f60ULL, 0x84c87814a1f0ab72ULL, 0x8cc702081a6439ecULL,
    0x90befffa23631e28ULL, 0xa4506cebde82bde9ULL, 0xbef9a3f7b2c67915ULL, 0xc67178f2e372532bULL,
    0xca273eceea26619cULL, 0xd186b8c721c0c207ULL, 0xeada7dd6cde0eb1eULL, 0xf57d4f7fee6ed178ULL,
    0x06f067aa72176fbaULL, 0x0a637dc5a2c898a6ULL, 0x113f9804bef90daeULL, 0x1b710b35131c471bULL,
    0x28db77f523047d84ULL, 0x32caab7b40c72493ULL, 0x3c9ebe0a15c9bebcULL, 0x431d67c49c100d4cULL,
    0x4cc5d4becb3e42b6ULL, 0x597f299cfc657e2aULL, 0x5fcb6fab3ad6faecULL, 0x6c44198c4a475817ULL,
};

typedef struct CEHashInfo {
    unsigned block;
    unsigned digest;
    uint64_t start[8];
} CEHashInfo;

/* Index: the engine's mode field (2 SHA-1, 3 SHA-224, 4 SHA-256, 5 SHA-384, 6 SHA-512). */
static const CEHashInfo hash_info[] = {
    [2] = { 64, 20, { 0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476, 0xc3d2e1f0 } },
    [3] = { 64, 28, { 0xc1059ed8, 0x367cd507, 0x3070dd17, 0xf70e5939,
                      0xffc00b31, 0x68581511, 0x64f98fa7, 0xbefa4fa4 } },
    [4] = { 64, 32, { 0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                      0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19 } },
    [5] = { 128, 48, { 0xcbbb9d5dc1059ed8ULL, 0x629a292a367cd507ULL,
                       0x9159015a3070dd17ULL, 0x152fecd8f70e5939ULL,
                       0x67332667ffc00b31ULL, 0x8eb44a8768581511ULL,
                       0xdb0c2e0d64f98fa7ULL, 0x47b5481dbefa4fa4ULL } },
    [6] = { 128, 64, { 0x6a09e667f3bcc908ULL, 0xbb67ae8584caa73bULL,
                       0x3c6ef372fe94f82bULL, 0xa54ff53a5f1d36f1ULL,
                       0x510e527fade682d1ULL, 0x9b05688c2b3e6c1fULL,
                       0x1f83d9abfb41bd6bULL, 0x5be0cd19137e2179ULL } },
};

static void sha1_block(uint64_t *h, const uint8_t *p)
{
    uint32_t w[80], a = h[0], b = h[1], c = h[2], d = h[3], e = h[4];

    for (unsigned i = 0; i < 80; i++) {
        uint32_t f, k, t;

        w[i] = i < 16 ? ldl_be_p(p + 4 * i)
                      : rol32(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
        if (i < 20) {
            f = (b & c) | (~b & d);
            k = 0x5a827999;
        } else if (i < 40) {
            f = b ^ c ^ d;
            k = 0x6ed9eba1;
        } else if (i < 60) {
            f = (b & c) | (b & d) | (c & d);
            k = 0x8f1bbcdc;
        } else {
            f = b ^ c ^ d;
            k = 0xca62c1d6;
        }
        t = rol32(a, 5) + f + e + k + w[i];
        e = d;
        d = c;
        c = rol32(b, 30);
        b = a;
        a = t;
    }
    h[0] = (uint32_t)(h[0] + a);
    h[1] = (uint32_t)(h[1] + b);
    h[2] = (uint32_t)(h[2] + c);
    h[3] = (uint32_t)(h[3] + d);
    h[4] = (uint32_t)(h[4] + e);
}

static void sha256_block(uint64_t *h, const uint8_t *p)
{
    uint32_t w[64], v[8];

    for (unsigned i = 0; i < 8; i++) {
        v[i] = h[i];
    }
    for (unsigned i = 0; i < 64; i++) {
        uint32_t t1, t2;

        if (i < 16) {
            w[i] = ldl_be_p(p + 4 * i);
        } else {
            uint32_t x = w[i - 15], y = w[i - 2];

            w[i] = w[i - 16] + (ror32(x, 7) ^ ror32(x, 18) ^ (x >> 3)) + w[i - 7] +
                   (ror32(y, 17) ^ ror32(y, 19) ^ (y >> 10));
        }
        t1 = v[7] + (ror32(v[4], 6) ^ ror32(v[4], 11) ^ ror32(v[4], 25)) +
             ((v[4] & v[5]) ^ (~v[4] & v[6])) + sha256_k[i] + w[i];
        t2 = (ror32(v[0], 2) ^ ror32(v[0], 13) ^ ror32(v[0], 22)) +
             ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
        memmove(v + 1, v, 7 * sizeof(v[0]));
        v[4] += t1;
        v[0] = t1 + t2;
    }
    for (unsigned i = 0; i < 8; i++) {
        h[i] = (uint32_t)(h[i] + v[i]);
    }
}

static void sha512_block(uint64_t *h, const uint8_t *p)
{
    uint64_t w[80], v[8];

    memcpy(v, h, sizeof(v));
    for (unsigned i = 0; i < 80; i++) {
        uint64_t t1, t2;

        if (i < 16) {
            w[i] = ldq_be_p(p + 8 * i);
        } else {
            uint64_t x = w[i - 15], y = w[i - 2];

            w[i] = w[i - 16] + (ror64(x, 1) ^ ror64(x, 8) ^ (x >> 7)) + w[i - 7] +
                   (ror64(y, 19) ^ ror64(y, 61) ^ (y >> 6));
        }
        t1 = v[7] + (ror64(v[4], 14) ^ ror64(v[4], 18) ^ ror64(v[4], 41)) +
             ((v[4] & v[5]) ^ (~v[4] & v[6])) + sha512_k[i] + w[i];
        t2 = (ror64(v[0], 28) ^ ror64(v[0], 34) ^ ror64(v[0], 39)) +
             ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
        memmove(v + 1, v, 7 * sizeof(v[0]));
        v[4] += t1;
        v[0] = t1 + t2;
    }
    for (unsigned i = 0; i < 8; i++) {
        h[i] += v[i];
    }
}

static void hash_block(unsigned mode, CEHash *hash, const uint8_t *block)
{
    if (mode == 2) {
        sha1_block(hash->h, block);
    } else if (mode <= 4) {
        sha256_block(hash->h, block);
    } else {
        sha512_block(hash->h, block);
    }
}

/* ---------------------------------------------------------------- memory access */
static bool ce_dma(SprdCE *s, hwaddr addr, void *data, size_t len, bool write)
{
    MemTxResult result = address_space_rw(&s->dma, addr, MEMTXATTRS_UNSPECIFIED, data, len, write);

    if (result != MEMTX_OK) {
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-ce: %s of %zu bytes at 0x%" HWADDR_PRIx " failed\n",
                      write ? "write" : "read", len, addr);
        return false;
    }
    return true;
}

static hwaddr ce_address(uint32_t low, uint32_t high)
{
    return low | ((hwaddr)(high & 0xf) << 32);
}

static void ce_done(SprdCE *s, unsigned unit, uint32_t status)
{
    s->fifo[unit].finished++;
    s->status |= status;
    ce_update_irq(s);
}

/* ---------------------------------------------------------------- hash command */
static void ce_run_hash(SprdCE *s, uint32_t algo_cfg, uint32_t cfg, hwaddr receive,
                        hwaddr dump)
{
    unsigned mode = extract32(algo_cfg, 4, 5);
    uint32_t left = s->regs[CE_SRC_LEN / 4] & 0xffffff;
    hwaddr source = ce_address(s->regs[CE_SRC_ADDR / 4], s->regs[CE_SRC_LEN / 4] >> 24);
    hwaddr target = ce_address(s->regs[CE_DST_ADDR / 4], s->regs[CE_DST_LEN / 4] >> 24);
    const CEHashInfo *info;
    g_autofree uint8_t *buffer = g_malloc(64 * KiB);
    uint8_t state[STATE_BYTES] = { 0 };
    CEHash hash = { 0 };

    if (mode >= ARRAY_SIZE(hash_info) || !hash_info[mode].block || extract32(algo_cfg, 12, 2)) {
        ce_reject("hash mode", algo_cfg);
        return;
    }
    info = &hash_info[mode];
    if (cfg & CFG_DONT_RCV) {
        memcpy(hash.h, info->start, sizeof(hash.h));
    } else {
        if (!ce_dma(s, receive, state, sizeof(state), false)) {
            return;
        }
        for (unsigned i = 0; i < 8; i++) {
            hash.h[i] = ldq_be_p(state + 8 * i);
        }
        hash.bytes = ldq_be_p(state + 64);
    }
    if (!(cfg & CFG_STD_END) && left % info->block) {
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-ce: hash part of %u bytes is no whole block\n", left);
        ce_done(s, 0, INT_LEN_ERR);
        return;
    }
    hash.bytes += left;
    while (left >= info->block) {
        uint32_t chunk = MIN(left, 64 * KiB) / info->block * info->block;

        if (!ce_dma(s, source, buffer, chunk, false)) {
            return;
        }
        for (uint32_t i = 0; i < chunk; i += info->block) {
            hash_block(mode, &hash, buffer + i);
        }
        source += chunk;
        left -= chunk;
    }
    if (cfg & CFG_STD_END) {
        uint8_t digest[64];
        unsigned word = info->block / 16;
        unsigned total = left + 1 + 2 * word > info->block ? 2 * info->block : info->block;

        memset(buffer, 0, total);
        if (left && !ce_dma(s, source, buffer, left, false)) {
            return;
        }
        buffer[left] = 0x80;
        stq_be_p(buffer + total - 8, hash.bytes * 8);
        for (unsigned i = 0; i < total; i += info->block) {
            hash_block(mode, &hash, buffer + i);
        }
        for (unsigned i = 0; i < 8; i++) {
            if (word == 4) {
                stl_be_p(digest + 4 * i, hash.h[i]);
            } else {
                stq_be_p(digest + 8 * i, hash.h[i]);
            }
        }
        if (!ce_dma(s, target, digest, info->digest, true)) {
            return;
        }
    }
    if (!(cfg & CFG_DONT_DUMP)) {
        for (unsigned i = 0; i < 8; i++) {
            stq_be_p(state + 8 * i, hash.h[i]);
        }
        stq_be_p(state + 64, hash.bytes);
        if (!ce_dma(s, dump, state, sizeof(state), true)) {
            return;
        }
    }
    ce_done(s, 0, INT_CMD_DONE);
}

/* ---------------------------------------------------------------- AES command */
enum { AES_MODE_ECB, AES_MODE_CBC, AES_MODE_CTR, AES_MODE_XTS, AES_MODE_CMAC };

static void ce_reg_bytes(SprdCE *s, unsigned reg, uint8_t *out, unsigned len)
{
    for (unsigned i = 0; i < len; i += 4) {
        stl_be_p(out + i, s->regs[(reg + i) / 4]);
    }
}

static void xor_block(uint8_t *out, const uint8_t *in)
{
    for (unsigned i = 0; i < AES_BLOCK_SIZE; i++) {
        out[i] ^= in[i];
    }
}

static void cmac_double(uint8_t *value)
{
    uint8_t carry = value[0] >> 7;

    for (unsigned i = 0; i < AES_BLOCK_SIZE - 1; i++) {
        value[i] = (value[i] << 1) | (value[i + 1] >> 7);
    }
    value[AES_BLOCK_SIZE - 1] = (value[AES_BLOCK_SIZE - 1] << 1) ^ (carry ? 0x87 : 0);
}

static void xts_double(uint8_t *value)
{
    uint8_t carry = value[AES_BLOCK_SIZE - 1] >> 7;

    for (unsigned i = AES_BLOCK_SIZE - 1; i > 0; i--) {
        value[i] = (value[i] << 1) | (value[i - 1] >> 7);
    }
    value[0] = (value[0] << 1) ^ (carry ? 0x87 : 0);
}

static void ce_run_aes(SprdCE *s, uint32_t algo_cfg, uint32_t cfg, hwaddr receive,
                       hwaddr dump)
{
    static const unsigned key_size[4] = { 16, 24, 32, 0 };
    bool decrypt = extract32(algo_cfg, 4, 1);
    unsigned mode = extract32(algo_cfg, 8, 4);
    unsigned key_len = key_size[extract32(algo_cfg, 12, 2)];
    uint32_t left = s->regs[CE_SRC_LEN / 4] & 0xffffff;
    hwaddr source = ce_address(s->regs[CE_SRC_ADDR / 4], s->regs[CE_SRC_LEN / 4] >> 24);
    hwaddr target = ce_address(s->regs[CE_DST_ADDR / 4], s->regs[CE_DST_LEN / 4] >> 24);
    bool last = cfg & CFG_STD_END;
    uint8_t key[32], chain[AES_BLOCK_SIZE], in[AES_BLOCK_SIZE], out[AES_BLOCK_SIZE];
    AES_KEY schedule, encrypt_schedule;

    if (mode > AES_MODE_CMAC || !key_len || extract32(algo_cfg, 14, 1)) {
        ce_reject("AES mode", algo_cfg);
        return;
    }
    if (cfg & CFG_KEY_IN_EFUSE) {
        uint32_t where = s->regs[CE_SEC_KEY_MODE / 4];

        if (extract32(where, 21, 9) != key_len || !s->efuse ||
            !sprd_efuse_get_key(s->efuse, extract32(where, 1, 10), key, key_len)) {
            qemu_log_mask(LOG_GUEST_ERROR, "sprd-ce: eFuse key 0x%x not available\n", where);
            ce_done(s, 0, INT_EFUSE_ERR);
            return;
        }
    } else {
        ce_reg_bytes(s, CE_KEY1, key, key_len);
    }
    AES_set_encrypt_key(key, key_len * 8, &encrypt_schedule);
    if (decrypt && mode != AES_MODE_CTR && mode != AES_MODE_CMAC) {
        AES_set_decrypt_key(key, key_len * 8, &schedule);
    } else {
        schedule = encrypt_schedule;
    }

    if (!(cfg & CFG_DONT_RCV)) {
        if (!ce_dma(s, receive, chain, sizeof(chain), false)) {
            return;
        }
    } else if (mode == AES_MODE_CMAC) {
        memset(chain, 0, sizeof(chain));
    } else {
        ce_reg_bytes(s, CE_IV0, chain, sizeof(chain));
        if (mode == AES_MODE_XTS) {
            AES_KEY tweak;

            ce_reg_bytes(s, CE_KEY2, key, key_len);
            AES_set_encrypt_key(key, key_len * 8, &tweak);
            AES_encrypt(chain, chain, &tweak);
        }
    }

    if (left % AES_BLOCK_SIZE && !(last && (mode == AES_MODE_CTR || mode == AES_MODE_CMAC))) {
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-ce: AES length %u is no whole block\n", left);
        ce_done(s, 0, INT_LEN_ERR);
        return;
    }
    while (left > (mode == AES_MODE_CMAC && last ? AES_BLOCK_SIZE : 0)) {
        unsigned size = MIN(left, AES_BLOCK_SIZE);

        if (!ce_dma(s, source, in, size, false)) {
            return;
        }
        switch (mode) {
        case AES_MODE_ECB:
            if (decrypt) {
                AES_decrypt(in, out, &schedule);
            } else {
                AES_encrypt(in, out, &schedule);
            }
            break;
        case AES_MODE_CBC:
            if (decrypt) {
                AES_decrypt(in, out, &schedule);
                xor_block(out, chain);
                memcpy(chain, in, sizeof(chain));
            } else {
                xor_block(in, chain);
                AES_encrypt(in, out, &schedule);
                memcpy(chain, out, sizeof(chain));
            }
            break;
        case AES_MODE_CTR:
            AES_encrypt(chain, out, &schedule);
            for (unsigned i = 0; i < size; i++) {
                out[i] ^= in[i];
            }
            for (int i = AES_BLOCK_SIZE - 1; i >= 0 && ++chain[i] == 0; i--) {
                /* 128-bit big-endian counter */
            }
            break;
        case AES_MODE_XTS:
            xor_block(in, chain);
            if (decrypt) {
                AES_decrypt(in, out, &schedule);
            } else {
                AES_encrypt(in, out, &schedule);
            }
            xor_block(out, chain);
            xts_double(chain);
            break;
        case AES_MODE_CMAC:
            xor_block(chain, in);
            AES_encrypt(chain, chain, &schedule);
            break;
        }
        if (mode != AES_MODE_CMAC && !ce_dma(s, target, out, size, true)) {
            return;
        }
        source += size;
        target += size;
        left -= size;
    }
    if (mode == AES_MODE_CMAC && last) {
        uint8_t subkey[AES_BLOCK_SIZE] = { 0 };

        memset(in, 0, sizeof(in));
        if (left && !ce_dma(s, source, in, left, false)) {
            return;
        }
        AES_encrypt(subkey, subkey, &schedule);
        cmac_double(subkey);
        if (left < AES_BLOCK_SIZE) {
            in[left] = 0x80;
            cmac_double(subkey);
        }
        xor_block(chain, in);
        xor_block(chain, subkey);
        AES_encrypt(chain, chain, &schedule);
        target = ce_address(s->regs[CE_DST_ADDR / 4], s->regs[CE_DST_LEN / 4] >> 24);
        if (!ce_dma(s, target, chain, sizeof(chain), true)) {
            return;
        }
    }
    if (!(cfg & CFG_DONT_DUMP) && !ce_dma(s, dump, chain, sizeof(chain), true)) {
        return;
    }
    ce_done(s, 0, INT_CMD_DONE);
}

/* ---------------------------------------------------------------- public-key unit */
static bool limbs_not_below(const uint32_t *a, const uint32_t *b, unsigned count)
{
    for (int i = count - 1; i >= 0; i--) {
        if (a[i] != b[i]) {
            return a[i] > b[i];
        }
    }
    return true;
}

static uint32_t limbs_subtract(uint32_t *a, const uint32_t *b, unsigned count)
{
    uint64_t borrow = 0;

    for (unsigned i = 0; i < count; i++) {
        uint64_t value = (uint64_t)a[i] - b[i] - borrow;

        a[i] = value;
        borrow = (value >> 32) & 1;
    }
    return borrow;
}

/* a = 2a mod n, for a < n */
static void limbs_double_mod(uint32_t *a, const uint32_t *n, unsigned count)
{
    uint32_t carry = 0;

    for (unsigned i = 0; i < count; i++) {
        uint32_t top = a[i] >> 31;

        a[i] = (a[i] << 1) | carry;
        carry = top;
    }
    if (carry || limbs_not_below(a, n, count)) {
        limbs_subtract(a, n, count);
    }
}

/* Montgomery product: out = a * b / 2^(32 * count) mod n */
static void montgomery(uint32_t *out, const uint32_t *a, const uint32_t *b,
                       const uint32_t *n, uint32_t inverse, unsigned count)
{
    uint32_t t[LIMBS + 2] = { 0 };

    for (unsigned i = 0; i < count; i++) {
        uint64_t carry = 0, sum;
        uint32_t factor;

        for (unsigned j = 0; j < count; j++) {
            sum = (uint64_t)a[j] * b[i] + t[j] + carry;
            t[j] = sum;
            carry = sum >> 32;
        }
        sum = (uint64_t)t[count] + carry;
        t[count] = sum;
        t[count + 1] = sum >> 32;

        factor = t[0] * inverse;
        carry = ((uint64_t)factor * n[0] + t[0]) >> 32;
        for (unsigned j = 1; j < count; j++) {
            sum = (uint64_t)factor * n[j] + t[j] + carry;
            t[j - 1] = sum;
            carry = sum >> 32;
        }
        sum = (uint64_t)t[count] + carry;
        t[count - 1] = sum;
        t[count] = t[count + 1] + (sum >> 32);
    }
    if (t[count] || limbs_not_below(t, n, count)) {
        limbs_subtract(t, n, count);
    }
    memcpy(out, t, count * 4);
}

static void limbs_load(uint32_t *out, const uint8_t *number, unsigned count)
{
    for (unsigned i = 0; i < count; i++) {
        out[i] = ldl_le_p(number + 4 * i);
    }
}

/* Register d = register a to the power of register b, modulo register 0. */
static uint32_t pka_mod_exp(SprdCE *s, unsigned len, unsigned d, unsigned a, unsigned b)
{
    unsigned count = DIV_ROUND_UP(len, 4);
    uint32_t n[LIMBS], base[LIMBS], power[LIMBS], result[LIMBS], inverse = 1;
    bool started = false, zero = true;

    limbs_load(n, s->pka[0], count);
    limbs_load(base, s->pka[a], count);
    limbs_load(power, s->pka[b], count);
    for (unsigned i = 0; i < count; i++) {
        zero = zero && !n[i];
    }
    if (zero) {
        return INT_DIV_ZERO_ERR;
    }
    if (!(n[0] & 1)) {
        ce_reject("even modulus", n[0]);
        return 0;
    }
    for (unsigned i = 0; i < 5; i++) {
        inverse *= 2 - n[0] * inverse;
    }
    inverse = -inverse;

    /* result = 2^(32 * count) mod n, the Montgomery form of 1 */
    memset(result, 0, sizeof(result));
    result[0] = 1;
    if (limbs_not_below(result, n, count)) {
        limbs_subtract(result, n, count);
    }
    for (unsigned i = 0; i < 32 * count; i++) {
        limbs_double_mod(result, n, count);
    }
    /* base in Montgomery form: reduce by shifting it in from the top bit */
    {
        uint32_t reduced[LIMBS] = { 0 };

        for (int i = 32 * count - 1; i >= 0; i--) {
            limbs_double_mod(reduced, n, count);
            if (base[i / 32] >> (i % 32) & 1) {
                uint64_t carry = 1;

                for (unsigned j = 0; j < count && carry; j++) {
                    carry += reduced[j];
                    reduced[j] = carry;
                    carry >>= 32;
                }
                if (carry || limbs_not_below(reduced, n, count)) {
                    limbs_subtract(reduced, n, count);
                }
            }
        }
        for (unsigned i = 0; i < 32 * count; i++) {
            limbs_double_mod(reduced, n, count);
        }
        memcpy(base, reduced, count * 4);
    }
    for (int i = 32 * count - 1; i >= 0; i--) {
        bool set = power[i / 32] >> (i % 32) & 1;

        if (started) {
            montgomery(result, result, result, n, inverse, count);
        }
        if (set) {
            montgomery(result, result, base, n, inverse, count);
            started = true;
        }
    }
    {
        uint32_t one[LIMBS] = { 1 };

        montgomery(result, result, one, n, inverse, count);
    }
    memset(s->pka[d], 0, PKA_REG_BYTES);
    for (unsigned i = 0; i < count; i++) {
        stl_le_p(s->pka[d] + 4 * i, result[i]);
    }
    return INT_PKA_DONE;
}

/* Memory holds big-endian numbers in every known use (load/store bit 17 set). */
static bool pka_transfer(SprdCE *s, uint32_t op, unsigned len, bool store)
{
    unsigned index = extract32(op, 18, 5);
    hwaddr addr = ((hwaddr)((store ? s->store_hi : s->load_hi) & 0x7ffff) << 17) |
                  extract32(op, 0, 17);
    uint8_t data[PKA_REG_BYTES];

    if (!extract32(op, 17, 1)) {
        ce_reject("PKA byte order", op);
        return false;
    }
    if (store) {
        for (unsigned i = 0; i < len; i++) {
            data[i] = s->pka[index][len - 1 - i];
        }
        return ce_dma(s, addr, data, len, true);
    }
    if (!ce_dma(s, addr, data, len, false)) {
        return false;
    }
    memset(s->pka[index], 0, PKA_REG_BYTES);
    for (unsigned i = 0; i < len; i++) {
        s->pka[index][i] = data[len - 1 - i];
    }
    return true;
}

static void ce_run_pka(SprdCE *s, uint32_t algo_cfg, uint32_t program_low)
{
    hwaddr program = ce_address(program_low, algo_cfg >> 28);

    if (extract32(algo_cfg, 24, 4) != 3 || (algo_cfg & 3) != 3) {
        ce_reject("PKA configuration", algo_cfg);
        return;
    }
    for (unsigned step = 0; step < PKA_MAX_STEPS; step++, program += 4) {
        uint8_t raw[4];
        uint32_t op, lengths = s->regs[CE_PKA_LEN01 / 4];
        unsigned len;

        if (!ce_dma(s, program, raw, sizeof(raw), false)) {
            return;
        }
        op = ldl_le_p(raw);
        if (op == UINT32_MAX) {
            ce_done(s, 1, INT_PKA_DONE);
            return;
        }
        len = extract32(op, 23, 4) == 0 ? extract32(lengths, 0, 10) :
              extract32(op, 23, 4) == 1 ? extract32(lengths, 16, 10) : 0;
        if (!len || len > PKA_REG_BYTES) {
            qemu_log_mask(LOG_GUEST_ERROR, "sprd-ce: PKA length %u in 0x%x\n", len, op);
            ce_done(s, 1, INT_PKA_LEN_ERR);
            return;
        }
        switch (op >> 27) {
        case 0x01:                          /* random number */
            memset(s->pka[extract32(op, 18, 5)], 0, PKA_REG_BYTES);
            qemu_guest_getrandom_nofail(s->pka[extract32(op, 18, 5)], len);
            break;
        case 0x0b: {                        /* modular exponentiation */
            uint32_t status = pka_mod_exp(s, len, extract32(op, 18, 5),
                                          extract32(op, 12, 5), extract32(op, 6, 5));

            if (status != INT_PKA_DONE) {
                if (status) {
                    ce_done(s, 1, status);
                }
                return;
            }
            break;
        }
        case 0x16:                          /* load */
        case 0x17:                          /* store */
            if (!pka_transfer(s, op, len, op >> 27 == 0x17)) {
                return;
            }
            break;
        default:
            ce_reject("PKA instruction", op);
            return;
        }
    }
    ce_reject("PKA program without end", program_low);
}

/* ---------------------------------------------------------------- command FIFOs */
static void ce_reg_write(SprdCE *s, uint32_t reg, uint32_t value)
{
    switch (reg) {
    case CE_INT_STATUS:
        break;
    case CE_INT_CLEAR:
        s->status &= ~value;
        break;
    case CE_PKA_STORE_HI:
        s->store_hi = value;
        break;
    case CE_PKA_LOAD_HI:
        s->load_hi = value;
        break;
    case CE_SEC_KEY_MODE:
        if ((value & SEC_KEY_BURN_HUK) && s->efuse) {
            uint8_t key[HUK_BYTES];

            qemu_guest_getrandom_nofail(key, sizeof(key));
            sprd_efuse_burn_huk(s->efuse, key);
        }
        s->regs[reg / 4] = value & ~SEC_KEY_BURN_HUK;  /* finished at once */
        break;
    default:
        if (reg < CE_REGS * 4) {
            s->regs[reg / 4] = value;
        } else {
            qemu_log_mask(LOG_UNIMP, "sprd-ce: write 0x%x to unknown register 0x%x\n",
                          value, reg);
        }
        break;
    }
    ce_update_irq(s);
}

static void ce_execute(SprdCE *s, unsigned unit)
{
    CEFifo *fifo = &s->fifo[unit];
    uint32_t algo = extract32(fifo->header, 20, 3);

    if (fifo->header >> 28 == 1) {
        for (unsigned i = 0; i < fifo->need; i++) {
            ce_reg_write(s, (fifo->header & 0xffff) + 4 * i, fifo->args[i]);
        }
        return;
    }
    qemu_log_mask(LOG_UNIMP, "sprd-ce: start unit=%u algo=%u cfg=0x%x/0x%x len=0x%x\n", unit, algo,
                  fifo->args[0], fifo->args[1], s->regs[CE_SRC_LEN / 4]);
    if (unit) {
        if (algo == ALGO_PKA) {
            ce_run_pka(s, fifo->args[0], fifo->args[1]);
        } else {
            ce_reject("PKA unit algorithm", algo);
        }
        return;
    }
    if (!(fifo->args[0] & 1) || (fifo->args[1] & CFG_UNSUPPORTED) ||
        (fifo->args[1] & CFG_ORDER_MASK) != CFG_ORDER_BYTES) {
        ce_reject("configuration", fifo->args[1]);
        return;
    }
    if (algo == ALGO_HASH || algo == ALGO_AES) {
        hwaddr receive = ce_address(fifo->args[2], extract32(fifo->header, 8, 4));
        hwaddr dump = ce_address(fifo->args[3], extract32(fifo->header, 12, 4));

        if (algo == ALGO_HASH) {
            ce_run_hash(s, fifo->args[0], fifo->args[1], receive, dump);
        } else {
            ce_run_aes(s, fifo->args[0], fifo->args[1], receive, dump);
        }
    } else {
        ce_reject("algorithm", algo);
    }
}

static void ce_fifo_push(SprdCE *s, unsigned unit, uint32_t value)
{
    CEFifo *fifo = &s->fifo[unit];

    if (!fifo->header) {
        uint32_t type = value >> 28;

        if (type != 1 && type != 2) {
            ce_reject("command", value);
            return;
        }
        fifo->header = value;
        fifo->have = 0;
        fifo->need = type == 1 ? extract32(value, 16, 5) : unit ? 2 : 4;
        if (fifo->need) {
            return;
        }
    } else {
        fifo->args[fifo->have++] = value;
        if (fifo->have < fifo->need) {
            return;
        }
    }
    ce_execute(s, unit);
    fifo->header = 0;
}

static uint64_t ce_read(void *opaque, hwaddr addr, unsigned size)
{
    SprdCE *s = opaque;
    uint32_t value = 0;

    switch (addr) {
    case CE_INT_STATUS:
        return s->status;
    case CE_FIFO_STATUS:
    case CE_FIFO_STATUS + CE_PKA_OFFSET:
        return 0;                           /* commands leave the FIFO at once */
    case CE_FINISH_COUNT:
    case CE_FINISH_COUNT + CE_PKA_OFFSET: {
        CEFifo *fifo = &s->fifo[addr >= CE_FINISH_COUNT + CE_PKA_OFFSET];

        value = fifo->finished;
        fifo->finished = 0;
        return value;
    }
    default:
        if (addr < CE_REGS * 4) {
            return s->regs[addr / 4];
        }
        qemu_log_mask(LOG_UNIMP, "sprd-ce: read of unknown register 0x%x\n", (unsigned)addr);
        return 0;
    }
}

static void ce_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    SprdCE *s = opaque;

    if (addr == CE_FIFO_ENTRY || addr == CE_FIFO_ENTRY + CE_PKA_OFFSET) {
        ce_fifo_push(s, addr != CE_FIFO_ENTRY, value);
    } else {
        ce_reg_write(s, addr, value);
    }
}

/* AP APB EB bit 30 ("ce_sec") must be open and RST bit 20 released. */
static bool ce_accepts(void *opaque, hwaddr addr, unsigned size, bool is_write,
                       MemTxAttrs attrs)
{
    SprdCE *s = opaque;

    if (!s->gate || s->in_reset) {
        qemu_log_mask(LOG_GUEST_ERROR, "sprd-ce: %s 0x%x refused, clock=%d reset=%d\n",
                      is_write ? "write" : "read", (unsigned)addr, s->gate, s->in_reset);
        return false;
    }
    return true;
}

static const MemoryRegionOps ce_ops = {
    .read = ce_read,
    .write = ce_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .accepts = ce_accepts },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void ce_reset(DeviceState *dev)
{
    SprdCE *s = SPRD_CE(dev);

    memset(s->regs, 0, sizeof(s->regs));
    memset(s->fifo, 0, sizeof(s->fifo));
    memset(s->pka, 0, sizeof(s->pka));
    s->store_hi = s->load_hi = s->status = 0;
    ce_update_irq(s);
}

/* Line 0: clock enable. Line 1: soft reset, active high. */
static void ce_ap_control(void *opaque, int line, int level)
{
    SprdCE *s = SPRD_CE(opaque);

    if (line == 0) {
        s->gate = level;
    } else {
        s->in_reset = level;
        if (level) {
            ce_reset(DEVICE(s));
        }
    }
}

static void ce_realize(DeviceState *dev, Error **errp)
{
    SprdCE *s = SPRD_CE(dev);

    address_space_init(&s->dma, s->memory ? s->memory : get_system_memory(), TYPE_SPRD_CE "-dma");
    memory_region_init_io(&s->iomem, OBJECT(dev), &ce_ops, s, TYPE_SPRD_CE, CE_MMIO_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->irq);
    qdev_init_gpio_in_named(dev, ce_ap_control, "ap-control", 2);
}

static const VMStateDescription vmstate_ce_fifo = {
    .name = "sprd-ce-fifo",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(header, CEFifo),
        VMSTATE_UINT32_ARRAY(args, CEFifo, 32),
        VMSTATE_UINT32(need, CEFifo),
        VMSTATE_UINT32(have, CEFifo),
        VMSTATE_UINT32(finished, CEFifo),
        VMSTATE_END_OF_LIST()
    }
};

static const VMStateDescription vmstate_ce = {
    .name = TYPE_SPRD_CE,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_BOOL(gate, SprdCE),
        VMSTATE_BOOL(in_reset, SprdCE),
        VMSTATE_UINT32_ARRAY(regs, SprdCE, CE_REGS),
        VMSTATE_UINT32(store_hi, SprdCE),
        VMSTATE_UINT32(load_hi, SprdCE),
        VMSTATE_UINT32(status, SprdCE),
        VMSTATE_STRUCT_ARRAY(fifo, SprdCE, 2, 1, vmstate_ce_fifo, CEFifo),
        VMSTATE_UINT8_2DARRAY(pka, SprdCE, PKA_REG_COUNT, PKA_REG_BYTES),
        VMSTATE_END_OF_LIST()
    }
};

static const Property ce_properties[] = {
    DEFINE_PROP_LINK("efuse", SprdCE, efuse, TYPE_SPRD_SEC_EFUSE, SprdSecEfuse *),
    /* The secure world drives this engine: its accesses are secure ones. */
    DEFINE_PROP_LINK("memory", SprdCE, memory, TYPE_MEMORY_REGION, MemoryRegion *),
};

static void ce_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = ce_realize;
    dc->vmsd = &vmstate_ce;
    dc->desc = "UNISOC cryptographic engine r2p0-lite (functional)";
    device_class_set_legacy_reset(dc, ce_reset);
    device_class_set_props(dc, ce_properties);
}

static const TypeInfo ce_info = {
    .name = TYPE_SPRD_CE,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(SprdCE),
    .class_init = ce_class_init,
};

static void ce_register_types(void)
{
    type_register_static(&ce_info);
}

type_init(ce_register_types)
