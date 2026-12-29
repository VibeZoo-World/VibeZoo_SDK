"""Platform agreement across the CLI, packaging, runtime and replay."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vibezoo.__main__ import parser
from vibezoo.env import checksum, make
from vibezoo.experiments import replay, save
from vibezoo.platforms import delivery_platform, platform_of, recommended_platform
from vibezoo import package_ue5


class PlatformTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def test_default_windows_and_cli_target(self):
        cli = parser()
        self.assertEqual(platform_of(None), 'windows')
        for target in ('windows', 'linux'):
            args = cli.parse_args(['package-ue5', 'a-campus', '--platform', target])
            self.assertEqual(args.platform, target)
        with self.assertRaises(ValueError):
            platform_of('mac')
        for host, expected in [('win32', 'windows'), ('linux', 'linux'), ('darwin', None)]:
            with self.subTest(host=host), patch('sys.platform', host):
                self.assertEqual(recommended_platform(), expected)

    def test_unsupported_platforms_rejected_in_delivery(self):
        for manifest, receipt in [({'platform': 'macos'}, None),
                                  ({'base': {'platform': 'macos'}}, None),
                                  ({}, {'platform': 'macos'})]:
            with self.subTest(manifest=manifest, receipt=receipt), self.assertRaisesRegex(ValueError, 'windows or linux'):
                delivery_platform(manifest, receipt)

    def test_package_platform_on_wire(self):
        with patch('vibezoo.publish._upload') as send:
            for platform in ('windows', 'linux'):
                package_ue5('a-campus', phrase='test', platform=platform)
                self.assertEqual(send.call_args.args[1]['platform'], platform)
                self.assertEqual(send.call_args.args[-1], '/api/worlds')

    def test_delivery_platform_and_mixed_payload(self):
        core = 'UnrealEnv/Core'
        files = {'UnrealZoo/Binaries/Linux/UnrealZoo': 'x', 'UnrealZoo/Content/Paks/pakchunk0-Linux.pak': 'x'}
        manifest = dict(
            platform='linux', base=dict(platform='linux', files=files), chunk=42, coreRoot=core,
            launch=core + '/Launch-42.sh', pak=core + '/UnrealZoo_UE5_9/Content/Paks/pakchunk42-Linux.pak',
            mount=core + '/UnrealZoo/Content/Paks/pakchunk42-Linux.pak', files={core + '/VibeZoo/42/Launch.py': 'x'},
        )
        self.assertEqual(delivery_platform(manifest, {'platform': 'linux'}), 'linux')
        for field, value in [('launch', core + '/Launch-42.cmd'), ('pak', core + '/pakchunk42-Windows.pak'),
                             ('mount', core + '/UnrealZoo/Content/Paks/pakchunk42-Windows.pak')]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                delivery_platform(manifest | {field: value})
        with self.assertRaises(ValueError):
            delivery_platform(manifest, {'platform': 'windows'})
        with self.assertRaises(ValueError):
            delivery_platform(dict(manifest, base={'platform': 'windows'}))
        self.assertEqual(delivery_platform({}), 'windows')

    def write_linux_world(self, receipt_platform):
        save(self.root / 'manifest.json', dict(platform='linux', track='track.json', receipt='receipt.json'))
        save(self.root / 'track.json', dict(env_map='test', safe_start=[[0, 0, 0], [300, 0, 0], [600, 0, 0]]))
        save(self.root / 'receipt.json', {'platform': receipt_platform})

    def test_make_rejects_mismatched_receipt_before_connection(self):
        self.write_linux_world('windows')
        with patch('vibezoo.unreal.Unreal') as driver, self.assertRaisesRegex(ValueError, 'platforms differ'):
            make(self.root, engine='unreal')
        driver.assert_not_called()

    def test_make_preserves_linux_binding(self):
        self.write_linux_world('linux')
        with patch('vibezoo.unreal.Unreal'), make(self.root, engine='unreal') as env:
            self.assertEqual(env.binding['platform'], 'linux')

    def test_rerun_rejects_cross_platform_before_connecting(self):
        config = self.root / 'config.json'
        receipt = self.root / 'receipt.json'
        save(config, {})
        save(receipt, {'platform': 'linux'})
        spec = dict(engine='unreal', task='person_following', agent='pedestrian', clock='ticks',
                    ticks=5, horizon=1, dt=.14, require_identity=True)
        binding = dict(config=str(config), config_sha256=checksum(config), platform='windows')
        save(self.root / 'experiment.json', dict(world=str(self.root), spec=spec, binding=binding, seed=1, options={}))
        rows = []
        for i in range(2):
            frame = self.root / f'{i:05d}.png'
            Image.new('RGB', (2, 2)).save(frame)
            rows.append({'frame': frame.name, 'sha256': checksum(frame), 'action': {}})
        save(self.root / 'trace.json', rows)
        with patch('vibezoo.experiments.assess', return_value={'status': 'failed', 'arrived': False}), \
                patch('vibezoo.experiments.make') as connect:
            with self.assertRaisesRegex(ValueError, 'different platform'):
                replay(self.root, rerun=str(self.root / 'new'), receipt=str(receipt))
            connect.assert_not_called()
