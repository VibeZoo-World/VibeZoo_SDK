"""SDK contract, real MuJoCo integration when available and opt-in Chromium tests."""
import copy
import gzip
import hashlib
import io
import json
import os
from contextlib import ExitStack
from importlib import metadata
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from importlib.util import find_spec
import zipfile

import numpy as np

import vibezoo
from vibezoo import project, pilot, source_guard
from vibezoo.env import frame_quality, spec_for
from vibezoo.experiments import evaluate, replay, save
from vibezoo.publish import publish
from vibezoo.training import train, Navigator
from vibezoo.unreal import masks, UnrealCV, MAGIC, PERSON, METAHUMAN, DRONE
from vibezoo.__main__ import parser


class UnrealZooTargetCase(unittest.TestCase):
    """Exercise the client and episode files without an engine or a network socket."""
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.world = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.cfg = dict(env_map='/Game/Test', safe_start=[[0,0,90],[250,0,90],[550,0,90]], heading=0)
        self.receipt = self.world/'receipt.json'
        self.config = self.world/'Track.json'
        self.manifest = self.world/'manifest.json'
        save(self.receipt, dict(port=9147, map=self.cfg['env_map']))
        save(self.config, self.cfg)
        self.core = dict(host='3e9f647167eab6d8',
                         sha256='d7d9fb9bac7d64f0f2a4365e7d72dd23a1d23d9984c94974d8cbb98e41bc6a52')
        self.release = dict(host=self.core['host'], base=self.core, map=self.cfg['env_map'], task='Tracking',
                            track=self.config.name, receipt=self.receipt.name)
        save(self.manifest, self.release)
        self.connect = stack.enter_context(patch('vibezoo.unreal.UnrealCV'))
        self.connect.return_value.side_effect = self.command
        stack.enter_context(patch('vibezoo.unreal.time.sleep'))
        stack.enter_context(patch('vibezoo.unreal.Unreal.observe', self.sample))
        self.commands = []

    def command(self, command):
        self.commands.append(command)
        if command.startswith('vget /scene/perception'):
            return json.dumps(dict(world_path=self.cfg['env_map']))
        if command == 'vget /action/game/is_paused':
            return 'false'
        if command.startswith('vset /objects/spawn_from_path '):
            return command.split()[3]
        if command.endswith(' nav_update_collision'):
            return json.dumps(dict(ReturnValue=25))
        if command == 'vget /action/game/step_ticks/status':
            return 'completed 0'
        return 'ok'

    @staticmethod
    def sample(driver):
        x = driver.ticks * 3
        image = np.full((24,36,3), 40, dtype=np.uint8)
        image[5:18,14:22] = 180
        return image, dict(player=[x,0,90], heading=0, target=[x+250,0,90], t=driver.ticks,
                           boxes={'target':[.4,.2,.6,.75]}, crowd=[], collision=None)

    def test_target_slots_and_default(self):
        from vibezoo.unreal import TARGET_ACTORS
        cases = {f'uz-{kind}-{idx:02d}': f'{cmd} {idx}'
                 for kind, cmd, lo, hi in (('human','set_app',1,19), ('dog','set_app',20,33),
                                           ('animal','set_animal_app',0,27))
                 for idx in range(lo,hi+1)}
        self.assertEqual(set(TARGET_ACTORS), set(cases))
        for actor, expected in [(None,'set_app 3'), *cases.items()]:
            with self.subTest(actor=actor), vibezoo.make(self.world, target_actor=actor, clock='ticks') as env:
                self.commands.clear()
                env.reset(options={'crowd':[dict(position=[250,100,90], heading=0, speed=70)]})
                updates = [cmd for cmd in self.commands if ' set_app ' in cmd or ' set_animal_app ' in cmd]
                names = env._driver.actors
                self.assertEqual(updates, [f"vbp {names['player']} set_app 12",
                                           f"vbp {names['target']} {expected}",
                                           f"vbp {names['ped0']} set_app 11"])
                self.assertLess(self.commands.index(updates[1]),
                                self.commands.index(f"vget /object/{names['target']}/color"))
                self.assertFalse(any(METAHUMAN in cmd for cmd in self.commands))
        self.manifest.unlink()
        with vibezoo.make(self.world, receipt=self.receipt, config=self.config) as plain:
            self.assertNotIn('target_actor', plain.spec)

    def test_reset_avoids_names_reserved_until_unreal_gc(self):
        options = {'crowd':[dict(position=[0,100,90], heading=0, speed=70)]}
        reserved = set()
        with vibezoo.make(self.world, target_actor='uz-animal-03', clock='ticks') as env:
            driver = env._driver
            for _ in range(3):
                old = set(driver.actors.values())
                self.commands.clear()
                env.reset(options=options)
                current = set(driver.actors.values())
                self.assertEqual(set(driver.actors), {'player', 'target', 'ped0'})
                self.assertTrue(reserved.isdisjoint(current))
                reserved.update(current)
                first_spawn = next(i for i,cmd in enumerate(self.commands)
                                   if cmd.startswith('vset /objects/spawn_from_path '))
                for name in old:
                    self.assertIn(f'vset /object/{name}/destroy', self.commands[:first_spawn])
                self.assertIn(f"vbp {driver.actors['target']} set_animal_app 3", self.commands)

    def test_world_supplied_metahumans_and_explicit_core_target(self):
        save(self.config, self.cfg | dict(metahuman_apps=[1,2]))
        for actor, bp, update in [(None, METAHUMAN, 'set_app 2'), ('uz-human-12', PERSON, 'set_app 12'),
                                  ('uz-animal-03', PERSON, 'set_animal_app 3')]:
            with self.subTest(actor=actor), vibezoo.make(self.world, target_actor=actor) as env:
                self.commands.clear()
                env.reset(options={'crowd':[dict(position=[0,100,90], heading=0, speed=70)]})
                for role, blueprint, appearance in [('player', METAHUMAN, 'set_app 1'), ('target', bp, update),
                                                     ('ped0', PERSON, 'set_app 11')]:
                    name = env._driver.actors[role]
                    prefix = f'vset /objects/spawn_from_path {blueprint} {name} '
                    self.assertTrue(any(cmd.startswith(prefix) for cmd in self.commands))
                    self.assertEqual([cmd for cmd in self.commands if cmd.startswith(f'vbp {name} ')],
                                     [f'vbp {name} SpawnDefaultController', f'vbp {name} {appearance}'])

    def test_metahuman_slots_do_not_replace_robot_or_drone(self):
        wheel = '/Game/Robot/BP_Robot.BP_Robot'
        save(self.config, self.cfg | dict(metahuman_apps=[2,1], wheeled_blueprint=wheel))
        for agent, bp in [('wheeled_robot', wheel), ('drone', DRONE)]:
            with self.subTest(agent=agent), vibezoo.make(self.world, agent=agent) as env:
                self.commands.clear()
                env.reset()
                player = env._driver.actors['player']
                self.assertTrue(any(f'spawn_from_path {bp} {player} ' in cmd for cmd in self.commands))
                self.assertFalse(any(f'vbp {player} set_app' in cmd for cmd in self.commands))
                self.assertIn(f"vbp {env._driver.actors['target']} set_app 1", self.commands)

    def test_invalid_metahuman_slots_fail_before_connecting(self):
        for slots in ([], [1], [1, 2, 3], [True, 2], [0, 2], [1, 5], ['1', 2], '12'):
            save(self.config, self.cfg | dict(metahuman_apps=slots))
            with self.subTest(slots=slots), self.assertRaisesRegex(ValueError, 'metahuman_apps'):
                vibezoo.make(self.world)
        self.connect.assert_not_called()

    def test_target_requires_matching_world_and_core_before_connection(self):
        kwargs = dict(receipt=self.receipt, config=self.config, target_actor='uz-human-01')
        for actor in ['uz-animal-28','uz-animal-1','uz-human-00','uz-human-20','uz-dog-19','uz-dog-34',
                      'uz-dog-20\n','uz-metahuman-01','uz-go1','',True,[]]:
            with self.subTest(actor=actor), self.assertRaises(ValueError):
                vibezoo.make(self.world, target_actor=actor)
        for options in [dict(engine='web'),dict(engine='mujoco'),dict(task='visual_navigation')]:
            with self.assertRaisesRegex(ValueError, 'person_following'):
                vibezoo.make(self.world, **kwargs, **options)
        for override in [dict(host='wrong'), dict(base={}), dict(base=dict(self.core,host='wrong')),
                         dict(base=dict(self.core,sha256='a'*64)), dict(map='/Game/Other'),
                         dict(task='Navigation'), dict(task=None)]:
            save(self.manifest, self.release | override)
            with self.assertRaises(ValueError):
                vibezoo.make(self.world, **kwargs)
        save(self.manifest, self.release)
        save(self.config, self.cfg | dict(task='Navigation'))
        with self.assertRaisesRegex(ValueError, 'Tracking'):
            vibezoo.make(self.world, **kwargs)
        self.manifest.unlink()
        with self.assertRaisesRegex(ValueError, 'manifest.json'):
            vibezoo.make(self.world, **kwargs)
        self.connect.assert_not_called()

    def test_target_eval_and_replay(self):
        actor = 'uz-animal-03'
        args = parser().parse_args(['eval',str(self.world),'--target-actor',actor,'--clock','ticks',
                                    '--out',str(self.world/'runs')])
        results = evaluate(args.worlds, args.out, target_actor=args.target_actor, policy=args.policy,
                           clock=args.clock, horizon=3)
        self.assertEqual(results['passed'], 1, results)
        self.assertEqual(results['episodes'][0]['target_actor'], actor)
        self.assertEqual(results['groups'][0]['spec']['target_actor'], actor)
        trial = Path(args.out)/'world-00-trial-000'
        record = json.loads((trial/'experiment.json').read_bytes())
        self.assertEqual(record['binding']['core_sha256'], self.core['sha256'])
        self.assertEqual(record['spec']['target_actor'], actor)
        self.commands.clear()
        rerun = replay(trial, rerun=self.world/'repeat')
        self.assertEqual(rerun['target_actor'], actor)
        self.assertEqual(rerun['rerun']['target_actor'], actor)
        self.assertEqual(rerun['rerun']['status'], 'passed')
        self.assertEqual(sum(cmd.endswith('target set_animal_app 3') for cmd in self.commands), 1)

    def test_target_rerun_pins_manifest_with_fresh_receipt(self):
        out = self.world/'runs'
        result = evaluate([self.world], out, receipt=self.receipt, config=self.config,
                          target_actor='uz-dog-20', clock='ticks', horizon=3)
        self.assertEqual(result['passed'], 1, result)
        trial = out/'world-00-trial-000'
        fresh = self.world/'fresh.json'
        save(fresh, dict(port=9188, map=self.cfg['env_map']))
        self.connect.reset_mock()
        replay(trial, rerun=self.world/'repeat', receipt=fresh)
        self.connect.assert_called_once_with(9188)
        rerun = json.loads((self.world/'repeat/experiment.json').read_bytes())
        self.assertEqual(rerun['binding']['manifest_sha256'], hashlib.sha256(self.manifest.read_bytes()).hexdigest())
        self.connect.reset_mock()
        save(self.manifest, self.release | dict(build='b'*48))
        for receipt in (None, fresh):
            with self.assertRaisesRegex(ValueError, 'manifest changed'):
                replay(trial, rerun=self.world/'other', receipt=receipt)
        self.manifest.unlink()
        with self.assertRaisesRegex(ValueError, 'manifest.json'):
            replay(trial, rerun=self.world/'other', receipt=fresh)
        self.assertEqual(replay(trial)['status'], 'passed')  # offline scoring requires only saved artifacts
        self.connect.assert_not_called()


class SDKCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.world = self.root/'campus'
        self.world.mkdir()
        self.cfg = project.campus('campus')
        self.cfg.update(dependencies={},entry='level.gltf')
        save(self.world/'vibezoo.json',self.cfg)
        save(self.world/'level.gltf',project.gltf(self.cfg['geometry']))

    def test_sdk_release_version(self):
        self.assertRegex(vibezoo.__version__, r'^\d+\.\d+\.\d+$')
        try:
            installed = metadata.distribution('vibezoo')
        except metadata.PackageNotFoundError:
            return  # Running directly from a source checkout.
        self.assertEqual(installed.version, vibezoo.__version__)
        commands = {e.name: e.value for e in installed.entry_points if e.group == 'console_scripts'}
        self.assertEqual(commands['vibezoo'], 'vibezoo.__main__:main')

    def test_packaged_templates(self):
        # Project generation should work from a wheel, even without a browser or a network.
        path = self.root / 'starter'
        with patch.dict(project.DEPENDENCIES, {}, clear=True):
            self.assertTrue(project.init(path)['ok'])
        for name in ('campus.js', 'index.html'):
            self.assertTrue((path / name).read_bytes())
        for name in ('SKILL.md', 'agents/openai.yaml'):
            self.assertTrue((project.TEMPLATES / 'vibezoo' / name).read_bytes())

    def test_check_pack_and_repair(self):
        self.assertTrue(project.check(self.world)['ok'])
        (self.world/'.env').write_text('secret')
        sha = []
        for idx in (0,1):
            archive = self.root/f'{idx}.zip'
            sha.append(project.pack(self.world,archive)['sha256'])
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(set(z.namelist()),{'level.gltf','vibezoo.json'})
                self.assertEqual(len(json.loads(z.read('level.gltf'))['nodes']),len(self.cfg['geometry']))
        self.assertEqual(*sha)
        with self.assertRaises(ValueError):
            project.pack(self.world,self.world/'bad.zip')
        self.cfg['safe_start'][0] = [20,370,80]
        self.cfg['entry'] = '../escaped'
        save(self.world/'vibezoo.json',self.cfg)
        result = project.check(self.world)
        self.assertFalse(result['ok'])
        self.assertEqual({r['field'] for r in result['errors']},{'safe_start[0]','entry'})

    def test_independent_counterexamples(self):
        spec = spec_for(self.cfg,'web','person_following','wheeled_robot','fixed',.14,5,5,True)
        rows = [dict(player=[12*i,0,80],target=[250+12*i,0,86],heading=0,t=.14*i,collision=False,
                     action={'lock':[.5,.5]},boxes={'target':[.45,.25,.55,.75],'ped0':[.2,.25,.3,.75]})
                for i in range(6)]
        def verdict():
            return vibezoo.assess(rows,spec,final=True)
        self.assertEqual('passed',verdict()['status'])
        rows[2]['image_quality']=frame_quality(np.full((96,128,3),255,np.uint8))
        self.assertEqual('environment_error',verdict()['status'])
        self.assertIn('render_quality',verdict()['reasons'])
        del rows[2]['image_quality']
        rows[1]['action']['lock'] = [.25,.5]
        self.assertEqual(['wrong_identity'],verdict()['reasons'])
        rows[1]['action']['lock'] = [.5,.5]
        spec['walls'] = [[40,-30,41,30]]
        self.assertIn('penetration',verdict()['reasons'])
        spec['walls'] = []
        for row in rows:
            row['player'] = [0,0,80]
        self.assertEqual(['stationary'],verdict()['reasons'])
        for i,row in enumerate(rows):
            row['player'] = [-12*i,0,80]
        self.assertEqual(['opposite_direction'],verdict()['reasons'])
        for row in rows:
            row['target'] = [250,0,80]
        self.assertEqual('environment_error',verdict()['status'])

    def test_transport_and_masks(self):
        def frame(payload):
            return struct.pack('<II',MAGIC,len(payload))+payload
        sock = MagicMock()
        sock.makefile.return_value = io.BytesIO(frame(b'connected')+frame(b'0:ok')+frame(b'3:mismatch'))
        with patch('vibezoo.unreal.socket.create_connection',return_value=sock):
            c = UnrealCV(9999)
            self.assertEqual(c('vget /level/name'),'ok')
            with self.assertRaises(RuntimeError):
                c('vget /objects')
            c.close()
        image = np.zeros((10,10,3),dtype='uint8')
        image[4:8,2:6] = [120,40,30]
        self.assertEqual(masks(image,{'target':[120,40,30]}),{'target':[.2,.4,.6,.8]})

    def test_drone_navigation_uses_configured_3d_goal_and_engine_status(self):
        cfg=copy.deepcopy(self.cfg)
        cfg['navigation']=dict(goal=[0,0,320],tolerance_cm=20)
        def spec():
            return spec_for(cfg,'unreal','visual_navigation','drone','ticks',.14,5,20,True)
        settings=spec()
        self.assertEqual(settings['goal'],[0,0,320])
        rows=[dict(player=[0,0,80+40*i],target=[0,0,320],heading=0,t=i*5,
                   navigation_status='EDroneNavigationState::Flying; waypoint=1/2')
              for i in range(7)]
        self.assertFalse(vibezoo.assess(rows,settings)['arrived'])
        rows[-1]['navigation_status']='EDroneNavigationState::Succeeded; reason=Arrived'
        self.assertEqual(vibezoo.assess(rows,settings,final=True)['status'],'passed')
        rows[-1]['player'][2]-=35
        self.assertFalse(vibezoo.assess(rows,settings)['arrived'])
        cfg.pop('navigation')
        self.assertEqual(spec()['goal'],cfg['safe_start'][2])

    def test_resumable_publisher(self):
        file = self.root/'scene.zip'
        project.pack(self.world,file)
        with patch('vibezoo.publish._upload') as send:
            # Gate hosts the original ZIP even when the author has no source link.
            publish(file,name='Example',sharing='source',sim_ready=False,phrase='dummy')
            send.assert_called_once()
            self.assertIs(send.call_args.args[1]['public_archive'], True)
            self.assertFalse(send.call_args.args[1]['sim_ready'])
        with patch('vibezoo.publish.requests.Session') as session:
            request = session.return_value.__enter__.return_value.request
            def reply(data):
                obj=MagicMock(ok=True,is_redirect=False)
                obj.json.return_value=data
                return obj
            request.side_effect=[reply(dict(id='f'*48,state='receiving',offset=11)),
                                 reply(dict(id='f'*48,state='queued',offset=file.stat().st_size))]
            result=publish(file,name='Example',sharing='binary',phrase='dummy')
            self.assertEqual(result['state'],'queued')
            payload=request.call_args_list[0].kwargs['json']
            self.assertIs(payload['sim_ready'],False)
            self.assertTrue({'task','platform','request'}.isdisjoint(payload))
            self.assertFalse(request.call_args.kwargs['allow_redirects'])
            self.assertEqual(request.call_args.kwargs['data'],file.read_bytes()[11:])

    def test_pack_and_external_zip_share_protected_source_checks(self):
        archive = self.root/'scene.zip'
        for name in ('Content/SmartLocomotion/Blueprints/BP_Character.uasset',
                     'Content/HumanCharacter/Mesh.uasset',
                     'Content/MetaHumans/Tracking/IK_Zoo.uexp',
                     'Content/Drone_Pack/Drone_Bp/BP_Drone_customized.uasset',
                     'Content/Robot-Dog-Unitree-Go1/Data.ubulk',
                     'Content/Paks/pakchunk955001-Windows.pak', 'Content/Paks/base.UCAS',
                     'VibeZooCore_UE5_9/Runtime/asset.bin', 'UnrealZoo.uproject',
                     'UnrealZoo_UE5_9_Win64.zip'):
            with self.subTest(name=name), patch('vibezoo.publish.requests.Session') as session:
                file = self.world/name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(b'fixture')
                with self.assertRaisesRegex(ValueError,'Protected UnrealZoo'):
                    project.pack(self.world, archive)
                self.assertFalse(archive.exists())
                file.unlink()
                with zipfile.ZipFile(archive, 'w') as z:
                    z.writestr(name.upper().replace('/', '\\'), b'fixture')
                with self.assertRaisesRegex(ValueError,'Protected UnrealZoo'):
                    publish(archive, name='Example', sharing='source', sim_ready=False, phrase='dummy')
                session.assert_not_called()
                archive.unlink()

    def test_renamed_protected_bytes_and_unrelated_blueprint(self):
        archive = self.root/'scene.zip'
        private = b'private fixture'
        same_size = b'authored object'
        self.assertEqual(len(private),len(same_size))
        with patch.dict(source_guard._KNOWN,{len(private):hashlib.sha256(private).hexdigest()}), \
                patch('vibezoo.publish.requests.Session') as session:
            copy_path = self.world/'paving.bin'
            copy_path.write_bytes(private)
            with self.assertRaisesRegex(ValueError,'Protected UnrealZoo'):
                project.pack(self.world,archive)
            project.pack(self.world, archive, sharing='binary')
            audit=set()
            with zipfile.ZipFile(archive) as packed:
                source_guard.check_archive(packed, audit=audit)
            self.assertIn('fingerprint',audit)
            archive.unlink()
            copy_path.unlink()
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('sculpture.data',private)
            with self.assertRaisesRegex(ValueError,'Protected UnrealZoo'):
                publish(archive, name='Example', sharing='source', source_url='https://example.org/scene.zip',
                        phrase='dummy')
            session.assert_not_called()
            archive.unlink()
            normal = self.world/'Content'/'CustomSmartLocomotion'/'BP_Character.uasset'
            normal.parent.mkdir(parents=True)
            normal.write_bytes(same_size)
            (self.world/'reference.json').write_text(json.dumps([PERSON, METAHUMAN, DRONE]))
            project.pack(self.world,archive)
            with zipfile.ZipFile(archive) as z:
                self.assertIn(normal.relative_to(self.world).as_posix(),z.namelist())
                source_guard.check_archive(z)

    def test_embedded_zip_and_runtime_url(self):
        archive = self.root/'scene.zip'
        nested = self.world/'vendor.zip'
        with zipfile.ZipFile(nested,'w') as z:
            z.writestr('assets/animal_pack_ultra_2/Mesh.uasset',b'fixture')
        with self.assertRaisesRegex(ValueError,'Protected UnrealZoo'):
            project.pack(self.world,archive)
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
            z.write(nested, 'vendor.zip')
        with patch('vibezoo.publish.requests.Session') as session:
            with self.assertRaisesRegex(ValueError,'Protected UnrealZoo'):
                publish(archive, name='Example', sharing='source', phrase='dummy')
            archive.unlink()
            with zipfile.ZipFile(nested,'w') as z:
                z.writestr('assets/surface.png', b'fixture')
            project.pack(self.world,archive)
            for url in ('https://www.modelscope.cn/datasets/UnrealZoo/VibeZoo',
                        'https://example.org/SmartLocomotion%2FBlueprints%2FBP_Character.uasset',
                        'https://example.org/download?FilePath=pakchunk955001-Windows.pak'):
                with self.subTest(url=url), self.assertRaisesRegex(ValueError,'source URL'):
                    publish(archive,name='Example',sharing='source',sim_ready=False,phrase='dummy',source_url=url)
            source_guard.check_source_url('https://example.org/characters/BP_Character.uasset')
            session.assert_not_called()

    def test_container_signatures_and_normal_authoring_files(self):
        tar = bytes(257) + b'ustar\0' + bytes(249)
        zip_bytes = io.BytesIO()
        with zipfile.ZipFile(zip_bytes,'w') as z:
            z.writestr('SmartLocomotion/Blueprints/BP_Character.uasset',b'synthetic')
        for data in (b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07\x01\0", tar, gzip.compress(tar), zip_bytes.getvalue()):
            with self.subTest(signature=data[:5]), self.assertRaises(ValueError):
                source_guard.check_member('example.data',len(data),lambda:io.BytesIO(data))
        for name in ('archive.tar.gz','backup.rar','assets.7z'):
            with self.assertRaisesRegex(ValueError,'Unpack embedded archive'):
                source_guard.check_member(name,1,lambda:io.BytesIO(b'x'))
        for name in ('Example.usdz', 'documentation.docx'):
            package = io.BytesIO()
            with zipfile.ZipFile(package,'w') as z:
                z.writestr('scene.usda' if name.endswith('.usdz') else 'word/document.xml',b'synthetic')
            data = package.getvalue()
            source_guard.check_member(name,len(data),lambda:io.BytesIO(data))
        data = gzip.compress(b'BLENDER-small-synthetic')
        source_guard.check_member('demo.blend',len(data),lambda:io.BytesIO(data))

    def test_renamed_pak_footer_is_bounded(self):
        for version, extra in ((3,0),(9,161),(12,160)):
            payload = bytes(777) + struct.pack('<IIqq',0x5a6f12e1,version,20,10) + bytes(20+extra)
            with self.subTest(version=version), self.assertRaisesRegex(ValueError,'Unreal Pak'):
                source_guard.check_member('ground.bin',len(payload),lambda:io.BytesIO(payload))
            shifted = payload + b' x'
            source_guard.check_member('notes.pdf',len(shifted),lambda:io.BytesIO(shifted))
        class Probe(io.BytesIO):
            read_bytes = 0
            def read(self,*args):
                data = super().read(*args)
                self.read_bytes += len(data)
                return data
        large = bytes(2*1024**2) + payload
        probe = Probe(large)
        with self.assertRaisesRegex(ValueError,'Unreal Pak'):
            source_guard.check_member('ground.bin',len(large),lambda:probe)
        self.assertEqual(probe.read_bytes,512+205)
        path = self.root/'ground.bin'
        path.write_bytes(large)
        with self.assertRaisesRegex(ValueError,'Unreal Pak'):
            source_guard.check_pak_tail(path)
        container = io.BytesIO()
        with zipfile.ZipFile(container, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('renamed.bin',large)
        data = container.getvalue()
        with self.assertRaisesRegex(ValueError,'Unreal Pak'):
            source_guard.check_member('nested.zip',len(data),lambda:io.BytesIO(data))

    @unittest.skipUnless(find_spec('mujoco'),'pip install vibezoo[physics]')
    def test_contact_and_replay(self):
        out=self.root/'benchmark'
        result=evaluate([self.world],out,engine='mujoco',task='push_object',policy='oracle')
        self.assertEqual(result['passed'],1,result)
        episode=out/'world-00-trial-000'
        score=replay(episode,self.root/'push.gif',self.root/'repeat')
        self.assertGreater(score['push_contact_steps'],0)
        self.assertAlmostEqual(score['object_displacement_cm'],score['rerun']['object_displacement_cm'],places=5)
        self.assertTrue((self.root/'push.gif').read_bytes().startswith(b'GIF'))
        if shutil.which('ffmpeg') or find_spec('imageio_ffmpeg'):
            rendered=replay(episode,video_path=self.root/'push.mp4')
            self.assertGreater(rendered['video']['frames'],score['steps'])
        (episode/'00000.png').write_bytes(b'bad frame')
        with self.assertRaises(ValueError):
            replay(episode)

    @unittest.skipUnless(find_spec('mujoco'),'pip install vibezoo[physics]')
    def test_train_and_eval(self):
        other=self.root/'court'
        other.mkdir()
        save(other/'vibezoo.json',project.campus('courtyard'))
        worlds=[self.world,other]
        result=train(worlds,self.root/'training',seeds=[1,2],engine='mujoco',horizon=5)
        self.assertEqual(len(result['episodes']),4)
        self.assertEqual(result['world_count'],2)
        self.assertGreater(result['states'],0)
        weights=Navigator(self.root/'training/policy.json')
        reports=evaluate(worlds,self.root/'test',engine='mujoco',seeds=[42],task='visual_navigation',
                         policy=weights,horizon=6)
        self.assertEqual(len(reports['episodes']),2)
        self.assertEqual(reports['errors'],0)
        self.assertTrue(all(x['seed']==42 for x in reports['episodes']))

    @unittest.skipUnless(find_spec('mujoco'),'pip install vibezoo[physics]')
    def test_observation_boundary(self):
        with vibezoo.make(self.world,engine='mujoco',horizon=4,randomize=True) as env:
            with self.assertRaises(RuntimeError):
                env.step([0,0])
            obs,info=env.reset(seed=123)
            self.assertEqual(set(obs),{'rgb','odometry','target_box'})
            self.assertTrue(obs['target_box'])
            self.assertEqual(obs['rgb'].shape,(288,512,3))
            self.assertNotIn('target',info)
            with self.assertRaises(ValueError):
                env.step([float('nan'),0])
            for _ in range(4):
                frame,_,term,trunc,_=env.step([0,0])
                self.assertEqual(set(frame),{'rgb','odometry'})
            self.assertTrue(trunc)
            self.assertIn('stationary',env.report()['reasons'])
            with self.assertRaises(RuntimeError):
                env.step([0,0])
            before = env.options.copy()
            env.reset(seed=123)
            self.assertEqual(env.options,before)
            env.reset(seed=999)
            self.assertNotEqual(env.options,before)

    def test_three_pinned_source_fallback(self):
        payload = b'fixture'
        pin = ('build/three.min.js', hashlib.sha256(payload).hexdigest())
        with patch.dict(os.environ, VIBEZOO_CACHE=str(self.root)), patch.dict(
                project.DEPENDENCIES, {'three.min.js': pin}), patch.object(
                project.requests.Session, 'get', side_effect=[
                    MagicMock(ok=False, status_code=502),
                    MagicMock(ok=True, content=b'wrong'),
                    MagicMock(ok=True, content=payload)]) as get:
            self.assertEqual(project.dependency('three.min.js'), payload)
            self.assertEqual(get.call_args.args[0],
                             'https://raw.githubusercontent.com/mrdoob/three.js/r160/build/three.min.js')

    def test_three_offline_cache_and_repair(self):
        payload = b'CPU-only fixture'
        digest = hashlib.sha256(payload).hexdigest()
        with patch.dict(os.environ, VIBEZOO_CACHE=str(self.root)), patch.dict(
                project.DEPENDENCIES, {'three.min.js': ('build/three.min.js', digest)}), patch.object(
                project.requests.Session, 'get', return_value=MagicMock(ok=True, content=payload)) as get:
            for _ in range(2):
                self.assertEqual(project.dependency('three.min.js'), payload)
            self.assertEqual(get.call_count, 1)
            entry = self.root/'three'/digest
            entry.write_bytes(b'corrupt')
            self.assertEqual(project.dependency('three.min.js'), payload)
            self.assertEqual(get.call_count, 2)
            self.assertEqual(entry.read_bytes(), payload)
            self.assertEqual(list(entry.parent.iterdir()), [entry])

    def test_three_invalid_bytes_and_network_failure(self):
        attempts = [project.requests.ReadTimeout('private proxy detail'),
                    MagicMock(ok=False, status_code=503), MagicMock(ok=True, content=b'wrong')]
        with patch.dict(os.environ, VIBEZOO_CACHE=str(self.root)), patch.object(
                project.requests.Session, 'get', side_effect=attempts * 2), self.assertRaises(RuntimeError) as cm:
            project.init(self.root/'native')
        for message in ('build/three.min.js', 'ReadTimeout', 'HTTP 503', 'SHA-256 mismatch', '(direct)'):
            self.assertIn(message, str(cm.exception))
        self.assertNotIn('private proxy detail', str(cm.exception))
        self.assertFalse((self.root/'native').exists())

    @unittest.skipUnless(os.environ.get('VZ_SDK_WEB')=='1','Set VZ_SDK_WEB=1 to fetch pinned Three.js and run Chromium')
    def test_native_web(self):
        root=self.root/'native'
        self.assertTrue(project.init(root)['ok'])
        with vibezoo.make(root,horizon=4) as env:
            obs,_=env.reset(seed=42)
            expected=copy.deepcopy(env._rows[0]['boxes'])
            self.assertEqual(set(obs),{'rgb','odometry','target_box'})
            obs['target_box'][0]=-10
            self.assertEqual(env._rows[0]['boxes'],expected)
            frame,_,_,_,info=env.step([50,0])
            self.assertEqual(set(frame),{'rgb','odometry'})
            self.assertEqual(set(info),{'status'})
        with vibezoo.make(root,task='visual_navigation',horizon=4) as env:
            obs,_=env.reset(seed=42)
            self.assertEqual(set(obs),{'rgb','odometry','point_goal'})
            self.assertEqual(obs['point_goal'],[1500,0,0])
        for policy,task,status in [('oracle','person_following','passed'),('vision','person_following','passed'),
                                   ('vision','visual_navigation','passed'),('wrong_person','person_following','failed')]:
            output=self.root/(policy+task)
            result=evaluate([root],output,policy=policy,task=task)
            row=result['episodes'][0]
            self.assertEqual(row['status'],status,row)
            if policy=='wrong_person':
                self.assertIn('wrong_identity',row['reasons'])
                score=replay(output/'world-00-trial-000',rerun=self.root/'again')
                self.assertEqual(score['reasons'],score['rerun']['reasons'])


class PilotCase(unittest.TestCase):
    def setUp(self):
        self.protocol=dict(task='following',rules='scoring-3',runtime='UE-5.9',author_team='authors',
                           currency='CNY',human_cap_h=8,timeout_s=600,tolerance=.02,candidates=[],assignments=[])
        self.data=dict(development={'human_h':40},adaptations=[],reruns=[],followups=[])
        for i in range(13):
            w=f'w{i}'
            self.protocol['candidates'].append(dict(id=w,origin='o'+w,source='custom' if i==12 else ('web','export')[i%2],
                                                    version='v1',license='permission',used_for_debug=False,include=True,
                                                    manual_engineer='AB'[i%2],vibezoo_engineer='BA'[i%2],experience_band='mid'))
            for arm,elapsed in [('manual',6),('vibezoo',2)]:
                self.data['adaptations'].append(dict(world=w,arm=arm,human_h=elapsed,remedy_h=.5,
                                                      fees=dict(compute=1,hosting=2,model=3),passed=True,
                                                      independent_check=True,evidence='run'))
            for team in ('t1','t2','t3'):
                run=dict(id=w+team,team=team,world=w,version='v1',task='following',rules='scoring-3',runtime='UE-5.9')
                self.protocol['assignments'].append(run)
                self.data['reruns'].append(dict(**run,success=True,isolated=True,wrong_identity_rejected=True,
                                               evidence='test-only',author_interventions=0,author_s=0,duration_s=120,
                                               metric_delta=0,at='2026-01-01T00:00:00Z'))
        self.plan=pilot.freeze(self.protocol)
        self.data['plan_sha256']=self.plan['sha256']

    def test_split_and_frozen_design(self):
        candidates=copy.deepcopy(self.protocol['candidates'])
        candidates.append(dict(candidates[0],id='skin',used_for_debug=True))
        groups=pilot.split(candidates,12)
        self.assertEqual({x['id'] for x in groups['train']},{'w0','skin'})
        self.protocol['timeout_s'] = 10000
        with self.assertRaises(ValueError):
            pilot.summarize(self.plan,self.data)

    def test_pilot_denominators(self):
        self.data['reruns'][0]['author_s']=10
        self.data['reruns'][1]['duration_s']=999
        self.data['reruns'][2]['wrong_identity_rejected']=False
        self.data['reruns'].pop(3)
        self.data['adaptations'][1].update(passed=False,reason='timeout')
        self.data['followups']=[dict(kind='patch',team='t2',world='w3',at='2026-01-30T12:00:00Z',reusable=True,evidence='patch'),
                                dict(kind='patch',team='t3',world='w4',at='2026-02-03T00:00:00Z',reusable=True,evidence='late')]
        score=pilot.summarize(self.plan,self.data)
        self.assertEqual(score['assignments'],36)
        self.assertEqual(score['independent_rerun_rate'],32/36)
        self.assertEqual(score['arms']['vibezoo']['hours_per_pass'],30/11)
        self.assertEqual(score['monthly']['2026-01']['environments'],12)
        self.assertEqual(score['repeat_teams_30d'],['t2'])
        self.assertEqual(score['failures'][0]['reason'],'timeout')
        self.assertFalse(score['all_met'])


if __name__ == '__main__':
    unittest.main()
