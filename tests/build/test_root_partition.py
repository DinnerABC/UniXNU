#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Independent root-image targets, native UFS arguments and official manifests."""
from pathlib import Path
from types import SimpleNamespace
import json
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from unixnu import cli, config, payload, pipeline, userdata
from unixnu.util import Error


CAPACITY = 274877906944
ARGUMENT = 'ufs-root-partition'


class RootPartitionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='root-partition-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.local = self.root / 'build.toml'
        self.local.write_text('[build]\n')
        self.ctx = SimpleNamespace(work=self.root, tree=self.root, device=self.root,
            name='test', config_name=None, config={}, config_path=self.root / '.config',
            schema_version=2, args=SimpleNamespace(root_partition='unixnu', root_partition_bytes=CAPACITY),
            board={'userdata': {'first_lba': 10, 'last_lba': 2057, 'lba_bytes': 4096,
                                'windows': [{'name': 'OS', 'component': 'OS'}]},
                   'payload': {'kernel_args': ['native-ufs-root=1', 'debug=1']},
                   'adt': {'defaults': {'u32': {'vmm-present': 1}}}})

    def load_options(self, document, *flags):
        self.local.write_text(document)
        args = cli.parser().parse_args(['build', 'userdata', '--config', str(self.local), *flags])
        config.load_build_options(args)
        return args

    def test_local_build_inputs_and_cli_override(self):
        args = self.load_options('[build]\nroot_partition="unixnu"\nroot_partition_bytes=274877906944\n')
        self.assertEqual(args.root_partition, 'unixnu')
        self.assertEqual(args.root_partition_bytes, CAPACITY)
        args = self.load_options('[build]\nroot_partition="unixnu"\nroot_partition_bytes=274877906944\n',
                                 '--root-partition', 'Root_2-test', '--root-partition-bytes', '4096')
        self.assertEqual(args.root_partition, 'Root_2-test')
        self.assertEqual(args.root_partition_bytes, 4096)

    def test_valid_names(self):
        for value in ('u', 'userdata', 'unixnu', 'Root_2-test', 'A' + '9' * 30):
            with self.subTest(value=value):
                self.assertEqual(config.check_root_partition(value), value)

    def test_invalid_names(self):
        for value in ('', '1', '1234', '1root', '0x100', '-root', '_root', 'root.name',
                      'A' * 32, 'A' * 36, 'mac OS', 'root/part', '../root', 'root;id',
                      'root=part', 'root\n', 'root\x00', '根', 'rööt', None, True, 123):
            with self.subTest(value=value), self.assertRaises(Error):
                config.check_root_partition(value)

    def test_invalid_local_names(self):
        for literal in ('""', '"1234"', '"1root"', '"root.name"', '"根"', 'true', '123'):
            with self.subTest(literal=literal), self.assertRaises(Error):
                self.load_options(f'[build]\nroot_partition={literal}\nroot_partition_bytes=4096\n')

    def test_invalid_capacities(self):
        for value in (0, -4096, 1, 4095, 4097, True, False, '4096', 4096.0):
            with self.subTest(value=value), self.assertRaisesRegex(Error, 'positive integer aligned'):
                config.check_root_partition_bytes(value)

    def test_invalid_local_capacities(self):
        for literal in ('0', '-4096', '4097', 'true', '"4096"', '4096.0'):
            with self.subTest(literal=literal), self.assertRaisesRegex(Error, 'positive integer aligned'):
                self.load_options(f'[build]\nroot_partition_bytes={literal}\n')

    def test_dedicated_target_does_not_require_board_geometry(self):
        self.ctx.board['userdata'] = {'windows': [{'name': 'OS', 'component': 'OS'}]}
        self.assertEqual(config.root_storage(self.ctx, require_capacity=True),
            {'root_partition': 'unixnu', 'root_partition_bytes': CAPACITY, 'capacity_source': 'build'})

    def test_dedicated_target_never_falls_back_to_userdata_capacity(self):
        self.ctx.args.root_partition_bytes = None
        with self.assertRaisesRegex(Error, 'requires explicit root_partition_bytes'):
            config.root_storage(self.ctx)
        with patch.object(userdata, 'Ipsw') as source, self.assertRaises(Error):
            userdata.build(self.ctx, dry_run=True)
        source.assert_not_called()
        self.assertFalse(userdata.paths(self.ctx)[0].exists())

    def test_default_userdata_geometry_and_explicit_capacity(self):
        self.ctx.args = SimpleNamespace()
        self.assertEqual(config.root_storage(self.ctx),
            {'root_partition': 'userdata', 'root_partition_bytes': 8 << 20, 'capacity_source': 'board.userdata'})
        self.ctx.args.root_partition_bytes = 4096
        self.assertEqual(config.root_storage(self.ctx)['root_partition_bytes'], 4096)
        self.assertEqual(config.root_storage(self.ctx)['capacity_source'], 'build')

    def test_legacy_512_byte_userdata_geometry_is_not_realigned(self):
        self.ctx.args = SimpleNamespace()
        self.ctx.board['userdata'].update(first_lba=10, last_lba=4106, lba_bytes=512)
        capacity = (2 << 20) + 512
        self.assertEqual(config.root_storage(self.ctx)['root_partition_bytes'], capacity)
        self.assertNotEqual(capacity % 4096, 0)
        image = self.build_root_image()
        self.assertEqual(image.stat().st_size, 2 << 20)
        self.assertLessEqual(image.stat().st_size, capacity)
        report = json.loads(userdata.paths(self.ctx)[2].read_text())
        self.assertEqual(report['userdata_bytes'], capacity)
        self.assertEqual(report['capacity_source'], 'board.userdata')
        self.assertEqual(report['flash_command'], f'fastboot flash userdata {image}')
        self.ctx.args.root_partition_bytes = capacity
        with self.assertRaisesRegex(Error, 'positive integer aligned'):
            config.root_storage(self.ctx)

    def test_context_validates_before_writing_state(self):
        (self.root / 'board.toml').write_text('[board]\nname="test"\n[userdata]\nfirst_lba=10\nlast_lba=2057\n')
        for flags in (['--root-partition', 'unixnu'], ['--root-partition', '123'],
                      ['--root-partition', 'unixnu', '--root-partition-bytes', '4097']):
            args = cli.parser().parse_args(['status', '--config', str(self.local), '-D', str(self.root),
                                           '--out', str(self.root / 'out'), *flags])
            with self.subTest(flags=flags), self.assertRaises(Error):
                config.Context(args)
        self.assertFalse((self.root / 'out').exists())

    def test_context_default_and_dedicated_capacity(self):
        (self.root / 'board.toml').write_text('[board]\nname="test"\n[userdata]\nfirst_lba=10\nlast_lba=2057\n')
        args = cli.parser().parse_args(['status', '--config', str(self.local), '-D', str(self.root),
                                       '--out', str(self.root / 'out')])
        ctx = config.Context(args)
        self.assertEqual(ctx.root_storage['root_partition'], 'userdata')
        self.assertEqual(ctx.root_storage['root_partition_bytes'], 8 << 20)
        args.root_partition, args.root_partition_bytes = 'unixnu', CAPACITY
        ctx = config.Context(args)
        self.assertEqual(ctx.root_storage['root_partition_bytes'], CAPACITY)

    def test_native_ufs_argument_is_automatic(self):
        self.assertEqual(payload.kernel_arguments(self.ctx),
                         ['native-ufs-root=1', 'debug=1', f'{ARGUMENT}=unixnu'])
        self.ctx.args.kernel_arg = ['debug=2']
        self.assertEqual(payload.kernel_arguments(self.ctx),
                         ['debug=2', 'native-ufs-root=1', f'{ARGUMENT}=unixnu'])

    def test_default_userdata_command_line_is_unchanged(self):
        self.ctx.args = SimpleNamespace()
        self.assertEqual(payload.kernel_arguments(self.ctx), ['native-ufs-root=1', 'debug=1'])
        self.ctx.args.kernel_arg = [f'{ARGUMENT}=userdata']
        self.assertEqual(payload.kernel_arguments(self.ctx),
                         ['native-ufs-root=1', 'debug=1', f'{ARGUMENT}=userdata'])

    def test_matching_partition_arguments_are_canonicalized(self):
        self.ctx.args.kernel_arg = [f'{ARGUMENT}=unixnu', f'{ARGUMENT}=unixnu']
        self.ctx.board['payload']['kernel_args'].append(f'{ARGUMENT}=unixnu')
        self.assertEqual(payload.kernel_arguments(self.ctx).count(f'{ARGUMENT}=unixnu'), 1)

    def test_conflicting_numeric_bare_and_empty_partition_arguments(self):
        invalid = (f'{ARGUMENT}=userdata', f'{ARGUMENT}=other', f'{ARGUMENT}=123',
                   f'{ARGUMENT}=1root', ARGUMENT, f'{ARGUMENT}=', f'{ARGUMENT}=root.name')
        for argument in invalid:
            with self.subTest(argument=argument):
                self.ctx.args.kernel_arg = [argument]
                with self.assertRaises(Error):
                    payload.kernel_arguments(self.ctx)
                self.ctx.args.kernel_arg = [f'{ARGUMENT}=unixnu']
                self.ctx.board['payload']['kernel_args'] = ['native-ufs-root=1', argument]
                with self.assertRaises(Error):
                    payload.kernel_arguments(self.ctx)

    def test_shadowed_local_partition_argument_cannot_be_overridden(self):
        for argument in (f'{ARGUMENT}=userdata', f'{ARGUMENT}=123', ARGUMENT, f'{ARGUMENT}='):
            with self.subTest(argument=argument):
                self.ctx.args = self.load_options(
                    f'[build]\nroot_partition="unixnu"\nroot_partition_bytes=274877906944\n'
                    f'kernel_args=["{argument}"]\n', '--kernel-arg', f'{ARGUMENT}=unixnu')
                with self.assertRaises(Error):
                    payload.kernel_arguments(self.ctx)

    def test_uefi_block_slices_do_not_activate_native_ufs_argument(self):
        self.ctx.board['payload']['kernel_args'] = ['debug=1']
        self.ctx.board['block_slice'] = [{'partition': 'userdata', 'offset': 1048576}]
        self.assertEqual(payload.kernel_arguments(self.ctx), ['debug=1'])
        self.ctx.args.kernel_arg = ['native-ufs-root=0']
        self.assertNotIn(f'{ARGUMENT}=unixnu', payload.kernel_arguments(self.ctx))
        self.ctx.args.kernel_arg.append(f'{ARGUMENT}=unixnu')
        with self.assertRaisesRegex(Error, 'requires native-ufs-root=1'):
            payload.kernel_arguments(self.ctx)

    def test_install_confirmation_cannot_override_target(self):
        self.ctx.board['payload']['install'] = {'confirm_args': [f'{ARGUMENT}=userdata']}
        with self.assertRaisesRegex(Error, 'conflicts'):
            payload.kernel_arguments(self.ctx)

    def build_root_image(self):
        source = SimpleNamespace(member=lambda component: None, disk_image=lambda component: self.root / 'OS.dmg', remote=False)
        with patch.object(userdata, 'Ipsw', return_value=source), \
             patch.object(userdata.platform, 'system', return_value='Linux'), \
             patch.object(userdata, 'image_size', return_value=4096), \
             patch.object(userdata, 'disk_blocks', side_effect=lambda *args: (block for block in [b'x' * 4096])):
            return userdata.build(self.ctx)

    def test_root_manifest_flash_target_and_vroot_objects(self):
        policy = self.root / 'hashes.bin'
        policy.write_bytes(b'hash table')
        self.ctx.args.object = [f'OS.vroot={policy}']
        image = self.build_root_image()
        report = json.loads(userdata.paths(self.ctx)[2].read_text())
        self.assertEqual(report['root_partition'], 'unixnu')
        self.assertEqual(report['root_partition_bytes'], CAPACITY)
        self.assertEqual(report['capacity_source'], 'build')
        self.assertNotIn('userdata_bytes', report)
        self.assertEqual(report['flash_command'], f'fastboot flash unixnu {image}')
        self.assertFalse(report['hardware_tested'])
        self.assertEqual(report['objects'][0]['name'], 'OS.vroot')
        with image.open('rb') as stream:
            header = stream.read(4096)
        self.assertEqual(header[:8], b'SHNGROOT')
        self.assertEqual(struct.unpack_from('<IIQ', header, 8), (2, 2, 3 << 20))

    def test_legacy_manifest_and_image_bytes_are_compatible(self):
        self.ctx.args = SimpleNamespace()
        self.build_root_image()
        old = json.loads(userdata.paths(self.ctx)[2].read_text())
        self.assertEqual(old['userdata_bytes'], 8 << 20)
        self.assertEqual(old['flash_command'].split()[2], 'userdata')
        self.ctx.args = SimpleNamespace(root_partition='unixnu', root_partition_bytes=8 << 20)
        self.build_root_image()
        new = json.loads(userdata.paths(self.ctx)[2].read_text())
        self.assertEqual(new['image_sha256'], old['image_sha256'])
        self.assertEqual(new['manifest_sha256'], old['manifest_sha256'])

    def test_small_partition_refuses_image_before_writing(self):
        self.ctx.args.root_partition_bytes = 4096
        with self.assertRaisesRegex(Error, 'larger than the unixnu partition'):
            self.build_root_image()
        self.assertFalse(userdata.paths(self.ctx)[1].exists())

    def write_payload_report(self, line=None):
        out, _, report = payload.paths(self.ctx)
        out.mkdir(exist_ok=True)
        report.write_text(json.dumps({'kernel_args': line or payload.check_args(payload.kernel_arguments(self.ctx)),
                                      'root_storage': config.root_storage(self.ctx)}))

    def output_files(self):
        files = pipeline.outputs(self.ctx)
        for path in files.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture')
        return files

    def test_official_package_manifest_records_input_target_and_capacity(self):
        self.write_payload_report()
        files = self.output_files()
        target = pipeline.write_manifest(self.ctx, {}, [], files)
        report = json.loads(target.read_text())
        self.assertEqual(report['inputs']['root_storage'], config.root_storage(self.ctx))
        self.assertIn(f'{ARGUMENT}=unixnu', report['kernel_command_line'])
        pipeline.verify(self.ctx, files, target)
        report['inputs']['root_storage']['root_partition_bytes'] = 4096
        target.write_text(json.dumps(report))
        with self.assertRaisesRegex(Error, 'root storage differs'):
            pipeline.verify(self.ctx, files, target)

    def test_dedicated_payload_requires_recorded_storage_inputs(self):
        with self.assertRaisesRegex(Error, 'root storage is not recorded'):
            payload.require_complete(self.ctx)

    def test_payload_cannot_be_reused_for_changed_target_or_capacity(self):
        for changes in ({'root_partition': 'userdata'}, {'root_partition_bytes': CAPACITY - 4096}):
            self.ctx.args = SimpleNamespace(root_partition='unixnu', root_partition_bytes=CAPACITY)
            self.write_payload_report()
            for key, value in changes.items():
                setattr(self.ctx.args, key, value)
            with self.subTest(changes=changes), self.assertRaisesRegex(Error, 'root storage differs'):
                payload.require_complete(self.ctx)

    def test_payload_report_arguments_must_select_recorded_target(self):
        for line in ('native-ufs-root=1', f'native-ufs-root=1 {ARGUMENT}=userdata',
                     f'native-ufs-root=1 {ARGUMENT}=123', f'native-ufs-root=1 {ARGUMENT}',
                     f'native-ufs-root=1 {ARGUMENT}=', f'{ARGUMENT}=unixnu',
                     f'native-ufs-root=1 {ARGUMENT}=unixnu {ARGUMENT}=unixnu'):
            with self.subTest(line=line):
                self.write_payload_report(line)
                with self.assertRaises(Error):
                    pipeline.write_manifest(self.ctx, {}, [], self.output_files())

    def test_payload_builder_writes_consistent_config_and_report(self):
        kernel = self.root / 'kernel.macho'
        kernel.write_bytes(b'kernel')
        captured = {}
        def volume(stage, image, label, size):
            captured['config'] = (stage / 'EFI/UniXNU/unixnu.toml').read_text()
            image.write_bytes(b'fake FAT')
        with patch('unixnu.devicetree.compile_hardware', return_value=b'dtb'), \
             patch('unixnu.devicetree.generate', return_value=b'adt'), \
             patch.object(payload, 'write_volume', side_effect=volume):
            payload.build(self.ctx, kernel)
        report = json.loads(payload.paths(self.ctx)[2].read_text())
        self.assertIn(f'{ARGUMENT}=unixnu', captured['config'])
        self.assertEqual(report['kernel_args'], payload.check_args(payload.kernel_arguments(self.ctx)))
        self.assertEqual(report['root_storage'], config.root_storage(self.ctx))
        payload.require_complete(self.ctx)

    def test_confirmation_preserves_the_existing_base_command_line_gate(self):
        prefix = 'native-ufs-root=1'
        self.ctx.board['payload']['kernel_args'] = [prefix, 'x' * (972 - len(prefix) - 1)]
        self.ctx.board['payload']['install'] = {'confirm_args': ['data-reset=1']}
        line = payload.check_args(payload.kernel_arguments(self.ctx))
        self.assertEqual(len(line), 998)
        self.assertEqual(len(line + ' data-reset=1'), 1011)

    def test_command_line_limit_is_not_relaxed(self):
        self.assertEqual(len(payload.check_args(['x' * 998])), 998)
        with self.assertRaisesRegex(Error, 'limit is 1000'):
            payload.check_args(['x' * 1001])
        line = 'native-ufs-root=1 ' + f'{ARGUMENT}=unixnu '
        for length in (998, 1000):
            self.write_payload_report(line + 'x' * (length - len(line)))
            files = self.output_files()
            manifest = pipeline.write_manifest(self.ctx, {}, [], files)
            if length == 998:
                pipeline.verify(self.ctx, files, manifest)
            else:
                with self.assertRaisesRegex(Error, 'limit is 999'):
                    pipeline.verify(self.ctx, files, manifest)


if __name__ == '__main__':
    unittest.main()
