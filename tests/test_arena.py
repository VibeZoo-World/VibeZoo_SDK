"""The planar lab uses small authored test fixtures. No warehouse or network is needed."""

from pathlib import Path
import hashlib
import importlib.util
import json
from unittest.mock import patch
import tempfile
import unittest
from copy import deepcopy

from vibezoo import arena_runner as runner
from vibezoo.arena_schema import load, validate
from vibezoo.__main__ import parser


def simple():
    def box(key, role, x, y, half, **extra):
        return dict(
            key=key,
            role=role,
            kind='box',
            mu=0.65,
            rotation=[1, 0, 0, 0],
            color=[0.2, 0.4, 0.6, 1],
            center=[x, y, half[2]],
            size=half,
            **extra,
        )

    def zone(name, x, y, kind='goal'):
        return dict(name=name, center=[x, y], radius=0.10, kind=kind)

    def task(name, kind, x, y, **fields):
        return dict(
            name=name,
            kind=kind,
            start=[x, y, 0],
            start_jitter=[0.05, 0.05, 0.1],
            avoid=['pit'],
            **fields,
        )

    return dict(
        schema='vibezoo.arena.v1',
        name='yard',
        asset_id='local-yard',
        size=[2.4, 2.4],
        gravity=9.81,
        floor_mu=0.8,
        items=[
            box('door_panel', 'gate', 0, 0.5, [0.015, 0.25, 0.13], body='door', travel=0.32),
            box('crate_box', 'crate', 0, -0.5, [0.045, 0.045, 0.04], body='crate', mass=0.05),
            box('mat_pad', 'plate', -0.31, 0.5, [0.08, 0.08, 0.002]),
        ],
        plates=[dict(name='mat', center=[-0.31, 0.5], size=0.16, yaw=0, opens='door')],
        zones=[
            zone('pit', 0, 0, 'hazard'),
            zone('station', 0.55, 0.5),
            zone('delivery', 0.55, -0.5),
            zone('bar', 0.55, 0),
            zone('west', -0.7, 0.5),
        ],
        tasks=[
            task('unlock', 'gate', -0.7, 0.5, plate='mat', gate='door', goal='station'),
            task('move', 'push', -0.7, -0.5, object='crate', goal='delivery'),
            task('bypass', 'goto', -0.7, 0, goal='bar'),
            task('return', 'visit', -0.6, 0.0, goals=['west', 'bar']),
        ],
    )


