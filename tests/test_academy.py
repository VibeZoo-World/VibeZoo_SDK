"""Geometry, task and offline-tour contracts for the Ginkgo Court generator."""
import base64
import hashlib
import io
import json
import os
import re
import struct
import tempfile
import unittest
import zipfile
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

import vibezoo
from vibezoo import academy, project
from vibezoo.__main__ import parser
from vibezoo.scoring import intersects


class AcademyGeometry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg, cls.model = academy.build(42, project.campus('academy'))

    def test_repeatable_seasons_and_layout(self):
        self.assertEqual(academy.build(42, project.campus('academy')), (self.cfg, self.model))
        other, mesh = academy.build(1, project.campus('academy'))
        self.assertNotEqual(other['layout_info'], self.cfg['layout_info'])
        self.assertNotEqual(other['walls_cm'], self.cfg['walls_cm'])
        self.assertEqual((self.cfg['season'], other['season']), ('autumn','summer'))
        self.assertNotEqual(mesh, self.model)
        for cfg, raw in ((self.cfg,self.model),(other,mesh)):
            self.assertEqual(hashlib.sha256(raw).hexdigest(), cfg['dependencies']['level.glb'])
            self.assertEqual(cfg['asset_unit'], 'm')
            self.assertEqual(cfg['unit'], 'cm')
            self.assertTrue(cfg['license'].startswith('Set your license'))
            self.assertLess(len(raw), 10*1024**2)
        for seed in (-1, 2**32, True, 1.0, '2'):
            with self.assertRaises(ValueError):
                academy.build(seed, {})

    def test_standalone_glb(self):
        raw = self.model
        magic, v, size, n, tag = struct.unpack_from('<4sIII4s',raw)
        self.assertEqual((magic,v,size,tag), (b'glTF',2,len(raw),b'JSON'))
        header = json.loads(raw[20:20+n])
        self.assertEqual(header['asset']['extras']['layout_seed'],42)
        self.assertFalse(any('uri' in obj for obj in header['buffers']+header['images']))
        self.assertIn('Clock tower', {node['name'] for node in header['nodes']})
        start = 28+n
        self.assertEqual(struct.unpack_from('<I4s',raw,start-8),(len(raw)-start,b'BIN\x00'))
        self.assertEqual(header['buffers'],[dict(byteLength=len(raw)-start)])

        def view(i):
            b = header['bufferViews'][i]
            pos = start+b['byteOffset']
            self.assertEqual(pos%4,0)
            self.assertLessEqual(pos+b['byteLength'],len(raw))
            return memoryview(raw)[pos:pos+b['byteLength']]

        def values(i):
            a = header['accessors'][i]
            dtype = {5121:'u1',5123:'<u2',5125:'<u4',5126:'<f4'}[a['componentType']]
            width = {'SCALAR':1,'VEC2':2,'VEC3':3,'VEC4':4}[a['type']]
            arr = np.frombuffer(view(a['bufferView']),dtype=dtype).reshape(a['count'],width)
            self.assertTrue(np.isfinite(arr).all())
            return arr

        for img in header['images']:
            with Image.open(io.BytesIO(view(img['bufferView']))) as im:
                self.assertEqual(im.format,'PNG')
                im.verify()
        self.assertIn('ground_ao',{img['name'] for img in header['images']})
        ntri = 0
        for mesh in header['meshes']:
            for p in mesh['primitives']:
                mat = header['materials'][p['material']]
                attrs = p['attributes']
                xyz = values(attrs['POSITION'])
                normals = values(attrs['NORMAL'])
                colors = values(attrs['COLOR_0'])
                self.assertEqual(len(normals),len(xyz))
                np.testing.assert_allclose(np.linalg.norm(normals,axis=1),1,atol=1e-5)
                self.assertTrue(header['accessors'][attrs['COLOR_0']]['normalized'])
                self.assertEqual(colors.shape,(len(xyz),4))
                if 'baseColorTexture' in mat['pbrMetallicRoughness']:
                    self.assertEqual(len(values(attrs['TEXCOORD_0'])),len(xyz))
                if 'occlusionTexture' in mat:
                    self.assertEqual(mat['occlusionTexture']['texCoord'],1)
                    uv = values(attrs['TEXCOORD_1'])
                    self.assertTrue(np.all((uv>=0)&(uv<=1)))
                idx = values(p['indices']).reshape(-1,3)
                self.assertLess(idx.max(),len(xyz))
                abc = xyz[idx].astype(float)
                face = np.cross(abc[:,1]-abc[:,0],abc[:,2]-abc[:,0])
                self.assertTrue(np.all(np.linalg.norm(face,axis=1)>1e-8))
                if not mat.get('doubleSided'):
                    self.assertTrue(np.all((face*normals[idx].mean(axis=1)).sum(axis=1)>0))
                ntri += len(idx)
        self.assertTrue(20000<ntri<120000)

    def test_layout_comes_from_static_geometry(self):
        cfg = self.cfg
        walls = cfg['walls_cm']
        boxes = cfg['geometry']
        self.assertEqual(len(boxes),len(set(b['id'] for b in boxes)))
        projected = []
        for b in boxes:
            if b['solid']:
                x,y,_ = b['center']
                dx,dy,_ = b['size']
                projected.append([x-dx/2,y-dy/2,x+dx/2,y+dy/2])
        np.testing.assert_allclose(walls,projected)
        start, target, end = cfg['safe_start']
        self.assertFalse(any(intersects(start,end,wall,35) for wall in walls))
        for v in cfg['views'][:-1]:
            x,y,z = v['eye']
            p = (-z*100,x*100)
            self.assertFalse(any(intersects(p,p,wall,35) for wall in walls),v['name'])
        nav = cfg['navigation']
        time = cfg['horizon']['visual_navigation']*.14
        self.assertGreater(time*.62*150,nav['goal'][0]-nav['tolerance_cm'])
        for ped in cfg['crowd']:
            x,y,z = ped['position']
            vy = ped['speed']*np.sin(np.deg2rad(ped['heading']))
            self.assertFalse(any(intersects([x,y],[x,y+time*vy],wall,25) for wall in walls))
            # Continuous minimum distance to moving people and the reference
            # navigation trajectory, independent of the simulation step.
            for offset,v,r in ((target[0],81,50),(target[0],99,50),(start[0],93,60)):
                rel = np.array([x-offset,y])
                vel = np.array([-v,vy])
                t = np.clip(-rel.dot(vel)/vel.dot(vel),0,time)
                self.assertGreater(np.linalg.norm(rel+t*vel),r)


