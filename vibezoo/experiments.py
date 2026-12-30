"""Batch experiments with observation-only policies and replayable artifacts."""
from __future__ import annotations

import datetime
import json
import math
import platform
import time
from pathlib import Path
from statistics import fmean

import numpy as np
from PIL import Image

from .env import make, read, checksum, frame_quality, local
from .scoring import assess, direction


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf8')


def center(box):
    return [(a+b)/2 for a, b in zip(box[:2], box[2:])] if box else None


def clip(x, maximum):
    return min(maximum, max(-maximum, x))


class Vision:
    """Small first-frame template matching baseline. Uses only RGB and initial cue."""
    def __init__(self, spec):
        self.spec = spec
        # A fixed anchor avoids drift on detailed UE textures. In simple native
        # scenes an adaptive template can reject brief occlusions by lookalikes.
        self.adaptive = spec['engine'] != 'unreal'
        self.anchor = None
        self.position = None

    def __call__(self, obs):
        if 'point_goal' in obs:
            distance, yaw, dz = obs['point_goal']
            cruise = self.spec['max_speed']*(.62 if self.adaptive else .8)
            return dict(speed=min(cruise, distance*3) if abs(yaw) < 55 else 0,
                        turn=clip(yaw*2, self.spec['max_turn']),
                        climb=clip(dz, 80) if self.spec['agent'] == 'drone' else 0)
        image = np.asarray(Image.fromarray(obs['rgb']).resize((96, 60)), dtype=np.float32)
        if 'target_box' in obs:
            self.position = center(obs['target_box'])
            if self.position is None:
                raise ValueError('No target visible in reset frame')
            x, y = self.position
            w = int(min(10, (obs['target_box'][2]-obs['target_box'][0])*48))
            h = int(min(16, (obs['target_box'][3]-obs['target_box'][1])*30))
            i, j = int(x*96), int(y*60)
            w, h = min(i, 95-i, max(1, w)), min(j, 59-j, max(1, h))
            self.anchor = image[j-h:j+h+1, i-w:i+w+1]
            self.extent = w, h
        else:
            w, h = self.extent
            x, y = self.position
            patches = np.lib.stride_tricks.sliding_window_view(image, (h*2+1, w*2+1), axis=(0, 1))
            patches = patches.transpose(0, 1, 3, 4, 2)
            xx, yy = np.meshgrid(np.arange(w, 96-w), np.arange(h, 60-h))
            # Sum in scanlines to keep memory bounded during long multi-world runs.
            errors = np.array([np.square(row - self.anchor).mean(axis=(1, 2, 3)) for row in patches])
            errors += ((xx-96*x)**2 + (yy-60*y)**2) * .8
            p = np.unravel_index(errors.argmin(), errors.shape)
            variance = max(float(np.var(self.anchor)), 1.)
            if self.adaptive and (errors[p] > .25*variance or abs(xx[p]-96*x) > max(3,w*.75)):
                # Abstain during occlusion rather than switch to another pedestrian.
                return dict(speed=min(80, self.spec['max_speed']), turn=0, lock=None)
            if self.adaptive:
                self.anchor = .85*self.anchor + .15*patches[p]
            self.position = [(float(xx[p])+.5)/96, (float(yy[p])+.5)/60]
        yaw = (self.position[0] - .5) * self.spec['fov']
        if self.adaptive and abs(yaw) < 1:
            yaw = 0
        return dict(speed=min(80, self.spec['max_speed']), turn=clip(yaw*1.1, self.spec['max_turn']),
                    lock=self.position.copy())


