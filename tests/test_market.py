"""Reproducible market projects, navigation, crowd schedules and RGB controls."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from importlib.util import find_spec
from pathlib import Path
import re
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np
from PIL import Image

import vibezoo
from vibezoo import experiments, market, navlab, project
from vibezoo.__main__ import parser
from vibezoo.pace import PaceTracker
from vibezoo.scoring import intersects


def generated(seed):
    return market.build(seed, project.campus('market'))


class TideMarket(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg, cls.model = generated(42)

    def test_repeatability_and_placements(self):
        self.assertEqual(generated(42), (self.cfg, self.model))
        other, glb = generated(2**32 - 1)
        self.assertNotEqual(other['walls_cm'], self.cfg['walls_cm'])
        self.assertNotEqual(other['merchants'], self.cfg['merchants'])
        for cfg, raw in ((other, glb), (self.cfg, self.model)):
            self.assertEqual(cfg['dependencies']['level.glb'], hashlib.sha256(raw).hexdigest())
            self.assertLess(len(raw), 16 * 1024**2)
            self.assertTrue(cfg['license'].startswith('Set your license'))
            self.assertEqual(len(cfg['merchants']), 8)
            self.assertEqual(set(cfg['merchants']), set(market.TRADERS))
            self.assertEqual(set(cfg['scenarios']), {'crossing', 'quiet'})
            self.assertEqual(len(cfg['views']), 4)
            self.check_placements(cfg)
        for seed in (-1, 2**32, True, 1.0, '2'):
            with self.assertRaises(ValueError):
                generated(seed)

    def check_placements(self, cfg):
        boxes = cfg['geometry']
        walls = cfg['walls_cm']
        self.assertEqual(len(boxes), len(set(b['id'] for b in boxes)))
        projected = []
        for box in boxes:
            if box['solid']:
                x, y, _ = box['center']
                dx, dy, _ = box['size']
                projected.append((x - dx / 2, y - dy / 2, x + dx / 2, y + dy / 2))
        np.testing.assert_allclose(projected, walls)

        def clear(a, b=None, r=35):
            self.assertFalse(
                any(intersects(a, b if b is not None else a, w, r) for w in walls), (a, b, r)
            )

        for name, stall in cfg['merchants'].items():
            self.assertEqual(stall['prices'], list(market.PRICES[name]))
            self.assertEqual(len(stall['prices']), 3)
            self.assertGreater(min(stall['prices']), 0)
            for field in ('customer', 'back'):
                x, z = stall[field]
                clear((-100 * z, 100 * x))
            self.assertGreater(stall['location'][0] * stall['yaw'], 0)
        for view in cfg['views']:
            x, _, z = view['eye']
            clear((-100 * z, 100 * x))
        start, target, end = cfg['safe_start']
        clear(start, end)
        clear(start, cfg['navigation']['goal'])
        clear(cfg['push']['position'], cfg['push']['goal'])
        duration = max(cfg['horizon'].values()) * 0.14
        tracking = cfg['horizon']['person_following'] * 0.14
        clear(target, [target[0] + tracking * cfg['tracking']['target_speed'] * 1.1, 0])
        for people in (cfg['crowd'], cfg['scenarios']['crossing']['crowd']):
            for ped in people:
                x, y, _ = ped['position']
                vy = ped['speed'] * np.sin(np.deg2rad(ped['heading']))
                clear((x, y), (x, y + duration * vy), 25)
                # Bound minimum separation of moving actors continuously.
                for origin, v, r in ((target[0], 81, 50), (target[0], 99, 50), (start[0], 93, 60)):
                    rel = np.array([x - origin, y])
                    vel = np.array([-v, vy])
                    t = np.clip(-rel.dot(vel) / vel.dot(vel), 0, duration)
                    self.assertGreater(np.linalg.norm(rel + t * vel), r)

    def test_glb_stalls_price_atlas_and_contact_envelopes(self):
        data = self.model
        magic, version, size, n, tag = struct.unpack_from('<4sIII4s', data)
        self.assertEqual((magic, version, size, tag), (b'glTF', 2, len(data), b'JSON'))
        doc = json.loads(data[20 : 20 + n])
        self.assertEqual(doc['scenes'][0]['name'], 'Tide Market')
        self.assertEqual(doc['asset']['extras']['layout_seed'], 42)
        self.assertFalse(any('uri' in obj for obj in doc['buffers'] + doc['images']))
        self.assertEqual(len(doc['nodes']), len(set(node['name'] for node in doc['nodes'])))
        self.assertEqual(doc['buffers'][0]['byteLength'], len(data) - 28 - n)

        def view(index):
            item = doc['bufferViews'][index]
            a = 28 + n + item['byteOffset']
            b = a + item['byteLength']
            self.assertEqual(a % 4, 0)
            self.assertLessEqual(b, len(data))
            return memoryview(data)[a:b]

        def array(index):
            attr = doc['accessors'][index]
            dtype = {5121: 'u1', 5123: '<u2', 5125: '<u4', 5126: '<f4'}[attr['componentType']]
            values = np.frombuffer(view(attr['bufferView']), dtype=dtype).reshape(attr['count'], -1)
            self.assertTrue(np.isfinite(values).all())
            return values

        materials = {m['name'] for m in doc['materials']}
        self.assertTrue({'paving', 'skylight', 'tickets', 'seal', 'clock'} <= materials)
        for code in market.TRADERS:
            self.assertIn('board_' + code, materials)
        for item in doc['images']:
            with Image.open(io.BytesIO(view(item['bufferView']))) as im:
                self.assertEqual(im.format, 'PNG')
                im.verify()
        proxies = {b['id']: b for b in self.cfg['geometry']}
        names = set()
        tickets = 0
        for mesh in doc['meshes']:
            name = mesh['name']
            for part in mesh['primitives']:
                material = doc['materials'][part['material']]
                attr = part['attributes']
                xyz = array(attr['POSITION'])
                normals = array(attr['NORMAL'])
                np.testing.assert_allclose(np.linalg.norm(normals, axis=1), 1.0, atol=1e-5)
                indices = array(part['indices']).reshape(-1, 3)
                self.assertLess(indices.max(), len(xyz))
                verts = xyz[indices].astype(float)
                face = np.cross(verts[:, 1] - verts[:, 0], verts[:, 2] - verts[:, 0])
                self.assertTrue(np.all(np.linalg.norm(face, axis=1) > 1e-8))
                if not material.get('doubleSided'):
                    self.assertTrue(np.all((face * normals[indices].mean(axis=1)).sum(axis=1) > 0))
                if name.startswith('Stand '):
                    names.add(name)
                    box = proxies[name]
                    # Only geometry within the 2.08 m high collision proxy is solid.
                    points = xyz[xyz[:, 1] <= 2.08]
                    xy = np.stack((-points[:, 2], points[:, 0]), axis=1) * 100
                    extent = np.asarray(box['size'][:2]) / 2
                    self.assertTrue(np.all(np.abs(xy - box['center'][:2]) <= extent + 0.01), name)
                if material['name'] == 'tickets':
                    tickets += len(indices) // 2
                    uv = array(attr['TEXCOORD_0'])
                    self.assertTrue(np.all((uv > 0) & (uv < 1)))
                    row = tuple(market.TRADERS).index(name.removeprefix('Stand '))
                    self.assertTrue(np.all((uv[:, 1] * 8).astype(int) == row))
                    self.assertEqual(set((uv[:, 0] * 3).astype(int)), {0, 1, 2})
                if name in ('South doors', 'Terminal clock') and len(xyz[xyz[:, 1] < 1.9]):
                    z = xyz[xyz[:, 1] < 1.9, 2]
                    self.assertTrue(
                        np.all(
                            np.abs(-z * 100 - proxies[name]['center'][0])
                            <= proxies[name]['size'][0] / 2 + 0.01
                        )
                    )
        self.assertEqual(tickets, 24)
        self.assertEqual(names, {'Stand ' + name for name in market.TRADERS})

    def test_market_navigation_and_source_consistency(self):
        args = parser().parse_args(
            ['navlab', 'example', '--variant', 'market', '--seed', '42', '--zip']
        )
        self.assertEqual((args.variant, args.seed, args.archive), ('market', [42], True))
        grid = navlab.floor(self.cfg, self.model)
        self.assertEqual(grid.asset_id, 'local-tide-42')
        self.assertEqual(len(grid.stops), 12)
        self.assertTrue(set(market.TRADERS).issubset(grid.stops))
        with self.assertRaises(ValueError):
            navlab.floor(self.cfg, self.model + b'x')
        with self.assertRaises(ValueError):
            navlab.floor(dict(self.cfg, merchants={}), self.model)
        cells = np.frombuffer(grid._cells, np.uint8).reshape((grid.rows, grid.columns))
        rows, cols = np.nonzero(cells)
        self.assertGreater(len(rows), 25000)
        forward = -100 * (grid.z0 + (rows + 0.5) * grid.cell)
        right = 100 * (grid.x0 + (cols + 0.5) * grid.cell)
        for x0, y0, x1, y1 in self.cfg['walls_cm']:
            clearance = np.maximum.reduce((x0 - forward, forward - x1, y0 - right, right - y1))
            self.assertGreater(float(clearance.min()), 27 + grid.cell_cm / 2)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(market, 'build', return_value=(self.cfg, self.model)),
            patch.object(project, 'dependency', side_effect=AssertionError),
        ):
            path = Path(tmp) / 'lab'
            with self.assertRaises(ValueError):
                navlab.create(path, variant='typo')
            report = navlab.create(path, [42], variant='market', archive=True)
            self.assertEqual(report['episodes'], 264)
            self.assertEqual(report['outcomes']['astar']['reached'], 132)
            self.assertTrue(0 < report['outcomes']['greedy']['reached'] < 132)
            with zipfile.ZipFile(report['archive']) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual(archive.read('models/local-tide-42.glb'), self.model)
                meta = json.loads(archive.read('models/local-tide-42.json'))
                self.assertEqual(meta['merchants'], self.cfg['merchants'])
                self.assertEqual(meta['floor_sha256'], grid.sha256)
                self.assertNotIn('season', meta)
                self.assertIn(b'Tide Market', archive.read('README.txt'))
                self.assertNotIn(b'<script src=', archive.read('index.html'))
            scores = json.loads((path / 'benchmark/results.json').read_bytes())
            for r in scores:
                run = grid.replay(path / 'benchmark' / r['trace'])
                self.assertEqual(run.info(), {k: r[k] for k in run.info()})

    def test_project_pack_and_standalone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scene = root / 'native'
            preview = root / 'market.html'
            args = parser().parse_args(
                ['init', str(scene), '--variant', 'market', '--seed', '42', '--preview', str(preview)]
            )
            self.assertEqual((args.variant, args.seed), ('market', 42))
            deps = {'three.min.js': b'/* offline fixture */', 'THREE-LICENSE.md': b'Example license'}
            pins = {k: (k, hashlib.sha256(v).hexdigest()) for k, v in deps.items()}
            with (
                patch.object(project, 'DEPENDENCIES', pins),
                patch.object(project, 'dependency', side_effect=deps.get),
            ):
                report = project.init(scene, variant='market', seed=42, preview=preview)
            self.assertTrue(report['ok'])
            self.assertTrue(report['warnings'])
            cfg = json.loads((scene / 'vibezoo.json').read_bytes())
            page = preview.read_bytes()
            self.assertIn(b'Tide Market', page)
            self.assertNotIn(b'<script src=', page)
            embedded = json.loads(re.search(rb'window\.VZEmbedded=(.+?);\n', page)[1])
            self.assertEqual(embedded['config'], cfg)
            self.assertEqual(base64.b64decode(embedded['model'], validate=True), self.model)
            self.assertEqual((scene / 'level.glb').read_bytes(), self.model)
            package = root / 'source.zip'
            project.pack(scene, package)
            with zipfile.ZipFile(package) as z:
                self.assertIsNone(z.testzip())
                self.assertEqual(set(z.namelist()), {'vibezoo.json', *cfg['dependencies']})
            with self.assertRaises(FileExistsError):
                project.init(root / 'another', variant='market', seed=42, preview=preview)
            with self.assertRaises(ValueError):
                project.init(root / 'another', variant='market', seed=-1)
            self.assertFalse((root / 'another').exists())

    @unittest.skipUnless(find_spec('mujoco'), 'requires vibezoo[physics]')
    def test_scenarios_replay_and_controller_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'vibezoo.json').write_text(json.dumps(self.cfg), encoding='utf8')
            with vibezoo.make(root, engine='mujoco', task='person_following') as env:
                env.reset(scenario='quiet')
                self.assertEqual(env.options['crowd'], [])
                env.reset()
                self.assertEqual(env.options['crowd'], self.cfg['crowd'])
                with self.assertRaises(ValueError):
                    env.reset(scenario='missing')
                with self.assertRaises(ValueError):
                    env.reset(scenario='quiet', options={'crowd': []})
                env.cfg = dict(self.cfg, scenarios={'unknown': dict(unused=True)})
                with self.assertRaises(ValueError):
                    env.reset(scenario='unknown')
            for policy in ('appearance', 'pace'):
                dest = root / policy
                result = experiments.evaluate(
                    [root],
                    dest,
                    engine='mujoco',
                    task='person_following',
                    scenario='crossing',
                    policy=policy,
                )
                self.assertEqual(result['errors'], 0, result)
                row = result['episodes'][0]
                self.assertEqual(result['groups'][0]['spec']['scenario'], 'crossing')
                self.assertEqual(row['scenario'], 'crossing')
                trial = dest / row['directory']
                meta = json.loads((trial / 'experiment.json').read_bytes())
                self.assertEqual(meta['options']['crowd'], self.cfg['scenarios']['crossing']['crowd'])
                self.assertFalse(meta['privileged'])
                self.assertEqual(meta['scenario'], 'crossing')
                self.assertEqual(experiments.replay(trial)['status'], row['status'])
                if policy == 'pace':
                    self.assertEqual(row['status'], 'passed', row)
                    self.assertEqual(row['wrong_identity_rate'], 0)
                    self.assertLess(abs(row['distance_cm'] - 290), 50)
                else:
                    self.assertIn('collision', row['reasons'])
            for task in ('visual_navigation', 'push_object'):
                with vibezoo.make(root, engine='mujoco', task=task) as env:
                    obs, _ = env.reset(42)
                    policy = experiments.baseline(env, 'vision')
                    for _ in range(env.spec['horizon']):
                        obs, _, done, truncated, _ = env.step(policy(obs))
                        if done or truncated:
                            break
                    self.assertEqual(env.report()['status'], 'passed', env.report())

    @unittest.skipUnless(os.getenv('VZ_SDK_WEB') == '1', 'opt in to Chromium')
    def test_mobile_and_observation_bridge(self):
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as tmp:
            scene = Path(tmp) / 'world'
            preview = Path(tmp) / 'market.html'
            project.init(scene, variant='market', seed=42, preview=preview)
            with sync_playwright() as pw:
                b = pw.chromium.launch(args=['--enable-unsafe-swiftshader'])
                try:
                    p = b.new_page(viewport={'width': 360, 'height': 780}, has_touch=True)
                    errors = []
                    p.on('pageerror', lambda e: errors.append(str(e)))
                    p.route(
                        'http*://**/*',
                        lambda route: (errors.append('external request'), route.abort()),
                    )
                    p.goto(preview.as_uri() + '?lang=en')
                    p.locator('body.ready').wait_for(timeout=25000)
                    self.assertEqual(p.locator('h1').inner_text(), 'Tide Market')
                    self.assertTrue(p.evaluate('document.body.scrollWidth===innerWidth'))
                    self.assertIn('Bakery', p.locator('#views').inner_text())
                    p.locator('#views button').nth(1).click()
                    p.keyboard.press('Home')
                    self.assertEqual(
                        p.locator('#views button').first.get_attribute('aria-pressed'), 'true'
                    )
                    p.locator('#locale').click()
                    p.locator('body.ready').wait_for(timeout=25000)
                    self.assertEqual(p.locator('h1').inner_text(), '潮汐市集')
                    self.assertIn('烘焙', p.locator('#views').inner_text())
                    snapshot = p.evaluate('window.vibezoo.reset(42)')
                    self.assertIn('target', snapshot['boxes'])
                    self.assertEqual(len(snapshot['crowd']), 2)
                    self.assertFalse(errors)
                finally:
                    b.close()


class PaceControl(unittest.TestCase):
    def test_responds_to_scale_and_resets_without_state_leaks(self):
        spec = dict(task='person_following', max_speed=100, max_turn=30, fov=90, dt=0.14)
        tracker = PaceTracker(spec)
        with self.assertRaises(ValueError):
            tracker({'rgb': np.zeros((144, 256, 3), dtype='uint8')})

        def frame(height):
            image = np.full((144, 256, 3), 204, dtype='uint8')
            image[72 - height // 2 : 72 + height // 2, 116:140] = [150, 37, 18]
            return image

        cue = dict(rgb=frame(72), target_box=[116 / 256, 0.25, 140 / 256, 0.75])
        first = tracker(cue)
        self.assertEqual(first['speed'], 80)
        for _ in range(6):
            action = tracker(dict(rgb=frame(66)))
        self.assertTrue(first['speed'] < action['speed'] <= 100)
        self.assertEqual(first, tracker(cue))
        for _ in range(6):
            action = tracker(dict(rgb=frame(78)))
        self.assertTrue(0 <= action['speed'] < first['speed'])
        for _ in range(12):
            action = tracker(dict(rgb=np.zeros((144, 256, 3), dtype='uint8')))
        self.assertIsNone(action['lock'])
        self.assertEqual(action['speed'], 0)
        self.assertEqual(first, tracker(cue))
        args = parser().parse_args(
            ['eval', 'world', '--out', 'out', '--scenario', 'quiet', '--policy', 'pace']
        )
        self.assertEqual((args.policy, args.scenario), ('pace', 'quiet'))


if __name__ == '__main__':
    unittest.main()
