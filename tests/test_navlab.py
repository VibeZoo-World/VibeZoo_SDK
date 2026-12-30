"""Offline procedural navigability and packaging."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np

from vibezoo import navlab, project, walk
from vibezoo.__main__ import parser


class NavigationLab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg, cls.model = navlab.build(42, project.campus('academy'))
        cls.grid = navlab.floor(cls.cfg, cls.model)

    def test_local_identity_and_static_clearance(self):
        g = self.grid
        self.assertEqual(g.stops, ('gate','west','clock','east','ginkgo','cycles'))
        self.assertTrue(g.local)
        self.assertEqual(g.model_sha256,hashlib.sha256(self.model).hexdigest())
        self.assertEqual(g._data,navlab.floor(self.cfg,self.model)._data)
        with self.assertRaises(ValueError):
            navlab.floor(self.cfg, self.model + b'x')
        with self.assertRaises(ValueError):
            g.task().link()
        with patch.object(walk,'_fetch',side_effect=AssertionError), self.assertRaises(ValueError):
            walk.load(g.asset_id)
        cells = np.frombuffer(g._cells, np.uint8).reshape((g.rows, g.columns))
        r, c = np.nonzero(cells)
        self.assertGreater(r.size, 60000)
        forward = -100*(g.z0+(r+.5)*g.cell)
        right = 100*(g.x0+(c+.5)*g.cell)
        for x0,y0,x1,y1 in self.cfg['walls_cm']:
            clearance = np.maximum.reduce((x0-forward,forward-x1,y0-right,right-y1))
            self.assertGreater(float(clearance.min()), 27+g.cell_cm/2)

    def test_lab_only_contains_generated_data_and_replay_files(self):
        args = parser().parse_args(['navlab','garden','--seed','42','--seed','1','--zip'])
        self.assertEqual(args.seed, [42,1])
        self.assertTrue(args.archive)
        with tempfile.TemporaryDirectory() as d, patch.object(navlab,'build',return_value=(self.cfg,self.model)), \
                patch.object(walk,'_fetch',side_effect=AssertionError), patch.object(project,'dependency',side_effect=AssertionError):
            root = Path(d)/'garden'
            result = navlab.create(root, [42], archive=True)
            self.assertEqual(result['scenes'],1)
            self.assertEqual(result['episodes'],60)
            self.assertEqual(result['outcomes']['astar']['reached'],30)
            self.assertGreater(result['outcomes']['greedy']['reached'],0)
            self.assertLess(result['outcomes']['greedy']['reached'],30)
            grid = walk.from_file('local-ginkgo-42',root/'benchmark/maps/local-ginkgo-42.json')
            self.assertEqual(grid.sha256,self.grid.sha256)
            scores = json.loads((root/'benchmark/results.json').read_bytes())
            for record in scores:
                self.assertEqual(record['task_url'],'')
                t = grid.replay(root/'benchmark'/record['trace'])
                self.assertEqual({k: record[k] for k in t.info()}, t.info())
            with zipfile.ZipFile(result['archive']) as archive:
                self.assertIsNone(archive.testzip())
                html = archive.read('index.html')
                self.assertNotIn(b'@@RELEASES@@', html)
                self.assertNotIn(b'<script src=', html)
                self.assertIn(b'local-ginkgo-42', html)
                self.assertIn(b'Ginkgo Court',html)
                self.assertIn(b'Permission is hereby granted',archive.read('LICENSES.txt'))
                self.assertEqual(archive.read('models/local-ginkgo-42.glb'),self.model)
                self.assertFalse(any('academy.js' in name for name in archive.namelist()))

    def test_invalid_seeds_and_existing_paths_leave_no_new_files(self):
        with tempfile.TemporaryDirectory() as d, patch.object(navlab,'build',side_effect=AssertionError):
            dest = Path(d)/'trial'
            for seeds in ([],[True],[1.0],['2'],[-1],[2**32],[1,1]):
                with self.subTest(seeds=seeds), self.assertRaises(ValueError):
                    navlab.create(dest,seeds)
            self.assertFalse(dest.exists())
            dest.with_suffix('.zip').write_bytes(b'test')
            with self.assertRaises(FileExistsError):
                navlab.create(dest,archive=True)
            self.assertFalse(dest.exists())
            dest.mkdir()
            with self.assertRaises(FileExistsError):
                navlab.create(dest)
            self.assertEqual(dest.with_suffix('.zip').read_bytes(),b'test')
