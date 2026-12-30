"""Offline controller for the reference planar proxy. It never moves a body directly."""

from math import dist, hypot, cos, sin, pi
import heapq
import numpy as np
import shapely as sh
from scipy.ndimage import distance_transform_edt
from scipy.spatial.transform import Rotation


class PathUnavailable(ValueError):
    pass


class Route:
    def __init__(self, scene, cell=0.018):
        width, height = scene['size']
        self.cell = cell
        self.x, self.y = np.meshgrid(
            np.arange(-width / 2, width / 2 + cell, cell),
            np.arange(-height / 2, height / 2 + cell, cell),
        )
        walls = [sh.box(-width / 2, -height / 2, width / 2, height / 2).boundary]
        ramp = deck = None
        self.movable = {}
        self.gates = {}
        for item in scene['items']:
            role = item['role']
            if role in ('bumps', 'plate', 'patch'):
                continue
            t, center = item['kind'], np.array(item['center'])
            rot = Rotation.from_quat(item['rotation'], scalar_first=True).as_matrix()
            if t == 'box':
                vertices = (
                    np.asarray([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)])
                    * item['size']
                )
            elif t == 'mesh':
                vertices = np.asarray(item['points'])
            else:
                r, h = item['size'][0], item['size'][-1]
                vertices = np.array(
                    [[r * cos(a), r * sin(a), z] for a in np.arange(0, 2 * pi, 0.15) for z in (-h, h)]
                )
            xyz = vertices @ rot.T + center
            if xyz[:, 2].max() < 0.017 or xyz[:, 2].min() > 0.174:
                continue
            poly = sh.MultiPoint(xyz[:, :2]).convex_hull
            if role == 'ramp':
                ramp = poly
                x, y = vertices.max(0)[:2]
                for z in (-y, y):
                    points = np.array([[-x, z, 0], [x, z, 0]]) @ rot.T + center
                    walls.append(sh.LineString(points[:, :2]))
            elif role == 'platform':
                deck = poly
            elif role == 'gate':
                self.gates[item['body']] = poly
            elif role in ('crate', 'ball'):
                self.movable[item['body']] = (poly, center[:2], item['size'][0])
            else:
                walls.append(poly)
        if deck is not None:
            walls.append(
                deck.boundary if ramp is None else deck.boundary.difference(ramp.buffer(0.02))
            )
        self.barriers = sh.union_all(walls)
        self.static_block = self.raster(self.barriers)

    def raster(self, geometry):
        shape = geometry.buffer(self.cell * 0.52, quad_segs=5)
        sh.prepare(shape)
        return sh.contains_xy(shape, self.x, self.y)

    def obstacles(self, env):
        parts = [v for key, v in self.gates.items() if key not in env.opened]
        for name in env.task.get('avoid', []):
            z = env.zones[name]
            parts.append(sh.Point(*z['center']).buffer(z['radius']))
        for name, (poly, _xy, r) in self.movable.items():
            a, b = env.pos(name)[:2]
            parts.append(sh.Point(a, b).buffer(r * (1.43 if poly.area > 3.5 * r * r else 1)))
        return self.static_block | self.raster(sh.union_all(parts)) if parts else self.static_block

    def plan(self, env, goal, clearance=0.069):
        block = self.obstacles(env)
        clearance_field = distance_transform_edt(~block) * self.cell
        begin = env.xy
        mask = clearance_field >= clearance
        mask[[0, -1], :] = False
        mask[:, [0, -1]] = False
        shape = mask.shape

        def nearest(pt):
            dx = self.x - pt[0]
            dy = self.y - pt[1]
            return int(np.argmin(dx * dx + dy * dy + 10 * ~mask))

        a, b = nearest(begin), nearest(goal)
        if hypot(self.x.flat[a] - begin[0], self.y.flat[a] - begin[1]) > 0.09:
            raise PathUnavailable('blocked start')
        if hypot(self.x.flat[b] - goal[0], self.y.flat[b] - goal[1]) > 0.115:
            raise PathUnavailable('blocked goal')
        if a == b:
            return np.array([goal])
        w = shape[1]
        steps = [(dy * w + dx, hypot(dx, dy)) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dx or dy]
        exits = mask.ravel().tolist()
        weight = (1 + np.maximum(0, 0.17 - clearance_field) ** 2 * 20).ravel().tolist()
        best = {a: 0}
        parents = {}
        seen = set()
        pending = [(0, a)]
        by, bx = divmod(b, w)
        while pending:
            _, q = heapq.heappop(pending)
            if q == b:
                break
            if q in seen:
                continue
            seen.add(q)
            for d, length in steps:
                j = q + d
                if not exits[j] or j in seen:
                    continue
                cost = best[q] + length * weight[j]
                if best.get(j, 1e8) <= cost:
                    continue
                parents[j] = q
                best[j] = cost
                y, x = divmod(j, w)
                heapq.heappush(pending, (cost + hypot(by - y, bx - x), j))
        if b not in parents:
            raise PathUnavailable('disconnected')
        points = [b]
        while points[-1] != a:
            points.append(parents[points[-1]])
        ids = np.array(points[::-1])
        return np.column_stack((self.x.ravel()[ids], self.y.ravel()[ids]))


