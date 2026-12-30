"""World binding, action limits and observation boundary."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import random
import time

import numpy as np
from PIL import Image

from .scoring import assess, direction
from .platforms import delivery_platform, platform_of


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def checksum(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for part in iter(lambda: stream.read(1024**2), b''):
            h.update(part)
    return h.hexdigest()


def local(root, name):
    file = (root / name).resolve()
    if not file.is_relative_to(root) or not file.is_file():
        raise ValueError(f'Missing or external input: {name}')
    return file


def number(x, low=-1e8, high=1e8):
    if isinstance(x, bool):
        raise ValueError('Boolean is not a coordinate')
    v = float(x)
    if not math.isfinite(v) or not low <= v <= high:
        raise ValueError(f'Expected [{low}, {high}], got {x}')
    return v


def vector(values, n=3):
    if not isinstance(values, (list, tuple)) or len(values) != n:
        raise ValueError(f'Expected {n} coordinates')
    return [number(v) for v in values]


def frame_quality(frame):
    """Measure rendered samples independently from movement success."""
    gray = np.asarray(Image.fromarray(frame).convert('L'))
    return dict(white=round(float(np.mean(gray>=250)),5),
                black=round(float(np.mean(gray<=5)),5), contrast=round(float(gray.std()),2))


def spec_for(cfg, engine, task, agent, clock, dt, ticks, horizon, require_identity):
    nav = cfg.get('navigation', {})
    if task not in ('person_following', 'visual_navigation', 'push_object'):
        raise ValueError('Choose person_following, visual_navigation or push_object')
    if task == 'push_object' and (engine != 'mujoco' or agent != 'wheeled_robot'):
        raise ValueError('push_object requires the MuJoCo planar base')
    if agent not in ('pedestrian', 'wheeled_robot', 'drone'):
        raise ValueError('Choose pedestrian, wheeled_robot or drone')
    if len(cfg['safe_start']) != 3:
        raise ValueError('Expected player, target and route end in safe_start')
    points = [vector(v) for v in cfg['safe_start']]
    goal = vector(nav.get('goal', points[2]))
    tolerance = number(nav.get('tolerance_cm', 45), 1, 1000)
    if task == 'push_object':
        push = cfg['push']
        goal = vector(push['goal'])
        tolerance = number(push['tolerance_cm'],1,100)
        if math.dist(vector(push['position'])[:2],goal[:2]) <= tolerance:
            raise ValueError('The box must start outside the goal')
    if task == 'visual_navigation' and math.dist(points[0][:3 if agent=='drone' else 2], goal[:3 if agent=='drone' else 2]) <= tolerance:
        raise ValueError('Navigation goal must be outside the reset region')
    if not isinstance(horizon, int) or not 1 <= horizon <= 10000:
        raise ValueError('Expected a positive horizon up to 10000')
    dt = number(dt, .01, 1)
    if not isinstance(ticks, int) or not 1 <= ticks <= 1000:
        raise ValueError('Expected 1..1000 frames per step')
    body = cfg.get('bodies', {}).get(agent, {})
    settings = dict(radius_cm=number(body.get('radius_cm', 35), 1, 500),
                    max_turn=number(body.get('max_turn', 60), 1, 360),
                    max_speed=number(body.get('max_speed', 150), 1, 2000),
                    fov=number(body.get('fov', 90), 30, 155))
    walls = [vector(w, 4) for w in cfg.get('walls_cm', ())]
    return dict(engine=engine, task=task, agent=agent, clock=clock, dt=dt, ticks=ticks,
                horizon=horizon, require_identity=require_identity, **settings,
                goal=goal, tolerance_cm=tolerance, walls=walls,
                vertical_limit_cm=number(cfg.get('vertical_limit_cm', 80), 1),
                max_step_cm=settings['max_speed']*(dt if clock == 'fixed' else max(dt*2, ticks/15)) + 30)


def make(world, task='person_following', agent=None, engine=None, *, receipt=None, config=None,
         clock=None, dt=.14, ticks=5, horizon=None, require_identity=True, randomize=False,
         target_actor=None):
    """Attach to an installed Unreal world or a native scene folder.

    Camera RGB is uint8 HWC. Controls are forward cm/s and turn degrees/s.
    Only drone profiles accept climb. A lock is a normalized point on the current image.
    target_actor selects a cooked UnrealZoo appearance for the tracked character.
    """
    root = Path(world).expanduser().resolve()
    engine = engine or ('web' if (root/'vibezoo.json').is_file() else 'unreal')
    if target_actor is not None and (engine != 'unreal' or task != 'person_following'):
        raise ValueError('target_actor requires Unreal and person_following')
    binding = {}
    if engine == 'unreal':
        from .unreal import Unreal, validate_target_actor
        manifest = None
        if (root/'manifest.json').is_file() or not config or not receipt or target_actor is not None:
            manifest = read(local(root, 'manifest.json'))
            binding.update(build=manifest.get('build'), host=manifest.get('host'))
            config = config or local(root, manifest['track'])
            receipt = receipt or local(root, manifest['receipt'])
        cfg = read(config)
        receipt_data = read(receipt)
        if manifest is None:
            if platform_of(receipt_data.get('platform')) != 'windows':
                raise ValueError('A non-Windows Unreal session requires its matching manifest')
            target_platform = 'windows'
        else:
            target_platform = delivery_platform(manifest, receipt_data)
        if 'platform' in cfg and platform_of(cfg['platform']) != target_platform:
            raise ValueError('Track configuration and world platforms differ')
        binding['platform'] = target_platform
        if target_actor is not None:
            validate_target_actor(target_actor, manifest, cfg)
            binding['core_sha256'] = manifest['base']['sha256']
        binding.update(receipt=str(Path(receipt).resolve()), map=cfg['env_map'])
        create = lambda spec: Unreal(cfg, receipt_data, spec)
    elif engine in ('web', 'mujoco'):
        config = config or root/'vibezoo.json'
        cfg = read(config)
        if engine == 'web':
            from .web import Web
            create = lambda spec: Web(root, cfg, spec)
        else:
            from .physics import Physics
            create = lambda spec: Physics(root, cfg, spec)
    else:
        raise ValueError('Choose unreal, web or mujoco')
    binding.update(config=str(Path(config).resolve()), config_sha256=checksum(config))
    if (root/'manifest.json').is_file():
        binding['manifest_sha256'] = checksum(root/'manifest.json')
    if not agent:
        agent = 'pedestrian' if engine == 'unreal' else 'wheeled_robot'
    clock = clock or ('realtime' if engine == 'unreal' else 'fixed')
    default_horizon = 7 if engine == 'unreal' and task == 'person_following' else 60
    if horizon is None:
        horizon = cfg.get('horizon', {}).get(task, default_horizon)
    spec = spec_for(cfg, engine, task, agent, clock, dt, ticks, horizon, require_identity)
    if target_actor is not None:
        spec['target_actor'] = target_actor
    return Environment(root, cfg, spec, create(spec), binding, randomize)


class Environment:
    """Gym-style episode. Only policy inputs cross the observation boundary."""
    def __init__(self, root, cfg, spec, driver, binding, randomize):
        self.root, self.cfg, self.spec = root, cfg, spec
        self._driver, self.binding, self.randomize = driver, binding, randomize
        self._done = True
        self._closed = False

    def reset(self, seed=0, options=None, *, scenario=None):
        """Start the default episode or select a named set of reset options from this world."""
        if self._closed:
            raise RuntimeError('Closed environment')
        self._done = True
        rng = random.Random(seed)
        if scenario is not None:
            if options is not None:
                raise ValueError('Use either a named scenario or explicit reset options')
            choices = self.cfg.get('scenarios')
            if not isinstance(scenario, str) or not scenario or not isinstance(choices, dict) or scenario not in choices:
                raise ValueError(f'Unknown world scenario {scenario!r}')
            options = choices[scenario]
            if not isinstance(options, dict) or set(options) - {'yaw_offset', 'target_speed', 'crowd'}:
                raise ValueError('Expected scenario reset options for yaw_offset, target_speed or crowd')
        options = dict(options or {})
        yaw = number(options.get('yaw_offset', rng.uniform(-3, 3) if self.randomize else 0), -180, 180)
        speed = self.cfg.get('tracking', {}).get('target_speed', 85)
        if self.randomize:
            speed *= rng.uniform(.9, 1.1)
        crowd = [dict(position=vector(x['position']), speed=number(x['speed'], -200, 200),
                      heading=number(x['heading'])) for x in options.get('crowd', self.cfg.get('crowd', []))]
        self.options = dict(yaw_offset=yaw, target_speed=number(options.get('target_speed', speed), 0, 200),
                            crowd=crowd)
        self.seed = seed
        start = time.perf_counter()
        frame, row = self._driver.reset(seed, self.options)
        row['image_quality'] = frame_quality(frame)
        row['reset_s'] = time.perf_counter() - start
        self._rows = [row]
        self._done = False
        return self._obs(frame, row, True), {'seed': seed, 'reset_s': row['reset_s']}

    def _obs(self, frame, row, initial=False):
        if frame.ndim != 3 or frame.shape[2] != 3 or frame.dtype != np.uint8:
            raise ValueError('Expected HWC uint8 RGB')
        p, start = row['player'], self._rows[0]
        angle = math.radians(start['heading'])
        dx, dy = p[0]-start['player'][0], p[1]-start['player'][1]
        obs = dict(rgb=frame, odometry=[dx*math.cos(angle)+dy*math.sin(angle),
                                        dy*math.cos(angle)-dx*math.sin(angle), p[2]-start['player'][2],
                                        math.remainder(row['heading']-start['heading'], 360)])
        if self.spec['task'] in ('visual_navigation','push_object'):
            goal = self.spec['goal']
            obs['point_goal'] = [math.dist(p[:2], goal[:2]), direction(p, goal, row['heading']), goal[2]-p[2]]
            if 'object' in row:
                obs['object_polar'] = [math.dist(p[:2],row['object'][:2]), direction(p,row['object'],row['heading'])]
        elif initial:
            box = (row.get('boxes') or {}).get('target')
            obs['target_box'] = list(box) if box else None
        return obs

    def step(self, action):
        if self._closed or self._done:
            raise RuntimeError('Call reset before stepping')
        if not isinstance(action, dict):
            speed, turn = action
            action = {'speed': speed, 'turn': turn}
        autonomous = action.get('navigate') is True
        if autonomous:
            if (self.spec['agent'],self.spec['engine'],self.spec['task']) != ('drone','unreal','visual_navigation'):
                raise ValueError('Native flight navigation requires an Unreal drone and visual_navigation')
            if set(action) != {'navigate'}:
                raise ValueError('Cannot combine manual control with autonomous navigation')
            action = {'speed':0,'turn':0}
        if set(action) - {'speed', 'turn', 'climb', 'lock'}:
            raise ValueError('Unsupported control')
        s = self.spec
        lock = action.get('lock')
        if lock is not None:
            lock = [number(x, 0, 1) for x in vector(lock, 2)]
        climb = number(action.get('climb', 0), -100, 100)
        if climb and s['agent'] != 'drone':
            raise ValueError('Ground agents cannot climb')
        command = dict(speed=number(action['speed'], -s['max_speed'], s['max_speed']),
                       turn=number(action['turn'], -s['max_turn'], s['max_turn']), lock=lock, climb=climb)
        if autonomous:
            command = {'navigate':True}
        start = time.perf_counter()
        frame, row = self._driver.step(command)
        row['image_quality'] = frame_quality(frame)
        row.update(action=command, step_s=time.perf_counter()-start)
        self._rows.append(row)
        score = assess(self._rows, s)
        timeout = len(self._rows)-1 >= s['horizon']
        terminal = bool(score['reasons']) or bool(score['arrived'])
        if terminal or timeout:
            score = assess(self._rows, s, final=True)
            self._done = True
        if score['arrived'] is not None:
            old = self._rows[-2]
            body = 'object' if s['task']=='push_object' else 'player'
            reward = (math.dist(old[body][:2], old['target'][:2]) - score['distance_cm'])/100
        else:
            reward = 1 - abs(score['distance_cm']-250)/250
        if self._done:
            reward += 2 if score['status'] == 'passed' else -2
        return self._obs(frame, row), float(reward), terminal, timeout and not terminal, {'status': score['status']}

    def report(self):
        if not self._done or not hasattr(self, '_rows'):
            raise RuntimeError('Complete an episode to obtain its verification report')
        return assess(self._rows, self.spec, final=True)

    def close(self):
        if not self._closed:
            self._closed = True
            self._driver.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
