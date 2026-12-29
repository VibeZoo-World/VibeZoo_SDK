"""UnrealCV transport for existing UnrealZoo sessions. Never launch a second engine."""
from __future__ import annotations

import json
import math
import re
import socket
import struct
import time
import uuid
from contextlib import suppress
from io import BytesIO

import numpy as np
from PIL import Image

MAGIC = 0x9e2b83c1
PERSON = '/Game/SmartLocomotion/Blueprints/BP_Character.BP_Character'
METAHUMAN = '/Game/MetaHumans/Tracking/BP_MetaHuman.BP_MetaHuman'
DRONE = '/Game/Drone_Pack/Drone_Bp/BP_Drone_customized.BP_Drone_customized'

# Appearance slots are specific to the cooked BP_Character in this Core.
# Keep external IDs separate from command names and numeric Blueprint inputs.
ACTOR_HOST = '3e9f647167eab6d8'
ACTOR_CORE_SHA256 = 'd7d9fb9bac7d64f0f2a4365e7d72dd23a1d23d9984c94974d8cbb98e41bc6a52'
TARGET_ACTORS = {
    f'uz-{kind}-{slot:02d}': (command, slot)
    for kind, command, slots in (
        ('human', 'set_app', range(1, 20)),
        ('dog', 'set_app', range(20, 34)),
        ('animal', 'set_animal_app', range(28)),
    )
    for slot in slots
}


def validate_target_actor(actor, manifest, cfg):
    if not isinstance(actor, str) or actor not in TARGET_ACTORS:
        raise ValueError('Unknown UnrealZoo tracking appearance. Use a human, dog or animal Gallery ID.')
    # Early Tracking exports omitted task from the Track JSON. The manifest is authoritative.
    if manifest.get('task') != 'Tracking' or cfg.get('task', 'Tracking') != 'Tracking':
        raise ValueError('Target appearance requires an exported Tracking world and matching Track configuration')
    base = manifest.get('base')
    if (manifest.get('host') != ACTOR_HOST or not isinstance(base, dict)
            or base.get('host') != ACTOR_HOST or base.get('sha256') != ACTOR_CORE_SHA256):
        raise ValueError('Target appearance requires the matching UnrealZoo Core listed in the Gallery')
    if manifest.get('map') != cfg['env_map']:
        raise ValueError('Track configuration does not match the installed world manifest')


class UnrealCV:
    def __init__(self, port):
        self.sock = socket.create_connection(('127.0.0.1', port), 5)
        self.sock.settimeout(40)
        self.reader = self.sock.makefile('rb')
        self.index = 0
        try:
            if not self.read().startswith(b'connected'):
                raise RuntimeError('Unexpected UnrealCV greeting')
        except BaseException:
            self.close()
            raise

    def read(self):
        header = self.reader.read(8)
        if len(header) != 8:
            raise EOFError('UnrealCV disconnected')
        magic, size = struct.unpack('<II', header)
        if magic != MAGIC or size > 128*1024**2:
            raise RuntimeError('Invalid UnrealCV header')
        raw = self.reader.read(size)
        if len(raw) != size:
            raise EOFError('Incomplete UnrealCV frame')
        return raw

    def __call__(self, cmd, raw=False):
        prefix = f'{self.index}:'.encode()
        self.index += 1
        payload = prefix + cmd.encode()
        self.sock.sendall(struct.pack('<II', MAGIC, len(payload)) + payload)
        reply = self.read()
        if not reply.startswith(prefix):
            raise RuntimeError('Unexpected UnrealCV reply')
        data = reply[len(prefix):]
        if data.lower().startswith(b'error'):
            raise RuntimeError(f'{cmd}: {data[:200].decode(errors="replace")}')
        return data if raw else data.decode().strip()

    def close(self):
        self.reader.close()
        self.sock.close()


def fmt(values):
    return ' '.join(f'{v:.4f}' for v in values)


