"""Capture a separate third-person shot in a running UnrealZoo world."""
import math
from io import BytesIO
from pathlib import Path
import re
import shutil
import tempfile
import time

from PIL import Image, ImageStat

from .env import make
from .media import video
from .unreal import fmt, masks, rgb, vec


def viewpoint(player, target, side):
    """Keep the path in view and both actors inside the horizontal field."""
    dx, dy = target[0]-player[0], target[1]-player[1]
    gap = math.hypot(dx, dy)
    if gap < 5 or side not in ('left', 'right'):
        raise ValueError('Choose left or right and two separate actors')
    yaw = math.atan2(dy, dx) + math.radians(63 if side == 'left' else -63)
    distance = max(535, 1.45*gap)
    x, y, z = [(a+b)/2 for a,b in zip(player, target)]
    return ([x-distance*math.cos(yaw), y-distance*math.sin(yaw), z+95],
            [-8, math.degrees(yaw), 0])


def capture(driver, side, colors):
    cv = driver.cv
    points = [vec(cv(f'vget /object/{driver.actors[role]}/location')) for role in ('player','target')]
    position, rotation = viewpoint(*points, side)
    cv('vset /camera/0/location ' + fmt(position))
    cv('vset /camera/0/rotation ' + fmt(rotation))
    # Drain buffered readbacks while the simulation remains paused.
    time.sleep(.05)
    def read(channel):
        return cv('vget /camera/0/' + channel + ' png', True)
    read('lit')
    read('lit')
    frame = read('lit')
    read('object_mask')
    boxes = masks(rgb(read('object_mask')), colors)
    if set(boxes) != {'player', 'target'}:
        raise RuntimeError('Both actors must be visible. Try --side ' + ('right' if side=='left' else 'left'))
    return frame


def match_exposure(driver, original, frame, bias, method='manual'):
    """Compensate for an UnrealCV exposure reset after the sensor changes size."""
    def brightness(data):
        with Image.open(BytesIO(data)) as image:
            return ImageStat.Stat(image.convert('L')).mean[0]

    reference = brightness(original)
    observed = brightness(frame)
    if abs(reference-observed) <= 22 or bias is None or method not in ('histogram','basic','manual'):
        return frame, None
    # Freeze exposure while sampling the same pose. Histogram adaptation is
    # tick-driven and otherwise continues changing throughout the shot.
    if method != 'manual':
        driver.original['exposure_method'] = method
        driver.cv('vset /camera/0/exposure_method manual')
    driver.original['exposure_bias'] = str(bias)
    low, high = -16, 16
    best = (float('inf'), bias, frame)
    for _ in range(7):
        bias = round((low+high)/2, 3)
        driver.cv('vset /camera/0/exposure_bias ' + str(bias))
        for _ in range(3):
            frame = driver.cv('vget /camera/0/lit png', True)
        observed = brightness(frame)
        delta = abs(reference-observed)
        if delta < best[0]:
            best = (delta, bias, frame)
        if delta <= 10:
            break
        if observed < reference:
            low = bias
        else:
            high = bias
    if best[0]>32:
        raise RuntimeError('Unable to recover the original exposure after resizing the camera')
    driver.cv('vset /camera/0/exposure_bias ' + str(best[1]))
    return best[2], best[1]


def record(world, video_path, target_actor='uz-animal-03', *, side='right', frames=60, ticks=3, fps=15, receipt=None):
    """Stage a demonstration without reporting observations, metrics or benchmark results."""
    if not 2 <= frames <= 3000 or not 1 <= fps <= 60:
        raise ValueError('Use 2–3000 frames and a playback rate of 1–60 fps')
    target = Path(video_path)
    if target.exists():
        raise FileExistsError(target)
    if target.suffix.lower() != '.mp4' or not target.parent.is_dir():
        raise ValueError('Choose an .mp4 path in an existing directory')
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder = Path(tmp)
        rows = []
        with make(world, engine='unreal', receipt=receipt, task='person_following',
                  agent='pedestrian', target_actor=target_actor, clock='ticks', ticks=ticks) as env:
            driver = env._driver
            env.reset(options={'crowd': []})
            colors = {}
            for role in ('player','target'):
                color = driver.cv(f'vget /object/{driver.actors[role]}/color')
                colors[role] = [int(x) for x in re.findall(r'[RGB]=(\d+)', color)]
            if any(len(v)!=3 or not any(v) for v in colors.values()) or colors['player']==colors['target']:
                raise RuntimeError('The two actors require distinct instance masks')
            driver.cv('vset /camera/0/fov 68')
            reference = capture(driver, side, colors)
            driver.original['size'] = driver.cv('vget /camera/0/size')
            driver.cv('vset /camera/0/size 1280 720')
            render = env.cfg.get('render', {})
            first, bias = match_exposure(driver, reference, capture(driver, side, colors),
                                         render.get('bias'), render.get('method'))
            for index in range(frames):
                if index:
                    driver.advance(dict(speed=min(driver.speed, env.spec['max_speed']), turn=0, climb=0))
                path = folder/f'{index}.png'
                path.write_bytes(capture(driver, side, colors) if index else first)
                rows.append(dict(frame=path.name, t=index/fps))
        # Encode only after the original camera and controls have been restored.
        result = video(folder, rows, {'clock':'playback'}, folder/'shot.mp4', fps=fps)
        with (folder/'shot.mp4').open('rb') as src, target.open('xb') as dst:
            shutil.copyfileobj(src, dst)
        result.update(path=str(target), platform=env.binding['platform'], map=env.binding['map'],
                      target_actor=target_actor, side=side, ticks_per_frame=ticks, samples=frames,
                      sensor_bias_override=bias,
                      timing='Presentation frame rate, not elapsed simulation time',
                      motion='UnrealZoo character animation, no quadruped dynamics')
        return result
