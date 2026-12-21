"""GICv3 profile regressions. Public fixtures do not exercise an accelerator.

Use --bundle DIR --qemu-img EXE to add the read-only export and disposable disk tests.
These are separate from Tests/run.py and from the independent GICv2 branch.
"""
from __future__ import annotations

import argparse
import contextlib
from pathlib import Path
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
    }
    for cpu in range(4):
        nodes[f'/cpus/cpu@{cpu << 8:x}'] = {'reg': [0, cpu << 8], 'phandle': 20 + cpu,
                                         'compatible': 'arm,cortex-a55', 'enable-method': 'psci'}
    for path, props in nodes.items():
        for name, value in props.items():
            tree.find(path, create=True).set(name, value)
    return tree


class KvmContracts(unittest.TestCase):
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
                        {'vnc': '0.0.0.0:0'}, {'run_overlay': 'last-stock.qcow2'}, {'adapt': ('quiet-services',)}):
            with self.subTest(**changes), self.assertRaises(ValueError):
                opts = dict(accel='kvm', mcu='firmware', from_state=kvm.STATE)
                stock.StockRun(kvm.PROFILE, **dict(opts, **changes))
        with self.assertRaises(ValueError):
            stock.StockRun('k706', accel='kvm')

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
                self.assertNotIn(kvm.ENTROPY_BOOTARG, run.extra_bootargs)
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
        report = ctl.evaluate('p4', 4, {}, '\n'.join(ctl.commands('p4')), {})
        self.assertEqual('INCOMPLETE', report['status'])
        for key in ('guest ELF32', 'sys.boot_completed', 'foreground HOME candidate', 'SurfaceFlinger PID'):
            self.assertFalse(report['checks'][key])

    def test_irq_and_redistributor_evidence(self):
        result = {'profile_variant': kvm.PROFILE, 'kvm_prestart': {'irqchip': 'kvm-arm-gicv3'},
                  'kvm_timing': {'verified': True}, 'inputs': {'Image': kvm.BOOT['boot/Image']}}
        text = ('Booting Linux on physical CPU 0x0\npsci: PSCIv1.0\nSMP: Total of 2 processors activated.\n'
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
        self.assertEqual('nohz=off', run.extra_bootargs[-1])
        self.assertIn('nohz=off', stock.k706_bootargs('console=ttyS1,115200n8', run.extra_bootargs).split())
        self.assertIn('el3=off', args[args.index('-machine') + 1])
        self.assertNotIn('-bios', args)
        self.assertNotIn('-incoming', args)
        self.assertTrue(run.touch_bridge)
        self.assertEqual(kvm.BOOT['boot/Image'], stock.sha256(run.image))
        self.assertEqual(kvm.BOOT['boot/ramdisk.cpio.gz'], run.ramdisk_record['original_sha256'])

    def test_exported_elf_programs_portable(self):
        for name in guest.PROGRAMS:
            data, stamp = guest.portable_program(name)
            self.assertEqual(data[:5], b'\x7fELF\x02')
            self.assertTrue(Path(stamp['path']).is_relative_to(self.local))

    def test_real_device_tree_with_touch(self):
        original = stock.load_runtime_dtb(self.fw)
        for smp in (1, 2, 4, 8):
            for display in ['none', 'dpu']:
                derived = stock.derive_k706_dtb(original, kvm.memory_bytes(6144), smp, 12345, display,
                                                touch_bridge=True, kvm=True)[0]
                kvm.validate_tree(derived, original, smp, 6144)
                tcg = stock.derive_k706_dtb(original, 4096 << 20, smp, 12345, display)[0]
                self.assertEqual('smc', fdt.Tree.parse(tcg).find('/psci').text('method'))
        self.assertEqual(stock.sha256(stock.load_runtime_dtb(self.fw)), kvm.BOOT['boot/runtime.dtb'])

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