class SharedTask(unittest.TestCase):
    def setUp(self):
        from vibezoo import arena_gallery as gallery

        self.gallery = gallery
        self.world = world = simple()
        world['asset_id'] = self.ident = 'a-kimi-microduck-qa-yard'
        world['attribution'] = dict(
            model_url='https://example.org/model.glb',
            model_sha256='f' * 64,
            license='Apache-2.0',
            license_text='Test fixture',
        )
        self.runs = [
            dict(
                world=self.ident,
                task=t['name'],
                policy=p,
                kind=t['kind'],
                schema='vibezoo.arena.trace.v1',
                scene_sha256=runner.fingerprint(world),
                simulator='mujoco',
                proxy='planar-v1',
                seed=None,
            )
            for t in world['tasks']
            for p in ('planner', 'direct')
        ]
        self.base = '/api/gallery/' + self.ident
        self.resources = {}
        self.update_recording()
        resource_patch = patch.object(gallery.walk, '_fetch', side_effect=self.read_resource)
        self.fetch = resource_patch.start()
        self.addCleanup(resource_patch.stop)

    def read_resource(self, path, limit):
        self.assertLessEqual(len(self.resources[path]), limit)
        return self.resources[path]

    def update_recording(self):
        raw = runner.canonical(
            dict(schema='vibezoo.arena.pack.v1', scene=self.world, traces=self.runs)
        )
        self.digest = digest = hashlib.sha256(raw).hexdigest()
        self.route = self.base + '/arena-' + digest + '.json'
        self.resources[self.route] = raw
        names = [t['name'] for t in self.world['tasks']]
        self.info = info = dict(
            url=self.route,
            sha256=digest,
            bytes=len(raw),
            names=names,
            tasks=len(names),
            model_sha256='1' * 64,
            source_sha256='f' * 64,
            kind='planar_v1',
            trace_schema='vibezoo.arena.trace.v1',
        )
        self.card = card = dict(
            id=self.ident,
            interactive_preview=dict(
                view='arena',
                arena=info,
                kind='static_glb',
                sha256='1' * 64,
                license='Apache-2.0',
                origin_url=self.world['attribution']['model_url'],
            ),
        )
        self.resources[self.base + '?lang=en'] = runner.canonical(card)
        self.link = f'https://vibezoo.world/gallery?scope=scenes&interactive=1&lang=zh#{self.ident}/arena/1/{digest}/bypass/direct'

    def test_only_metadata_and_matching_packet_are_requested_without_physics(self):
        with patch.object(runner, 'physics', side_effect=AssertionError('Unexpected physics import')):
            args = vars(parser().parse_args(['arena', self.link, '--list']))
            self.assertEqual(args.pop('cmd'), 'arena')
            result = self.gallery.run_link(**args)
        self.assertEqual(result['tasks'], [dict(world=self.ident, name='bypass', kind='goto')])
        self.assertEqual(result['recording_sha256'], self.digest)
        self.assertEqual(
            [c.args[0] for c in self.fetch.call_args_list], [self.base + '?lang=en', self.route]
        )

    def test_reject_invalid_links_and_options_before_network(self):
        for src in [
            'https://other.example/gallery',
            'http://vibezoo.world/gallery',
            'https://user@vibezoo.world/gallery',
            'https://vibezoo.world/gallery/other',
        ]:
            with self.subTest(src=src), self.assertRaises(ValueError):
                self.gallery.load(src + '#' + self.link.split('#')[1])
        for value in [
            self.link + '/extra',
            self.link.replace('/1/', '/2/'),
            self.link.replace('direct', 'custom'),
            self.link + '\n',
            self.link.replace('bypass', '../escape'),
        ]:
            with self.assertRaises(ValueError):
                self.gallery.load(value)
        for kwargs in [
            dict(verify=True, seed=2),
            dict(list_only=True, save='path'),
            dict(task='return'),
            dict(replay_path='r.json'),
            dict(verify=True, policy='both'),
        ]:
            with self.assertRaises(ValueError):
                self.gallery.run_link(self.link, **kwargs)
        self.fetch.assert_not_called()

    def test_reject_stale_links_unrelated_models_and_corrupt_traces(self):
        with self.assertRaisesRegex(ValueError, 'revision'):
            self.gallery.load(self.link.replace(self.digest, '0' * 64))
        self.assertEqual(self.fetch.call_count, 1)
        self.resources[self.route] = self.resources[self.route][:-1] + b'!'
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.gallery.load(self.link)
        for key, value in [
            ('url', 'https://example.org/a'),
            ('model_sha256', 'e' * 64),
            ('source_sha256', '0' * 64),
            ('bytes', 10**9),
        ]:
            self.update_recording()
            self.info[key] = value
            self.resources[self.base + '?lang=en'] = runner.canonical(self.card)
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.gallery.load(self.link)
        self.runs[1]['policy'] = 'planner'
        self.update_recording()
        with self.assertRaises(ValueError):
            self.gallery.load(self.link)

    @unittest.skipUnless(importlib.util.find_spec('mujoco'), 'requires MuJoCo')
    def test_pinned_failure_is_a_verified_record_and_saved_files_replay_offline(self):
        env = runner.physics().Arena(self.world)
        env.reset('bypass')
        self.runs[5] = runner.record(env, 'direct')
        self.update_recording()
        self.assertEqual(self.runs[5]['result'], 'hazard')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'case'
            result = self.gallery.run_link(self.link, verify=True, save=folder)
            self.assertTrue(result['verified'])
            self.assertEqual(result['run']['result'], 'hazard')
            self.assertEqual(result['run']['policy'], 'direct')
            with self.assertRaises(FileExistsError):
                self.gallery.run_link(self.link, save=folder)
            other = Path(tmp) / 'fresh'
            attempt = self.gallery.run_link(self.link, save=other)
            self.assertEqual(attempt['runs'][0]['policy'], 'direct')
            self.fetch.reset_mock()
            self.assertEqual(
                runner.run(folder, replay_path=folder / result['record'])['run'], result['run']
            )
            self.fetch.assert_not_called()


