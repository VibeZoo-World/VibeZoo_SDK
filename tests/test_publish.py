"""Exercise public imports and the direct ZIP limit without sending requests."""
import tempfile
import requests
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from vibezoo.__main__ import parser
from vibezoo.hub_url import download_url, parse_url
from vibezoo.publish import MAX_DIRECT_BYTES, publish, upload


class HubUrlTests(unittest.TestCase):
    def test_repository_and_revision(self):
        repo = 'https://modelscope.cn/datasets/example/campus'
        self.assertEqual(parse_url(repo + '/tree/main'), dict(
            source='https://www.modelscope.cn/datasets/example/campus',
            provider='modelscope', kind='datasets', repo='example/campus',
            revision='main', path='',
        ))
        self.assertEqual(parse_url('https://huggingface.co/example/campus')['kind'], 'models')

    def test_pinned_download_round_trip(self):
        base = 'https://huggingface.co/datasets/example/campus'
        item = parse_url(base + '/blob/main/levels/First%20scene.zip?download=true')
        self.assertEqual(item['path'], 'levels/First scene.zip')
        revision = 'a' * 40
        link = download_url(item['source'], revision, item['path'])
        self.assertEqual(link, f'{base}/resolve/{revision}/levels/First%20scene.zip')
        self.assertEqual(parse_url(link), item | {'revision': revision})
        self.assertEqual(parse_url(link.replace(revision, revision.upper())), parse_url(link))
        with self.assertRaises(ValueError):
            download_url(base, 'main', item['path'])


