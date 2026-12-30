"""The SDK and the standalone walk runner must work without a live Gallery."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vibezoo import walk


def fixture():
    # A wall forces a detour. Moving east from the start eventually loops.
    rows = ('.....', '..#..', '..#..', '..#..', '.....')
    rle = bytes(v for row in rows for c in row for v in (1, int(c == '.')))
    stops = [dict(id=k, x=x, z=.25, yaw=0, pitch=0) for k, x in [('west', .05), ('east', .45)]]
    record = dict(schema=1, model_sha256='e'*64, cell_cm=10, origin=[0, 0], columns=5, rows=5,
                  eye_cm=155, head_cm=186, step_cm=12, radius_cm=21, stops=stops,
                  height_rle=base64.b64encode(rle).decode('ascii'))
    return walk.Floor('a-test', json.dumps(record).encode())


class Walk(unittest.TestCase):
    def test_policy_inputs_and_repeated_positions(self):
        t = fixture().task()
        obs, info = t.reset()
        self.assertEqual(obs['goal_delta'], (.4, 0.))
        self.assertEqual(walk.greedy(obs), 2)
        obs, reward, done, cut, info = t.step(2)
        self.assertFalse(any(obs['action_mask'][1:4]))
        self.assertEqual(t.step(2), (obs, 0., False, False, info | dict(steps=2, collisions=1)))
        greedy = t.run(walk.greedy, stop_on_repeat=True)
        self.assertFalse(greedy['success'])
        self.assertLess(greedy['steps'], 10)
        actions = iter(t.reference())
        good = t.run(lambda obs: next(actions))
        self.assertTrue(good['success'])
        self.assertEqual(good['collisions'], 0)
        self.assertEqual(t.grid.replay(t.trace()).info(), good)

    def test_offline_round_trip(self):
        with tempfile.TemporaryDirectory() as d, patch.object(walk, '_fetch', side_effect=AssertionError):
            data, path = Path(d)/'map.json', Path(d)/'actions.json'
            g = fixture()
            g.save(data)
            t = g.task('east', 'west')
            action = iter(t.reference())
            t.run(lambda _: next(action))
            t.save(path)
            self.assertEqual(walk.from_file('a-test', data, sha256=g.sha256).replay(path).info(), t.info())
            with self.assertRaises(FileExistsError):
                g.save(path)
            with self.assertRaises(ValueError):
                walk.from_file('a-test', data, sha256='0'*64)

    def test_revision_pinned_links_have_no_user_actions(self):
        g = fixture()
        t = g.task('east', 'west')
        url = t.link('greedy', lang='zh')
        self.assertEqual(url, 'https://vibezoo.world/gallery?scope=scenes&interactive=1&lang=zh'
                         '#a-test/walk/1/'+g.sha256+'/east/west/greedy')
        t.step(0)
        self.assertEqual(url, t.link('greedy', lang='zh'))
        with self.assertRaises(ValueError):
            t.link('user')
        with self.assertRaises(ValueError):
            t.link(lang='zh&extra=true')

    def test_offline_comparison_is_repeatable(self):
        from vibezoo import walk_benchmark as bench
        with tempfile.TemporaryDirectory() as d, patch.object(walk, '_fetch', side_effect=AssertionError):
            out = Path(d)
            rows = bench.benchmark([fixture()], out/'one')
            self.assertEqual(len(rows), 4)
            self.assertEqual(sum(r['success'] for r in rows), 2)
            again = walk.from_file('a-test', out/'one/maps/a-test.json')
            self.assertEqual(bench.benchmark([again], out/'two'), rows)
            for path in (out/'one').rglob('*'):
                if path.is_file():
                    self.assertEqual(path.read_bytes(), (out/'two'/path.relative_to(out/'one')).read_bytes())
            with self.assertRaises(FileExistsError):
                bench.benchmark([again],out/'two')

    def test_replay_recomputes_results(self):
        g = fixture()
        t = g.task()
        t.step(2)
        trace = t.trace()
        self.assertFalse(g.replay(trace | dict(success=True)).success)
        for key, bad in [('schema', 'invalid'), ('asset_id', 'a-other'), ('floor_sha256', '0'*64),
                         ('model_sha256', '0'*64), ('actions', [8]), ('actions', [True]),
                         ('actions', [1]*4097), ('actions', list(t.reference())+[0])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                g.replay(trace | {key: bad})