class AppearancePolicy(unittest.TestCase):
    def test_target_loss_and_recovery_from_rgb_only(self):
        from vibezoo.tracker import AppearanceTracker
        spec = dict(task='person_following',max_speed=75,max_turn=30,fov=90)
        tracker = AppearanceTracker(spec)
        bg = np.full((108,192,3),205,dtype=np.uint8)
        frame = bg.copy()
        frame[19:89,85:107] = [175,25,12]
        frame[43:58,88:104] = [110,37,14]
        cue = [85/192,19/108,107/192,89/108]
        with self.assertRaises(ValueError):
            tracker(dict(rgb=frame))
        start = tracker(dict(rgb=frame,target_box=cue))
        np.testing.assert_allclose(start['lock'],[.5,.5])
        self.assertLessEqual(start['speed'],spec['max_speed'])
        for _ in range(6):
            action = tracker(dict(rgb=frame))
            self.assertIsNotNone(action['lock'])
        self.assertIsNone(tracker(dict(rgb=bg))['lock'])
        reacquired = tracker(dict(rgb=np.roll(frame,2,axis=1)))
        self.assertIsNotNone(reacquired['lock'])
        self.assertLess(abs(reacquired['lock'][0]-.5),.05)
        for bad in (None,[.8,.2,.2,.7],[0,0,1,1.02]):
            with self.assertRaises(ValueError):
                tracker(dict(rgb=frame,target_box=bad))
        with self.assertRaises(ValueError):
            AppearanceTracker(dict(spec,task='visual_navigation'))


