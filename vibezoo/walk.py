"""Small, deterministic point-to-point navigation tasks from VibeZoo.

Use as vibezoo.walk or with Python 3.10+ as a standalone file. No renderer,
login or third-party package is required. Only the verified floor is fetched.
The map is static and cannot represent moving objects or full 3D physics.

    python vibezoo_walk.py a-le-pli --start avenue --goal cafe --output route.json

Actions 0..7 move clockwise from grid up (-Z). +X points right, +Y up.
An episode starts at the centre of the start cell and ends on the goal cell.
"""
from __future__ import annotations

import argparse
import base64
from hashlib import sha256
from heapq import heappop, heappush
import json
from math import floor, sqrt
from pathlib import Path
import re
from urllib.request import build_opener, HTTPRedirectHandler, Request


SITE = 'https://vibezoo.world'
SCHEMA = 'vibezoo.walk.v1'
MAX_STEPS = 4096
MAX_TRACE = 65536
MAX_GRID = 131072
DIRECTIONS = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))
_DIAGONAL = sqrt(2)


def _require(condition, message='Invalid walk grid'):
    if not condition:
        raise ValueError(message)


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _number(value, limit):
    return type(value) in (int, float) and -limit <= value <= limit


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)


def _validate_id(asset_id):
    _require(isinstance(asset_id, str) and re.fullmatch('a-[a-z0-9_-]{1,88}', asset_id),
             'Use a Gallery scene ID, not a URL or filename')


class _Direct(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _fetch(path, limit):
    req = Request(SITE + path, headers={'Accept': 'application/json', 'Accept-Encoding': 'identity'})
    with build_opener(_Direct()).open(req, timeout=25) as r:
        _require(r.status == 200 and r.geturl() == req.full_url
                 and r.headers.get_content_type() == 'application/json', 'Invalid Gallery response')
        body = r.read(limit + 1)
        _require(0 < len(body) <= limit, 'Invalid Gallery response length')
        return body


def _read(path, limit):
    with Path(path).open('rb') as f:
        raw = f.read(limit + 1)
    _require(0 < len(raw) <= limit, 'File too large or empty')
    return raw


def _json(raw):
    try:
        value = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError) as e:
        raise ValueError('Invalid JSON file') from e
    _require(isinstance(value, dict), 'Expected a JSON object')
    return value


def _write(path, data):
    with Path(path).open('xb') as stream:
        stream.write(data)


def load(asset_id, *, sha256=None):
    """Load only the public scene metadata and the matching static floor JSON."""
    _validate_id(asset_id)
    prefix = '/api/gallery/' + asset_id
    meta = _json(_fetch(prefix + '?lang=en', 1024 * 1024))
    preview = meta.get('interactive_preview')
    _require(meta.get('id') == asset_id and isinstance(preview, dict)
             and preview.get('kind') == 'static_glb' and _digest(preview.get('sha256'))
             and isinstance(preview.get('walk'), dict), 'No walk grid available for this scene')
    item = preview['walk']
    digest = item.get('sha256')
    _require(_digest(digest) and item.get('kind') == 'static_floor'
             and _integer(item.get('bytes'), 20, MAX_GRID), 'Invalid floor metadata')
    _require(sha256 is None or sha256 == digest, 'Requested floor revision is unavailable')
    path = prefix + '/walk-' + digest + '.json'
    _require(item.get('url') == path, 'Unexpected floor URL')
    data = _fetch(path, item['bytes'])
    _require(len(data) == item['bytes'], 'Floor size mismatch')
    grid = Floor(asset_id, data, expected_sha256=digest)
    _require(grid.model_sha256 == preview['sha256'] and list(grid.stops) == item.get('stops')
             and grid.cell_cm == item.get('cell_cm'), 'Floor and scene metadata do not match')
    return grid


def from_file(asset_id, path, *, sha256=None):
    """Use a saved floor offline. Supply the published SHA-256 to verify its provenance."""
    return Floor(asset_id, _read(path, MAX_GRID), expected_sha256=sha256)


