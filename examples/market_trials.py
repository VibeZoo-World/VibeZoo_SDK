"""Paired RGB tracking trials in generated Tide Market layouts."""

import argparse
import copy
import hashlib
import json
from pathlib import Path
import statistics
import sys

import vibezoo
from vibezoo import market
from vibezoo.experiments import baseline

# A crossing near the target's path, swept over four approach speeds.
# Keep the trial order fixed. No seed is selected using the measured results.
SPEEDS = (49, 56, 59, 68)
SEED_BASE = 81000
POLICIES = ('appearance', 'pace')


def observation(env, seed, speed):
    """Reset before choosing any action. Keep all first-frame hashes for the audit."""
    crowd = copy.deepcopy(env.cfg['scenarios']['crossing']['crowd'])
    crowd[1]['speed'] = speed
    obs, _ = env.reset(seed=seed, options={'crowd': crowd})
    digest = hashlib.sha256(obs['rgb'].tobytes()).hexdigest()
    return obs, (env.options, obs['target_box'], digest)


def reference_frame(env, seed, speed):
    # Shader warm-up may change an edge by a single colour value. Require
    # two identical consecutive frames at the same seed before either run.
    history = []
    last = None
    for _ in range(5):
        _, key = observation(env, seed, speed)
        history.append(key[2])
        if last is not None and key[:2] != last[:2]:
            raise ValueError(f'Mismatched reset parameters at seed {seed}')
        if last == key:
            return key, history
        last = key
    raise ValueError(f'Unstable initial RGB at seed {seed}')


def run_one(env, seed, speed, policy, reference):
    checks = []
    for _ in range(4):
        obs, key = observation(env, seed, speed)
        checks.append(key[2])
        if key[:2] != reference[:2]:
            raise ValueError(f'Mismatched reset parameters at seed {seed}')
        if key == reference:
            break
    else:
        raise ValueError(f'Mismatched initial RGB at seed {seed}')
    decide = baseline(env, policy)
    # Score after each action. The policy only receives the public RGB
    # observation and initial target cue. No trace state feeds back into it.
    for _ in range(env.spec['horizon']):
        obs, _, done, limit, _ = env.step(decide(obs))
        if done or limit:
            break
    report = env.report()
    return dict(
        policy=policy,
        episode_seed=seed,
        crossing_speed_cm_s=speed,
        layout=env.cfg['layout_seed'],
        engine=env.spec['engine'],
        model_sha256=env.cfg['dependencies']['level.glb'],
        camera_sha256=key[2],
        reset_sha256=checks,
        target_box=key[1],
        options=env.options,
        **{
            key: report[key]
            for key in (
                'steps',
                'status',
                'reasons',
                'retention',
                'wrong_identity_rate',
                'collision_count',
                'distance_cm',
                'visible_steps',
                'missed_visible_steps',
                'target_cm',
                'player_cm',
            )
        },
    )


def compare(world, engine, repeats, output, policies=POLICIES):
    rows = []
    with vibezoo.make(world, engine=engine, task='person_following', randomize=True) as env:
        if env.cfg.get('origin') != market.ORIGIN or 'crossing' not in env.cfg.get('scenarios', {}):
            raise ValueError('Expected Tide Market with the crossing scenario')
        for repeat in range(repeats):
            for index, speed in enumerate(SPEEDS):
                seed = SEED_BASE + repeat * len(SPEEDS) + index
                reference, warmup = reference_frame(env, seed, speed)
                pair = [run_one(env, seed, speed, p, reference) for p in policies]
                if any(
                    r['options'] != pair[0]['options']
                    or r['camera_sha256'] != pair[0]['camera_sha256']
                    for r in pair[1:]
                ):
                    raise ValueError(f'Mismatched initial conditions at seed {seed}')
                for row in pair:
                    row['warmup_sha256'] = warmup
                    output.write(json.dumps(row, sort_keys=True) + '\n')
                output.flush()
                rows.extend(pair)
                print(
                    engine,
                    env.cfg['layout_seed'],
                    seed,
                    speed,
                    ', '.join(r['policy'] + ' ' + r['status'] for r in pair),
                    flush=True,
                )
    for policy in policies:
        trials = [r for r in rows if r['policy'] == policy]
        passed = sum(r['status'] == 'passed' for r in trials)
        reached = [r['distance_cm'] for r in trials if r['status'] == 'passed']
        print(
            policy,
            passed,
            '/',
            len(trials),
            'median final gap on passes (cm)',
            statistics.median(reached) if reached else 'n/a',
            flush=True,
        )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('world', type=Path)
    parser.add_argument('--engine', choices=['mujoco', 'web'], required=True)
    parser.add_argument('--repeats', type=int, default=1, help='Four episode seeds per repeat')
    parser.add_argument('--out', type=Path, required=True, help='New JSONL file for all trials')
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error('Use one or more repeats')
    with args.out.open('x', encoding='utf-8') as stream:
        rows = compare(args.world, args.engine, args.repeats, stream)
    return int(any(r['status'] == 'environment_error' for r in rows))


if __name__ == '__main__':
    sys.exit(main())