def unit(v):
    return v / max(0.0001, hypot(*v))


def limited(v, limit):
    return v * min(1, limit / max(0.0001, hypot(*v)))


class Pilot:
    """Clearance-aware A* with path tracking and object-relative push control."""

    def __init__(self, env, planner=None):
        self.env = env
        self.planner = planner or Route(env.scene)
        self.frames = [env.frame()]
        self.actions = []
        self.paths = []
        self.issues = []

    def tap(self, v):
        if self.env.result:
            return
        a = [round(float(x), 5) for x in limited(np.asarray(v), 0.4499)]
        self.env.step(a)
        self.actions.append(a)
        self.frames.append(self.env.frame())

    def follow(self, goal, done, slow=False):
        s = self.env
        for clearance in (0.072, 0.055, 0.038):
            try:
                path = self.planner.plan(s, goal, clearance)
                break
            except PathUnavailable:
                if clearance == 0.038:
                    raise
        self.paths.append((s.steps, path, clearance))
        j = 0
        stale = 0
        last = s.xy
        while not s.result and not done():
            p = s.xy
            j += int(np.argmin(np.sum((path[j : j + 12] - p) ** 2, axis=1)))
            t = min(len(path) - 1, j + 5)
            delta = (np.array(goal) if t == len(path) - 1 else path[t]) - p
            self.tap(limited(delta * (7 if not slow else 5.8), 0.36 if not slow else 0.277))
            stale += 1
            if hypot(*(last - s.xy)) > 0.018:
                stale = 0
                last = s.xy
            if stale > 33:
                raise PathUnavailable('stalled')

    def push(self):
        s = self.env
        name = s.task['object']
        goal = np.array(s.zones[s.task['goal']]['center'])

        def pos():
            return s.pos(name)[:2]

        behind = pos() - unit(goal - pos()) * 0.181
        self.follow(behind, lambda: hypot(*(behind - s.xy)) < 0.011, True)
        checkpoint = pos()
        stale = 0
        resets = 0
        while not s.result:
            xy = pos()
            aim = unit(goal - xy)
            rel = xy - s.xy
            lateral = rel - aim * np.dot(rel, aim)
            self.tap(aim * 0.26 + lateral * 11.0)
            stale += 1
            if dist(pos(), checkpoint) > 0.024:
                stale = 0
                checkpoint = pos()
            if stale >= 24 and not s.result:
                resets += 1
                stale = 0
                if resets > 5:
                    raise PathUnavailable('object stalled')
                away = unit(s.xy - pos())
                for _ in range(8):
                    self.tap(away * 0.21)
                if s.result:
                    break
                # Release a wedged crate by taking pressure off. Try a new
                # approach from either side if a straight retry also stalls.
                turn = (0.0, -0.45, 0.45, -0.7, 0.7)[resets - 1]
                aim = unit(goal - pos())
                aim = unit(aim + turn * np.array([-aim[1], aim[0]]))
                b = pos() - 0.168 * aim
                for _ in range(18):
                    if s.result or dist(b, s.xy) < 0.01:
                        break
                    self.tap(limited((b - s.xy) * 7, 0.22))
                for _ in range(14):
                    if s.result:
                        break
                    rel = pos() - s.xy
                    self.tap(0.30 * aim + 9 * (rel - aim * (rel @ aim)))
                checkpoint = pos()

    def run(self):
        s = self.env
        try:
            if s.task['kind'] == 'gate':
                plate = s.plates[s.task['plate']]
                self.follow(plate['center'], lambda: s.task['gate'] in s.opened)
                for _ in range(11):
                    self.tap([0, 0])
            if s.task['kind'] == 'push':
                self.push()
            else:
                for i, k in enumerate(s.goals):
                    self.follow(s.zones[k]['center'], lambda i=i: s.phase > i)
        except PathUnavailable as exc:
            self.issues.append(str(exc))
        return s.result