def baseline(env, policy):
    """Only the feasibility oracle and negative-control policies can see truth."""
    if callable(policy):
        return policy
    if policy == 'vision':
        return Vision(env.spec)
    if policy == 'pace':
        from .pace import PaceTracker
        return PaceTracker(env.spec)
    if policy == 'appearance':
        from .tracker import AppearanceTracker
        return AppearanceTracker(env.spec)
    if policy == 'autopilot':
        return lambda obs: {'navigate':True}
    if policy not in ('oracle', 'stationary', 'wrong_person'):
        raise ValueError(f'Unknown policy {policy}')
    def decide(obs):
        row = env._rows[-1]
        key = 'target' if policy != 'wrong_person' else 'ped0'
        if key != 'target' and not row['crowd']:
            raise ValueError('wrong_person requires a distractor')
        target = row['target'] if key == 'target' else row['crowd'][0]
        gap = math.dist(row['player'][:2], target[:2])
        error = direction(row['player'], target, row['heading'])
        speed = env.options['target_speed'] + .4*(gap - 250)
        if 'point_goal' in obs:
            speed = min(gap*3, 125)
        return dict(speed=0 if policy == 'stationary' or abs(error) > 55 else clip(speed, env.spec['max_speed']),
                    turn=clip(error*2, env.spec['max_turn']),
                    climb=clip(target[2]-row['player'][2], 80) if env.spec['agent'] == 'drone' else 0,
                    lock=center((row.get('boxes') or {}).get(key)))
    return decide


def episode(env, folder, seed, policy, *, options=None, scenario=None):
    from . import __version__
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    name = policy if isinstance(policy, str) else getattr(policy, '__name__', type(policy).__name__)
    meta = dict(schema=1, sdk=__version__, python=platform.python_version(), seed=seed, policy=name,
                privileged=name in ('oracle', 'stationary', 'wrong_person', 'autopilot'), spec=env.spec,
                world=str(env.root), binding=env.binding, randomize=env.randomize,
                started=datetime.datetime.now(datetime.timezone.utc).isoformat())
    start = time.perf_counter()
    if scenario is None:
        obs, _ = env.reset(seed=seed, options=options)
    else:
        obs, _ = env.reset(seed=seed, options=options, scenario=scenario)
        meta['scenario'] = scenario
    meta['options'] = env.options
    save(folder/'experiment.json', meta)
    decide = baseline(env, policy)
    latencies = []
    output = env._rows
    total_reward = 0.
    try:
        for index in range(env.spec['horizon']+1):
            name = f'{index:05d}.png'
            Image.fromarray(obs['rgb']).save(folder/name)
            output[-1]['frame'] = name
            output[-1]['sha256'] = checksum(folder/name)
            if env._done:
                break
            t = time.perf_counter()
            action = decide(obs)
            latencies.append(time.perf_counter()-t)
            obs, reward, _, _, _ = env.step(action)
            total_reward += reward
            output[-1].update(reward=reward, inference_s=latencies[-1])
    finally:
        save(folder/'trace.json', output)
    elapsed = time.perf_counter() - start
    score = env.report()
    record = dict(**score, seed=seed, world=str(env.root), elapsed_s=elapsed, reset_s=output[0]['reset_s'],
                  steps_per_s=score['steps']/elapsed, return_sum=total_reward,
                  mean_inference_ms=fmean(latencies)*1000, max_inference_ms=max(latencies)*1000,
                  engine=env.spec['engine'], clock=env.spec['clock'], policy=meta['policy'],
                  time_unit='ticks' if env.spec['clock'] == 'ticks' else 'seconds')
    if scenario is not None:
        record['scenario'] = scenario
    if 'target_actor' in env.spec:
        record['target_actor'] = env.spec['target_actor']
    save(folder/'result.json', record)
    return record