class AcademyProject(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.scene = self.root/'scene'
        self.preview = self.root/'tour.html'

    def test_preview_and_package(self):
        args = parser().parse_args(['init',str(self.scene),'--variant','academy',
                                    '--seed','42','--preview',str(self.preview)])
        self.assertEqual(args.seed,42)
        # The default unit suite never needs to contact a CDN.
        data = {'three.min.js': b'/* fixture */', 'THREE-LICENSE.md':b'Three license fixture'}
        deps = {k:('unused',hashlib.sha256(v).hexdigest()) for k,v in data.items()}
        with patch.object(project,'DEPENDENCIES',deps),patch.object(project,'dependency',side_effect=data.get):
            result = project.init(self.scene,variant=args.variant,seed=args.seed,preview=args.preview)
        self.assertTrue(result['ok'],result)
        self.assertTrue(result['warnings'])
        html = self.preview.read_bytes()
        self.assertEqual(result['preview']['sha256'],hashlib.sha256(html).hexdigest())
        self.assertIn(b'Three license fixture',html)
        self.assertNotIn(b'<script src=',html)
        match = re.search(rb'window\.VZEmbedded=(.+?);\n',html)
        embedded = json.loads(match[1])
        cfg = json.loads((self.scene/'vibezoo.json').read_bytes())
        self.assertEqual(cfg,embedded['config'])
        self.assertEqual(base64.b64decode(embedded['model'],validate=True),
                         (self.scene/'level.glb').read_bytes())
        path = self.root/'project.zip'
        project.pack(self.scene,path)
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(set(z.namelist()),{'vibezoo.json',*cfg['dependencies']})
        for name in ('academy.js','campus.js','level.glb','index.html'):
            f = self.scene/name
            before = f.read_bytes()
            f.write_bytes(before+b' ')
            self.assertFalse(project.check(self.scene)['ok'])
            f.write_bytes(before)

    def test_invalid_options_do_not_overwrite(self):
        self.preview.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):
            project.init(self.scene,'academy',preview=self.preview)
        self.assertEqual(self.preview.read_bytes(),b'keep')
        for kwargs in [dict(variant='academy',preview=self.scene/'in.html'),
                       dict(variant='academy',preview=self.root/'out.zip'),
                       dict(variant='campus',seed=4),dict(variant='courtyard',preview=self.root/'p.html'),
                       dict(variant='academy',seed=2**32)]:
            with self.assertRaises(ValueError):
                project.init(self.scene,**kwargs)
        self.assertFalse(self.scene.exists())

    @unittest.skipUnless(find_spec('mujoco'),'pip install vibezoo[physics]')
    def test_mujoco_proxies(self):
        from vibezoo.experiments import baseline
        self.scene.mkdir()
        cfg,_ = academy.build(42,project.campus('academy'))
        (self.scene/'vibezoo.json').write_text(json.dumps(cfg),encoding='utf-8')
        for task in ('visual_navigation','push_object','person_following'):
            with vibezoo.make(self.scene,engine='mujoco',task=task) as env:
                obs,_ = env.reset(seed=42)
                policy = baseline(env,'appearance' if task=='person_following' else 'vision')
                for _ in range(env.spec['horizon']):
                    obs,_,done,limit,_ = env.step(policy(obs))
                    if done or limit:
                        break
                report = env.report()
                self.assertEqual(report['status'],'passed',report)
                if task=='person_following':
                    self.assertEqual(report['wrong_identity_rate'],0)
                    self.assertGreater(report['retention'],.75)
                else:
                    self.assertTrue(report['arrived'])
                if task=='push_object':
                    self.assertGreater(report['push_contact_steps'],0)

    @unittest.skipUnless(os.getenv('VZ_SDK_WEB')=='1','opt in to Chromium')
    def test_offline_tour_then_fixed_step(self):
        from playwright.sync_api import sync_playwright
        project.init(self.scene,'academy',seed=42,preview=self.preview)
        with sync_playwright() as p:
            browser = p.chromium.launch(args=['--enable-unsafe-swiftshader'])
            try:
                page = browser.new_page(viewport=dict(width=375,height=790),has_touch=True)
                errors,requests = [],[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('request',lambda r:requests.append(r.url) if r.url.startswith('http') else None)
                page.goto(self.preview.as_uri()+'?lang=en')
                page.locator('body.ready').wait_for(timeout=25000)
                self.assertEqual(page.locator('h1').inner_text(),'Ginkgo Court')
                self.assertTrue(page.evaluate('document.body.scrollWidth === innerWidth'))
                self.assertEqual(page.locator('#views button').count(),4)
                page.locator('#views button').last.click()
                page.keyboard.press('Home')
                self.assertEqual(page.locator('#views button').first.get_attribute('aria-pressed'),'true')
                pad = page.locator('#pad').bounding_box()
                page.touchscreen.tap(pad['x']+pad['width']/2,pad['y']+pad['height']/4)
                self.assertFalse(page.locator('#views [aria-pressed=true]').count())
                page.locator('#hide').click()
                self.assertFalse(page.locator('footer').is_visible())
                result = page.evaluate("""() => {
                    const s=window.vibezoo.reset(42)
                    const c=document.querySelector('canvas')
                    return [s.player,s.boxes,c.width,c.height]
                }""")
                self.assertEqual(result[0],[0,0,86])
                self.assertIn('target',result[1])
                self.assertEqual(result[2:],[512,288])
                self.assertFalse(requests or errors,(requests,errors))
            finally:
                browser.close()
        with vibezoo.make(self.scene,engine='web',horizon=5) as env:
            obs,_ = env.reset(seed=42)
            frame = obs['rgb']
            self.assertEqual(frame.shape,(288,512,3))
            a,b,c,d = obs['target_box']
            self.assertTrue(0<a<.5<c<1 and 0<b<d<1)
            nxt,*_ = env.step(dict(speed=80,turn=0,lock=[(a+c)/2,(b+d)/2]))
            self.assertAlmostEqual(nxt['odometry'][0],11.2)
            self.assertNotIn('target_box',nxt)
            repeated,_ = env.reset(seed=42)
            np.testing.assert_array_equal(frame,repeated['rgb'])
            changed,_ = env.reset(seed=3418)
            self.assertFalse(np.array_equal(frame,changed['rgb']))


if __name__=='__main__':
    unittest.main()
