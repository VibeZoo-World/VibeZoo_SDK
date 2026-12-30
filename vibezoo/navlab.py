"""Generate an offline static navigation lab from generated SDK layouts."""
import base64
from collections import deque
import hashlib
from itertools import groupby
import json
import math
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import numpy as np

from . import market, walk, walk_benchmark
from .academy import build
from .project import campus

HERE = Path(__file__).parent
TEMPLATES = HERE/'templates'


def _stops(half):
    # The arcade bays and wings move with the seed. Keep their stops
    # between the piers and the facade, away from the tree beds.
    return [
        ('gate', '南门', 'South gate', .15, 2.85, 0, 6),
        ('west', '西侧拱廊', 'West arcade', -half-1.34, -16.8, 174, -2),
        ('clock', '钟楼前', 'Clock tower', 0, -22.8, 180, 4),
        ('east', '东侧拱廊', 'East arcade', half+1.34, -6.25, -3, -2),
        ('ginkgo', '银杏步道', 'Ginkgo path', -7.8, -10.72, 68, 9),
        ('cycles', '自行车旁', 'Bicycles', 7.05, 3.05, -7, -8),
    ]


def _market_stops(cfg):
    # Stop at the customer side of every stand. Add the two delivery
    # lanes so that crossing the hall may require finding a clear bay.
    stops = [
        ('gate', '南门', 'South gate', .15, 2.85, 0, 5),
        ('west', '西侧货道', 'West lane', -6.74, -6.1, 90, -2),
        ('clock', '大钟下', 'North clock', 0, -22.52, 180, 5),
        ('east', '东侧货道', 'East lane', 6.74, -14.1, -90, -2),
    ]
    merchants = cfg.get('merchants')
    if not isinstance(merchants, dict) or merchants.keys() != market.TRADERS.keys():
        raise ValueError('Expected eight market stalls')
    for key in market.TRADERS:
        stand = merchants[key]
        x, z = stand['customer']
        stops.append((key, stand['name_zh'], stand['name'], x, z, stand['yaw'], -10))
    return stops


def _component(mask, start):
    """Keep only the four-connected landing area. Outer cells are always blocked."""
    mask[[0, -1], :] = False
    mask[:, [0, -1]] = False
    w = mask.shape[1]
    valid = mask.tobytes()
    if not valid[start]:
        raise ValueError('Start stop is blocked')
    seen = bytearray(len(valid))
    seen[start] = 1
    todo = deque([start])
    while todo:
        i = todo.popleft()
        for k in (i-w, i+w, i-1, i+1):
            if valid[k] and not seen[k]:
                seen[k] = 1
                todo.append(k)
    return seen


def _rle(cells):
    encoded = bytearray()
    for code, group in groupby(cells):
        count = sum(1 for _ in group)
        while count:
            size = min(255, count)
            encoded.extend((size, code))
            count -= size
    return base64.b64encode(encoded).decode('ascii')


def floor(cfg, glb):
    """Derive a model-pinned floor from the generator's own collision boxes.

    The SDK stores its boxes in centimetres, X forward, Y right and Z up.
    A GLB cell (x, z) maps to the ground plane (-100*z, 100*x) in the SDK.
    """
    digest = hashlib.sha256(glb).hexdigest()
    hall = cfg.get('origin') == market.ORIGIN
    if (cfg.get('origin') not in (market.ORIGIN, 'Original procedural campus, VibeZoo SDK')
            or cfg.get('dependencies', {}).get('level.glb') != digest):
        raise ValueError('Expected a matching generated project')
    seed = cfg['layout_seed']
    half = cfg['layout_info']['width_m']/2
    cell, radius = 10, 27
    if hall:
        left, top, w, h = -970, -2400, 194, 280
    else:
        left, top, w, h = -1850, -2700, 370, 330
    x = left + (np.arange(w) + .5)*cell
    z = top + (np.arange(h) + .5)*cell
    # Enlarge each rectangle by the body radius and half a cell on
    # each side. A passable cell is safe at every point inside it.
    pad = radius + cell/2 + .01
    support = cfg['geometry'][0]
    if support['id'] != ('market-paving' if hall else 'courtyard') or support['solid']:
        raise ValueError('Expected generated paving')
    cx, cy, _ = support['center']
    sx, sy, _ = support['size']
    valid = (np.abs(-z-cx) < sx/2-pad)[:, None] & (np.abs(x-cy) < sy/2-pad)
    walls = cfg['walls_cm']
    if not walls or len(walls) != sum(bool(v['solid']) for v in cfg['geometry']):
        raise ValueError('Missing layout colliders')
    for lo, west, hi, east in walls:
        blocked_z = (-z >= lo-pad) & (-z <= hi+pad)
        blocked_x = (x >= west-pad) & (x <= east+pad)
        valid[np.ix_(blocked_z, blocked_x)] = False

    if hall:
        landmarks = _market_stops(cfg)
    else:
        # Bound the exercise to the inside of the three wings and south wall.
        valid[:, np.abs(x) > half*100+215] = False
        valid[(z > 530) | (z < -2670), :] = False
        landmarks = _stops(half)
    stops = []
    indices = []
    for name, zh, en, px, pz, yaw, pitch in landmarks:
        i = math.floor((px*100-left)/cell)
        j = math.floor((pz*100-top)/cell)
        if not (0 <= i < w and 0 <= j < h and valid[j, i]):
            raise ValueError(f'Blocked stop {name} in layout {seed}')
        stops.append(dict(id=name, title=zh, title_en=en, x=float(x[i])/100, z=float(z[j])/100, yaw=yaw, pitch=pitch))
        indices.append(j*w+i)
    cells = _component(valid, indices[0])
    if not all(cells[i] for i in indices):
        raise ValueError('Disconnected navigation stops')
    record = dict(schema=1, model_sha256=digest, columns=w, rows=h, origin=[left/100, top/100],
                  cell_cm=cell, step_cm=0, head_cm=185, eye_cm=165, radius_cm=radius,
                  height_rle=_rle(cells), stops=stops)
    raw = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    family = 'tide' if hall else 'ginkgo'
    return walk.Floor(f'local-{family}-{seed}', raw)


