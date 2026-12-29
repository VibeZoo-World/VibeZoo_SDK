"""Submit public projects to VibeZoo or request UE5 packages for Gallery scenes."""
import base64
import hashlib
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
import zipfile

import requests

from .source_guard import check_archive, check_source_url, protected_digest
from .hub_url import parse_url
from .platforms import platform_of


MAX_DIRECT_BYTES = 2_000_000_000
UPLOAD_MIGRATION = ('Upload the project first. Once listed, use its Gallery ID and a new task phrase '
                    'with vibezoo package-ue5 or vibezoo.package_ue5(). No request was sent.')
__all__ = ['upload','export']


def _task_phrase(site, phrase):
    phrase = phrase or os.environ.get('VIBEZOO_PHRASE', '')
    endpoint = urlsplit(site)
    if not phrase or (site != 'https://vibezoo.world' and endpoint.hostname not in ('127.0.0.1','localhost')):
        raise ValueError('Use VIBEZOO_PHRASE with https://vibezoo.world or a local test instance')
    return phrase


def export(asset_id, *, platform, task='Tracking', request='', author='',
           site='https://vibezoo.world', phrase=None):
    """Request a UE5 package for a Gallery scene. Follow this task with MCP task_status."""
    if not isinstance(asset_id,str) or not re.fullmatch(r'[a-z0-9_-]{1,90}',asset_id):
        raise ValueError('Provide a Gallery asset ID')
    if platform is None:
        raise ValueError('Choose a target platform for this UE5 package')
    if task not in ('Tracking','Navigation'):
        raise ValueError('Choose Tracking or Navigation')
    spec = dict(asset_id=asset_id, platform=platform_of(platform), task=task, request=request, author=author)
    return _upload(None, spec, site, _task_phrase(site,phrase), '/api/worlds')


def upload(archive, *, name='', sharing, source_url=None, kind='model', author='',
           site='https://vibezoo.world', phrase=None, **legacy):
    """Add a public project URL or a local ZIP to the Gallery."""
    # Older clients sent inactive options even for a listing-only submission.
    if legacy:
        unknown = legacy.keys() - {'sim_ready', 'task', 'request', 'platform'}
        if unknown:
            raise TypeError('Unexpected upload argument: ' + sorted(unknown)[0])
        if legacy.get('sim_ready') is not False:
            raise ValueError(UPLOAD_MIGRATION)
    phrase = _task_phrase(site, phrase)
    if sharing not in ('binary','source'):
        raise ValueError('Use sharing="source" for a public project')
    spec = dict(name=name, kind=kind, description='', sharing=sharing, sim_ready=False, author=author)
    if isinstance(archive, str) and '://' in archive:
        if sharing != 'source' or source_url:
            raise ValueError('Public imports require --sharing source. Supply only the project URL.')
        check_source_url(archive)
        if re.fullmatch(r'https://github\.com/[a-zA-Z0-9-]{1,39}/[a-zA-Z0-9_.-]{1,100}/?',archive):
            endpoint = '/api/github'
        else:
            parse_url(archive)
            endpoint = '/api/import'
        return _upload(None, dict(spec, url=archive), site, phrase, endpoint)
    if not name:
        raise ValueError('A local ZIP requires --name')
    if sharing == 'source':
        spec['public_archive'] = True
    elif source_url:
        raise ValueError('Legacy binary uploads cannot specify a public URL')
    if source_url:
        check_source_url(source_url)
        spec['source_url'] = source_url
    # Inspect and stream the same file handle, including when resuming an
    # externally created ZIP. Never send even the intake request on rejection.
    with Path(archive).open('rb') as src:
        if os.fstat(src.fileno()).st_size > MAX_DIRECT_BYTES:
            raise ValueError('Local ZIP upload limit is 2 GB (2,000,000,000 bytes). '
                             'For authorized public sources use a ModelScope or Hugging Face link.')
        try:
            with zipfile.ZipFile(src) as z:
                spec['unpacked_size'] = check_archive(z)
        except zipfile.BadZipFile as exc:
            raise ValueError('Cannot inspect the source ZIP') from exc
        src.seek(0)
        digest = hashlib.sha256()
        for block in iter(lambda: src.read(1024**2), b''):
            digest.update(block)
        spec.update(size=src.tell(), sha256=digest.hexdigest())
        if protected_digest(spec['sha256']):
            raise ValueError('Protected UnrealZoo package cannot be submitted as scene source')
        return _upload(src, spec, site, phrase)


# Preserve imports in scripts written before the upload command.
publish = upload


def _upload(src, spec, site, phrase, endpoint='/api/intake'):
    with requests.Session() as session:
        session.trust_env = False
        session.headers['Authorization'] = 'Scene ' + base64.b64encode(phrase.encode()).decode()
        def call(method, path, **kwargs):
            response = session.request(method, site+path, timeout=(10,150), allow_redirects=False, **kwargs)
            if not response.ok or response.is_redirect:
                if response.status_code == 400 and spec.get('sharing')=='binary':
                    raise ValueError('New projects require --sharing source for public reuse. Binary is for legacy jobs only.')
                raise RuntimeError(f'VibeZoo {method} {path} returned HTTP {response.status_code}. Retry with the same request and phrase.')
            return response.json()
        info = call('POST', endpoint, json=spec)
        if src is None:
            return info
        while info['state']=='receiving':
            offset = info['offset']
            if not re.fullmatch('[0-9a-f]{48}',info['id']) or not 0 <= offset <= spec['size']:
                raise RuntimeError('Invalid upload receipt')
            src.seek(offset)
            data = src.read(8*1024**2)
            info = call('PUT','/incoming/'+info['id'], data=data,
                        headers={'Offset':str(offset),'Content-Type':'application/octet-stream'})
            if info['state']=='receiving' and info['offset'] <= offset:
                raise RuntimeError('No progress. Retry with the same file and phrase.')
    return info
