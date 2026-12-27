"""Fixed-step MuJoCo planar base and flying-body proxy for the portable box scene."""
from __future__ import annotations

import math

import numpy as np

from .env import number, vector


def coordinates(p):
    return [p[0]/100, -p[1]/100, p[2]/100]


def fmt(values):
    return ' '.join(str(float(x)) for x in values)


class Physics:
    """Velocity-controlled body with actual MuJoCo contacts, RGB and instance masks.

    The model is a low-order actuator proxy, not a calibrated robot. Keep scores
    separate from Unreal/Three.js even when the portable source geometry is shared.
    """
    def __init__(self, root, cfg, spec):
        import mujoco
        if spec['clock'] != 'fixed' or not cfg.get('geometry'):
            raise ValueError('MuJoCo requires a fixed clock and geometry[] box primitives')
        self.mj = mujoco
        self.cfg, self.spec = cfg, spec
        self.renderer = None

    def model_xml(self):
        step = self.spec['dt']/self.substeps
        fovy = math.degrees(2*math.atan(math.tan(math.radians(self.spec['fov']/2))*9/16))
        items = [f'<mujoco><option timestep="{step}"/><worldbody>',
                 '<light pos="3 0 15" dir="0 0 -1" directional="true"/>']
        for box in self.cfg['geometry']:
            xyz = fmt(coordinates(vector(box['center'])))
            size = fmt([number(v, .01)/200 for v in vector(box['size'])])
            c = bytes.fromhex(box['color'].removeprefix('#'))
            rgba = fmt([x/255 for x in c]+[1])
            collide = int(bool(box.get('solid')))
            items.append(f'<geom type="box" size="{size}" pos="{xyz}" rgba="{rgba}" '
                         f'contype="{collide}" conaffinity="{collide}"/>')
        for name in self.people:
            tint = '.75 .22 .1 1' if name=='target' else '.68 .29 .22 1'
            items.append(f'<body mocap="true" name="{name}"><geom type="capsule" size=".22 .59" '
                         f'rgba="{tint}"/></body>')
        items.append('<body name="base"><joint type="slide" axis="1 0 0"/>'
                     '<joint type="slide" axis="0 1 0"/>')
        if self.flight:
            items.append('<joint type="slide" axis="0 0 1"/>')
        else:
            items.append(f'<joint type="slide" axis="0 0 1" range="{self.height} {self.height+.00001}"/>')
        items.append(f'<joint type="hinge" axis="0 0 1"/>'
                     f'<geom type="cylinder" size="{self.spec["radius_cm"]/100} .29" mass="18"/>'
                     f'<camera name="ego" pos="0 0 .52" xyaxes="0 -1 0 .15 0 1" fovy="{fovy}"/>'
                     '</body>')
        if self.spec['task']=='push_object':
            box = self.cfg['push']
            xyz = fmt(coordinates(vector(box['position'])))
            friction = number(box['frictionloss_n'],0,100)
            mass = number(box['mass_kg'],.01,100)
            items.append(f'<body name="box" pos="{xyz}">'
                         f'<joint type="slide" axis="1 0 0" damping="8" frictionloss="{friction}"/>'
                         f'<joint type="slide" axis="0 1 0" damping="8" frictionloss="{friction}"/>'
                         f'<geom type="box" size=".26 .26 .26" mass="{mass}" rgba=".89 .35 .09 1"/></body>')
        items.append('</worldbody></mujoco>')
        return ''.join(items)

    def reset(self, seed, options):
        self.close()
        a,b,_ = self.cfg['safe_start']
        self.height = a[2]/100
        self.flight = self.spec['agent']=='drone'
        self.substeps = math.ceil(self.spec['dt']/.005)
        self.people = {}
        if self.spec['task']=='person_following':
            self.people['target'] = (b,self.cfg['heading'],options['target_speed'])
        for i,ped in enumerate(options['crowd']):
            self.people[f'ped{i}'] = (ped['position'],ped['heading'],ped['speed'])
        self.model = self.mj.MjModel.from_xml_string(self.model_xml())
        self.data = self.mj.MjData(self.model)
        self.data.qpos[:4] = [*coordinates(a), -math.radians(self.cfg['heading']+options['yaw_offset'])]
        self.renderer = self.mj.Renderer(self.model, height=288, width=512)
        self.update_people()
        self.mj.mj_forward(self.model,self.data)
        self.base = self.model.body('base').id
        self.box = self.model.body('box').id if self.spec['task']=='push_object' else None
        self.pushing = False
        return self.observe(self.contact())

    def update_people(self):
        for name,(p,angle,speed) in self.people.items():
            body = self.model.body(name)
            theta = math.radians(angle)
            d = self.data.time * speed
            self.data.mocap_pos[body.mocapid[0]] = coordinates([p[0]+math.cos(theta)*d,p[1]+math.sin(theta)*d,p[2]])

    def contact(self):
        hit = False
        for c in self.data.contact:
            bodies = set(self.model.geom_bodyid[c.geom])
            if self.base in bodies:
                if self.box in bodies:
                    self.pushing = True
                else:
                    hit = True
        return hit

    def step(self, action):
        hit = False
        self.pushing = False
        for _ in range(self.substeps):
            self.update_people()
            theta = self.data.qpos[3]
            v = action['speed']/100
            self.data.qvel[:4] = [math.cos(theta)*v,math.sin(theta)*v,action['climb']/100,-math.radians(action['turn'])]
            self.mj.mj_step(self.model, self.data)
            hit |= self.contact()
        self.update_people()
        self.mj.mj_forward(self.model,self.data)
        return self.observe(hit or self.contact())

    def observe(self, hit):
        def pos(name):
            x,y,z = self.data.body(name).xpos
            return [float(x*100),float(-y*100),float(z*100)]
        self.renderer.update_scene(self.data, camera='ego')
        image = self.renderer.render().copy()
        boxes = None
        if 'target' in self.people:
            self.renderer.enable_segmentation_rendering()
            seg = self.renderer.render()
            self.renderer.disable_segmentation_rendering()
            boxes = {}
            for name in self.people:
                gid = self.model.body(name).geomadr[0]
                ys,xs = np.nonzero((seg[:,:,0]==gid) & (seg[:,:,1]==int(self.mj.mjtObj.mjOBJ_GEOM)))
                if xs.size >= 16:
                    boxes[name] = [float(xs.min()/512),float(ys.min()/288),
                                   float((xs.max()+1)/512),float((ys.max()+1)/288)]
        extra = dict(object=pos('box'),box_contact=self.pushing) if self.box is not None else {}
        return image, dict(t=self.data.time, player=pos('base'), heading=-math.degrees(self.data.qpos[3]), **extra,
                           target=pos('target') if 'target' in self.people else self.spec['goal'],
                           crowd=[pos(n) for n in self.people if n!='target'], collision=hit, boxes=boxes)

    def close(self):
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None
