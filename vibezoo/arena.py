"""A planar mobile-base proxy in reviewed Duck Worlds geometry. SI, Z up."""

import hashlib
import math
from copy import deepcopy

if __package__:
    from .arena_schema import validate
else:
    from arena_schema import validate
import xml.etree.ElementTree as ET
import numpy as np

try:
    import mujoco as mj
except ImportError as exc:
    raise ImportError(
        'This simulation needs MuJoCo. Install the vibezoo[arena] extra or the kit requirements.'
    ) from exc

DT = 0.04
SUBSTEPS = 16
RADIUS = 0.052
BODY = 0.035
SPEED = 0.45
LIMIT = 1600


def fmt(p):
    return ' '.join(str(float(v)) for v in p)


def model_xml(scene):
    root = ET.Element('mujoco')
    put = ET.SubElement
    put(root, 'compiler', angle='radian')
    put(
        root,
        'option',
        gravity=fmt([0, 0, -scene['gravity']]),
        timestep=str(DT / SUBSTEPS),
        integrator='implicitfast',
        cone='elliptic',
        iterations='40',
    )
    default = put(root, 'default')
    put(default, 'geom', solref='.008 1', solimp='.95 .99 .001')
    assets = put(root, 'asset')
    contacts = put(root, 'contact')

    def rolling_resistance(geom, friction):
        # Approximate free rollers on different surfaces. Ball and box contacts
        # with the world keep the source sliding friction.
        mu = min(0.28, max(0.02, 0.19 * friction))
        put(
            contacts,
            'pair',
            geom1='agent',
            geom2=geom,
            condim='3',
            friction=fmt([mu, mu, 0.002, 0.0001, 0.0001]),
            solref='.008 1',
            solimp='.95 .99 .001',
        )

    world = put(root, 'worldbody')
    put(world, 'light', pos='0 0 4', dir='.15 .3 -1', directional='true')
    w, h = scene['size']
    put(
        world,
        'geom',
        name='base_floor',
        type='box',
        pos='0 0 -.01',
        size=fmt([w / 2, h / 2, 0.01]),
        friction=fmt([scene['floor_mu'], 0.003, 0.0001]),
        rgba='.58 .62 .66 1',
    )
    rolling_resistance('base_floor', scene['floor_mu'])
    base = put(world, 'body', name='agent')
    for axis in ('1 0 0', '0 1 0', '0 0 1'):
        put(base, 'joint', type='slide', axis=axis)
    put(
        base,
        'geom',
        name='agent',
        type='capsule',
        size=fmt([RADIUS, BODY]),
        mass='.32',
        priority='1',
        friction='.19 .002 .0001',
        rgba='.08 .79 .65 1',
    )
    # Low-friction cylindrical bumper engages a ball near its equator.
    put(
        base,
        'geom',
        name='rim',
        type='cylinder',
        size='.055 .022',
        pos='0 0 -.031',
        mass='.02',
        priority='1',
        friction='.045 .001 .00005',
        rgba='.25 .33 .39 1',
    )
    for index, g in enumerate(scene['items']):
        if g['kind'] not in ('box', 'mesh', 'sphere', 'cylinder'):
            raise ValueError('unexpected collision geometry')
        target = world
        args = dict(
            name='item' + str(index),
            type=g['kind'],
            pos=fmt(g['center']),
            quat=fmt(g['rotation']),
            friction=fmt([g['mu'], 0.003, 0.00012]),
            rgba=fmt(g['color']),
        )
        if g['kind'] == 'mesh':
            # Keep separate source hulls separate. No file, texture or plugin loaders.
            key = 'h' + str(index)
            put(assets, 'mesh', name=key, vertex=fmt(np.asarray(g['points']).ravel()))
            args.update(mesh=key)
        else:
            args.update(size=fmt(g['size']))
        if g.get('body'):
            target = put(
                world, 'body', name='part' + str(index), pos=args.pop('pos'), quat=args.pop('quat')
            )
            if g['role'] == 'gate':
                target.set('mocap', 'true')
            else:
                put(target, 'freejoint')
                args.update(mass=str(g['mass']))
                if g['kind'] == 'sphere':
                    args.update(condim='6', friction=fmt([g['mu'], 0.003, 0.0014]))
        put(target, 'geom', **args)
        if g['role'] in ('patch', 'plate', 'platform', 'ramp'):
            rolling_resistance(args['name'], g['mu'])
    return ET.tostring(root, encoding='unicode')


