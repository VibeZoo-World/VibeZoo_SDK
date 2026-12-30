"""Generate an editable native project and matching portable geometry."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
import zipfile

import requests

from .env import checksum, local, read, vector
from .experiments import save
from .scoring import intersects
from .source_guard import check_member


DEPENDENCIES = {
    'three.min.js': ('build/three.min.js', '170c6789f43217c96b3170f4b42fafe135de7f7cd48497a4218f9757ee1d49fa'),
    'THREE-LICENSE.md': ('LICENSE', '852e0e8699169bf9f6fdc6bda3e682d078dcbc738b5d33e74df594721bff271d')
}
THREE_SOURCES = ('cdn.jsdelivr.net/npm/three@0.160.0', 'unpkg.com/three@0.160.0',
                 'raw.githubusercontent.com/mrdoob/three.js/r160')
EXCLUDE = {'.git', '.env', '.idea', '.vscode', '.venv', '__pycache__', 'node_modules',
           'Binaries', 'DerivedDataCache', 'Intermediate', 'Saved', 'venv'}
TEMPLATES = Path(__file__).parent/'templates'


def _cache_dependency(target, data):
    # Cache only complete files. Read-only home directories still support online init.
    pending = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            pending = Path(stream.name)
            stream.write(data)
        pending.replace(target)
    except OSError:
        if pending:
            try:
                pending.unlink(missing_ok=True)
            except OSError:
                pass


def dependency(name):
    path, expected = DEPENDENCIES[name]
    cache = Path(os.getenv('VIBEZOO_CACHE') or Path.home()/'.cache'/'vibezoo')/'three'/expected
    try:
        data = cache.read_bytes()
        if hashlib.sha256(data).hexdigest() == expected:
            return data
    except OSError:
        pass
    failures = []
    with requests.Session() as s:
        for trust in (True, False):
            s.trust_env = trust
            for source in THREE_SOURCES:
                try:
                    r = s.get(f'https://{source}/{path}', timeout=12)
                    if r.ok and hashlib.sha256(r.content).hexdigest() == expected:
                        _cache_dependency(cache, r.content)
                        return r.content
                    reason = 'SHA-256 mismatch' if r.ok else f'HTTP {r.status_code}'
                except requests.RequestException as exc:
                    # Exception messages may include proxy credentials. Only report the class.
                    reason = type(exc).__name__
                failures.append(f'{source.partition("/")[0]} ({"env" if trust else "direct"}) {reason}')
    raise RuntimeError(f'Failed to resolve pinned Three.js file {path} — ' + ', '.join(failures))


def campus(variant):
    geometry, walls = [], []
    def box(name, center, size, color, solid=False):
        geometry.append(dict(id=name, center=center, size=size, color=color, solid=solid))
        if solid:
            x,y,_ = center
            a,b,_ = size
            walls.append([x-a/2, y-b/2, x+a/2, y+b/2])
    box('ground', [1000,0,-20], [5100,4000,40], '#80a674')
    box('walk', [1000,0,1], [5100,520,2], '#c7b9a7')
    box('crossing', [710,0,3], [510,3000,2], '#b2aa9e')
    for i in range(24):
        box(f'paving-{i}', [i*165-650,0,2], [3,520,2], '#9d9383')
    for side in (-1, 1):
        for row, x in enumerate((-380, 1700)):
            name = f'block-{side}-{row}'
            height = 750 if side == -1 else 980
            box(name, [x,side*940,height/2], [1190,610,height],
                '#ae6d56' if variant == 'campus' else '#577384', True)
            box(name+'-roof', [x,side*940,height], [1230,635,32], '#3b4b5e')
            for floor in range(3):
                for col in range(7):
                    box(f'{name}-window-{col}-{floor}', [x-465+col*155,side*628,132+215*floor],
                        [99,15,143], '#26435a' if col%3 else '#c1dbe7')
        for i,x in enumerate((20,290,1150,1580,2230)):
            box(f'pole-{side}-{i}', [x,side*370,151], [19,19,302], '#314157', True)
            box(f'lamp-{side}-{i}', [x,side*370,313], [39,39,55], '#fff0b4')
    if variant == 'courtyard':
        box('kiosk', [1290,247,170], [230,174,340], '#b67b3e', True)
        box('bench', [485,-197,31], [185,56,62], '#683920', True)
    return dict(schema=1, name=variant, type='model', entry='index.html', scene='level.gltf', layout='preserve',
                scale=1, unit='cm', axes='X forward, Y right, Z up', asset_unit='m',
                origin='VibeZoo procedural example', license='Set your license before publication',
                safe_start=[[0,0,80],[270,0,86],[1650,0,86]], heading=0,
                tracking=dict(target_speed=90, tracker_speed=80),
                navigation=dict(goal=[1500,0,80], tolerance_cm=40),
                push=dict(position=[180,0,80],goal=[430,0,80],tolerance_cm=30,
                          mass_kg=2,frictionloss_n=1,provenance='estimated'),
                horizon=dict(person_following=69, visual_navigation=120),
                bodies={'wheeled_robot':dict(radius_cm=35, max_turn=60, max_speed=150, fov=90)},
                crowd=[dict(position=[540,-465,86],speed=114,heading=90),
                       dict(position=[825,815,86],speed=104,heading=-90)],
                geometry=geometry, walls_cm=walls, rng='seeded sun intensity',
                dependencies={k:v[1] for k,v in DEPENDENCIES.items()},
                bridge=dict(reset='reset(seed,options)', step='step({speed,turn,climb})',
                            clock='fixed', sensor='RGB', distance='cm', angles='degree'))


def gltf(geometry):
    positions = [v*.5 for z in (-1,1) for y in (-1,1) for x in (-1,1) for v in (x,y,z)]
    indices = [0,2,1,1,2,3,4,5,6,5,7,6,0,1,4,1,5,4,2,6,3,3,6,7,0,4,2,2,4,6,1,3,5,3,7,5]
    payload = struct.pack('<24f36H', *positions, *indices)
    palette = list(dict.fromkeys(b['color'] for b in geometry))
    materials, meshes, nodes = [], [], []
    for i, c in enumerate(palette):
        rgba = [(int(c[j:j+2],16)/255)**2.2 for j in (1,3,5)] + [1]
        materials.append(dict(pbrMetallicRoughness=dict(baseColorFactor=rgba, metallicFactor=0, roughnessFactor=.8)))
        meshes.append(dict(primitives=[dict(attributes={'POSITION':0}, indices=1, material=i)]))
    for item in geometry:
        x,y,z = item['center']
        a,b,c = item['size']
        nodes.append(dict(name=item['id'],mesh=palette.index(item['color']), translation=[y/100,z/100,-x/100],
                          scale=[b/100,c/100,a/100]))
    return dict(asset=dict(version='2.0',generator='VibeZoo SDK'), scene=0,
                scenes=[dict(nodes=list(range(len(nodes))))], nodes=nodes, meshes=meshes, materials=materials,
                buffers=[dict(uri='data:application/octet-stream;base64,'+base64.b64encode(payload).decode(),
                              byteLength=len(payload))],
                bufferViews=[dict(buffer=0,byteLength=96,target=34962),
                             dict(buffer=0,byteOffset=96,byteLength=72,target=34963)],
                accessors=[dict(bufferView=0,componentType=5126,count=8,type='VEC3',min=[-.5]*3,max=[.5]*3),
                           dict(bufferView=1,componentType=5123,count=36,type='SCALAR')])


def _tour_page(cfg):
    page = (TEMPLATES/'academy.html').read_text('utf-8')
    if cfg.get('name') == 'Tide Market':
        page = page.replace('Ginkgo Court', 'Tide Market').replace('银杏书院', '潮汐市集')
    return page


def _academy_preview(cfg, scene, deps):
    """Inline only the SDK's own templates and pinned dependency, never a user page."""
    data = dict(config=cfg, model=base64.b64encode(scene).decode('ascii'))
    embedded = json.dumps(data, separators=(',',':'), allow_nan=False).replace('<', r'\u003c')
    page = _tour_page(cfg)
    scripts = {
        'three.min.js': ('/*\n'+deps['THREE-LICENSE.md'].decode('utf-8')+'*/\n'
                         +'window.VZEmbedded='+embedded+';\n'+deps['three.min.js'].decode('utf-8')),
        'academy.js': (TEMPLATES/'academy.js').read_text('utf-8'),
        'campus.js': (TEMPLATES/'campus.js').read_text('utf-8'),
    }
    for name, code in scripts.items():
        tag = f'<script src="./{name}"></script>'
        if page.count(tag) != 1:
            raise ValueError(f'Missing script tag for {name}')
        safe = code.replace('</script>',r'<\/script>')
        page = page.replace(tag, '<script>\n'+safe+'\n</script>')
    return page.encode('utf-8')