def vec(text):
    p = [float(v) for v in text.split()]
    if len(p) != 3 or not all(map(math.isfinite, p)):
        raise RuntimeError('Invalid UnrealCV vector')
    return p


def rgb(raw):
    with Image.open(BytesIO(raw)) as im:
        return np.asarray(im.convert('RGB'))


def masks(image, colors):
    result = {}
    for name, color in colors.items():
        ys, xs = np.nonzero((image == color).all(axis=-1))
        if len(xs) >= 16:
            result[name] = [float(xs.min()/image.shape[1]), float(ys.min()/image.shape[0]),
                            float((xs.max()+1)/image.shape[1]), float((ys.max()+1)/image.shape[0])]
    return result


class Unreal:
    def __init__(self, cfg, receipt, spec):
        if receipt['map'] != cfg['env_map']:
            raise ValueError('Receipt and Track configuration belong to different worlds')
        if spec['clock'] not in ('realtime', 'ticks'):
            raise ValueError('Unreal requires realtime or ticks. A frame count is not a physical time step.')
        if spec['agent'] == 'wheeled_robot' and not cfg.get('wheeled_blueprint'):
            raise ValueError('Declare wheeled_blueprint with a compatible set_move interface in the scene')
        # Only a world that supplies the additional Blueprint can request it.
        self.metahuman_apps = {}
        if 'metahuman_apps' in cfg:
            slots = cfg['metahuman_apps']
            if (not isinstance(slots, list) or len(slots) != 2
                    or any(type(slot) is not int or not 1 <= slot <= 4 for slot in slots)):
                raise ValueError('metahuman_apps requires player and target slots in 1..4')
            self.metahuman_apps = dict(player=slots[0], target=slots[1])
        self.spec = spec
        self.cfg = cfg
        self.cv = UnrealCV(int(receipt['port']))
        self.actors = {}
        self.prefix = 'VZSDK' + uuid.uuid4().hex[:10]
        self.colors = {}
        self.paused = False
        try:
            if json.loads(self.cv('vget /scene/perception 500 4 4'))['world_path'] != receipt['map']:
                raise ValueError('Running map differs from receipt')
            self.original = {k: self.cv(f'vget /camera/0/{k}') for k in ('location', 'rotation', 'fov')}
            if self.cv('vget /action/game/is_paused') != 'false':
                raise ValueError('Use a running, unpaused UnrealZoo world')
        except BaseException:
            self.cv.close()
            raise

    def cleanup(self):
        if self.paused:
            self.cv('vset /action/game/resume')
            self.paused = False
        for actor in list(self.actors.values()):
            self.cv(f'vset /object/{actor}/destroy')
        # UE reserves destroyed UObject names until garbage collection. A reset
        # can spawn immediately by using fresh names for the next episode.
        if self.actors:
            self.prefix = 'VZSDK' + uuid.uuid4().hex[:10]
        self.actors.clear()
        self.colors.clear()

    def spawn(self, role, pose, yaw, bp=PERSON):
        appearance = None
        if bp == PERSON:
            actor = self.spec.get('target_actor') if role == 'target' else None
            if actor is not None:
                # Explicit Gallery appearances belong to BP_Character even in a MetaHuman world.
                appearance = TARGET_ACTORS[actor]
            elif role in self.metahuman_apps:
                bp = METAHUMAN
                appearance = 'set_app', self.metahuman_apps[role]
            else:
                # Older worlds and crowd members use civilian outfits from the Core.
                appearance = 'set_app', {'player': 12, 'target': 3}.get(role, 11)
        if not re.fullmatch(r'/Game/[\w/]+\.[\w]+', bp):
            raise ValueError('Invalid blueprint path')
        name = self.prefix + role
        reply = self.cv(f'vset /objects/spawn_from_path {bp} {name} ' + fmt(pose))
        if reply != name:
            raise RuntimeError(f'Cannot spawn {role} from {bp}: {reply}')
        self.actors[role] = name
        if appearance:
            command, slot = appearance
            self.cv(f'vbp {name} SpawnDefaultController')
            self.cv(f'vbp {name} {command} {slot}')
        if bp == DRONE:
            # Match the UnrealZoo drone template. The Blueprint's camera orbit faces
            # opposite the flight heading. Its native path planner uses the measured
            # collision envelope, not the display mesh radius.
            self.cv(f'vbp {name} set_phy 0')
            self.cv(f'vset /object/{name}/scale 0.1 0.1 0.1')
            self.cv(f'vbp {name} set_move 0 0 0 0')
            self.cv(f'vbp {name} set_rotation {math.remainder(yaw-180,360):.4f}')
            radius = json.loads(self.cv(f'vbp {name} nav_update_collision'))['ReturnValue']
            if not math.isfinite(radius) or radius <= 0:
                raise RuntimeError('Drone collision envelope unavailable')
            self.radius = radius
            self.cv(f'vbp {name} set_phy 1')
        else:
            self.cv(f'vset /object/{name}/rotation 0 {yaw} 0')
        if role != 'player':
            response = self.cv(f'vget /object/{name}/color')
            color = [int(x) for x in re.findall(r'[RGB]=(\d+)', response)]
            if len(color) == 3 and any(color):
                self.colors[role] = color

    def reset(self, seed, options):
        self.cleanup()
        existing = self.cv('vget /objects').split()
        # Launcher creates a free-standing character at the task origin.
        if 'VZPerson' in existing:
            self.cv('vset /object/VZPerson/destroy')
            time.sleep(.25)
        if 'VZTracker' in existing or 'VZTarget' in existing:
            raise RuntimeError('A previous run still owns VZTracker or VZTarget. Use a fresh launcher receipt.')
        a, b, _ = self.cfg['safe_start']
        yaw = self.cfg['heading']
        actor = self.spec['agent']
        blueprint = {'pedestrian': PERSON, 'drone': DRONE,
                     'wheeled_robot': self.cfg.get('wheeled_blueprint')}[actor]
        self.spawn('player', a, yaw + options['yaw_offset'], blueprint)
        if self.spec['task'] == 'person_following':
            self.spawn('target', b, yaw)
        self.crowd = options['crowd']
        for i, ped in enumerate(self.crowd):
            self.spawn(f'ped{i}', ped['position'], ped['heading'])
        self.speed = options['target_speed']
        self.navigating = False
        render = self.cfg.get('render', {})
        for field, command in (('source', 'lit_source'), ('method', 'exposure_method'), ('bias', 'exposure_bias')):
            if field in render:
                value = str(render[field])
                if not re.fullmatch(r'[-.\w]+', value):
                    raise ValueError(f'Invalid render value: {field}')
                self.cv(f'vset /camera/0/{command} {value}')
        self.cv(f'vset /camera/0/fov {self.spec["fov"]}')
        time.sleep(1.2)
        self.ticks = 0
        self.start = time.perf_counter()
        sample = self.observe()
        if self.spec['clock'] == 'ticks':
            self.cv('vset /action/game/pause')
            self.paused = True
        return sample

    def observe(self):
        loc = lambda role: vec(self.cv(f'vget /object/{self.actors[role]}/location'))
        player = loc('player')
        yaw = vec(self.cv(f"vget /object/{self.actors['player']}/rotation"))[1]
        rad = math.radians(yaw)
        # Camera 0 is a physical pawn in several UnrealZoo builds. Keep it clear of
        # the actor capsule, otherwise it pushes the agent backwards on every step.
        cam = [player[0]-75*math.cos(rad), player[1]-75*math.sin(rad), player[2]+165]
        self.cv('vset /camera/0/location ' + fmt(cam))
        self.cv('vset /camera/0/rotation ' + fmt([-27, yaw, 0]))
        if math.dist(cam, vec(self.cv('vget /camera/0/location'))) > 2:
            raise RuntimeError('Camera position did not follow player')
        cmd = 'vget /camera/0/lit png'
        # Pose updates are acknowledged before the renderer's asynchronous readback.
        # Drain both buffered frames, including after a large viewpoint change.
        time.sleep(.1)
        self.cv(cmd, True)
        self.cv(cmd, True)
        time.sleep(.16)
        rgb_frame = rgb(self.cv(cmd, True))
        boxes = None
        if 'target' in self.colors:
            mask_cmd = 'vget /camera/0/object_mask png'
            self.cv(mask_cmd, True)
            boxes = masks(rgb(self.cv(mask_cmd, True)), self.colors)
        target = loc('target') if 'target' in self.actors else self.spec['goal']
        t = self.ticks if self.spec['clock'] == 'ticks' else time.perf_counter() - self.start
        extra = {}
        if self.spec['agent']=='drone':
            extra['collision_radius_cm'] = self.radius
        if self.navigating:
            reply = json.loads(self.cv(f"vbp {self.actors['player']} get_nav_status"))['ReturnValue']
            extra['navigation_status'] = reply
        return rgb_frame, dict(player=player, heading=yaw, target=target, t=t, boxes=boxes, **extra,
                               crowd=[loc(f'ped{i}') for i in range(len(self.crowd))],
                               collision=None)

    def move(self, role, speed, turn=0., climb=0.):
        drone = role == 'player' and self.spec['agent'] == 'drone'
        # Manual drone inputs are normalized accelerations, unlike the character's
        # speed commands. The autonomous mode uses the native velocity controller.
        args = [speed/self.spec['max_speed'], 0, climb/100, turn/self.spec['max_turn']] if drone else [turn, speed]
        self.cv(f'vbp {self.actors[role]} set_move ' + fmt(args))

    def step(self, action):
        self.advance(action)
        return self.observe()

    def advance(self, action):
        try:
            if 'target' in self.actors:
                self.move('target', self.speed)
            for i, ped in enumerate(self.crowd):
                self.move(f'ped{i}', ped['speed'])
            if action.get('navigate'):
                if not self.navigating:
                    reply = self.cv(f"vbp {self.actors['player']} nav3d_to_goal " + fmt(self.spec['goal']))
                    if json.loads(reply).get('ReturnValue') is not True:
                        raise RuntimeError('Drone planner rejected the requested destination')
                    self.navigating = True
            else:
                if self.navigating:
                    self.cv(f"vbp {self.actors['player']} nav_release")
                    self.navigating = False
                self.move('player', action['speed'], action['turn'], action['climb'])
            if self.paused:
                ticks = self.spec['ticks']
                self.cv(f'vset /action/game/step_ticks {ticks}')
                deadline = time.monotonic() + 15
                remaining = ticks
                while True:
                    # A hot polling loop competes with the game thread. Detect loss
                    # of tick progress rather than imposing a total step timeout.
                    time.sleep(.04)
                    status = self.cv('vget /action/game/step_ticks/status')
                    if status == 'completed 0':
                        break
                    match = re.fullmatch(r'running (\d+)',status)
                    if match and int(match[1]) < remaining:
                        remaining = int(match[1])
                        deadline = time.monotonic() + 15
                    if status.startswith('error') or time.monotonic() > deadline:
                        raise RuntimeError(f'Unreal step_ticks failed: {status}')
                self.ticks += ticks
            else:
                time.sleep(self.spec['dt'])
        finally:
            for role in self.actors:
                if not (self.navigating and role=='player'):
                    self.move(role, 0)

    def close(self):
        try:
            self.cleanup()
            for key, value in self.original.items():
                with suppress(RuntimeError):
                    self.cv(f'vset /camera/0/{key} {value}')
        finally:
            self.cv.close()