class Floor:
    """Reviewed cell heights in GLB coordinates. Each cell has up to eight exits."""

    def __init__(self, asset_id, data, *, expected_sha256=None):
        self.local = isinstance(asset_id, str) and bool(re.fullmatch('local-[a-z0-9_-]{1,84}', asset_id))
        if not self.local:
            _validate_id(asset_id)
        _require(isinstance(data, bytes) and 20 <= len(data) <= MAX_GRID)
        self.asset_id = asset_id
        self._data = data
        self.sha256 = sha256(data).hexdigest()
        _require(expected_sha256 is None or expected_sha256 == self.sha256, 'Floor checksum mismatch')
        rec = _json(data)
        self.model_sha256 = rec.get('model_sha256')
        _require(_integer(rec.get('schema'), 1, 1) and _digest(self.model_sha256))
        for name, lo, hi in (('columns', 2, 1024), ('rows', 2, 1024), ('cell_cm', 1, 20),
                             ('step_cm', 0, 24), ('head_cm', 150, 220), ('eye_cm', 100, 195),
                             ('radius_cm', 10, 60)):
            _require(_integer(rec.get(name), lo, hi))
        w, h = self.columns, self.rows = rec['columns'], rec['rows']
        _require(w*h <= 524288 and rec['eye_cm'] + rec['step_cm'] <= rec['head_cm'])
        self.cell_cm = rec['cell_cm']
        self.cell = self.cell_cm / 100
        self.eye = rec['eye_cm'] / 100
        origin = rec.get('origin')
        _require(isinstance(origin, list) and len(origin) == 2 and all(_number(x, 10000) for x in origin))
        self.x0, self.z0 = origin
        text = rec.get('height_rle')
        _require(isinstance(text, str) and len(text) <= 98304)
        raw = base64.b64decode(text, validate=True)
        _require(len(raw) % 2 == 0)
        cells = bytearray()
        for n, code in zip(raw[::2], raw[1::2]):
            _require(n and len(cells) + n <= w*h and code <= 1 + (rec['step_cm'] + 1)//2)
            cells.extend(bytes([code]) * n)
        _require(len(cells) == w*h)
        self._cells = bytes(cells)
        points = rec.get('stops')
        _require(isinstance(points, list) and 2 <= len(points) <= 12)
        self._points = {}
        for point in points:
            _require(isinstance(point, dict))
            name = point.get('id')
            _require(isinstance(name, str) and re.fullmatch('[a-z][a-z0-9_-]{0,31}', name)
                     and name not in self._points)
            _require(_number(point.get('x'), 12000) and _number(point.get('z'), 12000)
                     and _number(point.get('yaw'), 180) and _number(point.get('pitch'), 60))
            c = floor((point['x'] - self.x0) / self.cell)
            r = floor((point['z'] - self.z0) / self.cell)
            _require(self._code(c, r) and r*w+c not in self._points.values())
            self._points[name] = r*w+c
        self.stops = tuple(self._points)

    def save(self, path):
        """Save the exact floor bytes, including the public stop names, for offline runs."""
        _write(path, self._data)

    def _code(self, c, r):
        return self._cells[r*self.columns+c] if 0 <= c < self.columns and 0 <= r < self.rows else 0

    def _move(self, index, action):
        dx, dz = DIRECTIONS[action]
        r, c = divmod(index, self.columns)
        if not self._code(c+dx, r+dz):
            return index
        if dx and dz and (not self._code(c+dx, r) or not self._code(c, r+dz)):
            return index
        return index + dz*self.columns + dx

    def _position(self, index):
        r, c = divmod(index, self.columns)
        return (self.x0 + (c+.5)*self.cell, (self._cells[index]-1)*.02, self.z0 + (r+.5)*self.cell)

    def task(self, start=None, goal=None):
        """Create an independent episode. Use task.reference() for the full-map baseline."""
        return Task(self, self.stops[0] if start is None else start, self.stops[1] if goal is None else goal)

    def replay(self, trace):
        """Recompute all metrics from actions. Never read reported results or coordinates."""
        if isinstance(trace, (str, Path)):
            trace = _json(_read(trace, MAX_TRACE))
        _require(isinstance(trace, dict) and trace.get('schema') == SCHEMA
                 and trace.get('asset_id') == self.asset_id
                 and trace.get('floor_sha256') == self.sha256
                 and trace.get('model_sha256') == self.model_sha256, 'Trace does not match this scene and floor')
        actions = trace.get('actions')
        _require(isinstance(actions, list) and 1 <= len(actions) <= MAX_STEPS, 'Invalid action count')
        episode = self.task(trace.get('start', ''), trace.get('goal', ''))
        _require(trace.get('start') == episode.start and trace.get('goal') == episode.goal, 'Missing stop')
        for action in actions:
            _require(not episode.success, 'Actions after reaching the goal')
            episode._apply(action)
        return episode


    def _route(self, src, dest):
        """A* on cell centres. Distances use 1 and sqrt(2) horizontal cell units."""
        w = self.columns
        end_z, end_x = divmod(dest, w)

        def priority(i, cost):
            z, x = divmod(i, w)
            a, b = abs(x-end_x), abs(z-end_z)
            h = max(a, b) + (_DIAGONAL-1)*min(a, b)
            return cost + h, h, i

        pending = [priority(src, 0)]
        costs = {src: 0}
        parents = {}
        seen = set()
        while pending:
            _, _, i = heappop(pending)
            if i == dest:
                path = []
                while i != src:
                    i, action = parents[i]
                    path.append(action)
                _require(len(path) <= MAX_STEPS, 'Reference exceeds step limit')
                return tuple(reversed(path))
            if i in seen:
                continue
            seen.add(i)
            for action in range(8):
                j = self._move(i, action)
                if j in seen:
                    continue
                cost = costs[i] + (_DIAGONAL if action % 2 else 1)
                if j not in costs or cost < costs[j]:
                    costs[j] = cost
                    parents[j] = i, action
                    heappush(pending, priority(j, cost))
        raise ValueError('Goal cannot be reached')


def greedy(obs):
    """Local policy selecting the valid exit closest to the goal, with stable tie breaking."""
    dx, dz = (round(v / obs['cell_m']) for v in obs['goal_delta'])

    def cost(action):
        x, z = DIRECTIONS[action]
        return (dx-x)**2 + (dz-z)**2

    return min((a for a, ok in enumerate(obs['action_mask']) if ok), key=cost)


class Task:
    """Static point navigation. Observations are local, the reference planner sees the full grid."""

    def __init__(self, grid, start, goal):
        _require(isinstance(start, str) and isinstance(goal, str) and start in grid.stops
                 and goal in grid.stops and start != goal, 'Select two different named stops')
        self.grid, self.start, self.goal = grid, start, goal
        self._src, self._dest = grid._points[start], grid._points[goal]
        self._reference = None
        self._reset()

    def _reset(self):
        self._index = self._src
        self._actions = []
        self._collisions = self._diagonal = self._straight = 0

    def reset(self):
        """Return (observation, info), with the agent back at the start."""
        self._reset()
        return self.observe(), self.info()

    @property
    def success(self):
        return self._index == self._dest

    @property
    def truncated(self):
        return not self.success and len(self._actions) == MAX_STEPS

    def observe(self):
        """11x11 occupancy centred on the agent. Row zero is north (-Z), true means passable."""
        g = self.grid
        r, c = divmod(self._index, g.columns)
        rz, cx = divmod(self._dest, g.columns)
        return dict(position=self.grid._position(self._index), cell_m=g.cell,
                    goal_delta=((cx-c)*g.cell, (rz-r)*g.cell),
                    action_mask=tuple(g._move(self._index, a) != self._index for a in range(8)),
                    patch=tuple(tuple(bool(g._code(x, z)) for x in range(c-5, c+6)) for z in range(r-5, r+6)))

    def info(self):
        """Path length is horizontal, in metres. Blocked actions count as steps."""
        return dict(success=self.success, steps=len(self._actions), collisions=self._collisions,
                    distance_m=round((self._straight + self._diagonal*_DIAGONAL)*self.grid.cell, 6))

    def _apply(self, action):
        _require(_integer(action, 0, 7), 'Action must be an integer from 0 to 7')
        nxt = self.grid._move(self._index, action)
        self._actions.append(action)
        if nxt == self._index:
            self._collisions += 1
        elif action % 2:
            self._diagonal += 1
        else:
            self._straight += 1
        self._index = nxt

    def step(self, action):
        """Move one cell. Reward is 1 on reaching the goal, otherwise 0."""
        if self.success or self.truncated:
            raise RuntimeError('Episode finished. Call reset() first.')
        self._apply(action)
        return self.observe(), float(self.success), self.success, self.truncated, self.info()

    def run(self, policy, *, stop_on_repeat=False):
        """Reset and run a policy on observations. Repeat detection is for memoryless policies."""
        obs, info = self.reset()
        seen = set()
        while True:
            if stop_on_repeat:
                if self._index in seen:
                    return info
                seen.add(self._index)
            obs, _, done, cut, info = self.step(policy(obs))
            if done or cut:
                return info

    def reference(self):
        """Return the deterministic full-map reference plan from the initial cell."""
        if self._reference is None:
            self._reference = self.grid._route(self._src, self._dest)
        return self._reference

    def link(self, policy='astar', *, lang='en'):
        """Link to a built-in policy on the same floor. No recorded actions are shared."""
        _require(not self.grid.local, 'Local tasks have no public Gallery link')
        _require(policy in ('astar', 'greedy') and lang in ('en', 'zh'), 'Unknown policy or language')
        base = f'{SITE}/gallery?scope=scenes&interactive=1&lang={lang}'
        return f'{base}#{self.grid.asset_id}/walk/1/{self.grid.sha256}/{self.start}/{self.goal}/{policy}'

    def trace(self):
        """A minimal replay contains the two revision pins, stops and actions, never a score."""
        _require(self._actions, 'Take a step before exporting a trace')
        return dict(schema=SCHEMA, asset_id=self.grid.asset_id, floor_sha256=self.grid.sha256,
                    model_sha256=self.grid.model_sha256, start=self.start, goal=self.goal,
                    actions=list(self._actions))

    def save(self, path):
        """Write a new replay file. Existing files are left untouched."""
        _write(path, (json.dumps(self.trace(), separators=(',', ':')) + '\n').encode('utf-8'))


def main(argv=None):
    parser = argparse.ArgumentParser(description='Run or replay a VibeZoo floor navigation task.')
    parser.add_argument('asset_id', help='Gallery scene ID, e.g. a-le-pli')
    parser.add_argument('--sha256', help='Require this exact floor SHA-256')
    parser.add_argument('--floor', help='Read a local floor JSON instead of contacting the Gallery')
    parser.add_argument('--save-floor', metavar='FILE', help='Keep an exact copy of the floor for offline use')
    parser.add_argument('--start', help='Start stop ID (default first stop)')
    parser.add_argument('--goal', help='Goal stop ID (default second stop)')
    parser.add_argument('--policy', choices=('astar','greedy'), help='Full-map A* (default) or greedy with local exits')
    parser.add_argument('--replay', metavar='FILE', help='Check and replay a local action trace instead of A*')
    parser.add_argument('--output', metavar='FILE', help='Save the actions for replay in the Gallery viewer')
    args = parser.parse_args(argv)
    if args.replay and (args.start or args.goal or args.policy):
        parser.error('A replay already specifies its start, goal and actions')
    try:
        grid = (from_file(args.asset_id, args.floor, sha256=args.sha256) if args.floor
                else load(args.asset_id, sha256=args.sha256))
        if args.replay:
            episode = grid.replay(args.replay)
        else:
            episode = grid.task(args.start, args.goal)
            if args.policy == 'greedy':
                episode.run(greedy, stop_on_repeat=True)
            else:
                for action in episode.reference():
                    episode._apply(action)
        if args.save_floor:
            grid.save(args.save_floor)
        if args.output:
            episode.save(args.output)
        print(json.dumps(dict(asset_id=grid.asset_id, floor_sha256=grid.sha256, stops=grid.stops,
                              start=episode.start, goal=episode.goal,
                              policy='replay' if args.replay else args.policy or 'astar', **episode.info())))
    except (OSError, ValueError) as e:
        parser.error(str(e))


if __name__ == '__main__':
    main()
