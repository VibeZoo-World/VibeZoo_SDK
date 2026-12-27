"""Small point-goal Q-learning example with shared weights across worlds."""
from __future__ import annotations

import random
import time
from pathlib import Path

from .env import make, read
from .experiments import save


class Navigator:
    def __init__(self, path=None):
        self.q = read(path)['q'] if path else {}

    def values(self, obs):
        distance, angle, _ = obs['point_goal']
        key = f'{min(int(distance/100),10)}:{round(angle/12)}'
        return self.q.setdefault(key, [0.]*5)

    @staticmethod
    def command(index):
        speed, turn = ((90,0), (40,30), (40,-30), (0,60), (0,-60))[index]
        return dict(speed=speed,turn=turn)

    def __call__(self, obs):
        values = self.values(obs)
        return self.command(values.index(max(values)))


def train(worlds, out, *, seeds=(1,2,3), engine=None, clock=None, horizon=120, epsilon=.1):
    if not worlds or not seeds or not 0 <= epsilon <= 1:
        raise ValueError('Supply worlds, seeds and epsilon between zero and one')
    dest = Path(out).resolve()
    dest.mkdir(parents=True,exist_ok=False)
    policy = Navigator()
    episodes = []
    started = time.perf_counter()
    binding = None
    for i,world in enumerate(worlds):
        with make(world, engine=engine, task='visual_navigation', clock=clock,
                  randomize=True,horizon=horizon) as env:
            model = {k:env.spec[k] for k in ('task','engine','agent','clock','dt','ticks')}
            if binding is not None and model != binding:
                raise ValueError('Use a common engine, clock and body for shared training')
            binding = model
            for seed in seeds:
                rng = random.Random(seed)
                obs,info = env.reset(seed)
                cumulative = 0.
                for j in range(horizon):
                    values = policy.values(obs)
                    index = rng.randrange(len(values)) if rng.random()<epsilon else values.index(max(values))
                    obs,reward,term,trunc,_ = env.step(policy.command(index))
                    td_target = reward if term or trunc else reward+.97*max(policy.values(obs))
                    values[index] += .25*(td_target-values[index])
                    cumulative += reward
                    if term or trunc:
                        break
                metrics = env.report()
                episodes.append(dict(world=str(env.root), version=env.binding['config_sha256'],
                                     seed=seed, yaw_offset=env.options['yaw_offset'], return_sum=cumulative,
                                     reset_s=info['reset_s'], **metrics))
                save(dest/'policy.json',dict(model=model,q=policy.q))
    elapsed = time.perf_counter()-started
    results = dict(model=binding, episodes=episodes,epsilon=epsilon,elapsed_s=elapsed,
                   steps_per_s=sum(e['steps'] for e in episodes)/elapsed,
                   world_count=len(worlds), seed_count=len(set(seeds)), states=len(policy.q))
    save(dest/'training.json',results)
    return results