def init(path, variant='campus', seed=None, preview=None):
    """Create a native Web project, along with its portable model and task layout."""
    generated = variant in ('academy', 'market')
    if not generated and seed is not None:
        raise ValueError('Layout seeds are available for academy and market')
    root = Path(path).resolve()
    if root.exists():
        raise FileExistsError(root)
    if preview is not None:
        if not generated:
            raise ValueError('One-file previews are available for academy and market')
        preview = Path(preview).resolve()
        if preview.is_relative_to(root) or preview.suffix.lower() != '.html':
            raise ValueError('Write the .html preview outside the project folder')
        if preview.exists():
            raise FileExistsError(preview)
    cfg = campus(variant)
    if generated:
        if variant == 'market':
            from .market import build
        else:
            from .academy import build
        cfg, scene = build(42 if seed is None else seed, cfg)
    deps = {name:dependency(name) for name in DEPENDENCIES}
    root.mkdir(parents=True)
    for name, content in deps.items():
        (root/name).write_bytes(content)
    shutil.copyfile(TEMPLATES/'campus.js', root/'campus.js')
    if generated:
        shutil.copyfile(TEMPLATES/'academy.js', root/'academy.js')
        (root/'index.html').write_bytes(_tour_page(cfg).encode('utf-8'))
        (root/cfg['scene']).write_bytes(scene)
        for name in ('academy.js', 'campus.js', 'index.html'):
            cfg['dependencies'][name] = checksum(root/name)
    else:
        shutil.copyfile(TEMPLATES/'index.html', root/'index.html')
        save(root/'level.gltf', gltf(cfg['geometry']))
    save(root/'vibezoo.json', cfg)
    report = check(root)
    if preview is not None and report['ok']:
        page = _academy_preview(cfg, scene, deps)
        preview.parent.mkdir(parents=True,exist_ok=True)
        with preview.open('xb') as out:
            out.write(page)
        report['preview'] = dict(path=str(preview),size=len(page),
                                 sha256=hashlib.sha256(page).hexdigest())
    return report