class PublishTests(unittest.TestCase):
    def test_zip_retries_shrink_only_after_confirmed_stall(self):
        def reply(data, status=200):
            response = MagicMock(ok=status==200, is_redirect=False, status_code=status)
            response.json.return_value = data
            return response

        with tempfile.TemporaryDirectory() as folder, patch('vibezoo.publish.requests.Session') as session, \
                patch('vibezoo.publish.sleep'):
            path = Path(folder) / 'campus.zip'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('scene.gltf', b'x' * (8 * 1024**2))
            request = session.return_value.__enter__.return_value.request
            initial = reply(dict(state='receiving', id='a'*48, offset=0))
            request.side_effect = [
                initial, requests.ReadTimeout('interrupted'),
                initial, reply(dict(error='上传分块不完整，本块未写入。'),400),
                initial, reply(dict(error='The incomplete chunk was not saved. Check progress.'),400),
                initial, reply(dict(state='queued', id='a'*48, offset=path.stat().st_size)),
            ]
            upload(path,name='Campus',sharing='source',phrase='test')
            self.assertEqual([len(call.kwargs['data']) for call in request.call_args_list if call.args[0]=='PUT'],
                             [8*1024**2,1024**2,256*1024,64*1024])
            request.reset_mock()
            request.side_effect = [initial,reply(dict(error='Invalid chunk offset'),400)]
            with self.assertRaisesRegex(RuntimeError, 'Invalid chunk offset'):
                upload(path,name='Campus',sharing='source',phrase='test')
            self.assertEqual(request.call_count,2)

    def test_improvement_keeps_base_and_description_on_all_transports(self):
        with tempfile.TemporaryDirectory() as folder, patch('vibezoo.publish._upload') as submit:
            path = Path(folder) / 'wheels.zip'
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr('wheels.gltf', '{}')
            for src in (str(path), 'https://github.com/example/car',
                        'https://huggingface.co/datasets/example/car', 'https://modelscope.cn/models/example/car'):
                with self.subTest(src=src):
                    args = vars(parser().parse_args(['upload', src, '--name', 'Wheels', '--sharing', 'source',
                                                     '--parent-asset-id', 'u-test', '--description', 'Rounded rims']))
                    args.pop('cmd')
                    upload(**args, phrase='test')
                    body = submit.call_args.args[1]
                    self.assertEqual(body['parent_asset_id'], 'u-test')
                    self.assertEqual(body['description'], 'Rounded rims')
                    self.assertEqual(body['sharing'], 'source')
                    self.assertNotIn('revision', body)
            self.assertEqual(submit.call_count, 4)

    def test_invalid_improvements_do_not_become_new_projects(self):
        with patch('vibezoo.publish._upload') as submit:
            for parent in ('', ' ', '../root', 'a ' * 50, 'a' * 91, 12):
                with self.assertRaisesRegex(ValueError, 'parent_asset_id'):
                    upload('missing.zip', name='Car', sharing='source', phrase='test', parent_asset_id=parent)
            with self.assertRaisesRegex(ValueError, 'sharing'):
                upload('missing.zip', name='Car', sharing='binary', phrase='test', parent_asset_id='a-car')
            with self.assertRaisesRegex(ValueError, 'description'):
                upload('missing.zip', name='Car', sharing='source', phrase='test', description='a'*501)
            submit.assert_not_called()

    def test_url_cli_uses_one_registration_request(self):
        for url, endpoint in (
            ('https://github.com/example/campus', '/api/github'),
            ('https://www.modelscope.cn/models/example/campus', '/api/import'),
            ('https://huggingface.co/datasets/example/campus/resolve/main/scene.zip', '/api/import'),
        ):
            with self.subTest(url=url), patch('vibezoo.publish.requests.Session') as session:
                request = session.return_value.__enter__.return_value.request
                request.return_value.is_redirect = False
                request.return_value.json.return_value = {'state': 'queued'}
                args = vars(parser().parse_args(['upload', url, '--sharing', 'source']))
                args.pop('cmd')
                result = upload(**args, phrase='test')
                self.assertEqual(result, {'state': 'queued'})
                request.assert_called_once()
                self.assertEqual(request.call_args.args, ('POST', 'https://vibezoo.world' + endpoint))
                body = request.call_args.kwargs['json']
                self.assertEqual(body['url'], url)
                self.assertTrue({'platform', 'task', 'request'}.isdisjoint(body))
                self.assertEqual(body['sharing'], 'source')
                self.assertIs(body['sim_ready'], False)
                self.assertNotIn('phrase', body)
                self.assertNotIn('revision', body)
                self.assertNotIn('parent_asset_id', body)
                self.assertNotIn('data', request.call_args.kwargs)
                self.assertIs(request.call_args.kwargs['allow_redirects'], False)

    def test_github_pin_cli_and_python_are_canonical(self):
        repo = 'https://github.com/example/campus'
        with patch('vibezoo.publish._upload') as send:
            for n in (40, 64):
                revision = '  ' + 'A' * n + '\n'
                args = vars(parser().parse_args(['upload', repo, '--sharing', 'source', '--revision', revision]))
                args.pop('cmd')
                upload(**args, phrase='test')
                self.assertEqual(send.call_args.args[1]['revision'], 'a'*n)
                self.assertEqual(send.call_args.args[-1], '/api/github')
                upload(repo, sharing='source', phrase='test', revision=revision)
                self.assertEqual(send.call_args.args[1]['revision'], 'a'*n)
            self.assertEqual(send.call_count, 4)

    def test_revision_errors_are_local_and_never_fall_back_to_head(self):
        with patch('vibezoo.publish._upload') as send:
            for revision in (None, True, 'main', ' ', 'z'*40, 'a'*39, 'a'*41, 'b'*63, 'c'*65):
                with self.subTest(revision=revision), self.assertRaises(ValueError):
                    upload('https://github.com/example/campus', sharing='source', phrase='test', revision=revision)
            for url in ('missing.zip', 'https://huggingface.co/datasets/example/campus',
                        'https://www.modelscope.cn/models/example/campus'):
                with self.subTest(url=url), self.assertRaisesRegex(ValueError, 'GitHub'):
                    upload(url, sharing='source', phrase='test', revision='a'*40)
            send.assert_not_called()

    def test_local_zip_defaults_to_gallery_and_ignores_inactive_package_fields(self):
        with tempfile.TemporaryDirectory() as folder, patch('vibezoo.publish._upload') as send:
            path = Path(folder) / 'campus.zip'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('scene.gltf', '{}')
            for options in ({}, dict(sim_ready=False, platform='linux', task='Navigation', request='Walk')):
                with self.subTest(options=options):
                    upload(path, name='Campus', sharing='source', phrase='test', **options)
                    spec = send.call_args.args[1]
                    self.assertIs(spec['sim_ready'], False)
                    self.assertIs(spec['public_archive'], True)
                    self.assertTrue({'platform', 'task', 'request'}.isdisjoint(spec))

    def test_legacy_explicit_listing_flags_are_ignored(self):
        url = 'https://github.com/example/campus'
        with patch('vibezoo.publish._upload') as send:
            args = vars(parser().parse_args([
                'publish', url, '--sharing', 'source', '--no-sim-ready',
                '--platform', 'linux', '--task', 'Navigation', '--request', 'Walk',
            ]))
            args.pop('cmd')
            publish(**args, phrase='test')
            spec = send.call_args.args[1]
            self.assertIs(spec['sim_ready'], False)
            self.assertTrue({'platform', 'task', 'request'}.isdisjoint(spec))

    def test_removed_upload_options_never_start_a_job(self):
        with patch('vibezoo.publish.requests.Session') as http:
            for project in ('missing.zip', 'https://github.com/example/campus',
                            'https://huggingface.co/datasets/example/campus',
                            'https://modelscope.cn/models/example/campus'):
                for options in (dict(sim_ready=True), dict(sim_ready=True, task='Navigation', platform='linux'),
                                dict(platform='windows'), dict(task='Tracking'), dict(request='Walk')):
                    with self.subTest(project=project, options=options), self.assertRaisesRegex(ValueError,'package-ue5'):
                        upload(project, name='Campus', sharing='source', phrase='test', **options)
            with self.assertRaises(TypeError):
                upload('missing.zip', sharing='source', phrase='test', misspelled='Walk')
            http.assert_not_called()

    def test_invalid_urls_and_conflicting_terms_are_rejected_locally(self):
        base = 'https://huggingface.co/example/campus'
        with patch('vibezoo.publish.requests.Session') as session:
            for url in (
                'https://example.org/scene.zip', 'http://huggingface.co/example/campus',
                base + '/blob/main/scene.txt', base + '/resolve/main/%2e%2e/scene.zip',
                base + '/resolve/main/a%2Fb.zip', base + '?token=example',
                'https://www.modelscope.cn/datasets/UnrealZoo/VibeZoo',
            ):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    publish(url, sharing='source', sim_ready=False, phrase='test')
            with self.assertRaises(ValueError):
                publish(base, sharing='binary', sim_ready=False, phrase='test')
            with self.assertRaises(ValueError):
                publish(base, sharing='source', source_url=base, sim_ready=False, phrase='test')
            session.assert_not_called()

    def test_local_zip_name_and_size_boundary(self):
        self.assertEqual(MAX_DIRECT_BYTES, 2_000_000_000)
        with tempfile.TemporaryDirectory() as folder, patch('vibezoo.publish._upload') as upload:
            path = Path(folder) / 'campus.zip'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('scene.gltf', '{}')
            args = dict(sharing='source', phrase='test')
            with self.assertRaisesRegex(ValueError, '--name'):
                publish(path, **args)
            # Scale the limit down to the actual fixture instead of writing a 2 GB file.
            size = path.stat().st_size
            with patch('vibezoo.publish.MAX_DIRECT_BYTES', size - 1), self.assertRaisesRegex(ValueError, '2 GB'):
                publish(path, name='campus', **args)
            upload.assert_not_called()
            with patch('vibezoo.publish.MAX_DIRECT_BYTES', size):
                publish(path, name='campus', **args)
            upload.assert_called_once()
            self.assertEqual(upload.call_args.args[1]['size'], size)
