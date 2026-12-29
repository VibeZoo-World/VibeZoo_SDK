"""Verify uploads and Gallery exports without submitting real jobs."""
from contextlib import redirect_stderr, redirect_stdout
import inspect
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import vibezoo
from vibezoo.__main__ import main, parser
from vibezoo.publish import publish


class ExportTests(unittest.TestCase):
    def test_upload_help_focuses_on_gallery_only(self):
        for cmd in ('upload', 'package-ue5'):
            with redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit) as exit_code:
                parser().parse_args([cmd, '--help'])
            self.assertEqual(exit_code.exception.code, 0)
            help_text = output.getvalue()
            for field in ('--platform', '--task', '--request'):
                self.assertEqual(field in help_text, cmd == 'package-ue5')
            for term in ('sim-ready', 'Compute', 'Gate'):
                self.assertNotIn(term, help_text)
            if cmd == 'upload':
                self.assertIn('--sharing', help_text)
                self.assertNotIn('UE5', help_text)

    def test_cli_help_uses_upload_and_export(self):
        help_text = parser().format_help()
        self.assertIn('upload', help_text)
        self.assertIn('package-ue5', help_text)
        self.assertNotIn('export', help_text)
        self.assertIs(vibezoo.package_ue5, vibezoo.export)
        for command in ('package-ue5', 'export'):
            self.assertEqual(parser().parse_args([command, 'a-paris', '--platform', 'linux']).cmd, 'package-ue5')
        self.assertNotIn('publish', help_text)
        self.assertIs(publish, vibezoo.upload)
        for command in ('upload', 'publish'):
            options = parser().parse_args([command, 'scene.zip', '--name', 'A',
                                           '--sharing', 'source', '--no-sim-ready'])
            self.assertEqual(options.cmd, 'upload')
            self.assertTrue({'sim_ready', 'platform', 'task', 'request'}.isdisjoint(vars(options)))

    def test_upload_api_and_skill_keep_packaging_separate(self):
        self.assertTrue({'sim_ready', 'platform', 'task', 'request'}.isdisjoint(
            inspect.signature(vibezoo.upload).parameters))
        root = Path(vibezoo.__file__).resolve().parent
        for path in (root/'templates/vibezoo/SKILL.md', Path(__file__).resolve().parents[1]/'README.md'):
            with self.subTest(path=path):
                page = path.read_text('utf8')
                self.assertRegex(page, r'(?m)(?:^|`)pip install --upgrade vibezoo(?:`|$)')
                self.assertNotIn('/sdk.zip', page)
                section = page.split('## Upload a project\n')[1].split('\n## ')[0]
                self.assertIn('/submit.en.md', section)
                self.assertIn('listed', section)
                self.assertNotRegex(section, r'(?i)sim.ready|--task|--platform|UE5|Tracking|Navigation')
                packaging = page.split('## Package a Gallery scene for UE5\n')[1].split('\n## ')[0]
                self.assertIn('/package.en.md', packaging)
                self.assertNotIn('/submit.en.md', packaging)

    def test_combined_cli_stops_before_any_network_request(self):
        with patch('requests.Session') as http:
            for cmd in ('upload', 'publish'):
                for flags in (['--sim-ready'], ['--task','Navigation'], ['--platform','linux'],
                              ['--request','test'], ['--no-sim-ready','--sim-ready']):
                    args = ['vibezoo',cmd,'scene.zip','--name','Campus','--sharing','source',*flags]
                    with self.subTest(args=args), patch.object(sys,'argv',args), \
                            redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
                        main()
                    self.assertEqual(stop.exception.code, 2)
                    if '--sim-ready' in flags:
                        self.assertIn('package-ue5', err.getvalue())
            http.assert_not_called()

    @patch('requests.Session')
    def test_export_cli_sends_one_authenticated_request_per_target(self, http):
        session = http.return_value.__enter__.return_value
        session.headers = {}
        response = session.request.return_value
        response.ok, response.is_redirect = True, False
        response.json.return_value = {'id': 'job', 'state': 'queued'}
        for platform in ('windows', 'linux'):
            session.request.reset_mock()
            argv = ['vibezoo', 'export', 'a-paris', '--platform', platform, '--task',
                    'Navigation', '--request', 'Walk to the river']
            with patch.object(sys, 'argv', argv), patch.dict(os.environ, VIBEZOO_PHRASE='test'), \
                    redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(main(), 0)
            self.assertEqual(json.loads(stdout.getvalue()), response.json.return_value)
            self.assertEqual(session.headers['Authorization'], 'Scene dGVzdA==')
            session.request.assert_called_once_with(
                'POST', 'https://vibezoo.world/api/worlds', timeout=(10, 150), allow_redirects=False,
                json=dict(asset_id='a-paris', platform=platform, task='Navigation',
                          request='Walk to the river', author=''))

    @patch('requests.Session')
    def test_invalid_exports_never_send(self, http):
        for cmd in ('package-ue5', 'export'):
            args = ['vibezoo', cmd, 'a-paris', '--platform', 'macos']
            with self.subTest(cmd=cmd), patch.object(sys, 'argv', args), \
                    redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
                main()
            self.assertEqual(stop.exception.code, 2)
            self.assertIn('{windows,linux}', err.getvalue())
        for asset, platform, task in [('a-paris', 'macos', 'Tracking'),
                                      ('a-paris', None, 'Tracking'), ('a-paris', 'bad', 'Tracking'),
                                      ('a/paris', 'windows', 'Tracking'), ('a-paris', 'linux', 'bad')]:
            with self.assertRaises(ValueError):
                vibezoo.export(asset, platform=platform, task=task, phrase='test')
        with patch.dict(os.environ, VIBEZOO_PHRASE=''), self.assertRaises(ValueError):
            vibezoo.export('a-paris', platform='windows')
        http.assert_not_called()
