"""Device authorization and uploads with isolated credentials and mocked transport."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zipfile

from PIL import Image
import requests

import vibezoo as vz
from vibezoo.__main__ import main
from vibezoo.auth import SITE, authorization


TOKEN = 'vza-' + 'c' * 64
JOB = 'a' * 48


def reply(data, status=200):
    response = MagicMock(status_code=status, ok=status == 200, is_redirect=False)
    response.json.return_value = data
    return response


class AgentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.credential = self.root / 'credential'
        for context in (patch('vibezoo.auth._path', return_value=self.credential),
                        patch.dict(os.environ, VIBEZOO_TOKEN='', VIBEZOO_PHRASE=''),
                        patch('vibezoo.auth.time.sleep'), patch('vibezoo.publish.sleep')):
            context.start()
            self.addCleanup(context.stop)
        mock = patch('requests.Session')
        self.session = mock.start().return_value.__enter__.return_value
        self.addCleanup(mock.stop)
        self.session.headers = {}
        self.request = self.session.request
        self.zip = self.root / 'scene.zip'
        with zipfile.ZipFile(self.zip, 'w') as z:
            z.writestr('scene.gltf', '{}')
        photo = BytesIO()
        Image.new('RGB', (2, 2), 'green').save(photo, format='PNG')
        self.image = self.root / 'cover.png'
        self.image.write_bytes(photo.getvalue())
        self.client = vz.Client(token=TOKEN)

    def test_login_approval_is_private_and_logout_revokes(self):
        start = dict(user_code='ABCD-2345', device_code='device-secret', interval=1, expires_in=600,
                     verification_uri=SITE + '/upload#agent',
                     verification_uri_complete=SITE + '/upload#agent?code=ABCD-2345')
        issued = dict(status='approved', token_type='Bearer', access_token=TOKEN, scopes=['submission'])
        self.request.side_effect = [reply(start), reply({'status': 'pending'}),
                                    reply(dict(status='slow_down', interval=6)), reply(issued),
                                    reply(dict(revoked=True))]
        output, error = StringIO(), StringIO()
        with patch.object(sys, 'argv', ['vibezoo', 'login', '--scope', 'submission', '--scope', 'public']), \
                redirect_stdout(output), redirect_stderr(error):
            self.assertEqual(main(), 0)
        self.assertEqual(json.loads(output.getvalue()), {'status': 'approved', 'scopes': ['submission']})
        self.assertIn(start['verification_uri_complete'], error.getvalue())
        for secret in (TOKEN, start['device_code']):
            self.assertNotIn(secret, error.getvalue() + output.getvalue())
        self.assertEqual(authorization(SITE), 'Bearer ' + TOKEN)
        if os.name == 'nt':
            self.assertNotIn(TOKEN.encode(), self.credential.read_bytes())
        else:
            self.assertEqual(self.credential.stat().st_mode & 0o077, 0)
        self.assertEqual(vz.logout(), {'revoked': True})
        self.assertFalse(self.credential.exists())
        self.assertEqual(self.session.headers['Authorization'], 'Bearer ' + TOKEN)
        self.assertTrue(all(not call.kwargs['allow_redirects'] for call in self.request.call_args_list))
        self.assertFalse(self.session.trust_env)

    def test_denied_and_expired_never_cache_or_forward(self):
        for status in ('denied', 'expired'):
            start = dict(verification_uri=SITE + '/upload', device_code='demo', user_code='ABCD-1234',
                         expires_in=600, interval=5)
            self.request.side_effect = [reply(start), reply({'status': status})]
            with self.assertRaises(RuntimeError):
                vz.login(notify=lambda url, code: None)
            self.assertFalse(self.credential.exists())
        with self.assertRaises(ValueError):
            vz.login(scopes=['public'])
        with self.assertRaises(ValueError):
            vz.Client(site='https://vibezoo.world@other.example', token=TOKEN)
        with patch.dict(os.environ, VIBEZOO_PHRASE='task', VIBEZOO_TOKEN=TOKEN):
            self.assertTrue(authorization(SITE).startswith('Scene '))
            self.assertEqual(authorization(SITE, token=TOKEN), 'Bearer ' + TOKEN)
        with patch.dict(os.environ, VIBEZOO_TOKEN=TOKEN), self.assertRaises(ValueError):
            authorization('http://localhost:9000')

    def test_zip_photo_role_labels_recover_without_duplicate(self):
        initial = reply(dict(id=JOB, state='receiving', offset=0))
        resumed = reply(dict(id=JOB, state='receiving', offset=5))
        done = reply(dict(id=JOB, state='queued'))
        self.request.side_effect = [initial, requests.Timeout(), resumed, done, done]
        options = dict(name='校园', sharing='binary', cover=self.image, role='scene', labels=['campus'],
                       photos=[{'path': self.image, 'kind': 'reference', 'caption': 'View'}],
                       metadata=dict(title_en='Campus', license_note='Original'))
        self.assertEqual(self.client.upload(self.zip, **options)['id'], JOB)
        self.assertEqual(self.client.upload(self.zip, **options)['state'], 'queued')
        self.assertEqual(self.session.headers['Authorization'], 'Bearer ' + TOKEN)
        posted = [c.kwargs['json'] for c in self.request.call_args_list if c.args[0] == 'POST']
        self.assertEqual(posted, [posted[0]] * 3)
        self.assertRegex(posted[0]['request_id'], '^[0-9a-f]{32}$')
        self.assertNotIn(TOKEN, json.dumps(posted))
        self.assertNotIn(str(self.image), json.dumps(posted))
        meta = posted[0]['metadata']
        self.assertEqual((meta['role'], meta['labels'], meta['cover_index']), ('scene', ['campus'], 0))
        self.assertEqual(base64.b64decode(meta['photos'][0]['data']), self.image.read_bytes())
        self.assertEqual(meta['photos'][1]['kind'], 'reference')
        self.assertNotIn('public_archive', posted[0])
        self.assertEqual(self.request.call_args_list[3].kwargs['data'], self.zip.read_bytes()[5:])
        self.assertNotIn('photos', options['metadata'])

    def test_source_and_repo_metadata_with_legacy_compatibility(self):
        self.request.return_value = reply(dict(id=JOB, state='queued'))
        for link in (self.zip, 'https://github.com/a/demo', 'https://huggingface.co/demo/model'):
            for auth in ({'token': TOKEN}, {'phrase': 'test'}):
                vz.upload(link, name='Demo', sharing='source', cover=self.image, scope='component',
                          role='robot', parent_asset_id='u-test', **auth)
                body = self.request.call_args.kwargs['json']
                self.assertEqual(body['metadata']['role'], 'robot')
                self.assertEqual('request_id' in body, 'token' in auth)
                self.assertEqual(body['parent_asset_id'], 'u-test')
                self.assertEqual('public_archive' in body, link == self.zip)
        self.assertEqual(self.session.headers['Authorization'], 'Scene dGVzdA==')

    def test_invalid_inputs_stop_before_network(self):
        for fields in (dict(cover=self.zip), dict(cover=self.image, cover_index=0),
                       dict(photos=[self.image] * 7), dict(photos=[{'path': self.image, 'kind': 'reference'}],
                                                           cover_index=0),
                       dict(photos=[self.image], cover_index=1), dict(role='object', labels=['indoor']),
                       dict(labels=['invalid']), dict(metadata={'photos': [{'path': self.image}]}),
                       dict(metadata={'title': 'bad'}), dict(request_id='bad'),
                       dict(scope='real', role='object'), dict(role='object', metadata={'role': 'robot'})):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.client.upload(self.zip, sharing='binary', name='Demo', **fields)
        self.request.assert_not_called()

    def test_cli_manifest_replay_order_and_failure_isolation(self):
        item = dict(archive='scene.zip', cover='cover.png', name='Demo', sharing='binary', role='robot')
        manifest = self.root / 'manifest.json'
        manifest.write_text(json.dumps([item, dict(item, archive='missing.zip'),
                                        dict(item, token='forbidden'), dict(item, name='Second')]))
        self.request.return_value = reply(dict(state='queued', id=JOB))
        first = self.client.upload_batch(manifest, concurrency=3, resume=True, skip_submitted=True)
        self.assertEqual([i['ok'] for i in first], [True, False, False, True])
        self.assertEqual([i['index'] for i in first], list(range(4)))
        ids = {c.kwargs['json']['request_id'] for c in self.request.call_args_list}
        self.assertEqual(len(ids), 2)
        self.request.reset_mock()
        with patch.dict(os.environ, VIBEZOO_TOKEN=TOKEN), redirect_stdout(StringIO()) as out, \
                patch.object(sys, 'argv', ['vibezoo', 'upload-batch', str(manifest), '--workers', '2']):
            self.assertEqual(main(), 1)
        self.assertEqual(json.loads(out.getvalue()), first)
        self.assertEqual({c.kwargs['json']['request_id'] for c in self.request.call_args_list}, ids)
        self.assertEqual(self.request.call_count, 2)
        self.assertNotIn(TOKEN, out.getvalue())

    def test_cli_puts_metadata_and_cover_in_intake(self):
        path = self.root / 'details.json'
        path.write_text('{"license_note":"Model by Team"}')
        self.request.return_value = reply(dict(state='queued', id=JOB))
        args = ['vibezoo', 'upload', str(self.zip), '--sharing', 'binary', '--name', 'Campus',
                '--role', 'scene', '--label', 'campus', '--label', 'indoor', '--cover', str(self.image),
                '--metadata-file', str(path)]
        with patch.dict(os.environ, VIBEZOO_TOKEN=TOKEN), patch.object(sys, 'argv', args), redirect_stdout(StringIO()):
            self.assertEqual(main(), 0)
        meta = self.request.call_args.kwargs['json']['metadata']
        self.assertEqual(meta['labels'], ['campus', 'indoor'])
        self.assertEqual(meta['license_note'], 'Model by Team')
        self.assertEqual(meta['cover_index'], 0)

    def test_project_community_and_build_calls(self):
        self.request.return_value = reply(dict(state='queued', id=JOB))
        client = self.client
        client.task_status(JOB)
        self.assertEqual(self.request.call_args.kwargs['params'], {'id': JOB})
        client.list_projects(page=1)
        self.assertEqual(self.request.call_args.args, ('GET', SITE + '/api/projects'))
        client.retry_task(JOB)
        self.assertEqual(self.request.call_args.kwargs['json'], {'id': JOB})
        client.get_rating('u-demo')
        self.assertEqual(self.request.call_args.args, ('GET', SITE + '/api/gallery/u-demo/rating'))
        client.rate_asset('u-demo', 4.5)
        self.assertEqual(self.request.call_args.kwargs['json'], {'score': 4.5})
        with self.assertRaises(ValueError):
            client.rate_asset('u-demo', True)
        client.edit_asset('u-demo', cover=self.image, edit_version='v1')
        self.assertEqual(self.request.call_args.kwargs['json']['edit_version'], 'v1')
        client.post_feedback('u-demo', 'Test')
        self.assertEqual(self.request.call_args.args[1], SITE + '/api/gallery/u-demo/feedback')
        client.report_run('u-demo', usage='test', success=True)
        self.assertEqual(self.request.call_args.args[1], SITE + '/api/gallery/u-demo/runs')
        client.package_ue5('u-demo', platform='linux')
        self.assertRegex(self.request.call_args.kwargs['json']['request_id'], '^[a-f0-9]{32}$')
        client.submit_batch([{'action': 'github', 'request_id': 'f' * 32}])
        self.assertEqual(self.request.call_args.args[1], SITE + '/api/submissions')
        client.upload_chunk(JOB, 5, b'data')
        self.assertEqual(self.request.call_args.kwargs['headers']['Offset'], '5')
        with self.assertRaises(ValueError):
            client.edit_asset('../admin', role='robot')
        with self.assertRaises(ValueError):
            client.task_status()

    def test_stdio_proxy_forwards_initialize_and_ignores_notification_response(self):
        calls = [
            dict(jsonrpc='2.0', id=1, method='initialize', params=dict(protocolVersion='2025-06-18')),
            dict(jsonrpc='2.0', method='notifications/initialized'),
            dict(jsonrpc='2.0', id=2, method='tools/list'),
            dict(jsonrpc='2.0', id=3, method='tools/call', params={'arguments': {'token': 'private'}}),
            dict(jsonrpc='2.0', id=4, method='ping', url='https://external.example'),
        ]
        stdin = StringIO('\n'.join(map(json.dumps, calls)) + '\ninvalid\n')
        init = dict(jsonrpc='2.0', id=1, result={'protocolVersion': '2025-06-18'})
        self.session.post.side_effect = [
            reply(init), reply(None, 202), reply(dict(jsonrpc='2.0', id=2, result={'echo': TOKEN}))]
        with patch.object(sys, 'argv', ['vibezoo', 'mcp']), patch.object(sys, 'stdin', stdin), \
                patch.dict(os.environ, VIBEZOO_TOKEN=TOKEN, VIBEZOO_PHRASE='unused'), \
                redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            self.assertEqual(main(), 0)
        lines = list(map(json.loads, out.getvalue().splitlines()))
        self.assertEqual([row['id'] for row in lines], [1, 2, 3, 4, None])
        self.assertEqual(lines[0], init)
        self.assertNotIn(TOKEN, out.getvalue())
        self.assertEqual(err.getvalue(), '')
        self.assertEqual(self.session.post.call_count, 3)
        for i, record in enumerate(self.session.post.call_args_list):
            self.assertEqual(record.args, (SITE + '/mcp',))
            self.assertEqual(record.kwargs['json'], calls[i])
            self.assertFalse(record.kwargs['allow_redirects'])
            self.assertEqual(record.kwargs['headers']['Authorization'], 'Bearer ' + TOKEN)