def _blob(data):
    return base64.b64encode(data).decode('ascii')


def _layout(seed, models, variant='academy'):
    hall = variant == 'market'
    generate = market.build if hall else build
    cfg, glb = generate(seed, campus(variant))
    grid = floor(cfg, glb)
    key = grid.asset_id
    model_hash = grid.model_sha256
    prefix = f'/api/gallery/{key}/'
    (models/(key+'.glb')).write_bytes(glb)
    details = {k: cfg[k] for k in (('merchants', 'prices_unit', 'merchant_axes') if hall else ('season',))}
    (models/(key+'.json')).write_text(json.dumps(dict(
        seed=seed, model_sha256=model_hash, floor_sha256=grid.sha256,
        layout=cfg['layout_info'], **details, boxes=cfg['geometry'], axes=cfg['axes'],
        unit=cfg['unit'], glb_axes='X right, Y up, Z back', glb_unit='m', license=cfg['license']),
        ensure_ascii=False, indent=2), encoding='utf-8')
    preview = dict(kind='static_glb', view=variant, bytes=len(glb), sha256=model_hash,
                   url=prefix+'preview-'+model_hash+'.glb',
                   walk=dict(kind='static_floor', url=prefix+'walk-'+grid.sha256+'.json', sha256=grid.sha256,
                             bytes=len(grid._data), stops=grid.stops, cell_cm=grid.cell_cm,
                             trace_schema=walk.SCHEMA, max_steps=walk.MAX_STEPS))
    if hall:
        title = [f'潮汐市集 · 布局 {seed}', f'Tide Market · Layout {seed}']
    else:
        autumn = cfg['season'] == 'autumn'
        title = [('银杏庭院 · 秋' if autumn else '银杏庭院 · 夏')+' '+str(seed),
                 ('Ginkgo Court · Autumn' if autumn else 'Ginkgo Court · Summer')+' '+str(seed)]
    item = dict(id=key, name=title, local=True, seed=seed, cameras=cfg['views'],
                credit='VibeZoo SDK · '+('Tide Market' if hall else 'Ginkgo Court'), notice=cfg['license'], preview=preview,
                model=_blob(glb), floor=_blob(grid._data))
    return grid, item