class WorldChecks(unittest.TestCase):
    def test_listing_and_cli_without_physics(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'yard.arena.json'
            p.write_text(json.dumps(simple()), encoding='utf8')
            args = vars(parser().parse_args(['arena', d, '--list']))
            self.assertEqual(args.pop('cmd'), 'arena')
            self.assertEqual(
                [t['kind'] for t in runner.run(**args)['tasks']], ['gate', 'push', 'goto', 'visit']
            )
            with self.assertRaises(ValueError):
                runner.run(p, task='missing')
            with self.assertRaises(ValueError):
                runner.run(d, seed=1, list_only=True)
            with self.assertRaises(ValueError):
                runner.run(d, seed=-1)

    def test_reject_malformed_models_before_compiling(self):
        for path, bad in [
            (['items', 0, 'kind'], 'hfield'),
            (['items', 0, 'center'], [float('nan'), 0, 0]),
            (['items', 2, 'key'], 'door_panel'),
            (['tasks', 0, 'plate'], 'unknown'),
            (['tasks', 1, 'object'], 'door'),
            (['tasks', 0, 'goal'], 'pit'),
            (['tasks', 0, 'name'], '../file'),
            (['tasks', 3, 'goals'], ['west', 'west']),
            (['plates', 0, 'yaw'], 1),
            (['size'], [100, 100]),
            (['zones', 0, 'radius'], False),
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                w = simple()
                parent = w
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = bad
                validate(w)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'data'
            for bad in (b'{"id":"x","id":"y"}', b'[NaN]', b' ' * 1048577):
                path.write_bytes(bad)
                with self.assertRaises(ValueError):
                    load(path)


@unittest.skipUnless(
    all(importlib.util.find_spec(n) for n in ('mujoco', 'shapely', 'scipy')), 'requires arena extras'
)
class Episodes(unittest.TestCase):
    def setUp(self):
        self.env = runner.physics().Arena(simple())

    def test_controller_uses_contact_plates_and_order(self):
        for task in self.env.scene['tasks']:
            with self.subTest(task=task['name']):
                self.env.reset(task)
                trace = runner.record(self.env)
                self.assertEqual(trace['result'], 'success')
                self.assertEqual(trace['steps'] + 1, len(trace['frames']))
                self.assertEqual(trace, runner.replay(self.env, trace))
                if task['kind'] == 'push':
                    self.assertEqual(trace['events'][0][1:], ['contact', 'crate'])
                if task['kind'] == 'gate':
                    self.assertEqual(trace['events'][0][1:], ['plate', 'mat'])
                self.assertEqual([e[2] for e in trace['events'] if e[1] == 'goal'], self.env.goals)
                with self.assertRaises(RuntimeError):
                    self.env.step([0, 0])

    def test_no_reaching_into_a_danger_zone(self):
        self.env.reset('bypass')
        trace = runner.record(self.env, 'direct')
        self.assertEqual(trace['result'], 'hazard')
        self.assertEqual(trace['events'][-1][1:], ['hazard', 'pit'])
        self.assertEqual(self.env.observe()['remaining'], ['bar'])

    def test_bad_commands_do_not_advance_simulation(self):
        with self.assertRaises(RuntimeError):
            self.env.step([0, 0])
        start = self.env.reset('move', seed=42)
        for a in ([0], [0, float('inf')], ['a', 'b'], [0, 1, 2], [0.0, float('nan')]):
            with self.assertRaises(ValueError):
                self.env.step(a)
        self.assertEqual(self.env.steps, 0)
        obs = self.env.step([2, 0])
        self.assertEqual(obs['step'], 1)
        self.assertEqual(start, self.env.reset('move', seed=42))
        self.assertNotEqual(start, self.env.reset('move', seed=43))

    def test_replay_detects_changes_in_events_actions_frames_and_layout(self):
        self.env.reset('move', seed=7)
        trace = runner.record(self.env)
        for k in ('events', 'actions', 'frames', 'scene_sha256', 'result'):
            other = deepcopy(trace)
            if k in ('actions', 'frames'):
                other[k][0][0] += 0.025
            elif k == 'events':
                other[k] = []
            else:
                other[k] = 'different'
            with self.subTest(k=k), self.assertRaises(ValueError):
                runner.replay(self.env, other)

    def test_cli_dual_run_and_replay_without_losing_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'yard.arena.json'
            out = Path(d) / 'runs'
            p.write_text(json.dumps(simple()), encoding='utf8')
            report = runner.run(p, task='bypass', policy='both', seed=42, save=out)
            self.assertEqual(report['totals']['planner']['success'], 1)
            self.assertEqual(len(report['runs']), 2)
            with self.assertRaises(FileExistsError):
                runner.run(p, save=out)
            for row in report['runs']:
                self.assertTrue(runner.run(p, replay_path=out / row['record'])['verified'])
