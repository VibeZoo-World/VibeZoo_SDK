"""Data-only, metre-scale collision world format shared by the SDK and field kit."""

from pathlib import Path
import json
import math
import re


def read_json(path, limit=1024 * 1024):
    def distinct(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError('duplicate JSON key')
        return data

    path = Path(path)
    if not path.is_file():
        raise ValueError('expected a JSON file')
    with path.open('rb') as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError('JSON file exceeds size limit')
    try:
        return json.loads(
            data.decode('utf8'),
            object_pairs_hook=distinct,
            parse_constant=lambda x: fail('non-finite JSON number'),
        )
    except RecursionError as exc:
        raise ValueError('excessive JSON nesting') from exc


def fail(key):
    raise ValueError('Invalid arena data at ' + key)


def check(ok, key):
    if not ok:
        fail(key)


def number(v, lo, hi):
    return type(v) in (int, float) and lo <= v <= hi


def vector(v, n, lo=-12.0, hi=12.0):
    return type(v) is list and len(v) == n and all(number(x, lo, hi) for x in v)


def token(v):
    return isinstance(v, str) and re.fullmatch('[a-z][a-zA-Z0-9_-]{0,95}', v)


def keyed(rows, key, maximum, minimum=0):
    check(type(rows) is list and minimum <= len(rows) <= maximum, key)
    result = {}
    for row in rows:
        check(type(row) is dict and token(row.get(key)) and row[key] not in result, key)
        result[row[key]] = row
    return result


def validate(scene):
    """Reject ambiguous references and bound the amount of work before compiling MJCF."""
    check(type(scene) is dict and scene.get('schema') == 'vibezoo.arena.v1', 'schema')
    check(token(scene.get('name')) and token(scene.get('asset_id')), 'name')
    check(vector(scene.get('size'), 2, 0.5, 10.0), 'floor')
    x, y = scene['size']

    def in_room(p):
        return vector(p, 2) and abs(p[0]) <= x / 2 and abs(p[1]) <= y / 2

    check(number(scene.get('gravity'), 0.5, 30) and number(scene.get('floor_mu'), 0.01, 3), 'physics')
    items = keyed(scene.get('items'), 'key', 256)
    shapes = {'box': 3, 'cylinder': 2, 'sphere': 1, 'mesh': 0}
    bodies = {}
    vertices = 0
    for key, g in items.items():
        role = g.get('role')
        kind = g.get('kind')
        check(token(role) and token(kind) and kind in shapes, key)
        check(vector(g.get('center'), 3) and vector(g.get('color'), 4, 0, 1), key)
        check(number(g.get('mu'), 0.0, 3.0), key)
        check(
            vector(g.get('rotation'), 4, -1, 1) and abs(math.hypot(*g['rotation']) - 1) < 0.0001, key
        )
        if kind == 'mesh':
            points = g.get('points')
            check(
                type(points) is list
                and 4 <= len(points) <= 1024
                and all(vector(p, 3) for p in points),
                key,
            )
            vertices += len(points)
        else:
            check(vector(g.get('size'), shapes[kind], 0.00001, 10.0), key)
        if role in ('gate', 'ball', 'crate'):
            name = g.get('body')
            check(
                token(name)
                and name not in bodies
                and kind == ('sphere' if role == 'ball' else 'box'),
                key,
            )
            bodies[name] = role
            check(
                number(g.get('travel'), 0.01, 4)
                if role == 'gate'
                else number(g.get('mass'), 0.001, 10.0),
                key,
            )
        else:
            check('body' not in g, key)
    check(vertices <= 24000 and len(bodies) <= 16, 'geometry limits')
    zones = keyed(scene.get('zones'), 'name', 64, 1)
    for k, z in zones.items():
        check(
            in_room(z.get('center'))
            and z.get('kind') in ('goal', 'hazard')
            and number(z.get('radius'), 0.015, 2.0),
            k,
        )
    plates = keyed(scene.get('plates'), 'name', 16)
    for k, p in plates.items():
        check(
            in_room(p.get('center')) and token(p.get('opens')) and bodies.get(p['opens']) == 'gate', k
        )
        check(number(p.get('size'), 0.04, 2.0) and number(p.get('yaw'), 0, 0), k)
    check(len(set(p['opens'] for p in plates.values())) == len(plates), 'duplicate switch')
    tasks = keyed(scene.get('tasks'), 'name', 64, 1)
    for k, t in tasks.items():
        mode = t.get('kind')
        check(
            mode in ('push', 'visit', 'goto', 'gate')
            and vector(t.get('start'), 3)
            and in_room(t['start'][:2]),
            k,
        )
        if 'start_jitter' in t:
            check(vector(t['start_jitter'], 3, 0, math.pi) and max(t['start_jitter'][:2]) <= 0.3, k)
        avoid = t.get('avoid', [])
        check(
            type(avoid) is list
            and len(avoid) <= 64
            and all(token(i) and zones.get(i, {}).get('kind') == 'hazard' for i in avoid),
            k,
        )
        if mode == 'visit':
            ids = t.get('goals')
            check('goal' not in t and type(ids) is list and 2 <= len(ids) <= 16, k)
        else:
            ids = [t.get('goal')]
            check('goals' not in t, k)
        check(
            all(token(i) and zones.get(i, {}).get('kind') == 'goal' for i in ids)
            and len(set(ids)) == len(ids),
            k,
        )
        if mode == 'push':
            check(token(t.get('object')) and bodies.get(t['object']) in ('ball', 'crate'), k)
        if mode == 'gate':
            check(
                token(t.get('plate'))
                and t['plate'] in plates
                and plates[t['plate']]['opens'] == t.get('gate'),
                k,
            )
    return scene


def load(path):
    return validate(read_json(path))