def _readme(grid):
    key = grid.asset_id
    if key.startswith('local-tide-'):
        title = '潮汐市集导航实验  /  Tide Market navigation lab'
        obstacles = '市集的摊位、手推车、花盆、货架、立柱和墙体'
    else:
        title = '银杏庭院导航实验  /  Ginkgo Court navigation lab'
        obstacles = '庭院的墙体、树池、长椅和自行车'
    return f"""VibeZoo  ·  {title}

打开 index.html 可离线查看。用 WebGL 2 探索场景，或选择俯视模式。地图采用 10 厘米网格，避开{obstacles}的碰撞框。身体半径为 27 厘米。当前位置、起点和终点按格心计算。
Open index.html locally. Use WebGL 2 or Map view. Each 10 cm cell is tested against the layout's collision boxes with 27 cm of clearance. Start and goal are at cell centres.

A* 使用完整通行图。贪心策略只观察相邻格与目标偏移，首次重复位置后停止。0 至 7 号动作从图上方顺时针排列。受阻计一步，不增加距离。实验只包含静态地面，没有移动行人、动态碰撞或机器人动力学。
A* sees the complete map. Greedy considers legal exits and the goal offset, stopping at the first repeated cell. Actions 0–7 are clockwise from grid up. A blocked step adds no distance. The floor is static. Moving pedestrians, dynamic contacts and robot physics are outside this task.

Python 3.10+  ·  仅使用标准库  /  Standard library only
在解压目录中执行以下命令。输出文件需使用新名称。
Run inside the extracted folder and choose unused output paths.

python walk_benchmark.py --offline benchmark/maps --out rerun
python vibezoo_walk.py {key} --floor benchmark/maps/{key}.json --start gate --goal west --policy greedy --output trial.json

也可以在同一目录保存并运行自己的策略。用网页载入生成的 JSON 轨迹。
Save a custom policy in the same directory. Load the resulting trace into the matching scene.

import vibezoo_walk as walk
grid = walk.from_file("{key}", "benchmark/maps/{key}.json")
task = grid.task("gate", "west")
obs, info = task.reset()
for _ in range(200):
    action = walk.greedy(obs)
    obs, reward, done, truncated, info = task.step(action)
    if done or truncated:
        break
task.save("custom.json")
print(info)

models/<id>.glb  ·  米制三维场景，Y 向上 / Generated GLB in metres, Y up
models/<id>.json  ·  布局种子与厘米制碰撞框 / Layout seed and collision boxes in centimetres
benchmark/maps  ·  静态通行图 / Static floors
benchmark/traces  ·  逐次实验动作 / Verified action sequences
benchmark/results.csv  ·  结果表 / Metrics
SHA256SUMS  ·  文件校验 / File checksums

生成场景为本地项目，不包含线上资产链接。分享前请自行设置授权条款。
These are local scenes with no public asset links. Choose terms before sharing generated assets.
"""


def _write(output, seeds, variant):
    models = output/'models'
    models.mkdir()
    layouts = [_layout(seed, models, variant) for seed in seeds]
    scores = walk_benchmark.benchmark([g for g, _ in layouts], output/'benchmark')
    for grid, item in layouts:
        item['scores'] = [{k: row[k] for k in ('start','goal','policy','steps','collisions','distance_m','success','trace')}
                          for row in scores if row['asset_id'] == grid.asset_id]
    data = json.dumps([item for _,item in layouts], separators=(',', ':'), ensure_ascii=True).replace('<', r'\u003c')
    template = (TEMPLATES/'navigation.html').read_text('utf-8')
    if template.count('@@RELEASES@@') != 1:
        raise ValueError('Missing navigation template')
    (output/'index.html').write_bytes(template.replace('@@RELEASES@@', data).encode('utf-8'))
    (output/'README.txt').write_bytes(_readme(layouts[0][0]).encode('utf-8'))
    shutil.copyfile(TEMPLATES/'navigation-licenses.txt', output/'LICENSES.txt')
    shutil.copyfile(HERE/'walk.py', output/'vibezoo_walk.py')
    shutil.copyfile(HERE/'walk_benchmark.py', output/'walk_benchmark.py')
    sums = [hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.relative_to(output).as_posix()+'\n'
            for p in sorted(output.rglob('*')) if p.is_file()]
    (output/'SHA256SUMS').write_bytes(''.join(sums).encode('ascii'))
    return dict(scenes=len(layouts), episodes=len(scores),
                outcomes={policy: dict(total=sum(r['policy']==policy for r in scores),
                                      reached=sum(r['success'] and r['policy']==policy for r in scores))
                          for policy in ('astar', 'greedy')})


def create(path, seed=None, archive=False, variant='academy'):
    """Generate a local navigation lab. No uploads, server or third-party downloads."""
    if variant not in ('academy', 'market'):
        raise ValueError('Expected an academy or market layout')
    supplied = Path(path)
    target = supplied.parent.resolve()/supplied.name
    dest = target.with_name(target.name + '.zip')
    seeds = [42] if seed is None else list(seed)
    if (not seeds or any(type(s) is not int or not 0 <= s < 2**32 for s in seeds)
            or len(set(seeds)) != len(seeds)):
        raise ValueError('Supply distinct unsigned 32-bit layout seeds')
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    if archive and (dest.exists() or dest.is_symlink()):
        raise FileExistsError(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        prepared = Path(tmp)
        report = _write(prepared, seeds, variant)
        shutil.copytree(prepared, target)
        if archive:
            with ZipFile(dest, 'x') as output:
                for file in sorted(prepared.rglob('*')):
                    if file.is_file():
                        info = ZipInfo(file.relative_to(prepared).as_posix())
                        info.compress_type = ZIP_DEFLATED
                        info.external_attr = 0o100644 << 16
                        output.writestr(info, file.read_bytes())
            report['archive'] = str(dest)
    return report | dict(path=str(target), index=str(target/'index.html'), seeds=seeds)
