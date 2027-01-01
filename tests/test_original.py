from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import requests
import vibezoo
from vibezoo.__main__ import main, parser


def archive(files, revision=''):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as z:
        z.comment = revision.encode('ascii')
        for name, content in files.items():
            z.writestr(name, content)
    return output.getvalue()


def digest(data):
    return hashlib.sha256(data).hexdigest()


class OriginalAssetTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output = Path(self.directory.name) / 'asset.glb'
        self.metadata = dict(id='a-sample', source_url='https://example.org/project',
                             download_url='https://example.org/model.glb')
        self.lookup = self.enter_mock('post')
        self.lookup.return_value.json.return_value = dict(result=dict(structuredContent=self.metadata))
        self.fetch = self.enter_mock('get')
        self.file = self.fetch.return_value.__enter__.return_value
        self.file.status_code = 200
        self.file.headers = {}
        self.file.iter_content.return_value = [b'glTF', b'payload']

    def enter_mock(self, method):
        mock = patch('vibezoo.original.requests.' + method)
        self.addCleanup(mock.stop)
        return mock.start()

    def test_site_proxy_requires_explicit_available_decision_but_upstream_does_not(self):
        self.metadata.update(download_transport='proxy', proxy_download='blocked', decision=False)
        with self.assertRaisesRegex(ValueError, 'site cannot provide'):
            vibezoo.source('a-sample', output=self.output)
        self.fetch.assert_not_called()
        for value in (False, None, 'true', 1):
            self.metadata.update(proxy_download='allowed', decision=value)
            with self.assertRaisesRegex(ValueError, 'site cannot provide'):
                vibezoo.source('a-sample', output=self.output)
        self.fetch.assert_not_called()
        self.metadata.update(download_transport='upstream', proxy_download='blocked', decision=False)
        saved = vibezoo.source('a-sample', output=self.output)
        self.assertEqual(saved['saved_bytes'], len(b'glTFpayload'))
        self.assertEqual(self.fetch.call_args.args[0], self.metadata['download_url'])

    def test_licensed_bundle_is_a_zip_not_the_original_file(self):
        body = archive({'model.glb': b'glTF model', 'LICENSE.txt': b'license'})
        self.file.iter_content.return_value = [body]
        self.metadata.update(download_transport='proxy', proxy_download='allowed', decision=True,
                             download_kind='licensed_bundle', download_filename='a-sample.zip',
                             original_status='verified_parts',
                             original_file=dict(name='model.blend', size=1, sha256='0'*64, parts=[]),
                             verified_entry=dict(path='model.glb', size=1, sha256='0'*64),
                             download_bytes=1, sha256='0'*64)
        with self.assertRaisesRegex(ValueError, r'\.zip'):
            vibezoo.source('a-sample', output=self.output)
        self.fetch.assert_not_called()
        result = vibezoo.source('a-sample', output=self.output.with_suffix('.zip'))
        self.assertEqual(result['saved_kind'], 'licensed_bundle')
        self.assertFalse(result['original_verified'])
        self.assertEqual(result['saved_sha256'], digest(body))
        self.assertEqual(self.output.with_suffix('.zip').read_bytes(), body)

    def test_licensed_bundle_rejects_unsafe_filename(self):
        self.metadata.update(download_transport='proxy', proxy_download='allowed', decision=True,
                             download_kind='licensed_bundle')
        for filename in (None, '../asset.zip', 'folder\\asset.zip', 'CON.zip', 'bad?.zip', 'asset.blend'):
            self.metadata['download_filename'] = filename
            with self.assertRaisesRegex(ValueError, 'filename'):
                vibezoo.source('a-sample', output=self.output.with_suffix('.zip'))
        self.metadata.update(download_filename='asset.zip', download_transport='upstream')
        with self.assertRaisesRegex(ValueError, 'site proxy'):
            vibezoo.source('a-sample', output=self.output.with_suffix('.zip'))
        self.fetch.assert_not_called()

    def test_blocked_proxy_keeps_author_parts_available_for_local_restoration(self):
        parts = [b'BLENDER', b'-data']
        self.metadata.update(download_transport='proxy', proxy_download='blocked', decision=False,
                             download_url=None, original_status='verified_parts', download_kind='verified_parts',
                             original_file=dict(name='model.blend', size=sum(map(len, parts)),
                                 sha256=digest(b''.join(parts)),
                                 parts=[dict(url=f'https://author.example/{i}', size=len(p), sha256=digest(p))
                                        for i, p in enumerate(parts)]))
        self.file.iter_content.side_effect = [[part] for part in parts]
        dest = self.output.with_suffix('.blend')
        result = vibezoo.source('a-sample', output=dest)
        self.assertTrue(result['original_verified'])
        self.assertEqual(dest.read_bytes(), b''.join(parts))

    def test_blocked_proxy_keeps_local_recipe_and_author_source_archive(self):
        body = b'BLENDER-data'
        self.metadata.update(download_transport='none', proxy_download='unknown', decision=False,
                             download_url=None, original_status='verified_recipe', download_kind='verified_recipe',
                             source_archive_url='https://author.example/source.zip',
                             original_file=dict(name='model.blend', size=len(body), sha256=digest(body)))
        def restore(original, stream):
            stream.write(body)
            return hashlib.sha256(body)
        dest = self.output.with_suffix('.blend')
        with patch('vibezoo.recipe.restore', side_effect=restore):
            result = vibezoo.source('a-sample', output=dest)
        self.assertTrue(result['original_verified'])
        self.assertEqual(dest.read_bytes(), body)
        zip_body = archive({'source.py': b'# source'})
        self.file.iter_content.return_value = [zip_body]
        saved = vibezoo.source('a-sample', output=self.output.with_suffix('.zip'), source_archive=True)
        self.assertEqual(saved['saved_kind'], 'source_code')
        self.assertEqual(self.fetch.call_args.args[0], self.metadata['source_archive_url'])

    def test_web_scene_requires_exact_reviewed_html_release_and_never_executes(self):
        content = b'<!doctype html><html><canvas></canvas></html>'
        project = 'https://github.com/studio/campus'
        asset = project + '/releases/download/v1.2/Main.html'
        entry = dict(path='Main.html', size=len(content), sha256=digest(content))
        self.metadata.update(download_url=asset, source_url=project+'/releases/tag/v1.2',
                             download_kind='repository_file', original_status='entry_verified',
                             download_bytes=len(content), sha256=digest(content), verified_entry=entry)
        self.file.iter_content.return_value = [content]
        dest = self.output.with_suffix('.html')
        verified = self.metadata.copy()
        for change in (dict(source_url=project+'2'), dict(source_url=project+'/releases/tag/v2'),
                       dict(sha256=''), dict(download_bytes=None), dict(verified_entry=None),
                       dict(verified_entry=entry | dict(path='other.html')), dict(original_status='unverified'),
                       dict(download_url='https://example.org/Main.html')):
            self.metadata.update(verified | change)
            with self.assertRaisesRegex(ValueError, 'verified HTML'):
                vibezoo.source('a-sample', output=dest)
            self.assertFalse(dest.exists())
        self.fetch.assert_not_called()
        self.metadata.update(verified)
        self.file.headers = {'Content-Type':'text/html;charset=UTF-8'}
        self.file.iter_content.return_value = [content.replace(b'canvas',b'script')]
        with self.assertRaises(ValueError):
            vibezoo.source('a-sample', output=dest)
        self.assertFalse(dest.exists())
        self.file.iter_content.return_value = [content]
        result = vibezoo.source('a-sample', output=dest)
        self.assertTrue(result['original_verified'])
        self.assertEqual(dest.read_bytes(), content)

    def test_unverified_output_never_becomes_html(self):
        for ext in ('.html','.htm','.xhtml','.HTML'):
            dest = self.output.with_suffix(ext)
            with self.assertRaisesRegex(ValueError, 'verified HTML'):
                vibezoo.source('a-sample', output=dest)
            self.assertFalse(dest.exists())
        self.fetch.assert_not_called()

    def test_bom_prefixed_html_is_not_a_generic_download(self):
        dest = self.output.with_suffix('.bin')
        self.file.iter_content.return_value = [b'\xef\xbb\xbf \n<!DoCtYpe html><html>Missing</html>']
        with self.assertRaisesRegex(ValueError, 'web page'):
            vibezoo.source('a-sample', output=dest)
        self.assertFalse(dest.exists())

    def texture_manifest(self):
        body = json.dumps({'asset': {'version': '2.0'},
                           'images': [{'uri': '../../shared/tree.ktx2'},
                                      {'uri': 'leaf.png'}, {'bufferView': 0}]}).encode()
        body += b' ' * (-len(body) % 4)
        glb = b'glTF\x02\0\0\0' + (20 + len(body)).to_bytes(4, 'little') + len(body).to_bytes(4, 'little') + b'JSON' + body
        prefix = 'https://raw.githubusercontent.com/example/trees/' + 'd' * 40 + '/'
        files = {'art/trees/large/tree.glb': glb, 'art/shared/tree.ktx2': b'texture', 'art/trees/large/leaf.png': b'leaf'}
        entry, *images = [dict(path=key, size=len(data), sha256=digest(data), url=prefix + key)
                          for key, data in files.items()]
        url = entry.pop('url')
        self.metadata.update(download_kind='repository_file', original_status='entry_verified',
                             download_url=url, download_bytes=len(glb), sha256=entry['sha256'], verified_entry=entry,
                             dependency_count=len(images), dependencies=images)
        self.file.iter_content.side_effect = [[raw] for raw in files.values()]
        return files

    def test_zip_keeps_the_original_glb_and_its_verified_relative_paths(self):
        files = self.texture_manifest()
        dest = self.output.with_suffix('.zip')
        result = vibezoo.source('a-sample', output=dest, with_dependencies=True)
        self.assertEqual(result['saved_kind'], 'model_with_textures')
        self.assertEqual(result['saved_entry'], next(iter(files)))
        self.assertEqual(result['saved_sha256'], digest(dest.read_bytes()))
        self.assertTrue(result['original_verified'])
        self.assertTrue(all(call.kwargs['allow_redirects'] is False for call in self.fetch.call_args_list))
        with zipfile.ZipFile(dest) as z:
            self.assertEqual({key: z.read(key) for key in z.namelist()}, files)
            self.assertIsNone(z.testzip())
        self.assertTrue(parser().parse_args(['source', 'a-sample', '--with-dependencies', '--output', 'model.zip']).with_dependencies)
        # The individual GLB is still an option. A new download never overwrites a prior archive.
        with self.assertRaises(FileExistsError):
            vibezoo.source('a-sample', output=dest, with_dependencies=True)
        self.texture_manifest()
        raw = vibezoo.source('a-sample', output=self.output)
        self.assertEqual(raw['saved_kind'], 'repository_file')
        self.assertEqual(self.output.read_bytes(), next(iter(files.values())))

    def gltf_manifest(self, **override):
        document = {
            'asset': {'version': '2.0'},
            'extensionsRequired': ['EXT_meshopt_compression'],
            'buffers': [{'uri': './mesh.bin', 'byteLength': 4},
                        {'byteLength': 48, 'extensions': {'EXT_meshopt_compression': {'fallback': True}}}],
            'images': [{'uri': '../shared/paint.webp'}, {'bufferView': 0}],
            **override,
        }
        files = {'models/tree/scene.gltf': json.dumps(document).encode(),
                 'models/tree/mesh.bin': b'mesh', 'models/shared/paint.webp': b'paint'}
        version = 'd' * 40
        prefix = 'https://raw.githubusercontent.com/example/trees/' + version + '/'
        entry, *related = [dict(path=path, size=len(data), sha256=digest(data), url=prefix + path)
                           for path, data in files.items()]
        self.metadata.update(original_status='entry_verified', download_kind='project_bundle',
                             download_url='https://codeload.github.com/example/trees/zip/' + version,
                             model_entry_url=entry.pop('url'), verified_entry=entry,
                             dependencies=related, dependency_count=len(related))
        self.file.iter_content.side_effect = [[data] for data in files.values()]
        return files

    def test_gltf_with_meshopt_saves_a_portable_zip_and_keeps_project_default(self):
        files = self.gltf_manifest()
        output = self.output.with_suffix('.zip')
        result = vibezoo.source('a-sample', output=output, with_dependencies=True)
        self.assertEqual(result['saved_kind'], 'model_with_dependencies')
        self.assertEqual(result['saved_entry'], next(iter(files)))
        self.assertEqual(result['saved_sha256'], digest(output.read_bytes()))
        self.assertTrue(result['original_verified'])
        self.assertEqual([call.args[0] for call in self.fetch.call_args_list],
                         [self.metadata['model_entry_url'], *(item['url'] for item in self.metadata['dependencies'])])
        with zipfile.ZipFile(output) as z:
            self.assertEqual({key: z.read(key) for key in z.namelist()}, files)
        full = archive({**{'trees-main/' + key: value for key, value in files.items()},
                        'trees-main/README.md': b'Author instructions'}, 'd' * 40)
        self.file.iter_content.side_effect = [[full]]
        project = output.with_name('project.zip')
        result = vibezoo.source('a-sample', output=project)
        self.assertEqual(self.fetch.call_args.args[0], self.metadata['download_url'])
        self.assertEqual(project.read_bytes(), full)
        self.assertTrue(result['original_verified'])

    def test_gltf_invalid_references_stop_before_downloading_siblings(self):
        output = self.output.with_suffix('.zip')
        for override in (
                dict(extensionsRequired=[]), dict(asset={'version': '1.0'}),
                dict(buffers=[dict(uri='mesh.bin', byteLength=3)]),
                dict(buffers=[dict(uri='mesh.bin', byteLength=4), dict(byteLength=48)]),
                dict(buffers=[dict(uri='../shared/paint.webp', byteLength=5)]),
                dict(images=[dict(uri='./mesh.bin'), dict(uri='../shared/paint.webp')]),
                dict(images=[dict(uri='../../../shared/paint.webp')]),
                dict(images=[dict(uri='https://example.org/other.webp')]),
                dict(images=[])):
            with self.subTest(override=override):
                self.gltf_manifest(**override)
                self.fetch.reset_mock()
                with self.assertRaises(ValueError):
                    vibezoo.source('a-sample', output=output, with_dependencies=True)
                self.fetch.assert_called_once()
                self.assertFalse(output.exists())

    def test_gltf_different_project_or_revision_is_not_fetched(self):
        output = self.output.with_suffix('.zip')
        for part, replacement in [('example/trees', 'example/flowers'), ('d' * 40, 'f' * 40)]:
            self.gltf_manifest()
            self.metadata['download_url'] = self.metadata['download_url'].replace(part, replacement)
            with self.assertRaises(ValueError):
                vibezoo.source('a-sample', output=output, with_dependencies=True)
        self.fetch.assert_not_called()
        self.assertFalse(output.exists())

    def test_reject_unsafe_or_mixed_revision_textures_before_fetch(self):
        for key, value in [('url', 'https://example.org/other.png'), ('path', '../escape.png'),
                           ('path', 'NUL.png'), ('path', 'file:other.jpg'), ('path', 'test.js'),
                           ('size', 65 << 20), ('sha256', 'short')]:
            with self.subTest(key=key, value=value):
                self.texture_manifest()
                im = self.metadata['dependencies'][0]
                if key == 'path':
                    im['url'] = self.metadata['download_url'].split('art/')[0] + value
                im[key] = value
                with self.assertRaises(ValueError):
                    vibezoo.source('a-sample', output=self.output.with_suffix('.zip'), with_dependencies=True)
        self.fetch.assert_not_called()

    def test_invalid_or_partial_sets_leave_no_zip(self):
        dest = self.output.with_suffix('.zip')
        for error in ('count', 'missing', 'wrong', 'extra', 'offline', 'bad_header'):
            with self.subTest(error=error):
                files = self.texture_manifest()
                data = list(files.values())
                if error == 'count':
                    self.metadata['dependency_count'] += 1
                if error == 'missing':
                    self.metadata['dependencies'].pop()
                    self.metadata['dependency_count'] = 1
                if error in ('wrong', 'extra'):
                    data[-1] = b'fail' if error == 'wrong' else b'leaf!'
                if error == 'bad_header':
                    data[0] = b'ERR!' + data[0][4:]
                    self.metadata['verified_entry']['sha256'] = self.metadata['sha256'] = digest(data[0])
                self.file.iter_content.side_effect = [[d] for d in data[:-1]] + [
                    requests.Timeout() if error == 'offline' else [data[-1]]]
                with self.assertRaises((ValueError, requests.Timeout)):
                    vibezoo.source('a-sample', output=dest, with_dependencies=True)
                self.assertFalse(dest.exists())

    def test_unverified_bundle_is_a_saved_zip_only(self):
        self.metadata.update(download_kind='project_bundle', original_status='unverified_bundle')
        self.file.iter_content.return_value = [archive({'repo/README.md': b'Project'})]
        saved = vibezoo.source('a-sample', output=self.output.with_suffix('.zip'))
        self.assertFalse(saved['original_verified'])
        self.assertEqual(saved['saved_kind'], 'unverified_bundle')

    def test_lookup_only(self):
        self.assertEqual(vibezoo.source('a-sample'), self.metadata)
        self.lookup.assert_called_once()
        self.assertEqual(self.lookup.call_args.args[0], 'https://vibezoo.world/mcp?lang=en')
        self.assertEqual(self.lookup.call_args.kwargs['json']['params'],
                         dict(name='get_source_url', arguments={'asset_id': 'a-sample'}))
        self.fetch.assert_not_called()
        opts = parser().parse_args(['source', 'a-sample'])
        self.assertIsNone(opts.output)
        self.assertFalse(hasattr(opts, 'platform'))

    def test_download_preserves_existing_file(self):
        self.metadata.update(sha256=hashlib.sha256(b'glTFpayload').hexdigest(), download_bytes=11)
        result = vibezoo.source('a-sample', output=self.output)
        self.assertEqual(self.output.read_bytes(), b'glTFpayload')
        self.assertEqual(result['saved_sha256'], self.metadata['sha256'])
        with self.assertRaises(FileExistsError):
            vibezoo.source('a-sample', output=self.output)
        self.fetch.assert_called_once()
        self.assertEqual(self.fetch.call_args.args[0], self.metadata['download_url'])

    def test_restricted_or_unavailable(self):
        self.metadata['download_url'] = None
        for reason in ('rights_reserved', 'source_unavailable'):
            self.metadata['download_unavailable_reason'] = reason
            self.assertEqual(vibezoo.source('a-sample')['download_unavailable_reason'], reason)
            with self.assertRaises(ValueError):
                vibezoo.source('a-sample', output=self.output)
        self.lookup.return_value.json.return_value = dict(result=dict(isError=True))
        with self.assertRaises(ValueError):
            vibezoo.source('a-sample', output=self.output)
        self.fetch.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_reject_invalid_downloads_and_clean_up(self):
        self.lookup.return_value.json.return_value = dict(result=dict(content=[dict(text=json.dumps(self.metadata))]))
        for body in (b'', b'<!DOCTYPE html>', b'version https://git-lfs.github.com/spec/v1'):
            self.file.iter_content.return_value = [body]
            with self.assertRaises(ValueError):
                vibezoo.source('a-sample', output=self.output)
            self.assertFalse(self.output.exists())
        self.file.iter_content.return_value = [b'glTF']
        for mismatch in (dict(download_bytes=100), dict(sha256='0'*64)):
            self.lookup.return_value.json.return_value = dict(result=dict(structuredContent={**self.metadata, **mismatch}))
            with self.assertRaises(ValueError):
                vibezoo.source('a-sample', output=self.output)
            self.assertFalse(self.output.exists())

    def test_wrong_asset_and_invalid_id(self):
        with self.assertRaises(ValueError):
            vibezoo.source('../internal')
        self.lookup.assert_not_called()
        with self.assertRaises(ValueError):
            vibezoo.source('a-other', output=self.output)
        self.fetch.assert_not_called()

    def test_file_contents_cannot_be_renamed_to_another_format(self):
        project = archive({'project.blend': b'BLENDER-data'})
        for suffix, payload in (('.glb', project), ('.blend', project), ('.zip', b'glTF'),
                                ('.blend', b'glTF'), ('.glb', b'BLENDER-data'),
                                ('.zip', b'PK\x03\x04broken'), ('.zip', archive({}))):
            with self.subTest(suffix=suffix, header=payload[:8]):
                self.file.iter_content.return_value = [payload]
                output = self.output.with_suffix(suffix)
                with self.assertRaises(ValueError):
                    vibezoo.source('a-sample', output=output)
                self.assertFalse(output.exists())

    def test_known_extension_or_absent_code_archive_rejects_before_fetch(self):
        for kind, url, suffix in (
                ('repository_file', 'https://example.org/house%2Eglb?download=true', '.blend'),
                ('project_bundle', 'https://example.org/house.zip', '.glb')):
            self.metadata.update(download_kind=kind, download_url=url)
            with self.assertRaises(ValueError):
                vibezoo.source('a-sample', output=self.output.with_suffix(suffix))
        with self.assertRaises(ValueError):
            vibezoo.source('a-sample', output=self.output.with_suffix('.zip'), source_archive=True)
        self.fetch.assert_not_called()

    def test_code_archive_requires_explicit_cli_option_and_matching_revision(self):
        revision = 'd' * 40
        url = f'https://github.com/example/repo/archive/{revision}.zip'
        self.metadata.update(download_kind='project_source', source_archive_url=url, download_url=None)
        dest = self.output.with_suffix('.zip')
        self.assertFalse(parser().parse_args(['source', 'a-sample']).source_archive)
        for status in ('generator_only', 'different_release'):
            self.metadata['original_status'] = status
            with self.assertRaisesRegex(ValueError, '--source-archive'):
                vibezoo.source('a-sample', output=dest)
        with self.assertRaises(ValueError):
            vibezoo.source('a-sample', output=self.output.with_suffix('.blend'), source_archive=True)
        self.fetch.assert_not_called()
        files = {'repo/src/generator.py': b'raise AssertionError'}
        for wrong in ('a' * 40, ''):
            self.file.iter_content.return_value = [archive(files, wrong)]
            with self.assertRaises(ValueError):
                vibezoo.source('a-sample', output=dest, source_archive=True)
        self.assertFalse(dest.exists())
        body = archive(files, revision)
        self.file.iter_content.return_value = [body]
        argv = ['vibezoo', 'source', 'a-sample', '--source-archive', '--output', str(dest)]
        with patch.object(sys, 'argv', argv), redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(main(), 0)
        saved = json.loads(stdout.getvalue())
        self.assertEqual(saved['saved_kind'], 'source_code')
        self.assertEqual(saved['saved_sha256'], digest(body))
        self.assertEqual(dest.read_bytes(), body)
        self.assertEqual(self.fetch.call_args.args[0], url)

    def test_pinned_github_bundles_must_match_archive_and_project_page(self):
        revision = 'Ab' * 32
        page = 'https://github.com/example/repo/tree/' + revision.lower()
        files = {'repo/scene.glb': b'glTF asset'}
        dest = self.output.with_suffix('.zip')
        for url, source_archive in (
            (f'https://github.com/example/repo/archive/{revision}.zip', True),
            (f'https://github.com/example/repo/archive/{revision}.zip?download=1', False),
            (f'https://codeload.github.com/example/repo/zip/{revision}', False),
        ):
            with self.subTest(url=url):
                self.metadata.update(download_kind='project_bundle', download_url=url, source_archive_url=url)
                for source_url, comment in ((page, ''), (page, 'b'*64), (page, 'a'*40),
                                            (page.replace('/repo/', '/other/'), revision),
                                            (page.replace(revision.lower(), 'f'*64), revision)):
                    self.metadata['source_url'] = source_url
                    self.file.iter_content.return_value = [archive(files, comment)]
                    with self.assertRaises(ValueError):
                        vibezoo.source('a-sample', output=dest, source_archive=source_archive)
                    self.assertFalse(dest.exists())
                self.metadata['source_url'] = page
                body = archive(files, revision.upper()+'\r\n')
                self.file.iter_content.return_value = [body]
                saved = vibezoo.source('a-sample', output=dest, source_archive=source_archive)
                self.assertEqual(saved['saved_sha256'], digest(body))
                self.assertEqual(dest.read_bytes(), body)
                dest.unlink()

    def split_file(self):
        chunks = (b'BLENDER-', b'part-two', b'part-three')
        body = b''.join(chunks)
        parts = [dict(url=f'https://example.org/room.blend.{i:03d}', size=len(chunk), sha256=digest(chunk))
                 for i, chunk in enumerate(chunks, 1)]
        self.metadata.update(original_status='verified_parts', download_kind='verified_parts',
                             original_file=dict(name='room.blend', parts=parts, size=len(body), sha256=digest(body)))
        return chunks, self.output.with_suffix('.blend')

    @patch('vibezoo.original.time.sleep')
    def test_split_resume_rolls_back_partial_and_corrupt_attempts(self, sleep):
        chunks, dest = self.split_file()

        def interrupted():
            yield b'part-'
            raise requests.exceptions.ChunkedEncodingError('interrupted part')

        self.file.iter_content.side_effect = [
            [chunks[0]], interrupted(), [b'bad-part'], [chunks[1]], [chunks[2]]]
        saved = vibezoo.source('a-sample', output=dest)
        self.assertEqual(dest.read_bytes(), b''.join(chunks))
        self.assertEqual(saved['saved_sha256'], self.metadata['original_file']['sha256'])
        self.assertEqual(saved['saved_bytes'], len(dest.read_bytes()))
        self.assertEqual(sleep.call_count, 2)
        urls = [p['url'] for p in self.metadata['original_file']['parts']]
        self.assertEqual([c.args[0] for c in self.fetch.call_args_list],
                         [urls[0], urls[1], urls[1], urls[1], urls[2]])

    @patch('vibezoo.original.time.sleep')
    def test_split_retry_exhaustion_and_whole_file_hash_cleanup(self, sleep):
        chunks, dest = self.split_file()
        self.file.iter_content.side_effect = [[chunks[0]], [b'short'], [b'bad-part'], [b'bad-part']]
        with self.assertRaises(ValueError):
            vibezoo.source('a-sample', output=dest)
        self.assertEqual(self.fetch.call_count, 4)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(list(dest.parent.iterdir()), [])
        self.metadata['original_file']['sha256'] = '0' * 64
        self.file.iter_content.side_effect = [[chunk] for chunk in chunks]
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            vibezoo.source('a-sample', output=dest)
        self.assertEqual(list(dest.parent.iterdir()), [])

    def test_split_manifest_is_not_used_for_explicit_source_zip(self):
        _, dest = self.split_file()
        self.metadata['original_file']['size'] += 1
        with self.assertRaises(ValueError):
            vibezoo.source('a-sample', output=dest)
        self.fetch.assert_not_called()
        revision = 'a' * 40
        url = f'https://github.com/example/project/archive/{revision}.zip'
        self.metadata.update(source_archive_url=url, sha256='f' * 64, download_bytes=999)
        body = archive({'project/README.md': b'source'}, revision)
        self.file.iter_content.return_value = [body]
        saved = vibezoo.source('a-sample', output=dest.with_suffix('.zip'), source_archive=True)
        self.fetch.assert_called_once()
        self.assertEqual(self.fetch.call_args.args[0], url)
        self.assertEqual(saved['saved_sha256'], digest(body))

    def test_bundle_requires_one_exact_entry_with_matching_size_and_digest(self):
        entry, model = 'scene/out/campus.blend', b'BLENDER-campus'
        self.metadata.update(download_kind='project_bundle', download_url='https://example.org/archive.zip',
                             verified_entry=dict(path=entry, size=len(model), sha256=digest(model)))
        dest = self.output.with_suffix('.zip')
        for files in ({'other/campus.blend': model}, {entry: model[:-1]},
                      {entry: model[:-1] + b'X'}, {'one/'+entry: model, 'two/'+entry: model}):
            with self.subTest(entries=list(files)):
                self.file.iter_content.return_value = [archive(files)]
                with self.assertRaises(ValueError):
                    vibezoo.source('a-sample', output=dest)
                self.assertFalse(dest.exists())
        for prefix in ('', 'repository-commit/'):
            body = archive({prefix + entry: model, prefix + 'scene/textures/wall.png': b'image'})
            self.file.iter_content.return_value = [body]
            output = dest.with_name(prefix.rstrip('/') + 'asset.zip')
            saved = vibezoo.source('a-sample', output=output)
            self.assertEqual(saved['saved_kind'], 'project_bundle')
            self.assertEqual(saved['saved_sha256'], digest(body))
            self.assertEqual(output.read_bytes(), body)
