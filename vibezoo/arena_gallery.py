"""Load a versioned VibeZoo Gallery task recording as data, without rendering or project code."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
from urllib.parse import urlsplit

from . import arena_runner as runner
from . import arena_schema
from . import walk

_TASK = re.compile(
    r'(a-kimi-microduck-[a-z0-9-]{1,68})/arena/1/([0-9a-f]{64})/'
    r'([a-z][a-z0-9_]{0,69})/(planner|direct)'
)
_LIMIT = 1024 * 1024


def require(ok, error='Invalid Gallery arena recording'):
    if not ok:
        raise ValueError(error)


def parse_link(link):
    """Return only the pinned ID, digest, task and policy. Never request the user-supplied URL."""
    message = 'Expected a task link copied from a VibeZoo replay'
    require(
        isinstance(link, str) and len(link) <= 768 and link.isascii() and link.isprintable(), message
    )
    u = urlsplit(link)
    require(u.scheme == 'https' and u.netloc == 'vibezoo.world' and u.path == '/gallery', message)
    match = _TASK.fullmatch(u.fragment)
    require(match, message)
    return match.groups()


@dataclass(frozen=True)
class Task:
    scene: dict
    trace: dict
    sha256: str

    def verify(self):
        """Re-simulate the selected reference actions and compare every frame and event."""
        return runner.replay(runner.physics().Arena(self.scene), self.trace)


def load(link):
    """Fetch two public JSON resources. No login, original model or GPU required."""
    asset, digest, name, policy = parse_link(link)
    prefix = '/api/gallery/' + asset
    card = walk._json(walk._fetch(prefix + '?lang=en', _LIMIT))
    preview = card.get('interactive_preview')
    require(
        card.get('id') == asset
        and isinstance(preview, dict)
        and preview.get('view') == 'arena'
        and preview.get('kind') == 'static_glb'
        and walk._digest(preview.get('sha256')),
        'This scene does not have a public task replay',
    )
    info = preview.get('arena')
    require(
        isinstance(info, dict)
        and info.get('kind') == 'planar_v1'
        and info.get('trace_schema') == 'vibezoo.arena.trace.v1'
    )
    require(info.get('sha256') == digest, 'The task link belongs to a different recording revision')
    path = prefix + '/arena-' + digest + '.json'
    size = info.get('bytes')
    require(info.get('url') == path and type(size) is int and 0 < size <= _LIMIT)
    require(info.get('model_sha256') == preview['sha256'] and walk._digest(info.get('source_sha256')))
    require(
        isinstance(info.get('names'), list) and name in info['names'],
        'Task unavailable for this scene',
    )
    raw = walk._fetch(path, size)
    require(
        len(raw) == size and sha256(raw).hexdigest() == digest, 'Recording size or SHA-256 mismatch'
    )
    packet = walk._json(raw)
    require(packet.get('schema') == 'vibezoo.arena.pack.v1' and runner.canonical(packet) == raw)
    scene = arena_schema.validate(packet.get('scene'))
    attribution = scene.get('attribution')
    require(
        scene['asset_id'] == asset
        and isinstance(attribution, dict)
        and attribution.get('model_sha256') == info['source_sha256']
        and attribution.get('model_url') == preview.get('origin_url')
        and attribution.get('license') == preview.get('license') == 'Apache-2.0'
        and isinstance(attribution.get('license_text'), str)
        and len(attribution['license_text']) > 0
    )
    names = [t['name'] for t in scene['tasks']]
    require(info['names'] == names and info.get('tasks') == len(names))
    runs = packet.get('traces')
    require(isinstance(runs, list) and len(runs) == 2 * len(names))
    fingerprint = runner.fingerprint(scene)
    by_key = {}
    for i, t in enumerate(scene['tasks']):
        for j, p in enumerate(('planner', 'direct')):
            row = runs[i * 2 + j]
            require(
                isinstance(row, dict)
                and row.get('world') == asset
                and row.get('schema') == info['trace_schema']
                and row.get('scene_sha256') == fingerprint
                and row.get('kind') == t['kind']
                and row.get('task') == t['name']
                and row.get('policy') == p
                and row.get('proxy') == 'planar-v1'
                and row.get('simulator') == 'mujoco'
                and row.get('seed') is None
            )
            by_key[t['name'], p] = row
    return Task(scene, by_key[name, policy], digest)


def run_link(
    path,
    *,
    task=None,
    policy=None,
    seed=None,
    save=None,
    list_only=False,
    replay_path=None,
    verify=False,
):
    """Run or verify the shared task. Save a self-contained world alongside a new recording."""
    _, _, name, method = parse_link(path)
    require(task is None or task == name, 'The shared link already pins a different task')
    require(replay_path is None, 'Use --verify with a task link or --replay TRACE with a local world')
    if verify or list_only:
        require(policy is None and seed is None, 'Run options do not apply to --verify or --list')
    require(not (list_only and (save or verify)), 'Use --list without --save or --verify')
    if save and Path(save).exists():
        raise FileExistsError('Choose a new output directory')
    entry = load(path)
    scene = entry.scene
    if verify:
        trace = entry.verify()
        result = dict(verified=True, run=runner.summary(trace))
        if save:
            Path(save).mkdir(parents=True, exist_ok=False)
            result['record'] = 'reference.json'
            walk._write(Path(save) / result['record'], runner.canonical(trace) + b'\n')
    else:
        result = runner.run_worlds(
            {scene['asset_id']: scene},
            task=name,
            policy=None if list_only else policy or method,
            seed=seed,
            save=save,
            list_only=list_only,
        )
    if save:
        result['world_file'] = 'scene.arena.json'
        walk._write(Path(save) / result['world_file'], runner.canonical(scene) + b'\n')
    result['recording_sha256'] = entry.sha256
    return result
