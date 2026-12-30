"""Compare two built-in policies on every ordered pair of stops.

    python walk_benchmark.py --scene a-le-pli --out trial
    python walk_benchmark.py --offline trial/maps --out rerun

For the standalone version keep vibezoo_walk.py beside this file.
"""
import argparse
import csv
from itertools import permutations
import json
from pathlib import Path

if __package__:
    from . import walk
else:
    import vibezoo_walk as walk


def benchmark(grids, output):
    """Read only the supplied floors. Reproduce every result before accepting it."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    maps = output / 'maps'
    actions = output / 'traces'
    maps.mkdir()
    actions.mkdir()
    results = []
    for grid in sorted(grids, key=lambda item: item.asset_id):
        grid.save(maps / (grid.asset_id + '.json'))
        for start, goal in permutations(grid.stops, 2):
            for name in ('astar', 'greedy'):
                task = grid.task(start, goal)
                if name == 'astar':
                    plan = iter(task.reference())
                    info = task.run(lambda obs: next(plan))
                else:
                    info = task.run(walk.greedy, stop_on_repeat=True)
                target = actions / f'trace-{len(results)+1:04d}.json'
                task.save(target)
                if grid.replay(target).info() != info:
                    raise ValueError('Replay failed for ' + target.name)
                results.append(dict(asset_id=grid.asset_id, start=start, goal=goal, policy=name,
                                    **info, floor_sha256=grid.sha256, model_sha256=grid.model_sha256,
                                    trace=target.relative_to(output).as_posix(), task_url=task.link(name) if not grid.local else ""))
    if not results:
        raise ValueError('Provide at least one public walk grid')
    with (output/'results.csv').open('x', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
    (output/'results.json').write_text(json.dumps(results, indent=2) + '\n', encoding='utf-8')
    return results


def main():
    parser = argparse.ArgumentParser(description='Compare A* and local greedy on Gallery scenes.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--offline', type=Path, help='Directory of previously saved ID.json maps')
    source.add_argument('--scene', action='append', help='Public Gallery ID, repeat for more scenes')
    parser.add_argument('--out', required=True, type=Path, help='New directory to create')
    args = parser.parse_args()
    try:
        if args.offline is not None:
            paths = sorted(p for p in args.offline.glob('*.json') if p.name.startswith(('a-', 'local-')))
            if not paths:
                parser.error('No maps in the offline directory')
            grids = [walk.from_file(path.stem, path) for path in paths]
        else:
            grids = [walk.load(key) for key in sorted(set(args.scene))]
        rows = benchmark(grids, args.out)
        for name in ('astar', 'greedy'):
            runs = [r for r in rows if r['policy'] == name]
            print(name, sum(r['success'] for r in runs), '/', len(runs), 'reached the goal')
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