class Arena:
    """XY velocity commands in m/s. Positions are metres, rotations are radians or WXYZ.

    XY and height evolve by force and contact. Yaw follows the commanded direction
    for display only, since the collision body is axially symmetric. Runs are
    independent of the viewer. No GPU or renderer is needed.
    """

    def __init__(self, scene):
        self.scene = scene = deepcopy(validate(scene))
        self.task = None
        self.result = None
        self.model = mj.MjModel.from_xml_string(model_xml(scene))
        self.data = mj.MjData(self.model)
        self.zones = {g['name']: g for g in scene['zones']}
        self.plates = {g['name']: g for g in scene['plates']}
        self.moving = {
            g['body']: self.model.body('part' + str(i)).id
            for i, g in enumerate(scene['items'])
            if g.get('body')
        }
        self.lifts = {g['body']: g for g in scene['items'] if g['role'] == 'gate'}
        self.active = self.model.body('agent').id

    @property
    def xy(self):
        return self.data.qpos[:2].copy()

    def pos(self, key):
        return self.data.xpos[self.moving[key]].copy()

    def reset(self, task, seed=None):
        """Use the authored starting pose unless an explicit jitter seed was given."""
        if isinstance(task, str):
            task = next((t for t in self.scene['tasks'] if t['name'] == task), None)
        if task not in self.scene['tasks']:
            raise ValueError('unknown task')
        self.task = task = deepcopy(task)
        self.goals = task.get('goals') or [task['goal']]
        self.opened = {}
        self.touched = set()
        self.result = None
        self.phase = 0
        self.steps = 0
        self.length = 0.0
        self.events = []
        self.seed = seed
        start = np.array(task['start'], dtype=float)
        if seed is not None:
            if type(seed) is not int or not 0 <= seed < 2**32:
                raise ValueError('seed must be an unsigned 32-bit integer')
            if 'start_jitter' not in task:
                raise ValueError('task has no start variation')
            key = f'{seed}/{self.scene["asset_id"]}/{task["name"]}'.encode()
            rng = np.random.default_rng(int.from_bytes(hashlib.sha256(key).digest()[:8], 'little'))
        for _ in range(32):
            pose = start if seed is None else start + rng.uniform(-1, 1, 3) * task['start_jitter']
            mj.mj_resetData(self.model, self.data)
            self.data.qpos[:3] = [*pose[:2], RADIUS + BODY + 0.008]
            mj.mj_forward(self.model, self.data)
            if any(abs(x) + 0.055 > w / 2 for x, w in zip(pose[:2], self.scene['size'], strict=True)):
                continue
            if any(
                math.dist(pose[:2], self.zones[z]['center']) <= self.zones[z]['radius']
                for z in task.get('avoid', ())
            ):
                continue
            if not any(
                c.dist < -0.003 and self.active in self.model.geom_bodyid[c.geom]
                for c in self.data.contact
            ):
                break
        else:
            raise ValueError('No safe starting pose')
        self.yaw = float(pose[2])
        for _ in range(48):
            mj.mj_step(self.model, self.data)
        mj.mj_forward(self.model, self.data)
        self.initial = self.xy
        self.hazards = [
            (name, *self.zones[name]['center'], self.zones[name]['radius'] ** 2)
            for name in task.get('avoid', ())
        ]

        return self.observe()

    def observe(self):
        """Small serializable state for a controller. All velocities are world-frame."""
        if self.task is None:
            raise RuntimeError('reset before observing')
        return dict(
            step=self.steps,
            position=self.data.qpos[:3].tolist(),
            velocity=self.data.qvel[:3].tolist(),
            yaw=float(self.yaw),
            bodies={name: self.pos(name).tolist() for name in self.moving},
            opened=sorted(self.opened),
            contact=sorted(self.touched),
            remaining=self.goals[self.phase :],
            result=self.result,
        )

    def detect(self):
        t = self.task
        p = self.xy
        for plate in self.plates.values():
            a = plate['opens']
            if a not in self.opened and max(abs(p - plate['center'])) <= plate['size'] / 2:
                self.opened[a] = self.data.time
                self.events.append([self.steps, 'plate', plate['name']])
        if t['kind'] == 'gate' and t['gate'] not in self.opened:
            return
        if t['kind'] == 'push':
            if t['object'] not in self.touched:
                return
            p = self.pos(t['object'])[:2]
        z = self.zones[self.goals[self.phase]]
        if math.dist(p, z['center']) <= z['radius']:
            self.events.append([self.steps, 'goal', z['name']])
            self.phase += 1
            if self.phase == len(self.goals):
                self.result = 'success'

    def step(self, action):
        if self.task is None:
            raise RuntimeError('reset before stepping')
        if self.result:
            raise RuntimeError('episode finished')
        try:
            value = np.asarray(action, dtype=float)
        except (TypeError, OverflowError, ValueError) as exc:
            raise ValueError('invalid velocity') from exc
        if value.shape != (2,):
            raise ValueError('expected [vx, vy] in m/s')
        x, y = value
        norm = math.hypot(x, y)
        if not math.isfinite(norm):
            raise ValueError('non-finite velocity')
        target = np.asarray([x, y]) * min(1, SPEED / max(0.0001, norm))
        before = self.xy
        d = self.data
        m = self.model
        self.steps += 1
        if norm > 0.02:
            a = math.atan2(y, x) - self.yaw
            self.yaw += max(-0.36, min(0.36, math.atan2(math.sin(a), math.cos(a))))
        for _ in range(SUBSTEPS):
            for name, start in self.opened.items():
                b = self.lifts[name]
                v = min(1.0, (d.time - start) / 0.38)
                d.mocap_pos[m.body_mocapid[self.moving[name]], 2] = b['center'][2] + b[
                    'travel'
                ] * v * v * (3 - 2 * v)
            force = 48 * (target - d.qvel[:2])
            d.qfrc_applied[:2] = force * min(1, 6.0 / max(0.000001, math.hypot(*force)))
            mj.mj_step(m, d)
            px, py = d.qpos[:2]
            if not self.result:
                for name, hx, hy, r2 in self.hazards:
                    if (px - hx) ** 2 + (py - hy) ** 2 <= r2:
                        self.result = 'hazard'
                        self.events.append([self.steps, 'hazard', name])
                        break
            if not self.result and self.task['kind'] == 'push':
                name = self.task['object']
                if name not in self.touched:
                    ids = self.moving[name]
                    for contact in d.contact:
                        a, b = m.geom_bodyid[contact.geom]
                        if a == self.active and b == ids or b == self.active and a == ids:
                            self.touched.add(name)
                            self.events.append([self.steps, 'contact', name])
                            break
        mj.mj_forward(m, d)
        self.length += math.dist(before, self.xy)
        if not np.all(np.isfinite(d.qpos)) or any(q.number for q in d.warning):
            raise RuntimeError('MuJoCo step failed')
        if not self.result:
            self.detect()
        if not self.result and self.steps >= LIMIT:
            self.result = 'timeout'

        return self.observe()

    def frame(self):
        frame = [*self.data.qpos[:3], self.yaw]
        for i in self.moving.values():
            frame.extend([*self.data.xpos[i], *self.data.xquat[i]])
        return np.round(frame, 6).tolist()
