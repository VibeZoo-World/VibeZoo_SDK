from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zlib

import requests

from vibezoo import recipe, source


def info(body):
    return dict(size=len(body), sha256=sha256(body).hexdigest())


def encode(value):
    return json.dumps(value).encode()


def compress(body):
    return recipe.zstd.compress(body)


class MissingDecoderTests(unittest.TestCase):
    @patch.object(recipe, 'zstd', None)
    def test_missing_decoder_reports_installation_option(self):
        with self.assertRaisesRegex(RuntimeError, 'pip install zstandard'):
            recipe.restore({}, BytesIO())


@unittest.skipIf(recipe.zstd is None, 'Python 3.14 or zstandard required to exercise recipe decoding')
class RecipeTests(unittest.TestCase):
    def setUp(self):
        self.fetch = self.start_patch('vibezoo.recipe.requests.get')
        self.sleep = self.start_patch('vibezoo.recipe.time.sleep')
        self.fetch.side_effect = self.respond
        self.content = {}
        self.output = BytesIO()
        self.name = 'stage/model.blend'
        self.target = b'BLENDER-first-second-first'
        self.release = 'https://github.com/author/scene/releases/download/v1/'
        self.base = 'https://raw.githubusercontent.com/author/scene/v1/recipes/'

    def start_patch(self, name):
        mock = patch(name)
        self.addCleanup(mock.stop)
        return mock.start()

    def respond(self, url, **kwargs):
        self.assertTrue(kwargs['stream'])
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = 200
        content = self.content[url]
        response.iter_content.return_value = [content[:2], content[2:]]
        return response

    def prepare(self, fmt='zlib_json_blocks'):
        self.original = dict(name='model.blend', path=self.name, **info(self.target))
        self.record = self.original['recipe'] = dict(format=fmt, repository='author/scene',
                                                     tag='v1', pack_count=2, download_bytes=0)
        self.index = dict(files={self.name: info(self.target)}, packs=[])
        self.packs = self.index['packs']
        for i, body in enumerate((b'-second', b'elsewhere', b'BLENDER-first')):
            data = compress(body)
            name = f'p-{i}.zst'
            self.content[self.release + name] = data
            self.packs.append(dict(name=name, raw=len(body), **info(data)))
            if i != 1:
                self.record['download_bytes'] += len(data)
        self.layout = dict(blocks=[[0, 0, 7], [1, 0, 9], [2, 0, 7], [2, 7, 6]],
                           files={self.name: [2, 3, 0, 3]})
        if fmt == 'zlib_json_blocks':
            self.index.update(format=1, repository='author/scene', tag='v1')
        else:
            self.index['files'][self.name]['recipe'] = 'model.zst'
            for pack, begin, end in zip(self.packs, [0, 1, 2], [1, 2, 4]):
                pack.update(begin=begin, end=end)
            self.lengths = [7, 9, 7, 6]
        self.pin()

    def pin(self):
        if self.record['format'] == 'zlib_json_blocks':
            layout = zlib.compress(encode(self.layout))
            self.content[self.base + 'layout.zlib'] = layout
            self.index['layout_sha256'] = info(layout)['sha256']
        else:
            layout = compress(struct.pack('<4I', *self.lengths))
            sequence = compress(struct.pack('<4I', *self.layout['files'][self.name]))
            self.content[self.base + 'lengths.zst'] = layout
            self.content[self.base + 'model.zst'] = sequence
            self.record['sequence'] = info(sequence)
        self.record['layout'] = info(layout)
        index = encode(self.index)
        self.content[self.base + 'index.json'] = index
        self.record['index'] = info(index)

    def test_both_layouts_select_only_used_packs_and_restore_repeated_blocks(self):
        for fmt in ('zlib_json_blocks', 'zstd_uint32le_lengths'):
            with self.subTest(fmt=fmt):
                self.prepare(fmt)
                stream = BytesIO()
                self.fetch.reset_mock()
                digest = recipe.restore(self.original, stream)
                self.assertEqual(stream.getvalue(), self.target)
                self.assertEqual(stream.tell(), len(self.target))
                self.assertEqual(digest.hexdigest(), self.original['sha256'])
                fetched = [c.args[0] for c in self.fetch.call_args_list]
                self.assertCountEqual([u for u in fetched if u.startswith(self.release)],
                                      [self.release + 'p-0.zst', self.release + 'p-2.zst'])

    def test_reject_unsafe_urls_and_nonempty_output_before_get(self):
        self.prepare()
        existing = BytesIO(b'existing')
        with self.assertRaisesRegex(ValueError, 'empty'):
            recipe.restore(self.original, existing)
        self.assertEqual(existing.getvalue(), b'existing')
        for key, value in (('repository', 'owner/../project'), ('tag', '../x'),
                           ('repository', 'evil.com?foo/bar'), ('format', 'run_script')):
            self.prepare()
            self.record[key] = value
            with self.assertRaises(ValueError):
                recipe.restore(self.original, self.output)
        self.fetch.assert_not_called()

    def test_fail_before_pack_download_for_bad_layouts_or_missing_binding(self):
        for case in ('start', 'sequence', 'offset', 'count', 'name', 'entry', 'first', 'array'):
            with self.subTest(case=case):
                self.prepare('zstd_uint32le_lengths' if case in ('first', 'array') else 'zlib_json_blocks')
                if case == 'start':
                    self.layout['blocks'][0][1] = -1
                elif case == 'sequence':
                    self.layout['files'][self.name][-1] = -1
                elif case == 'offset':
                    self.layout['blocks'][3][1] += 1
                elif case == 'count':
                    self.record['pack_count'] += 1
                elif case == 'name':
                    self.packs[0]['name'] = '../foreign.zst'
                elif case == 'entry':
                    self.index['files'][self.name]['sha256'] = '0' * 64
                elif case == 'first':
                    self.packs[0]['begin'] = 1
                elif case == 'array':
                    self.layout['files'][self.name][0] = 4
                self.pin()
                with self.assertRaises(ValueError):
                    recipe.restore(self.original, self.output)
                self.assertFalse(any(c.args[0].startswith(self.release) for c in self.fetch.call_args_list))
                self.assertFalse(self.output.getvalue())

    def test_pin_mismatch_and_corrupt_frames_rollback(self):
        for kind in ('index', 'layout', 'pack', 'frame', 'expanded_size', 'whole'):
            with self.subTest(kind=kind):
                self.prepare()
                url = self.release + 'p-0.zst'
                if kind in ('index', 'layout'):
                    self.record[kind]['sha256'] = '0' * 64
                elif kind == 'pack':
                    self.content[url] += b'junk'
                elif kind in ('frame', 'expanded_size'):
                    bad = b'bad-frame' if kind == 'frame' else compress(b'-second-long')
                    self.record['download_bytes'] += len(bad) - self.packs[0]['size']
                    self.content[url] = bad
                    self.packs[0].update(info(bad))
                    self.pin()
                else:
                    self.original['sha256'] = '0' * 64
                    self.index['files'][self.name]['sha256'] = '0' * 64
                    self.pin()
                with self.assertRaises(ValueError):
                    recipe.restore(self.original, self.output)
                self.assertEqual(self.output.getvalue(), b'')

    def test_interrupted_pack_retries_without_duplicate_output(self):
        self.prepare()
        retries = 0

        def intermittent(url, **kwargs):
            nonlocal retries
            if url.endswith('/p-0.zst') and retries < 2:
                retries += 1
                raise requests.exceptions.ConnectionError()
            return self.respond(url, **kwargs)

        self.fetch.side_effect = intermittent
        recipe.restore(self.original, self.output)
        self.assertEqual(self.output.getvalue(), self.target)
        self.assertEqual(self.sleep.call_count, 2)

    @patch('vibezoo.original.requests.post')
    def test_source_uses_recipe_instead_of_code_zip_and_cleans_failed_output(self, lookup):
        self.prepare()
        record = dict(id='a-scene', original_status='verified_recipe', download_kind='verified_recipe',
                      original_file=self.original, source_archive_url='https://example.org/code.zip')
        lookup.return_value.json.return_value = dict(result=dict(structuredContent=record))
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / 'model.blend'
            with self.assertRaises(ValueError):
                source('a-scene', output=dest.with_suffix('.zip'))
            self.fetch.assert_not_called()
            self.record['download_bytes'] += 1
            with self.assertRaisesRegex(ValueError, 'byte total'):
                source('a-scene', output=dest)
            self.assertEqual(list(dest.parent.iterdir()), [])
            self.record['download_bytes'] -= 1
            saved = source('a-scene', output=dest)
            self.assertEqual(saved['saved_kind'], 'verified_recipe')
            self.assertEqual(saved['saved_bytes'], len(self.target))
            self.assertEqual(saved['saved_sha256'], sha256(self.target).hexdigest())
            self.assertEqual(dest.read_bytes(), self.target)