def check(path):
    root = Path(path).resolve()
    cfg = read(root/'vibezoo.json')
    errors = []
    warnings = []
    for key in ('entry','scene'):
        name = cfg.get(key)
        if key == 'scene' and not name:
            continue
        try:
            local(root, name)
        except (ValueError, TypeError):
            errors.append(dict(field=key, issue='Missing file or invalid path', value=name))
    for name, expected in cfg.get('dependencies', {}).items():
        try:
            if checksum(local(root, name)) != expected:
                raise ValueError
        except ValueError:
            errors.append(dict(field=f'dependencies.{name}', issue='Missing file or digest mismatch'))
    if 'safe_start' in cfg:
        if cfg.get('unit') != 'cm':
            errors.append(dict(field='unit',issue='Use centimetres for SDK route coordinates'))
        radius = cfg.get('bodies', {}).get('wheeled_robot', {}).get('radius_cm',35)
        for i, v in enumerate(cfg['safe_start']):
            p = vector(v)
            for j,w in enumerate(cfg.get('walls_cm', [])):
                if intersects(p,p,w,radius):
                    errors.append(dict(field=f'safe_start[{i}]', wall=j, location=p, issue='Body intersects wall'))
    if not cfg.get('license') or cfg['license'].startswith('Set your'):
        warnings.append('Specify project license and confirm source and binary redistribution rights before uploading')
    names = [o['id'] for o in cfg.get('geometry',[])]
    if len(names) != len(set(names)):
        errors.append(dict(field='geometry',issue='Object IDs must be unique'))
    return dict(ok=not errors, errors=errors, warnings=warnings, entry=cfg.get('entry'),
                geometry_objects=len(names), scope='Static inputs. Evaluate the task in the selected engine separately.')


def pack(path, output, *, sharing='source'):
    if sharing not in ('binary','source'):
        raise ValueError('Unknown sharing mode')
    root = Path(path).resolve()
    output = Path(output).resolve()
    if output.is_relative_to(root):
        raise ValueError('Write archives outside the project')
    report = check(root)
    if not report['ok']:
        raise ValueError(report['errors'])
    files = []
    for f in root.rglob('*'):
        rel = f.relative_to(root)
        if any(k in EXCLUDE or k.startswith('.') for k in rel.parts):
            continue
        if f.is_symlink() or f.resolve() != f or not f.is_file():
            continue
        if f.suffix.lower() in ('.pyc','.pem','.key','.pfx') or f.name.lower() in ('credentials.json','auth.json'):
            continue
        files.append((rel.as_posix(), f))
    if any(k not in {n for n,_ in files} for k in [report['entry'], *read(root/'vibezoo.json').get('dependencies',{})]):
        raise ValueError('An entry or dependency is excluded from this package')
    expanded = 0
    for name, f in files:
        size = f.stat().st_size
        expanded += size
        check_member(name, size, lambda: f.open('rb'), audit=set() if sharing=='binary' else None)
    if expanded >= 30*1024**3:
        raise ValueError('Unpacked project must be under 30 GiB')
    with zipfile.ZipFile(output, 'x', allowZip64=True) as z:
        for name, f in sorted(files):
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            with z.open(info,'w',force_zip64=True) as dst, f.open('rb') as src:
                shutil.copyfileobj(src,dst,1024**2)
    return dict(path=str(output), sha256=checksum(output), size=output.stat().st_size,
                unpacked_size=expanded, entries=[k for k,_ in files], warnings=report['warnings'])
