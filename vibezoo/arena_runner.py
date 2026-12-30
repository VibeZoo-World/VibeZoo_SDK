"""Run reviewed small-world tasks offline. No network, rendering or source-script execution."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

if __package__:
    from .arena_schema import load, read_json, vector
else:
    from arena_schema import load, read_json, vector


def options(parser, *, gallery=False):
    source = 'An .arena.json world or a directory of worlds'
    parser.add_argument('path', help=source + (', or a Gallery task link' if gallery else ''))
    parser.add_argument('--task', help='Task name. Omit for all tasks in the supplied world(s)')
    parser.add_argument(
        '--policy', choices=('planner', 'direct', 'both'), default=None, help='Default is planner'
    )
    parser.add_argument('--seed', type=int, help='Use a reproducible variation of the authored spawn')
    parser.add_argument(
        '--save', metavar='NEW_DIR', help='Save state and action records in a new directory'
    )
    action = parser.add_mutually_exclusive_group()
    if gallery:
        action.add_argument(
            '--verify',
            action='store_true',
            default=argparse.SUPPRESS,
            help='Re-simulate the exact trace in a shared task link',
        )
    action.add_argument(
        '--list',
        action='store_true',
        dest='list_only',
        help='Inspect tasks without installing MuJoCo',
    )
    action.add_argument(
        '--replay',
        dest='replay_path',
        metavar='TRACE',
        help='Re-simulate an action record and compare its states',
    )
    return parser


def canonical(data):
    return json.dumps(
        data, sort_keys=True, separators=(',', ':'), allow_nan=False, ensure_ascii=False
    ).encode('utf8')


def fingerprint(scene):
    return hashlib.sha256(canonical(scene)).hexdigest()


def read_worlds(path):
    here = Path(path)
    files = [here]
    if here.is_dir():
        root = here / 'worlds' if (here / 'worlds').is_dir() else here
        files = sorted(root.glob('*.arena.json'))
    if not 1 <= len(files) <= 32:
        raise ValueError('expected 1 to 32 .arena.json files')
    worlds = {}
    for p in files:
        world = load(p)
        if world['asset_id'] in worlds:
            raise ValueError('duplicate world ID')
        worlds[world['asset_id']] = world
    return worlds


def physics():
    if __package__:
        from . import arena
    else:
        import arena
    return arena


def direct(env, tick):
    """Aim at the active waypoint without a map search or local obstacle avoidance."""
    import numpy as np

    stage = None
    if env.task['kind'] == 'gate':
        stage = 'plate'
    if env.task['kind'] == 'push':
        stage = 'approach'
    window = []
    while not env.result:
        task = env.task
        target = np.asarray(env.zones[env.goals[env.phase]]['center'])
        if stage == 'plate':
            if task['gate'] in env.opened:
                for _ in range(11):
                    if not env.result:
                        tick([0.0, 0.0])
                stage = None
                window.clear()
                continue
            target = np.asarray(env.plates[task['plate']]['center'])
        if task['kind'] == 'push':
            obj = env.pos(task['object'])[:2]
            direction = target - obj
            behind = obj - direction * (0.18 / max(0.0001, math.hypot(*direction)))
            if stage == 'approach' and (math.dist(behind, env.xy) < 0.016 or env.touched):
                stage = 'push'
            target = behind if stage == 'approach' else obj
        velocity = (target - env.xy) * 6.0
        limit = 0.26 if task['kind'] == 'push' else 0.36
        tick(velocity * min(1.0, limit / max(0.0001, math.hypot(*velocity))))
        window.append(env.xy)
        if len(window) > 40 and math.dist(window.pop(0), env.xy) < 0.012:
            return


def record(env, policy='planner', planner=None):
    """Capture both commands and observations, including the initial state."""
    if env.task is None or env.steps:
        raise ValueError('reset before recording')
    if policy == 'planner':
        try:
            if __package__:
                from .arena_plan import Pilot
            else:
                from arena_plan import Pilot
        except ImportError as exc:
            raise ImportError('The planner needs SciPy and Shapely. See kit requirements.') from exc
        driver = Pilot(env, planner)
        driver.run()
        actions, frames = driver.actions, driver.frames
    elif policy == 'direct':
        actions = []
        frames = [env.frame()]

        def tick(values):
            command = [round(float(v), 5) for v in values]
            env.step(command)
            actions.append(command)
            frames.append(env.frame())

        direct(env, tick)
    else:
        raise ValueError('unknown controller')
    return receipt(env, policy, actions, frames)


def receipt(env, policy, actions, frames):
    engine = physics()
    return dict(
        schema='vibezoo.arena.trace.v1',
        world=env.scene['asset_id'],
        scene_sha256=fingerprint(env.scene),
        task=env.task['name'],
        kind=env.task['kind'],
        policy=policy,
        seed=env.seed,
        simulator='mujoco',
        version=engine.mj.__version__,
        proxy='planar-v1',
        dt=engine.DT,
        substeps=engine.SUBSTEPS,
        body_order=list(env.moving),
        actions=actions,
        frames=frames,
        events=env.events,
        steps=env.steps,
        length_m=round(env.length, 6),
        result=env.result or 'incomplete',
    )


def replay(env, trace):
    """Reproduce actions from a reset, without loading or trusting the policy."""
    engine = physics()
    if not isinstance(trace, dict) or trace.get('scene_sha256') != fingerprint(env.scene):
        raise ValueError('The trace and collision scene differ')
    commands = trace.get('actions')
    if not (
        isinstance(commands, list)
        and len(commands) <= engine.LIMIT
        and all(vector(c, 2) and math.hypot(*c) <= engine.SPEED for c in commands)
    ):
        raise ValueError('Invalid command stream')
    if trace.get('policy') not in ('planner', 'direct', 'custom') or not isinstance(
        trace.get('task'), str
    ):
        raise ValueError('Invalid trace header')
    env.reset(trace['task'], trace.get('seed'))
    frames = [env.frame()]
    for a in commands:
        if env.result:
            raise ValueError('The trace continues after termination')
        env.step(a)
        frames.append(env.frame())
    actual = receipt(env, trace['policy'], commands, frames)
    if canonical(actual) != canonical(trace):
        if actual['version'] != trace.get('version'):
            raise ValueError('MuJoCo version differs from this record')
        previous = trace.get('frames')
        if isinstance(previous, list):
            for i, (f, g) in enumerate(zip(previous, frames, strict=False)):
                if f != g:
                    raise ValueError(f'Replay diverged at frame {i}')
        raise ValueError('Trace outcomes or metadata differ')
    return actual


def summary(trace):
    return {
        k: trace[k]
        for k in ('world', 'task', 'kind', 'policy', 'seed', 'result', 'steps', 'length_m', 'events')
    }


def run(path, task=None, policy=None, seed=None, save=None, list_only=False, replay_path=None):
    if (list_only or replay_path) and (policy is not None or save is not None or seed is not None):
        raise ValueError('list and replay do not accept run options')
    return run_worlds(
        read_worlds(path),
        task=task,
        policy=policy,
        seed=seed,
        save=save,
        list_only=list_only,
        replay_path=replay_path,
    )


def run_worlds(
    worlds, *, task=None, policy=None, seed=None, save=None, list_only=False, replay_path=None
):
    if replay_path:
        if task is not None:
            raise ValueError('the replay already specifies a task')
        trace = read_json(replay_path, 5 * 1024 * 1024)
        if (
            not isinstance(trace, dict)
            or not isinstance(trace.get('world'), str)
            or trace['world'] not in worlds
        ):
            raise ValueError('no matching world for replay')
        env = physics().Arena(worlds[trace['world']])
        return dict(verified=True, run=summary(replay(env, trace)))
    selected = [
        (w, t) for w in worlds.values() for t in w['tasks'] if task is None or task == t['name']
    ]
    if not selected:
        raise ValueError('no matching task')
    if list_only:
        return dict(
            tasks=[dict(world=w['asset_id'], name=t['name'], kind=t['kind']) for w, t in selected]
        )
    if seed is not None and not 0 <= seed < 2**32:
        raise ValueError('seed must be an unsigned 32-bit integer')
    policies = ['planner', 'direct'] if policy == 'both' else [policy or 'planner']
    engine = physics()
    if save:
        Path(save).mkdir(parents=True, exist_ok=False)
    rows = []
    previous = None
    for w, t in selected:
        if w is not previous:
            env = engine.Arena(w)
            previous = w
        for method in policies:
            env.reset(t, seed)
            trace = record(env, method)
            row = summary(trace)
            if save:
                name = f'{len(rows) + 1:04}-{t["name"]}.{method}.json'
                with (Path(save) / name).open('xb') as f:
                    f.write(canonical(trace) + b'\n')
                row['record'] = name
            rows.append(row)
    totals = {
        p: dict(
            success=sum(r['result'] == 'success' for r in rows if r['policy'] == p),
            tasks=len(selected),
        )
        for p in policies
    }
    return dict(
        proxy='planar-v1',
        engine=f'MuJoCo {engine.mj.__version__}',
        dt=engine.DT,
        totals=totals,
        runs=rows,
    )


def main():
    args = options(argparse.ArgumentParser(description=__doc__)).parse_args()
    try:
        print(json.dumps(run(**vars(args)), indent=2, ensure_ascii=False))
        return 0
    except (ValueError, RuntimeError, OSError, ImportError) as exc:
        print('arena', str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
