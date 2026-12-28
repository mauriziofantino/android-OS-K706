"""GICv3 profile regressions. Public fixtures do not exercise an accelerator.

Use --bundle DIR --qemu-img EXE to add the read-only export and disposable disk tests.
These are separate from Tests/run.py and from the independent GICv2 branch.
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Emulation import emmc, kvm_gicv3 as kvm, kvm_timing, stock  # noqa: E402
from Emulation.guest import build as guest  # noqa: E402
from Kernel import fdt  # noqa: E402
from Scripts import cm3588 as ctl  # noqa: E402
from Scripts.known_digests import known  # noqa: E402
from Emulation.console_tap import Await as stock_await  # noqa: E402


def console_typed(argv):
    """The probes typed by a cm3588 command line, without the sequential-console suffix every one must carry (the
    last probe of a watch session ends it by lowering the console level instead of restoring it)."""
    typed = [argv[i + 1] for i, arg in enumerate(argv) if arg == '--console-cmd']
    stripped = []
    for text in typed:
        suffix = next((s for s in (ctl.DONE_SUFFIX, ctl.WATCH_LAST_SUFFIX) if text.endswith(s)), None)
        assert suffix is not None, 'probe without the done marker'
        stripped.append(text[:-len(suffix)])
    return stripped


def fixture():
    tree = fdt.Tree(fdt.Node())
    tree.root.set('interrupt-parent', 10)
    nodes = {
        '/cpus': {'#address-cells': 2}, '/pmu': {'status': 'disabled'},
        '/psci': {'compatible': 'arm,psci-0.2', 'method': 'smc'},
        '/timer': {'interrupts': kvm.TIMER_PPI}, '/memory': {'reg': [0, 0x80000000, 1, 0x7ffff000]},
        kvm.GIC: {'compatible': 'arm,gic-v3', 'interrupt-controller': b'', 'phandle': 10,
                  '#interrupt-cells': 3, 'reg': kvm.GIC_REG, '#redistributor-regions': 1,
                  'redistributor-stride': [0, 0x20000], 'interrupts': [1, 9, 4]},
        '/soc/sdio@71400000': {'interrupts': [0, 10, 4]},
        '/aliases': {'serial1': '/soc/ap-apb/serial@70100000'},
        '/soc/ap-apb/serial@70100000': {'compatible': ['sprd,ums518-uart', 'sprd,sc9836-uart'],
                                        'reg': [0, 0x70100000, 0, 0x100], 'interrupts': [0, 3, 4],
                                        'dma-names': ['rx', 'tx'], 'dmas': [31, 19, 31, 20], 'status': 'okay',
                                        'phandle': 294},
        # As the TCG derivation leaves it: every node without a model disabled, the PMIC below the ADI too.
        kvm.ADI: {'compatible': ['sprd,sharkl5-adi', 'sprd,sharkl5pro-adi'], 'reg': [0, 0x32100000, 0, 0x100000],
                  'status': 'disabled'},
        kvm.ADI + '/pmic@0': {'compatible': 'sprd,sc2730', 'interrupts': [0, 173, 4], 'status': 'disabled'},
        kvm.ADI + '/pmic@0/watchdog@40': {'compatible': 'sprd,sc2730-wdt'},
    }
    for cpu in range(4):
        nodes[f'/cpus/cpu@{cpu << 8:x}'] = {'reg': [0, cpu << 8], 'phandle': 20 + cpu,
                                         'compatible': 'arm,cortex-a55', 'enable-method': 'psci'}
    for path, props in nodes.items():
        for name, value in props.items():
            tree.find(path, create=True).set(name, value)
    return tree


class KvmContracts(unittest.TestCase):
    def setUp(self):
        # hermetic: a real Local/identity/k706-identity.json on this machine never reaches these tests
        patcher = mock.patch.object(ctl, 'IDENTITY', ROOT / 'Tests' / 'no-such-identity.json')
        patcher.start()
        self.addCleanup(patcher.stop)
        # public: one fixture value instead of the private digests of the firmware files
        digests = mock.patch.object(ctl, 'known', return_value='ef' * 32)
        digests.start()
        self.addCleanup(digests.stop)

    def test_tree_aff0_hvc_unchanged_gic(self):
        tree = fixture()
        original = tree.serialize()
        kvm.adapt_tree(tree, 4, [])
        report = kvm.validate_tree(tree.serialize(), original, 4, 6144)
        self.assertEqual([0, 1, 2, 3], report['mpidr'])
        self.assertEqual('hvc', report['psci'])
        self.assertEqual('smc', fdt.Tree.parse(original).find('/psci').text('method'))
        self.assertEqual(tree.find(kvm.GIC).props, fdt.Tree.parse(original).find(kvm.GIC).props)
        self.assertEqual('/soc', report['dma_coherent'])
        self.assertTrue(tree.find('/soc').has('dma-coherent'))
        self.assertFalse(fdt.Tree.parse(original).find('/soc').has('dma-coherent'))
        tree.find('/soc').delete('dma-coherent')
        with self.assertRaisesRegex(ValueError, 'dma-coherent'):
            kvm.validate_tree(tree.serialize(), original, 4, 6144)

    def test_entropy_uart_and_restart_controller(self):
        tree = fixture()
        original = tree.serialize()
        edits = []
        kvm.adapt_tree(tree, 4, edits)
        report = kvm.validate_tree(tree.serialize(), original, 4, 6144)
        self.assertEqual((kvm.ENTROPY_UART, kvm.ADI), (report['entropy_uart'], report['restart']))
        uart = tree.find(kvm.ENTROPY_UART)
        self.assertEqual(tree.find('/soc/ap-apb/serial@70100000').get('compatible'), uart.get('compatible'))
        self.assertEqual([0, 0x70E00000, 0, 0x100], uart.cells('reg'))
        self.assertEqual([0, 16, 4], uart.cells('interrupts'))
        for absent in ('phandle', 'dmas', 'dma-names'):
            self.assertFalse(uart.has(absent), absent)
        self.assertEqual(kvm.ENTROPY_UART, tree.find('/aliases').text('serial4'))
        self.assertEqual('okay', tree.find(kvm.ADI).text('status'))
        for path in ('/pmic@0', '/pmic@0/watchdog@40'):
            self.assertEqual('disabled', tree.find(kvm.ADI + path).text('status'), path)
        self.assertTrue(any(edit.startswith(kvm.ENTROPY_UART + ': TESTBENCH') for edit in edits))
        for name, change in [
                ('PMIC enabled without a model', lambda t: t.find(kvm.ADI + '/pmic@0').set('status', 'okay')),
                ('PMIC child enabled', lambda t: t.find(kvm.ADI + '/pmic@0/watchdog@40').set('status', 'okay')),
                ('no restart controller', lambda t: t.find(kvm.ADI).set('status', 'disabled')),
                ('ADI moved', lambda t: t.find(kvm.ADI).set('reg', [0, 0x32100000, 0, 0x1000])),
                ('ADI hardware spinlock', lambda t: t.find(kvm.ADI).set('hwlocks', [5, 1])),
                ('entropy UART with DMA', lambda t: t.find(kvm.ENTROPY_UART).set('dmas', [31, 19])),
                ('entropy UART IRQ', lambda t: t.find(kvm.ENTROPY_UART).set('interrupts', [0, 17, 4])),
                ('entropy UART address', lambda t: t.find(kvm.ENTROPY_UART).set('reg', [0, 0x70D00000, 0, 0x100])),
                ('no ttyS4 alias', lambda t: t.find('/aliases').delete('serial4')),
                ('SPI 16 shared', lambda t: t.find('/k706-other', create=True).set('interrupts', [0, 16, 4]))]:
            with self.subTest(name):
                tree = fixture()
                original = tree.serialize()
                kvm.adapt_tree(tree, 4, [])
                change(tree)
                with self.assertRaises(ValueError):
                    kvm.validate_tree(tree.serialize(), original, 4, 6144)
        for name, change in [('ADI with hwlocks', lambda t: t.find(kvm.ADI).set('hwlocks', [5, 1])),
                             ('no ADI', lambda t: t.find('/soc/aon').children.clear()),
                             ('UART already there', lambda t: t.find(kvm.ENTROPY_UART, create=True))]:
            with self.subTest(name), self.assertRaises(ValueError):
                tree = fixture()
                change(tree)
                kvm.adapt_tree(tree, 4, [])

    def test_entropy_program_runs_first_from_an_appended_archive(self):
        ramdisk = gzip.compress(b'070701 original cpio', mtime=0) + b'\0'      # odd length: padding needed
        binary = b'\x7fELF\x02\x01\x01' + bytes(57) + b'program'
        stamp = {'sha256': 'program-digest', 'source_sha256': 'source-digest', 'compiler': 'clang test'}
        result, record = kvm.ramdisk_with_entropy(ramdisk, binary, stamp)
        self.assertEqual(ramdisk, result[:len(ramdisk)])
        start = len(ramdisk) + (-len(ramdisk) % 4)
        self.assertEqual(0, start % 4)
        self.assertEqual(bytes(start - len(ramdisk)), result[len(ramdisk):start])
        archive = gzip.decompress(result[start:])
        self.assertEqual(b'070701', archive[:6])
        self.assertEqual(b'000081ED', archive[14:22])                       # regular file, 0755
        self.assertIn(b'k706-entropy\0', archive)
        self.assertIn(binary, archive)
        self.assertIn(b'TRAILER!!!\0', archive)
        self.assertEqual('rdinit=/k706-entropy', record['bootarg'])
        self.assertEqual(('program-digest', 'source-digest'), (record['program_sha256'],
                                                               record['program_source_sha256']))
        self.assertEqual(hashlib.sha256(result).hexdigest(), record['sha256'])
        for bad_ramdisk, bad_binary in [(b'070701', binary), (ramdisk, b'#!/bin/sh\n')]:
            with self.assertRaises(ValueError):
                kvm.ramdisk_with_entropy(bad_ramdisk, bad_binary, stamp)

    def test_entropy_shim_credits_only_what_it_read(self):
        self.assertEqual('k706_entropy.c', guest.PROGRAMS[kvm.ENTROPY_PROGRAM])
        source = (ROOT / 'Emulation/guest/k706_entropy.c').read_text()
        for needle in ('#define K706_BYTES 128', '#define K706_BITS_PER_BYTE 4', 'RNDADDENTROPY 0x40085203',
                       'info.entropy_count = (int)(got * K706_BITS_PER_BYTE);', 'info.buf_size = (int)got;',
                       'wipe(&info, sizeof(info));', 'TCFLSH, TCIFLUSH', 'O_RDWR | O_NOCTTY | O_CLOEXEC',
                       '"/k706-entropy-sys/class/tty/ttyS4/dev"', 'private_node(random, 1, 8)',
                       'syscall6(SYS_umount2, (long)mountpoint', '"/k706-sockbuf"', '"/init"', 'NOT CREDITED'):
            self.assertIn(needle, source)
        for absent in ('RNDADDTOENTCNT', 'RNDCLEARPOOL', 'RNDZAPENTCNT', '/dev/urandom'):
            self.assertNotIn(absent, source)

    def test_software_keymaster_service_is_the_vendor_one_at_software_level(self):
        self.assertEqual('k706_keymaster.c', guest.PROGRAMS[kvm_timing.KEYMASTER_PROGRAM])
        self.assertEqual({'libc.so', 'libdl.so'}, set(guest.DYNAMIC[kvm_timing.KEYMASTER_PROGRAM]))
        for flag in ('-pie', '--dynamic-linker', '/system/bin/linker64', '--no-undefined'):
            self.assertIn(flag, guest.DYNAMIC_LINK_FLAGS)
        source = (ROOT / 'Emulation/guest/k706_keymaster.c').read_text()
        for needle in ('_ZN9keymaster4V4_02ng21CreateKeymasterDeviceEN7android8hardware9keymaster4V4_013SecurityLevelE',
                       '#define SECURITY_LEVEL_SOFTWARE 0u', 'device = create(SECURITY_LEVEL_SOFTWARE);',
                       'symbol("libkeymaster4.so", CREATE)', 'string_init(name, "default", 7);',
                       'status = register_service(device, name);', 'configure(1, 1);', 'join();',
                       '__libc_init(raw_args, 0, main, structors);'):
            self.assertIn(needle, source)
        self.assertNotIn('TRUSTED_ENVIRONMENT', source.split('*/', 1)[1])     # never claims a TEE
        rc = kvm_timing.KEYMASTER_RC_TEXT
        for needle in ('service vendor.k706.keymaster-4-0 /vendor/bin/hw/k706-keymaster\n',
                       '    interface android.hardware.keymaster@4.0::IKeymasterDevice default\n',
                       '    class early_hal\n', '    user system\n', 'not part of the original firmware'):
            self.assertIn(needle, rc)
        self.assertTrue(all(line.startswith('#') for line in rc.splitlines()[:5]))
        binary, rc_file = kvm_timing.keymaster_files(b'\x7fELF')
        self.assertEqual(('/bin/hw/k706-keymaster', '/etc/init/k706-kvm-keymaster.rc'), (binary[0], rc_file[0]))
        self.assertEqual(('/bin/hw/android.hardware.keymaster@4.0-unisoc.service', 0o100755, 0, 2000,
                          'u:object_r:hal_keymaster_unisoc_exec:s0'), kvm_timing.KEYMASTER_TEMPLATES[binary[0]])

    def test_entropy_source_and_pmic_watchdog_models(self):
        uart = (ROOT / 'Emulation/QEMU/src/hw/char/sprd_uart.c').read_text()
        tick = uart.split('static void sprd_uart_entropy_tick(void *opaque)', 1)[1].split('\n}\n', 1)[0]
        self.assertIn('qemu_guest_getrandom_nofail(&byte, 1);', tick)
        self.assertIn('if (!s->entropy_left || fifo8_is_full(&s->rx_fifo))', tick)
        self.assertIn('DEFINE_PROP_BOOL("entropy-source", SPRDUARTState, entropy_source, false)', uart)
        load = uart.split('static int sprd_uart_entropy_post_load(', 1)[1].split('\n}\n', 1)[0]
        self.assertIn('fifo8_reset(&s->rx_fifo);', load)                     # never the same bytes twice
        adi = (ROOT / 'Emulation/QEMU/src/hw/misc/sprd_adi.c').read_text()
        for needle in ('#define R_RD_CMD            0x28', '#define R_RD_DATA           0x2c',
                       '#define R_ARM_FIFO_STS      0x30', '#define PMIC_WDG_BASE       0x40',
                       '#define PMIC_MODULE_EN      0x1808', '#define PMIC_CLK_EN         0x1810',
                       '#define PMIC_RST_STATUS     0x1bac', '#define WDG_UNLOCK_KEY      0xe551',
                       'qemu_system_reset_request(SHUTDOWN_CAUSE_GUEST_RESET);',
                       's->pmic[PMIC_RST_STATUS / 4] = status;'):
            self.assertIn(needle, adi)
        header = (ROOT / 'Emulation/QEMU/src/include/hw/misc/sprd_adi.h').read_text()
        self.assertIn('#define SPRD_ADI_SLAVE_OFFSET   0x20000', header)
        machine = (ROOT / 'Emulation/QEMU/src/hw/arm/k706.c').read_text()
        for needle in ('#define K706_UART_ENTROPY       0x70e00000', '#define K706_ADI                0x32100000',
                       '#define K706_SPI_UART_ENTROPY   16', 'if (kms->entropy_bridge) {', 'if (kms->pmic_reset) {',
                       'qdev_prop_set_bit(dev, "entropy-source", true);'):
            self.assertIn(needle, machine)
        patch = (ROOT / 'Emulation/QEMU/patches/0009-hw-misc-sprd-adi-build.patch').read_text()
        self.assertIn("+system_ss.add(when: 'CONFIG_K706', if_true: files('sprd_glb.c', 'sprd_adi.c'))", patch)

    def test_emmc_bulk_io_is_kvm_only_and_keeps_the_byte_wise_semantics(self):
        patch = (ROOT / 'Emulation/QEMU/patches/0010-hw-sd-emmc-bulk-multi-block-io.patch').read_text()
        added = '\n'.join(line[1:] for line in patch.splitlines() if line.startswith('+'))
        removed = [line[1:].strip() for line in patch.splitlines() if line.startswith('-') and not line.startswith('---')]
        self.assertEqual(['* Only read one byte at a time. We will be called again with the', '* remaining.',
                          'length = 1;', 'sd->data[sd->data_offset++] = value[0];',
                          'sd_blk_write(sd, sd->data_start, sd->data_offset);',
                          '* We will only read one byte at a time. We will be called again with',
                          '* the remaining buffer.', 'length = 1;', '*value = dummy_byte;',
                          '*value = sd->data[sd->data_offset++];'], removed)     # CMD24 and CMD17 unchanged
        for needle in ('DEFINE_PROP_BOOL("bulk-io", SDState, bulk_io, false)',
                       'length = sd->bulk_io ? MIN(length, blk_len - sd->data_offset) : 1;',
                       'memcpy(sd->data + sd->data_offset, value, length);',
                       'memcpy(value, sd->data + sd->data_offset, length);',
                       'if (!sd->bulk_io || !sd->blk || len > SD_WB_MAX)',
                       'sd->wb_start + sd->wb_len != addr', 'sd->wb_len + len > SD_WB_MAX',
                       '.pre_save = sd_vmstate_pre_save,', 'qemu_vfree(sd->wb_buf);'):
            self.assertIn(needle, added)
        self.assertEqual(2, added.count('length = sd->bulk_io ? MIN(length, blk_len - sd->data_offset) : 1;'))
        # flushed at the start of every command, at reset, at the end of a counted transfer, before a save and
        # before gathering a block that does not follow the gathered ones or would exceed SD_WB_MAX
        self.assertEqual(5, added.count('sd_wb_flush(sd);') + added.count('sd_wb_flush(opaque);'))
        self.assertIn('    sd->ra_len = 0;\n+    /* and the blocks gathered from a write transfer are programmed first */\n'
                      '+    sd_wb_flush(sd);', patch)
        self.assertIn('/* Stop! */\n+                    sd_wb_flush(sd);', patch)
        self.assertEqual(('-global', 'emmc.bulk-io=on'), kvm.DEVICE_GLOBALS)

    def test_invalid_topology_controller_timer_or_clock(self):
        for path, field, value in [('/cpus/cpu@1', 'reg', [1, 1]), ('/cpus/cpu@3', 'reg', [0, 0x300]),
                                    ('/pmu', 'status', 'okay'), ('/psci', 'method', 'smc'),
                                    (kvm.GIC, 'reg', [0, 0x12000000, 0, 4096]),
                                    (kvm.GIC, 'redistributor-stride', [0, 65536]),
                                    ('/timer', 'clock-frequency', 26000000),
                                    ('/memory', 'reg', [0, 0x80000000, 1, 0x80000000]),
                                    ('/soc/sdio@71400000', 'interrupts', [0, 11, 4])]:
            with self.subTest(path=path, field=field):
                tree = fixture()
                original = tree.serialize()
                kvm.adapt_tree(tree, 4, [])
                tree.find(path).set(field, value)
                with self.assertRaises(ValueError):
                    kvm.validate_tree(tree.serialize(), original, 4, 6144)

    def test_ram_allocation_window(self):
        self.assertEqual(6144 * 1024**2 - 4096, kvm.memory_bytes(6144))
        self.assertEqual(4096 << 20, kvm.memory_bytes(4096))
        for bad in (6145, 0, -1):
            with self.assertRaises(ValueError):
                kvm.memory_bytes(bad)

    def test_cpu_allowlist(self):
        self.assertEqual({4, 5, 6, 7}, kvm.cpuset('4-7'))
        self.assertEqual({0, 2, 3}, kvm.cpuset('0,2-3'))
        for bad in ('4-0', '4-7; reboot', 'x', '1-', '', None):
            with self.assertRaises(ValueError):
                kvm.cpuset(bad)

    def test_transport_refusals(self):
        for changes in ({'accel': 'tcg'}, {'accel': 'hvf'}, {'mttcg': True}, {'demo_snapshot': 'bad'},
                        {'mcu': 'none'}, {'from_state': None}, {'smp': 9}, {'mem': 6145}, {'icount': True},
                        {'vnc': '0.0.0.0:0'}, {'run_overlay': 'last-stock.qcow2'}, {'adapt': ('quiet-services',)},
                        {'kvm_guest_reset': 'halt'}, {'save_state': 'kvm3-clean'}):
            with self.subTest(**changes), self.assertRaises(ValueError):
                opts = dict(accel='kvm', mcu='firmware', from_state=kvm.STATE)
                stock.StockRun(kvm.PROFILE, **dict(opts, **changes))
        with self.assertRaises(ValueError):
            stock.StockRun('k706', accel='kvm')
        with self.assertRaises(ValueError):
            stock.StockRun('k706', accel='tcg', kvm_guest_reset='stop')
        with self.assertRaises(ValueError):
            stock.StockRun('k706', accel='tcg', stop_file='watch.stop')          # stop file: KVM sessions only

    def test_tcg_and_hvf_have_no_profile_leakage(self):
        with mock.patch.object(stock, 'load_stock', return_value=(b'Image', b'rd')), \
                mock.patch.object(stock, 'Kallsyms'):
            for accel in ['tcg', 'hvf']:
                run = stock.StockRun('k706', accel=accel)
                run.overlay = 'run.qcow2'
                argv = run.argv()
                self.assertEqual('STOCK', run.configuration)
                self.assertNotIn('taskset', argv)
                self.assertNotIn('-vnc', argv)
                self.assertNotIn('-L', argv)
                self.assertNotIn('nohz=off', run.extra_bootargs)
                self.assertNotIn(kvm.ENTROPY_BOOTARG, run.extra_bootargs)
                self.assertFalse(any('ddrsize' in arg for arg in run.extra_bootargs))   # STOCK keeps its bootargs
                self.assertNotIn(stock.KVM_CONSOLE_ROTATION, argv)
                self.assertIsNone(run.entropy_record)
                self.assertIn('-no-reboot', argv)
                machine = argv[argv.index('-machine') + 1]
                self.assertNotIn('pmic-reset', machine)
                self.assertNotIn('entropy-bridge', machine)
                self.assertFalse(any('bulk-io' in str(arg) for arg in argv))
                self.assertEqual(accel == 'tcg', '-bios' in argv)
                self.assertEqual('host' if accel == 'hvf' else 'cortex-a55', run.cpu)

    def test_dpu_scanout_is_coherent_under_kvm_only(self):
        source = (ROOT / 'Emulation/QEMU/src/hw/display/sprd_dpu.c').read_text()
        reader = source.split('static MemTxResult sprd_dpu_dma_read(', 1)[1].split('\n}\n', 1)[0]
        self.assertIn('if (kvm_enabled())', reader)
        self.assertIn('dc civac', reader)
        self.assertIn('return address_space_read(&s->dma_as, pa, MEMTXATTRS_UNSPECIFIED, buf, len);', reader)
        self.assertEqual(1, source.count('address_space_read('))        # only the fallback
        self.assertEqual(2, source.count('sprd_dpu_dma_read(s,'))          # IOMMU entry and layer data

    def test_nisv_pairs_are_emulated_and_everything_else_aborts(self):
        patch = (ROOT / 'Emulation/QEMU/patches/0008-arm-kvm-emulate-nisv-load-store-pairs.patch').read_text()
        added = '\n'.join(line[1:] for line in patch.splitlines() if line.startswith('+'))
        for needle in ('extract32(insn, 27, 3) != 5 || extract32(insn, 26, 1)', 'opc == 1 && (!load || mode == 0)',
                       'sextract32(insn, 15, 7)', '(va & 0xfff) + 2 * size > 0x1000',
                       'memory_region_is_ram(mr) || memory_region_is_romd(mr)', 'env->xregs[rn] = base + offset;',
                       # LDP/LDNP Wt zero-extend (ldl_le_p returns int); only LDPSW sign-extends
                       '(uint32_t)ldl_le_p(data)', 'loaded[i] = (uint64_t)(int64_t)(int32_t)loaded[i];',
                       'env->pc += 4;', 'CPU(cpu)->vcpu_dirty = false;', 'RCU_READ_LOCK_GUARD();'):
            self.assertIn(needle, added)
        log = (b'arm-kvm: NISV cpu=1 ipa=0x20300020 iss=0x45 pc=0xffffff80084e7c08 insn=0x29000c02 emulated STP 2x32\n'
               b'sprd-dpu: register 0x000c (dpu) has no model\n'
               b'arm-kvm: NISV cpu=2 ipa=0x20300040 iss=0x45 pc=0xffffff8008000000 insn=0xf9000000 not a pair: '
               b'external abort\n')
        aborted, emulated = stock.kvm_nisv(log)
        self.assertEqual(1, len(emulated))
        self.assertEqual(['arm-kvm: NISV cpu=2 ipa=0x20300040 iss=0x45 pc=0xffffff8008000000 insn=0xf9000000 '
                          'not a pair: external abort'], aborted)
        self.assertEqual(([], []), stock.kvm_nisv(b''))

    def test_vnc_stage_has_its_keymap(self):
        script = (ROOT / 'Emulation/QEMU/build-unix.sh').read_text()
        self.assertIn('cp -f "$TREE/pc-bios/keymaps/en-us" "$OUT/keymaps/en-us"', script)
        self.assertIn('"keymap_en_us_sha256"', script)

    def test_bare_metal_nisv_check_matches_the_patch(self):
        sys.path.insert(0, str(ROOT / 'Tests'))
        import kvm_nisv
        patch = (ROOT / 'Emulation/QEMU/patches/0008-arm-kvm-emulate-nisv-load-store-pairs.patch').read_text()
        for kind in kvm_nisv.EMULATED:
            self.assertIn(f'"emulated {kind}"', patch)
        for reason in kvm_nisv.REFUSED:
            self.assertIn(f'"{reason}"', patch)
        source = kvm_nisv.SOURCE.read_text()
        self.assertEqual(kvm_nisv.CASES, len(set(re.findall(r'"(T\d\d) ', source))))
        for needle in ('stp %w1, %w2, [%0, #8]!', 'ldp %w1, %w2, [%0], #-8', 'stp %1, %2, [%0, #-16]!',
                       'ldpsw %0, %1, [%2]', 'stnp %1, %2, [%0, #24]', 'ldnp %w0, %w1, [%2, #24]', 'stp wzr, %w1',
                       'ldp xzr, %0', 'stp %[lo], %[hi], [sp, #-16]!', 'ldp %[r0], %[r1], [sp], #16',
                       '.inst 0x3d800140', 'msr vbar_el1, x0', 'ldr x0, =0x84000008'):
            self.assertIn(needle, source)
        uart = ('K706-NISV-TEST start: EL1, MMU off, one vCPU\n' +
                ''.join(f'T{n:02d} case PASS\n' for n in range(1, kvm_nisv.CASES + 1)) +
                f'K706-NISV-TEST PASS {kvm_nisv.CASES}/{kvm_nisv.CASES}\n')
        log = ''.join(f'arm-kvm: NISV cpu=0 ipa=0x20300188 iss=0x0 pc=0x80081038 insn=0x29000000 emulated {kind}\n'
                      for kind in sorted(kvm_nisv.EMULATED))
        log += ''.join(f'arm-kvm: NISV cpu=0 ipa=0x50000000 iss=0x0 pc=0x80081640 insn=0xa9000000 {reason}: '
                       'external abort\n' for reason in kvm_nisv.REFUSED)
        self.assertEqual('PASS', kvm_nisv.evaluate(uart, log)['status'])
        self.assertEqual('FAIL', kvm_nisv.evaluate(uart.replace('T03 case PASS', 'T03 case FAIL'), log)['status'])
        self.assertEqual('FAIL', kvm_nisv.evaluate(uart, log.replace('not a pair', 'RAM, not MMIO'))['status'])
        self.assertEqual('FAIL', kvm_nisv.evaluate(uart, log.replace('emulated LDPSW 2x32', 'emulated LDP 2x32'))
                         ['status'])

    def test_no_gic_switch_and_kvm_only_ram_exception(self):
        code = (ROOT / 'Emulation/QEMU/src/hw/arm/k706.c').read_text()
        self.assertNotIn('gic-version', code)
        self.assertIn('qdev_new(gicv3_class_name())', code)
        self.assertIn('kvm_enabled() && machine->ram_size == K706_KVM_RAM_ALLOC', code)
        self.assertIn('memory_region_init_alias(&kms->dram_window', code)
        self.assertIn('arm_cpu_mp_affinity(ARM_CPU(cpuobj)) != affinity', code)
        self.assertIn('object_property_set_bool(cpuobj, "pmu", false', code)

    def test_real_reset_for_powered_off_secondary_cpus(self):
        source = (ROOT / 'Emulation/QEMU/src/hw/arm/k706.c').read_text()
        reset = source.split('static void k706_el1_reset(void *opaque)', 1)[1].split('\n}', 1)[0]
        self.assertIn('if (kvm_enabled())', reset)
        self.assertIn('i < MACHINE(kms)->smp.cpus', reset)
        self.assertIn('cpu_reset(qemu_get_cpu(i));', reset)
        self.assertIn('"start-powered-off", n > 0', source)
        self.assertNotIn('icc_sre_el1', source)
        self.assertEqual(kvm.memory_bytes(kvm.RAM_MIB), 6143 << 20)

    def test_default_timing_never_inherits(self):
        self.assertEqual({'watchdog_multiplier': 1, 'permctrl_multiplier': 1}, kvm_timing.policy())
        self.assertEqual(1, kvm_timing.policy({'watchdog_multiplier': None})['watchdog_multiplier'])
        for value in (0, 61, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                kvm_timing.policy({'watchdog_multiplier': value})
        with self.assertRaises(ValueError):
            kvm.inherited_policy({'name': 'untrusted', 'source': {}, 'configuration': 'A10_EMU',
                                  'graphics': 'swiftshader', 'userdata': 'ext4-silent'})

    def test_preflight_checks_actual_accelerator_and_affinity(self):
        vm = mock.Mock()
        results = {'query-kvm': {'enabled': True}, 'query-status': {'running': False},
                   'query-cpus-fast': [{'thread-id': 52, 'cpu-index': 0, 'qom-path': '/cpu'}],
                   'mp-affinity': 0, 'pmu': False}
        vm.request.side_effect = lambda name, **kw: results[kw.get('property', name)]
        vm.hmp.return_value = 'gic (kvm-arm-gicv3)'
        cores = lambda tid: {4, 5, 6, 7}
        self.assertTrue(kvm.check_paused(vm, 1, '4-7', cores)['paused'])
        for key, value in [('query-kvm', {'enabled': False}), ('mp-affinity', 1), ('pmu', True)]:
            with mock.patch.dict(results, {key: value}), self.assertRaises(ValueError):
                kvm.check_paused(vm, 1, '4-7', cores)
        with self.assertRaises(ValueError):
            kvm.check_paused(vm, 1, '0-3', cores)
        vm.hmp.return_value = 'other'
        with self.assertRaises(ValueError):
            kvm.check_paused(vm, 1, '4-7', cores)

    def test_command_defaults_and_phase_separation(self):
        for p in ctl.SECONDS:
            cmd = ctl.make_command(ctl.cli([p]), 'kvm3-test.qcow2')
            for key, value in [('--host-cpus', '4-7'), ('--mem', '6143'), ('--smp', '4'),
                               ('--accel', 'kvm'), ('--watchdog-multiplier', '1.0'),
                               ('--permctrl-multiplier', '1.0'), ('--qemu-stage', 'bin-kvm3'),
                               ('--kvm-bootanimation', 'on')]:
                self.assertEqual(value, cmd[cmd.index(key) + 1])
            self.assertEqual(p in ('p3', 'p4'), 'dpu' in cmd)
            self.assertEqual(p in ('p3', 'p4'), '--vnc' in cmd)
            if '--vnc' in cmd:
                self.assertEqual('127.0.0.1:0', cmd[cmd.index('--vnc') + 1])
            self.assertNotIn('--demo-snapshot', cmd)
            off = ctl.make_command(ctl.cli([p, '--bootanimation', 'off']), 'kvm3-test.qcow2')
            self.assertEqual('off', off[off.index('--kvm-bootanimation') + 1])
            self.assertEqual('reboot', cmd[cmd.index('--kvm-guest-reset') + 1])
            self.assertEqual(p != 'p1', '--stop-marker' in cmd)
            typed = console_typed(cmd)
            self.assertTrue(typed and all(ctl.MARKER not in text for text in typed))
            raw = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == '--console-cmd']
            self.assertTrue(all(text.endswith(ctl.DONE_SUFFIX) for text in raw))   # gated phases restore level 8
            if p != 'p1':
                self.assertEqual(ctl.MARKER, cmd[cmd.index('--stop-marker') + 1])
                self.assertEqual(ctl.FINISHED, typed[-1])
        for argv in (['p4', '--save-state', 'kvm3-clean'], ['p3', '--reboots', '1'],
                     ['p4', '--reboots', '1', '--guest-reset', 'stop'],
                     ['p3', '--save-state', 'kvm3-clean', '--guest-reset', 'stop']):
            with self.subTest(argv=argv), self.assertRaises(ValueError):
                ctl.make_command(ctl.cli(argv), 'kvm3-test.qcow2')
        saving = ctl.make_command(ctl.cli(['p4', '--save-state', 'kvm3-clean', '--guest-reset', 'stop']), 'x.qcow2')
        typed = console_typed(saving)
        self.assertEqual(('stop', 'kvm3-clean'), (saving[saving.index('--kvm-guest-reset') + 1],
                                                  saving[saving.index('--save-state') + 1]))
        self.assertNotIn('--stop-marker', saving)                   # the guest's own restart ends the run
        self.assertTrue(typed[-1].endswith('; reboot; sleep 3600'))
        repeated = ctl.make_command(ctl.cli(['p4', '--reboots', '2']), 'x.qcow2')
        typed = console_typed(repeated)
        self.assertEqual(2, sum(text.endswith('; reboot; sleep 3600') for text in typed))
        self.assertEqual(3, sum(text.startswith(ctl.BOOTED + '; ' + ctl.LAUNCHED) for text in typed))
        self.assertEqual(3, typed.count(ctl.SYSTEM_SERVER))
        self.assertEqual((1, 2), (typed.count(ctl.DMA_WRITE), typed.count(ctl.DMA_READ)))
        self.assertLess(typed.index(ctl.DMA_WRITE), typed.index(ctl.DMA_READ))
        self.assertEqual(1, typed.count(ctl.quiet(ctl.HOMES)))
        # after each intermediate restart nothing is typed until the next kernel's banner
        order = [(arg, repeated[i + 1].removesuffix(ctl.DONE_SUFFIX)) for i, arg in enumerate(repeated)
                 if arg in ('--console-cmd', '--console-await')]
        pauses = [i for i, (arg, _) in enumerate(order) if arg == '--console-await']
        self.assertEqual(2, len(pauses))
        for i in pauses:
            self.assertEqual('Booting Linux on physical CPU', order[i][1])
            self.assertTrue(order[i - 1][1].endswith('; reboot; sleep 3600'))
            self.assertEqual(ctl.quiet(ctl.IRQ + '; sleep 3; ' + ctl.IRQ), order[i + 1][1])
        self.assertNotIn('--console-await', saving)                 # the final restart ends the run
        self.assertEqual([ctl.TOUCH, ctl.BACKTAP, ctl.quiet(ctl.IRQ), ctl.FINISHED], typed[-4:])
        self.assertNotIn(ctl.TOUCH, console_typed(saving))
        self.assertEqual((12, 34), ctl.cli(['p4', '--tap', '12,34']).tap)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            ctl.cli(['p4', '--tap', '1280,10'])
        for marker in ctl.INPUT_MARKERS:
            self.assertFalse(any(marker in text for text in typed))  # only the output announces the wait
        # every evidence line starts a fresh line: the echo of a command typed ahead can stand before it
        self.assertEqual([], [text for text in typed if re.search(r'(?<!echo; )echo K3_', text)])
        # sequential console: one probe at a time, each ends by printing DONE (never part of the typed text)
        self.assertEqual(ctl.DONE, repeated[repeated.index('--console-done') + 1])
        self.assertFalse(any(ctl.DONE in text for text in repeated if text != ctl.DONE))

    def test_console_await_keeps_its_place(self):
        parser = argparse.ArgumentParser()
        parser.add_argument('--console-cmd', action='append', default=[])
        parser.add_argument('--console-await', dest='console_cmd', action=stock.ConsoleAwait)
        options = parser.parse_args(['--console-cmd', 'a', '--console-await', 'banner', '--console-cmd', 'b'])
        self.assertEqual(['a', 'banner', 'b'], options.console_cmd)
        self.assertEqual([False, True, False], [isinstance(item, stock_await) for item in options.console_cmd])
        self.assertEqual([], parser.parse_args([]).console_cmd)            # the default list is never changed

    def test_boot_table_and_planned_or_unexpected_restarts(self):
        boot = ('[    0.000000] c0 Booting Linux on physical CPU 0x0\n'
                '[    1.200000] c0 k706-entropy (A10_EMU_KVM_GICV3, testbench): ttyS4 128 bytes, credited 512 bits, '
                'input pool 3 -> 387 bits\n'
                '[    1.210000] c0 random: crng init done\n'
                '[    9.000000] c1 e2fsck: userdata: {check}\n'
                "[   20.000000] c2 init: starting service 'zygote'...\n"
                'K3_SS_WAIT 12 32.50 2122\n'
                'K3_BOOTDONE 95.20 reboot,shell\n'
                'K3_LAUNCHED 9 104.30\n')
        first = (boot.format(check='2446/3661824 files (0.6% non-contiguous), 297637/29276663 blocks') +
                 "[  120.000000] c0 init: Got shutdown_command 'reboot,' Calling HandlePowerctlMessage()\n"
                 '[  125.000000] c0 reboot: Restarting system\n')
        second = boot.format(check='clean, 2446/3661824 files, 297637/29276663 blocks')
        rows = ctl.boot_table(first + 'console:/ # ' + second)
        self.assertEqual(2, len(rows))
        self.assertEqual(['full', 'clean'], [row['userdata_check'] for row in rows])
        self.assertEqual([95.2, 95.2], [row['boot_completed_s'] for row in rows])
        self.assertEqual([104.3, 104.3], [row['launcher_s'] for row in rows])
        late = ctl.boot_table(first.replace('K3_LAUNCHED 9 104.30', 'K3_LAUNCHED 240 335.30'))
        self.assertEqual([None], [row['launcher_s'] for row in late])             # never in front
        self.assertEqual(['reboot', None], [row['restart'] for row in rows])
        self.assertEqual('reboot,', rows[0]['shutdown_command'])
        self.assertEqual((512, 1.21, 20.0), (rows[0]['entropy']['credited_bits'], rows[0]['crng_init_s'],
                                             rows[0]['zygote_start_s']))
        self.assertEqual('2122', rows[0]['system_server_wait']['pid'])
        coloured = ctl.evaluate('p3', 4, {}, first.replace('K3_SS_WAIT', '\x1b[0mK3_SS_WAIT'), {})
        self.assertTrue(coloured['checks']['system_server after zygote'])     # prompt colour before the line
        unexpected = ctl.evaluate('p3', 4, {}, first + second, {})
        self.assertEqual('FAIL', unexpected['status'])
        self.assertTrue(any(error.startswith('unexpected guest restart') for error in unexpected['errors']))
        resets = {'guest_resets': ['sprd-adi: PMIC watchdog expired: guest reset 1, reboot mode 0x40']}
        planned = ctl.evaluate('p4', 4, resets, first + second, {}, {'reboots': 1})
        self.assertEqual([], [error for error in planned['errors'] if 'restart' in error])
        for key in ('guest restarts through the PMIC watchdog', 'userdata clean after a guest restart',
                    'entropy credited', 'CRNG ready before 30 s', 'boot_completed at each boot',
                    'QF launcher at each boot'):
            self.assertTrue(planned['checks'][key], key)
        self.assertFalse(planned['checks']['eMMC DMA write, read-back and persistence'])     # no K3_DMA lines
        digest, other = 'a' * 64, 'b' * 64
        dma = first.replace('K3_BOOTDONE 95.20', f'K3_DMA write {digest} {digest}\nK3_BOOTDONE 95.20')
        good = dma + second.replace('K3_BOOTDONE 95.20', f'K3_DMA reboot {digest}\nK3_BOOTDONE 95.20')
        bad = dma + second.replace('K3_BOOTDONE 95.20', f'K3_DMA reboot {other}\nK3_BOOTDONE 95.20')
        self.assertTrue(ctl.evaluate('p4', 4, resets, good, {}, {'reboots': 1})['checks'][
            'eMMC DMA write, read-back and persistence'])
        self.assertFalse(ctl.evaluate('p4', 4, resets, bad, {}, {'reboots': 1})['checks'][
            'eMMC DMA write, read-back and persistence'])
        self.assertEqual('FAIL', ctl.evaluate('p4', 4, resets, good + '[  130.0] c1 device-mapper: verity: 254:3: '
                                              'data block 7 is corrupted\n', {}, {'reboots': 1})['status'])
        table = ("[  381.0] c1 init: [libfs_avb]Built verity table: '1 /dev/block/by-name/socko /dev/block/by-name/socko "
                 "4096 4096 18877 18877 sha1 4f6f 9680 10 restart_on_corruption ignore_zero_blocks'\n")
        self.assertEqual([], ctl.evaluate('p1', 4, {}, first + table, {})['errors'])
        self.assertFalse(ctl.evaluate('p4', 4, {}, first + second, {}, {'reboots': 1})['checks'][
            'guest restarts through the PMIC watchdog'])
        uncredited = (first + second).replace('credited 512 bits, input pool 3 -> 387 bits',
                                              'credited 0 bits, input pool -1 -> -1 bits; NOT CREDITED, step -50', 1)
        self.assertFalse(ctl.evaluate('p4', 4, resets, uncredited, {}, {'reboots': 1})['checks']['entropy credited'])
        late = first.replace('[    1.210000] c0 random: crng init done', '[  222.000000] c0 random: crng init done')
        self.assertFalse(ctl.evaluate('p1', 4, {}, late, {})['checks']['CRNG ready before 30 s'])
        stopped = ctl.evaluate('p4', 4, dict(resets, guest_stopped={'status': 'shutdown', 'seconds': 130.0}),
                               first, {}, {'final_reboot': True})
        self.assertTrue(stopped['checks']['guest stopped itself'])
        self.assertTrue(any('stopped the run' in error for error in ctl.evaluate(
            'p3', 4, {'guest_stopped': {'status': 'shutdown'}}, first, {})['errors']))
        self.assertTrue(ctl.approved_state(kvm.STATE, []))
        row = {'phase': 'p4', 'status': 'PASS', 'saved_state': {'name': 'kvm3-clean'},
               'checks': {'guest stopped itself': True}}
        self.assertTrue(ctl.approved_state('kvm3-clean', [(None, row)]))
        for change in ({'status': 'INCOMPLETE'}, {'checks': {}}, {'saved_state': {'name': 'kvm3-other'}}):
            self.assertFalse(ctl.approved_state('kvm3-clean', [(None, dict(row, **change))]))

    def test_bootanimation_is_the_original_unless_requested(self):
        on = kvm_timing.plan_bootanimation(kvm_timing.BOOTANIM_OFF, True)
        self.assertEqual(kvm_timing.BOOTANIM_ON, on)
        self.assertEqual(1, sum(a != b for a, b in zip(kvm_timing.BOOTANIM_OFF, on)))
        self.assertIn(b'\n#   setprop debug.sf.nobootanimation 1\n', on)
        self.assertNotIn(b'\n    setprop', on)
        self.assertEqual(on, kvm_timing.plan_bootanimation(on, True))
        self.assertEqual(kvm_timing.BOOTANIM_OFF, kvm_timing.plan_bootanimation(on, False))
        with self.assertRaisesRegex(ValueError, 'bootanim-off rc'):
            kvm_timing.plan_bootanimation(b'on early-init\n', True)

    def test_bootanimation_check_follows_the_setting(self):
        enabled = {'kvm_timing': {'bootanimation': {'enabled': True}}}
        disabled = {'kvm_timing': {'bootanimation': {'enabled': False}}}
        running = 'K3_BOOTANIM running nobootanimation=\nK3_BOOTANIM stopped nobootanimation=\n'
        off = 'K3_BOOTANIM stopped nobootanimation=1\n'

        def check(result, transcript):
            return ctl.evaluate('p3', 4, result, transcript, {})['checks']['bootanimation as configured']

        self.assertTrue(check(enabled, running))
        self.assertFalse(check(disabled, running))
        self.assertTrue(check(disabled, off))
        self.assertFalse(check(enabled, off))
        self.assertFalse(check(enabled, '\n'.join(ctl.commands('p3'))))
        self.assertFalse(check(enabled, 'K3_BOOTANIM stopped nobootanimation=\n'))

    def test_gate_invalidates_new_failed_attempt(self):
        def result(phase, ok):
            return None, dict(phase=phase, parameters={'id': 1}, status='PASS' if ok else 'FAIL')
        rows = [result('preflight', True), result('p1', True)]
        self.assertTrue(ctl.previous_ok(rows, {'id': 1}, 'p2'))
        self.assertFalse(ctl.previous_ok(rows, {'id': 2}, 'p2'))
        rows.append(result('p1', False))
        self.assertFalse(ctl.previous_ok(rows, {'id': 1}, 'p2'))

    def test_no_false_positives_from_command_echo(self):
        for reboots in (0, 2):
            report = ctl.evaluate('p4', 4, {}, '\n'.join(ctl.commands('p4', reboots)), {}, {'reboots': reboots})
            self.assertEqual('INCOMPLETE', report['status'])
            for key in ('guest ELF32', 'sys.boot_completed', 'launcher in front', 'SurfaceFlinger PID',
                        'system_server after zygote', 'boot_completed at each boot', 'entropy credited',
                        'tap on the launcher starts an activity', 'back arrow returns to the launcher',
                        'QF launcher at each boot', 'ART heap from the DDR size'):
                self.assertFalse(report['checks'][key], key)
            self.assertEqual([], report['boots'])

    def test_radio_identity_file_contract(self):
        fake_serial, fake_dt = 'TESTSERIAL0001', 'ab' * 32               # fixtures only, never a real identity
        self.assertEqual(['loglevel=8', 'androidboot.serialno=<identity file>'],
                         kvm.recorded_bootargs(['loglevel=8', 'androidboot.serialno=' + fake_serial]))
        with tempfile.TemporaryDirectory(dir=ROOT / 'Tests') as tmp:
            good = Path(tmp) / 'k706-identity.json'
            good.write_text(json.dumps({'schema': kvm.IDENTITY_SCHEMA, 'values': {
                'androidboot.serialno': fake_serial, 'dt_root_serial_number': fake_dt}}), encoding='utf-8')
            identity = kvm.load_identity(good)
            self.assertEqual((fake_serial, fake_dt), (identity['serialno'], identity['serial_number']))
            self.assertEqual(('androidboot.serialno=' + fake_serial,), kvm.identity_bootargs(identity))
            record = json.dumps(kvm.identity_record(identity))
            self.assertNotIn(fake_serial, record)                        # a receipt never holds the values
            self.assertNotIn(fake_dt, record)
            self.assertEqual(hashlib.sha256((fake_dt + '\n').encode()).hexdigest()[:16],
                             kvm.identity_digests(identity)['ro.qf.cpu.id'])
            for values in ({'androidboot.serialno': 'bad serial', 'dt_root_serial_number': fake_dt},
                           {'androidboot.serialno': fake_serial, 'dt_root_serial_number': 'xyz'},
                           {'androidboot.serialno': fake_serial + ' androidboot.x=1', 'dt_root_serial_number': fake_dt}):
                bad = Path(tmp) / 'bad.json'
                bad.write_text(json.dumps({'schema': kvm.IDENTITY_SCHEMA, 'values': values}), encoding='utf-8')
                with self.assertRaises(ValueError):
                    kvm.load_identity(bad)
            bad.write_text(json.dumps({'schema': 'other', 'values': {}}), encoding='utf-8')
            with self.assertRaises(ValueError):
                kvm.load_identity(bad)
            # cm3588 passes the file only with --identity auto and only when it exists
            with mock.patch.object(ctl, 'IDENTITY', good):
                cmd = ctl.make_command(ctl.cli(['p4']), 'x.qcow2')
                self.assertEqual(str(good), cmd[cmd.index('--kvm-identity') + 1])
                self.assertNotIn('--kvm-identity', ctl.make_command(ctl.cli(['p4', '--identity', 'none']), 'x.qcow2'))
                watch = ctl.make_command(ctl.cli(['watch']), 'x.qcow2')
                self.assertEqual(str(good), watch[watch.index('--kvm-identity') + 1])
                self.assertEqual(ctl.watch_commands(True), console_typed(watch))
                self.assertIn(ctl.quiet(ctl.IDENTITY_PROBE), console_typed(watch))
                raw = [watch[i + 1] for i, arg in enumerate(watch) if arg == '--console-cmd']
                self.assertEqual([True, True], [raw[0].endswith(ctl.DONE_SUFFIX),
                                                raw[-1].endswith(ctl.WATCH_LAST_SUFFIX)])
            with mock.patch.object(ctl, 'IDENTITY', Path(tmp) / 'absent.json'):
                self.assertNotIn('--kvm-identity', ctl.make_command(ctl.cli(['p4']), 'x.qcow2'))
            with mock.patch.object(stock, 'load_stock', return_value=(b'Image', b'rd')), mock.patch.object(stock, 'Kallsyms'):
                with self.assertRaises(ValueError):
                    stock.StockRun('k706', accel='tcg', kvm_identity=good)   # identity only for the KVM profile

    def test_radio_identity_and_overlay_evidence(self):
        banner = '[    0.000000] c0 Booting Linux on physical CPU 0x0\n'
        expected = {'ro.serialno': '1' * 16, 'ro.qf.cpu.id': '2' * 16}
        overlay = {'screen.ppm': {'valid': True, 'width': 1280, 'height': 720, 'sample_colours': 900,
                                  'overlay_area_white': 0.012}}

        def checks(transcript, screens=overlay, identity=expected):
            return ctl.evaluate('p4', 2, {}, banner + transcript, screens, None, identity)['checks']

        good = checks(f'K3_IDENTITY {"1" * 16} {"2" * 16}\n')
        self.assertTrue(all(good[key] for key in ('radio identity: ro.serialno', 'radio identity: ro.qf.cpu.id',
                                                  'QF activation overlay absent')))
        self.assertFalse(checks(f'K3_IDENTITY {"1" * 16} {"3" * 16}\n')['radio identity: ro.qf.cpu.id'])
        self.assertFalse(checks('')['radio identity: ro.serialno'])
        shown = {'screen.ppm': dict(overlay['screen.ppm'], overlay_area_white=0.671)}
        self.assertFalse(checks(f'K3_IDENTITY {"1" * 16} {"2" * 16}\n', shown)['QF activation overlay absent'])
        self.assertNotIn('QF activation overlay absent', checks('', identity=None))   # anonymous VM: not checked
        self.assertFalse(any(text.startswith('K3_IDENTITY') for text in ctl.commands('p4', 2)))
        # the white share of the overlay area, measured on a 1280x720 scan-out
        frame = bytearray(1280 * 720 * 3)
        for y in range(0, 420):
            frame[3 * y * 1280:3 * (y * 1280 + 300)] = b'\xff' * 900
        white = ctl.screen_info(b'P6 1280 720 255\n' + bytes(frame))
        dark = ctl.screen_info(b'P6 1280 720 255\n' + bytes(1280 * 720 * 3))
        self.assertEqual((1.0, 0.0), (white['overlay_area_white'], dark['overlay_area_white']))

    def test_watch_session_command(self):
        cmd = ctl.make_command(ctl.cli(['watch']), 'kvm3-test.qcow2')
        for key, value in [('--seconds', str(ctl.WATCH_SECONDS)), ('--display', 'dpu'), ('--vnc', '127.0.0.1:0'),
                           ('--stop-file', str(ctl.WATCH_STOP)), ('--kvm-guest-reset', 'reboot'),
                           ('--from-state', kvm.STATE), ('--console-done', ctl.DONE), ('--mcu', 'firmware')]:
            self.assertEqual(value, cmd[cmd.index(key) + 1], key)
        for absent in ('--stop-marker', '--screendump-at', '--save-state', '--kvm-identity', '--console-await'):
            self.assertNotIn(absent, cmd)
        typed = console_typed(cmd)
        self.assertEqual([ctl.BOOTED + '; ' + ctl.LAUNCHED + '; ' + ctl.quiet(ctl.FRAMEWORK)], typed)
        # after the last probe the console keeps kernel warnings and errors only, not the SELinux audit flood
        self.assertTrue(cmd[cmd.index('--console-cmd') + 1].endswith('echo K3_D""ONE; dmesg -n 5'))
        self.assertEqual(5, ctl.WATCH_CONSOLE_LEVEL)
        for probe in (ctl.TOUCH, ctl.BACKTAP, ctl.REBOOT, ctl.FINISHED, ctl.quiet(ctl.HOMES)):
            self.assertNotIn(probe, typed)                          # nothing tapped, restarted or ended for the user
        self.assertEqual([], [text for text in typed if re.search(r'(?<!echo; )echo K3_', text)])
        self.assertEqual('600', ctl.make_command(ctl.cli(['watch', '--seconds', '600']), 'x.qcow2')[
            cmd.index('--seconds') + 1])
        self.assertEqual('kvm3-clean-1', ctl.make_command(ctl.cli(['watch', '--state', 'kvm3-clean-1']), 'x.qcow2')[
            cmd.index('--from-state') + 1])
        for argv in (['watch', '--reboots', '1'], ['watch', '--save-state', 'kvm3-x', '--guest-reset', 'stop'],
                     ['watch', '--seconds', '20000']):
            with self.subTest(argv=argv), self.assertRaises(ValueError):
                ctl.make_command(ctl.cli(argv), 'kvm3-test.qcow2')
        self.assertEqual(ctl.LOGS / 'watch.stop', ctl.WATCH_STOP)          # Scripts/cm3588.sh stop creates it
        script = (ROOT / 'Scripts' / 'cm3588.sh').read_text(encoding='utf-8')
        self.assertIn(': > Local/cm3588/watch.stop', script)
        self.assertLess(script.index('watch.stop'), script.index('flock -n 9'))   # stop works while watch holds it

    def test_watch_report_is_an_observation(self):
        banner = '[    0.000000] c0 Booting Linux on physical CPU 0x0\n'
        expected = {'ro.serialno': '1' * 16, 'ro.qf.cpu.id': '2' * 16}
        report = ctl.watch_report({}, banner, {})
        self.assertEqual(('watch', 'DONE', 'time limit', None), (report['phase'], report['status'],
                                                                 report['ended_by'], report['identity_reported']))
        self.assertNotIn('checks', report)                          # never a PASS: a manual session is not a test
        self.assertEqual(1, len(report['boots']))
        stopped = ctl.watch_report({'stopped_on_request': {'file': 'x', 'seconds': 9.0}}, banner, {})
        self.assertEqual('stop request', stopped['ended_by'])
        failed = ctl.watch_report({}, banner + '[   80.000000] c1 Kernel panic - not syncing: test\n', {})
        self.assertEqual('FAIL', failed['status'])
        self.assertEqual('FAIL', ctl.watch_report({'nisv': True}, banner, {})['status'])
        seen = ctl.watch_report({}, banner + f'K3_IDENTITY {"1" * 16} {"2" * 16}\n',
                                {'screen.ppm': {'overlay_area_white': 0.0}}, expected)
        self.assertEqual((True, 0.0), (seen['identity_reported'], seen['overlay_area_white']))
        self.assertFalse(ctl.watch_report({}, banner + f'K3_IDENTITY {"1" * 16} {"3" * 16}\n', {}, expected)
                         ['identity_reported'])
        self.assertIsNone(ctl.watch_report({}, banner, {}, expected)['identity_reported'])   # ended before the probe
        echo = ctl.watch_report({}, '\n'.join(ctl.watch_commands(True)), {}, expected)    # typed text only
        self.assertEqual((None, []), (echo['identity_reported'], echo['boots']))
        self.assertEqual(ctl.failure_lines({}, 'EXT4-fs error (device mmcblk0p46)'), ['EXT4-fs error (device mmcblk0p46)'])

    def test_watch_gate_follows_p4_and_documentation_only_commits(self):
        def row(phase, ok=True, **changes):
            return None, dict(phase=phase, parameters=dict({'commit': 'a', 'state': 's'}, **changes),
                              status='PASS' if ok else 'FAIL')
        chain = [row(phase) for phase in ('preflight', 'p1', 'p2', 'p3', 'p4')]
        settings = {'commit': 'a', 'state': 's'}
        self.assertTrue(ctl.watch_gate(chain, settings))
        self.assertFalse(ctl.watch_gate(chain[:-1], settings))                 # p3 is not enough
        self.assertFalse(ctl.watch_gate(chain + [row('p4', ok=False)], settings))   # a failed retry invalidates
        self.assertFalse(ctl.watch_gate(chain, dict(settings, state='other')))
        self.assertTrue(ctl.watch_gate(chain + [(None, dict(phase='watch', parameters=settings, status='DONE'))],
                                       settings))                              # a session does not use up the gate
        later = dict(settings, commit='b')
        for changed, allowed in ((['Documentation/CM3588_KVM_GICV3.md', 'CHANGELOG.md'], True),
                                 (['Scripts/cm3588_viewer.py', 'Tests/cm3588_viewer.py', 'Scripts/radio.sh'], True),
                                 (['Documentation/CM3588_KVM_GICV3.md', 'Scripts/cm3588.py'], False),
                                 (['Scripts/cm3588.sh'], False), (['Emulation/stock.py'], False),
                                 (['Tests/kvm_gicv3.md.py'], False), (None, False)):
            with self.subTest(changed=changed), mock.patch.object(ctl, 'changed_files', return_value=changed):
                self.assertEqual(allowed, ctl.watch_gate(chain, later))

    def test_radio_wrapper_only_starts_the_gated_watch(self):
        script = (ROOT / 'Scripts' / 'radio.sh').read_text(encoding='utf-8')
        self.assertNotIn('\r', script)
        self.assertIn('setsid nohup bash Scripts/cm3588.sh watch --state "$STATE" "$@"', script)
        self.assertIn('STATE="${K706_STATE:-kvm3-clean-1}"', script)
        self.assertIn('Scripts/cm3588_viewer.py --launch --screen-only', script)
        self.assertIn('bash Scripts/cm3588.sh stop', script)
        # never a gated phase, a disk state written or the QEMU process signalled directly
        for forbidden in ('cm3588.sh p4', 'cm3588.sh preflight', '--save-state', 'kill ', 'pkill'):
            self.assertNotIn(forbidden, script)
        self.assertTrue(ctl.OUTSIDE_THE_RUN.fullmatch('Scripts/radio.sh'))

    def test_timer_ticks_compared_within_one_boot(self):
        def irq(cpu0, cpu1):
            return f'  3:   {cpu0}   {cpu1}   GICv3  27 Level arch_timer\n'

        def timer_ok(transcript):
            return ctl.evaluate('p2', 2, {}, transcript, {})['checks']['timer INTID 27 on each vCPU']

        banner = '[    0.000000] c0 Booting Linux on physical CPU 0x0\n'
        # counters start again after a restart: lower counts in a later boot are not a stopped timer
        self.assertTrue(timer_ok(banner + irq(100, 90) + irq(200, 180) + banner + irq(5, 4) + irq(60, 50)))
        self.assertFalse(timer_ok(banner + irq(100, 90) + irq(200, 90)))           # vCPU 1 stopped ticking
        self.assertFalse(timer_ok(banner + irq(100, 90) + banner + irq(5, 4)))     # one sample per boot only

    def test_launcher_in_front_is_neither_chooser_nor_fallback(self):
        banner = '[    0.000000] c0 Booting Linux on physical CPU 0x0\n'
        launcher = 'com.android.launcher.city/com.android.launcher3.Launcher'
        chooser = 'android/com.android.internal.app.ResolverActivity'

        def framework(front, named='com.android.launcher.city', home=chooser):
            return (f'K3_LAUNCHER {named}\nK3_HOME {home}\n  mCurrentFocus=Window{{1 u0 {front}}}\n'
                    f'    mResumedActivity: ActivityRecord{{2 u0 {front} t5}}\n')

        def in_front(transcript):
            return ctl.evaluate('p4', 2, {}, banner + transcript, {})['checks']['launcher in front']

        # QF's PackageManager answers a generic HOME query with the chooser even with its launcher in front
        self.assertTrue(in_front(framework('com.android.settings/.FallbackHome') + framework(launcher)))
        self.assertFalse(in_front(framework(launcher) + framework('com.android.settings/.FallbackHome')))
        self.assertFalse(in_front(framework(chooser)))
        self.assertFalse(in_front(framework(launcher).replace('mCurrentFocus=Window{1 u0 com.android.launcher.city',
                                                               'mCurrentFocus=Window{1 u0 com.qf.music')))
        # without the QF property a concrete HOME answer names the launcher; the chooser never does
        self.assertTrue(in_front(framework(launcher, named='', home='com.android.launcher.city/.Launcher')))
        self.assertFalse(in_front(framework(chooser, named='', home=chooser)))
        self.assertFalse(in_front(framework('com.android.settings/.FallbackHome', named='',
                                            home='com.android.settings/.FallbackHome')))

    def test_tap_and_back_arrow_evidence(self):
        banner = '[    0.000000] c0 Booting Linux on physical CPU 0x0\n'
        launcher = 'com.android.launcher.city/com.android.launcher3.Launcher'
        front = (f'K3_LAUNCHER com.android.launcher.city\n  mCurrentFocus=Window{{1 u0 {launcher}}}\n'
                 f'    mResumedActivity: ActivityRecord{{2 u0 {launcher} t5}}\n')
        x, y = ctl.TAP
        touched = (f'K3_TOUCH_READY 80.10 /dev/input/event0 4878\n'
                   f'K3_GETEVENT [      75.010196] EV_ABS       ABS_MT_TRACKING_ID   00000000\n'
                   f'K3_GETEVENT [      75.010196] EV_ABS       ABS_MT_POSITION_X    {x - 1:08x}\n'
                   f'K3_GETEVENT [      75.010196] EV_ABS       ABS_MT_POSITION_Y    {y - 1:08x}\n'
                   f'K3_TOUCHED 1 com.qf.musicplayer/.ui.MainActivity\n'
                   + 'K3_RECENT MotionEvent, age=1308.7ms\n' * 4)
        backed = f'K3_BACK_READY 85.00\nK3_BACKED 1 {launcher}\n'

        def checks(transcript, plan=None):
            return ctl.evaluate('p4', 2, {}, banner + front + transcript, {}, plan)['checks']

        good = checks(touched + backed)
        self.assertTrue(good['tap on the launcher starts an activity'])
        self.assertFalse(checks(touched.replace('K3_RECENT MotionEvent, age=1308.7ms\n', '') + backed)[
            'tap on the launcher starts an activity'])                            # never dispatched
        self.assertTrue(good['back arrow returns to the launcher'])
        self.assertFalse(checks(touched.replace('com.qf.musicplayer/.ui.MainActivity', launcher))[
            'tap on the launcher starts an activity'])                            # nothing opened
        self.assertFalse(checks(touched.replace('K3_TOUCHED 1', 'K3_TOUCHED 30'))[
            'tap on the launcher starts an activity'])                            # timed out
        self.assertFalse(checks(touched.replace(f'X    {x - 1:08x}', f'X    {y:08x}'))[
            'tap on the launcher starts an activity'])                            # delivered at the wrong place
        self.assertFalse(checks(touched.replace(f'X    {x - 1:08x}', 'X    00000000').replace(
            f'Y    {y - 1:08x}', 'Y    00000000'))['tap on the launcher starts an activity'])   # relative VNC: (0, 0)
        self.assertFalse(checks(touched + backed.replace(launcher, 'com.qf.musicplayer/.ui.MainActivity'))[
            'back arrow returns to the launcher'])
        saving = checks(touched + backed, {'reboots': 0, 'final_reboot': True})
        self.assertNotIn('tap on the launcher starts an activity', saving)      # a final restart has no input test

    def test_guest_input_waits_for_the_probe_and_speaks_rfb(self):
        import socket
        import threading
        received = bytearray()
        server = socket.socket()
        server.bind(('127.0.0.1', 0))
        server.listen(4)
        port = server.getsockname()[1]

        def serve():
            for _ in range(2):
                link, _ = server.accept()
                with link:
                    link.sendall(b'RFB 003.008\n')
                    link.recv(12)
                    link.sendall(b'\x01\x01')                   # one security type: None
                    link.recv(1)
                    link.sendall(b'\x00\x00\x00\x00')
                    link.recv(1)                                  # ClientInit
                    link.sendall(b'\x05\x00\x02\xd0' + bytes(16) + b'\x00\x00\x00\x01k')
                    link.settimeout(2)
                    try:
                        while chunk := link.recv(4096):
                            received.extend(chunk)
                    except socket.timeout:
                        pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        with tempfile.TemporaryDirectory(dir=ROOT / 'Tests') as tmp:
            mirror = Path(tmp) / 'run.console.log'
            mirror.write_bytes(b'console:/ # L=$(getprop persist.sys.qf.launcher); echo K3_TOUCH_""READY $(cut)\r\n')
            driver = ctl.GuestInput(mirror, port, (370, 594))
            driver.poll(1.0)
            self.assertEqual([], driver.actions)                  # the typed text is not the announcement
            with mirror.open('ab') as handle:
                handle.write(b'\x1b[0mK3_TOUCH_READY 80.1\r\n')
            driver.poll(2.0)
            with mirror.open('ab') as handle:
                handle.write(b'K3_TOUCHED 1 com.qf.music/.Music\r\nK3_BACK_READY 85.0\r\n')
            driver.poll(3.0)
            driver.poll(4.0)
        thread.join(10)
        server.close()
        self.assertEqual([('K3_TOUCH_READY', [370, 594], [1280, 720]), ('K3_BACK_READY', list(ctl.BACK_ARROW), [1280, 720])],
                         [(a['marker'], a['tap'], list(a['console'])) for a in driver.actions])
        encodings = bytes([2, 0, 0, 1, 0, 0, 0, 0])                 # SetEncodings Raw: QEMU takes absolute positions

        def tap(x, y):
            return b''.join(bytes([5, buttons]) + x.to_bytes(2, 'big') + y.to_bytes(2, 'big') for buttons in (0, 1, 0))

        self.assertEqual(encodings + tap(370, 594) + encodings + tap(*ctl.BACK_ARROW), bytes(received))

    def test_bootloader_ddr_size_selects_the_art_heap(self):
        self.assertEqual(('androidboot.ddrsize=6143M', 'androidboot.ddrsize.range=[2048,)'), kvm.ddr_bootargs(6143))
        self.assertEqual(['[0,512)', '[512,1024)', '[1024,2048)', '[1024,2048)', '[2048,)'],
                         [kvm.ddr_bootargs(m)[1].split('=')[1] for m in (511, 512, 1024, 2047, 2048)])
        self.assertEqual(set(ctl.ART_HEAPS), {kvm.ddr_bootargs(m)[1].split('=')[1] for m in (256, 768, 1536, 4096)})
        self.assertNotIn('androidboot.ddrsize', stock.K706_BOOTARGS)  # the STOCK whitelist itself is unchanged
        banner = '[    0.000000] c0 Booting Linux on physical CPU 0x0\n'

        def heap_ok(line, memory=6143):
            return ctl.evaluate('p2', 2, {}, banner + line, {}, {'memory_mib': memory})['checks'][
                'ART heap from the DDR size']

        self.assertTrue(heap_ok('K3_HEAP [2048,) 512m 192m\n'))
        self.assertFalse(heap_ok('K3_HEAP   \n'))                    # no range: ART's 16 MiB default
        self.assertFalse(heap_ok(''))
        self.assertTrue(heap_ok('K3_HEAP [1024,2048) 256m 128m\n', memory=1536))

    def test_irq_and_redistributor_evidence(self):
        result = {'profile_variant': kvm.PROFILE, 'kvm_prestart': {'irqchip': 'kvm-arm-gicv3'},
                  'kvm_timing': {'verified': True}, 'inputs': {'Image': ctl.known('boot/Image')}}
        text = ('[    0.000000] c0 Booting Linux on physical CPU 0x0\n'
                '[    1.200000] c0 k706-entropy (A10_EMU_KVM_GICV3, testbench): ttyS4 128 bytes, credited 512 bits, '
                'input pool 3 -> 387 bits\n[    1.210000] c0 random: crng init done\n'
                'psci: PSCIv1.0\nSMP: Total of 2 processors activated.\n'
                'CPU1: Booted secondary processor\narch_timer: cp15 timer(s) running at 24.00MHz (virt).\n'
                'GICv3: CPU0: found redistributor 0 region 0:0x0000000012040000\n'
                'GICv3: CPU1: found redistributor 1 region 0:0x0000000012060000\n')
        self.assertEqual('PASS', ctl.evaluate('p1', 2, result, text, {})['status'])
        self.assertEqual('INCOMPLETE', ctl.evaluate('p1', 2, result, text.replace('1 region', '100 region'), {})['status'])
        self.assertEqual('FAIL', ctl.evaluate('p1', 2, result, text + 'Unhandled fault', {})['status'])
        self.assertEqual('FAIL', ctl.evaluate('p1', 2, dict(result, nisv=['ipa=0x20300020']), text, {})['status'])
        self.assertEqual({'27': [[4, 3]]}, ctl.irq_samples('  3:   4   3   GICv3  27 Level arch_timer', 2))

    def test_reject_unknown_bundle(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'Tests') as tmp:
            (Path(tmp) / 'k706-bundle.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'manifest'):
                kvm.verify_bundle(tmp)
            approved = kvm.file_hash(Path(tmp) / 'k706-bundle.json')
            with mock.patch.object(kvm, 'MANIFEST_SHA256', approved), \
                    self.assertRaisesRegex(RuntimeError, 'boot/Image cannot be checked'):    # no private record
                kvm.verify_bundle(tmp)


class ExportTests(unittest.TestCase):
    """A verified portable export supplied explicitly; all writes go to fresh temporary run overlays."""

    @classmethod
    def setUpClass(cls):
        cls.local = cls.bundle / 'Local'
        cls.fw = cls.local / 'Firmware.zip'
        cls.inputs = cls.local / 'k706-qemu'
        cls.top = cls.inputs / 'states' / ('k706-state-' + kvm.STATE + '.qcow2')
        cls.checks = kvm.verify_bundle(cls.bundle)
        # Point readers at the export. Never point new run/state directories at its layers.
        patches = contextlib.ExitStack()
        cls.addClassCleanup(patches.close)
        for module, key, value in [(stock, 'BASE', cls.bundle), (stock, 'FIRMWARE', cls.fw),
                                   (guest, 'OUTPUT', cls.inputs / 'guest'), (emmc, 'LOCAL', cls.local),
                                   (emmc, 'STATES', cls.inputs / 'states'), (emmc, 'QEMU_IMG', cls.img)]:
            patches.enter_context(mock.patch.object(module, key, value))

    def test_export_and_argv(self):
        self.assertEqual(6, self.checks['layers'])
        run = stock.StockRun(kvm.PROFILE, firmware=self.fw, smp=4, mem=6144, accel='kvm', mcu='firmware',
                             from_state=kvm.STATE, vnc='127.0.0.1:0', dpu_refresh_hz=10)
        run.overlay = 'kvm3-dry.qcow2'
        args = run.argv()
        self.assertEqual(['taskset', '-c', '4-7'], args[:3])
        self.assertEqual('kvm,kernel-irqchip=on', args[args.index('-accel') + 1])
        self.assertEqual(1, args.count('-accel'))
        self.assertEqual('host,pmu=off', args[args.index('-cpu') + 1])
        self.assertEqual('6144', args[args.index('-m') + 1])
        self.assertEqual('A10_EMU', run.configuration)
        self.assertEqual('127.0.0.1:0', args[args.index('-vnc') + 1])
        self.assertEqual(str(stock.K706_QEMU.parent), args[args.index('-L') + 1])
        self.assertEqual('-global', args[args.index(stock.KVM_CONSOLE_ROTATION) - 1])   # VNC = touch coordinates
        self.assertNotIn('nohz=off', run.extra_bootargs)
        self.assertIn('el3=off', args[args.index('-machine') + 1])
        self.assertTrue(args[args.index('-machine') + 1].endswith(',' + kvm.MACHINE_OPTIONS))
        self.assertEqual((kvm.ENTROPY_BOOTARG, 'androidboot.ddrsize=6144M', 'androidboot.ddrsize.range=[2048,)'),
                         run.extra_bootargs)
        self.assertIsNone(run.identity)                              # anonymous unless a file is given
        with tempfile.TemporaryDirectory(dir=ROOT / 'Tests') as tmp:
            fake = Path(tmp) / 'k706-identity.json'                  # fixture values, never a real identity
            fake.write_text(json.dumps({'schema': kvm.IDENTITY_SCHEMA, 'values': {
                'androidboot.serialno': 'TESTSERIAL0001', 'dt_root_serial_number': 'ab' * 32}}), encoding='utf-8')
            named = stock.StockRun(kvm.PROFILE, firmware=self.fw, smp=4, mem=6144, accel='kvm', mcu='firmware',
                                   from_state=kvm.STATE, vnc='127.0.0.1:0', kvm_identity=fake)
            self.assertEqual('androidboot.serialno=TESTSERIAL0001', named.extra_bootargs[-1])
        self.assertEqual('reboot', run.guest_reset)
        self.assertNotIn('-no-reboot', args)                    # the guest's restart resets the machine
        self.assertNotIn('-seed', args)                         # host random bytes stay non-deterministic
        self.assertEqual('-global', args[args.index('emmc.bulk-io=on') - 1])
        _, stamp = guest.portable_program(kvm.ENTROPY_PROGRAM)
        self.assertEqual(stamp['sha256'], run.entropy_record['program_sha256'])
        self.assertEqual(stock.sha256(run.ramdisk), run.entropy_record['sha256'])
        self.assertEqual(run.ramdisk_record['sha256'], run.entropy_record['before_sha256'])  # after sockbuf
        self.assertNotIn('-bios', args)
        self.assertNotIn('-incoming', args)
        self.assertTrue(run.touch_bridge)
        self.assertEqual(known('boot/Image', self.local), stock.sha256(run.image))
        self.assertEqual(known('boot/ramdisk.cpio.gz', self.local), run.ramdisk_record['original_sha256'])
        stop = stock.StockRun(kvm.PROFILE, firmware=self.fw, smp=4, mem=6144, accel='kvm', mcu='firmware',
                              from_state=kvm.STATE, kvm_guest_reset='stop', save_state='kvm3-dry-clean')
        stop.overlay = 'kvm3-dry.qcow2'
        self.assertIn('-no-reboot', stop.argv())

    def test_exported_elf_programs_portable(self):
        for name in guest.PROGRAMS:
            data, stamp = guest.portable_program(name)
            self.assertEqual(data[:5], b'\x7fELF\x02')
            self.assertTrue(Path(stamp['path']).is_relative_to(self.local))

    def test_real_device_tree_identity_only_on_request(self):
        original = stock.load_runtime_dtb(self.fw)
        anonymous = fdt.Tree.parse(stock.derive_k706_dtb(original, kvm.memory_bytes(6144), 4, 12345, kvm=True)[0])
        self.assertFalse(anonymous.root.has('serial-number'))
        self.assertNotIn('androidboot.serialno', anonymous.find('/chosen').text('bootargs'))
        blob, edits = stock.derive_k706_dtb(original, kvm.memory_bytes(6144), 4, 12345, kvm=True,
                                            serial_number='ab' * 32,
                                            extra_args=('androidboot.serialno=TESTSERIAL0001',))
        named = fdt.Tree.parse(blob)
        self.assertEqual('ab' * 32, named.root.text('serial-number'))
        self.assertIn('androidboot.serialno=TESTSERIAL0001', named.find('/chosen').text('bootargs').split())
        self.assertFalse(any('ab' * 32 in edit or 'TESTSERIAL0001' in edit for edit in edits))
        kvm.validate_tree(blob, original, 4, 6144)
        with self.assertRaises(ValueError):
            stock.derive_k706_dtb(original, 4096 << 20, 4, 12345, serial_number='ab' * 32)    # not outside KVM

    def test_real_device_tree_with_touch(self):
        original = stock.load_runtime_dtb(self.fw)
        for smp in (1, 2, 4, 8):
            for display in ['none', 'dpu']:
                derived = stock.derive_k706_dtb(original, kvm.memory_bytes(6144), smp, 12345, display,
                                                touch_bridge=True, kvm=True)[0]
                kvm.validate_tree(derived, original, smp, 6144)
                tcg = stock.derive_k706_dtb(original, 4096 << 20, smp, 12345, display)[0]
                self.assertEqual('smc', fdt.Tree.parse(tcg).find('/psci').text('method'))
                tcg_tree = fdt.Tree.parse(tcg)
                self.assertIsNone(tcg_tree.find(kvm.ENTROPY_UART))
                self.assertIsNone(tcg_tree.find('/aliases').get(kvm.ENTROPY_ALIAS))
                self.assertEqual('disabled', tcg_tree.find(kvm.ADI).text('status'))
                self.assertFalse(tcg_tree.find('/soc').has('dma-coherent'))
        self.assertEqual(stock.sha256(stock.load_runtime_dtb(self.fw)), known('boot/runtime.dtb', self.local))

    def test_disposable_timing_and_neighbours(self):
        tmp = ROOT / 'Local/tmp'
        tmp.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=tmp) as directory:
            base = Path(directory)
            for factor, expected in [(1, [60000, 30000]), (2, [131072, 60000]), (20, [1245184, 655360])]:
                disk = base / f'kvm3-test-{factor}.qcow2'
                emmc.overlay_on(disk, self.top)
                old = dict.fromkeys(kvm_timing.SITES, 20)
                opts = {} if factor == 1 else dict.fromkeys(kvm_timing.SITES, factor)
                # Bootanimation on only at 1x: at 20x the overlay must stay fresh for the refusal below.
                result = kvm_timing.apply(disk, opts, old, root=base, bootanimation=factor == 1)
                self.assertEqual((0 if factor == 20 else 3) + (factor == 1), result['written_blocks'])
                self.assertEqual(expected, [v['effective_ms'] for v in result['files'].values()])
                boot = result['bootanimation']
                self.assertEqual((factor == 1, int(factor == 1)), (boot['enabled'], boot['changed_bytes']))
                wanted = kvm_timing.BOOTANIM_ON if factor == 1 else kvm_timing.BOOTANIM_OFF
                self.assertEqual(kvm_timing.digest(wanted), boot['after_sha256'])
                if factor == 1:
                    for item in result['files'].values():
                        self.assertEqual(item['original_sha256'], item['after_sha256'])
                    with self.assertRaisesRegex(ValueError, 'not fresh'):
                        kvm_timing.apply(disk, opts, old, root=base)
                if factor == 20:
                    with self.assertRaisesRegex(ValueError, 'unexpected inherited'):
                        kvm_timing.apply(disk, {}, {}, root=base)
        self.assertTrue(kvm.verify_bundle(self.bundle)['hashed_all_layers'])

    def test_software_keymaster_files_in_a_disposable_overlay(self):
        tmp = ROOT / 'Local/tmp'
        tmp.mkdir(parents=True, exist_ok=True)
        program = guest.portable_program(kvm_timing.KEYMASTER_PROGRAM)
        with tempfile.TemporaryDirectory(dir=tmp) as directory:
            base = Path(directory)
            disk = base / 'kvm3-test-keymaster.qcow2'
            emmc.overlay_on(disk, self.top)
            result = kvm_timing.apply(disk, {}, dict.fromkeys(kvm_timing.SITES, 20), root=base, keymaster=program)
            keys = result['keymaster']
            self.assertEqual([True, True], [item['created'] for item in keys['files']])
            self.assertEqual(program[1]['sha256'], keys['files'][0]['sha256_after'])
            self.assertEqual('u:object_r:hal_keymaster_unisoc_exec:s0', keys['files'][0]['selinux'])
            self.assertEqual('SOFTWARE', keys['security_level'])
            self.assertGreater(result['written_blocks'], 4)
            from contextlib import closing
            from Emulation import datafs
            with closing(datafs.Qcow2(disk)) as image:
                vendor, _, _ = kvm_timing.logical_view(image, 'vendor')
                self.assertTrue(vendor.check()['ok'])
                rc = vendor.read(vendor.inode(vendor.lookup(kvm_timing.KEYMASTER_RC)))
                self.assertEqual(kvm_timing.KEYMASTER_RC_TEXT.encode('ascii'), rc)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path)
    parser.add_argument('--qemu-img', type=Path)
    options = parser.parse_args()
    if bool(options.bundle) != bool(options.qemu_img):
        parser.error('--bundle and --qemu-img are required together for private tests')
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromTestCase(KvmContracts)
    if options.bundle:
        ExportTests.bundle = options.bundle.resolve()
        ExportTests.img = options.qemu_img.resolve()
        suite.addTests(loader.loadTestsFromTestCase(ExportTests))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful() or bool(result.skipped))