def evaluate(worlds, out, *, seeds=(42,), policy='vision', scenario=None, **kwargs):
    """Never average outcomes from incompatible clocks, embodiments or backends."""
    folder = Path(out).resolve()
    folder.mkdir(exist_ok=False, parents=True)
    rows, groups = [], {}
    group_fields = ('engine', 'clock', 'task', 'agent', 'dt', 'ticks', 'horizon', 'platform')
    if kwargs.get('target_actor') is not None:
        group_fields += ('target_actor',)
    seeds = list(seeds)
    if not seeds:
        raise ValueError('At least one seed is required')
    for idx, world in enumerate(worlds):
        for trial, seed in enumerate(seeds):
            dest = folder/f'world-{idx:02d}-trial-{trial:03d}'
            try:
                with make(world, **kwargs) as env:
                    item = episode(env, dest, seed, policy, scenario=scenario)
                    tag = tuple(env.binding.get('platform') if k == 'platform' else env.spec[k] for k in group_fields)
                    groups.setdefault(tag, []).append(item)
            except Exception as error:
                item = dict(world=str(world), seed=seed, status='error', error=f'{type(error).__name__}: {error}')
                if scenario is not None:
                    item['scenario'] = scenario
                if isinstance(kwargs.get('target_actor'), str):
                    item['target_actor'] = kwargs['target_actor']
                dest.mkdir(exist_ok=True)
                save(dest/'error.json', item)
            rows.append(dict(item, directory=dest.name))
    if not rows:
        raise ValueError('At least one world is required')
    summary = []
    for key, runs in groups.items():
        valid = [r for r in runs if r['status'] != 'environment_error']
        spec = dict(zip(group_fields, key))
        if scenario is not None:
            spec['scenario'] = scenario
        summary.append(dict(spec=spec,
                            episodes=len(runs), valid=len(valid),
                            success_rate=sum(r['status']=='passed' for r in valid)/len(valid) if valid else None,
                            steps_per_s=sum(r['steps'] for r in runs)/sum(r['elapsed_s'] for r in runs),
                            mean_reset_s=fmean(r['reset_s'] for r in runs)))
    report = dict(episodes=rows, groups=summary, passed=sum(r['status']=='passed' for r in rows),
                  errors=sum(r['status'] in ('error', 'environment_error') for r in rows))
    save(folder/'report.json', report)
    return report


def replay(folder, out=None, rerun=None, receipt=None, *, video_path=None):
    """Re-score measured states, optionally export animated frames or reapply recorded actions."""
    root = Path(folder)
    exp = read(root/'experiment.json')
    spec = exp['spec']
    rows = read(root/'trace.json')
    if len(rows) < 2:
        raise ValueError('Incomplete trace')
    for i, row in enumerate(rows):
        if row['frame'] != f'{i:05d}.png' or checksum(root/row['frame']) != row['sha256']:
            raise ValueError(f'Frame {i} changed')
        with Image.open(root/row['frame']) as image:
            row['image_quality'] = frame_quality(np.asarray(image.convert('RGB')))
    result = assess(rows, spec, final=True)
    if 'target_actor' in spec:
        result['target_actor'] = spec['target_actor']
    if len(rows)-1 < spec['horizon'] and result['status']=='passed' and not result['arrived']:
        raise ValueError('Truncated trace')
    if video_path:
        from .media import video
        result['video'] = video(root,rows,spec,video_path)
    if out:
        def frames():
            for row in rows:
                with Image.open(root/row['frame']) as im:
                    yield im.convert('RGB')
        it = frames()
        next(it).save(out, format='GIF', append_images=it, save_all=True, loop=0,
                      duration=max(20, int(1000*spec['dt'])))
    if rerun:
        cfg = exp['binding']['config']
        if checksum(cfg) != exp['binding']['config_sha256']:
            raise ValueError('World configuration changed. Re-evaluate this revision.')
        params = {k:spec[k] for k in ('task','engine','agent','clock','ticks','horizon','dt','require_identity')}
        if exp['binding'].get('manifest_sha256'):
            manifest = local(Path(exp['world']).resolve(), 'manifest.json')
            if checksum(manifest) != exp['binding']['manifest_sha256']:
                raise ValueError('World manifest changed. Re-evaluate this revision.')
        if 'target_actor' in spec:
            params['target_actor'] = spec['target_actor']
        if spec.get('engine') == 'unreal':
            from .platforms import platform_of
            current_receipt = read(receipt or exp['binding'].get('receipt'))
            if 'platform' in current_receipt and platform_of(current_receipt['platform']) != exp['binding'].get('platform', 'windows'):
                raise ValueError('Cannot rerun an experiment on a different platform')
        actions = iter([r['action'] for r in rows[1:]])
        def recorded(obs):
            return next(actions)
        with make(exp['world'], config=cfg, receipt=receipt or exp['binding'].get('receipt'), **params) as env:
            if env.binding.get('platform', 'windows') != exp['binding'].get('platform', 'windows'):
                raise ValueError('Cannot rerun an experiment on a different platform')
            result['rerun'] = episode(env, rerun, exp['seed'], recorded, options=exp['options'])
    return result
