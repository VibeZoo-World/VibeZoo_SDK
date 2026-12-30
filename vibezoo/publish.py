"""Submit public projects to VibeZoo or request UE5 packages for Gallery scenes."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
from time import sleep
from urllib.parse import urlsplit
import zipfile

import requests

from .source_guard import check_archive, check_source_url, protected_digest
from .hub_url import github_revision, parse_url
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


def upload(archive, *, name='', sharing, source_url=None, kind='model', author='', revision='',
           site='https://vibezoo.world', phrase=None, parent_asset_id=None, description='', **legacy):
    """Submit a project or a complete improved version of an existing Gallery asset.

    Use the current public Gallery ID for parent_asset_id. A GitHub revision
    pins the upstream commit and is independent of the Gallery version.
    """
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
    if not isinstance(description, str) or len(description) > 500:
        raise ValueError('Use a description of up to 500 characters')
    spec = dict(name=name, kind=kind, description=description, sharing=sharing, sim_ready=False, author=author)
    if parent_asset_id is not None:
        if not isinstance(parent_asset_id, str) or not re.fullmatch(r'[a-z0-9_-]{1,90}', parent_asset_id):
            raise ValueError('Use the current Gallery asset ID for parent_asset_id')
        if sharing != 'source':
            raise ValueError('Improved versions require sharing="source"')
        spec['parent_asset_id'] = parent_asset_id
    github = isinstance(archive, str) and re.fullmatch(
        r'https://github\.com/[a-zA-Z0-9-]{1,39}/[a-zA-Z0-9_.-]{1,100}/?', archive)
    if revision != '':
        if not github:
            raise ValueError('A separate revision requires a GitHub repository URL')
        spec['revision'] = github_revision(revision)
    if isinstance(archive, str) and '://' in archive:
        if sharing != 'source' or source_url:
            raise ValueError('Public imports require --sharing source. Supply only the project URL.')
        check_source_url(archive)
        if github:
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


class _Unconfirmed(RuntimeError):
    """The server may have accepted a request whose receipt did not arrive."""


class _BusyUpload(_Unconfirmed):
    """Back off and refresh the receipt without shrinking the next PUT."""


def _upload(src, spec, site, phrase, endpoint='/api/intake'):
    with requests.Session() as session:
        session.trust_env = False
        session.headers['Authorization'] = 'Scene ' + base64.b64encode(phrase.encode()).decode()
        def call(method, path, **kwargs):
            try:
                response = session.request(method, site+path, timeout=(10,150), allow_redirects=False, **kwargs)
            except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError,
                    requests.exceptions.ContentDecodingError) as exc:
                raise _Unconfirmed(f'{method} {path}: {type(exc).__name__}') from exc
            if not response.ok or response.is_redirect:
                status = response.status_code
                if method=='PUT' and status in (429,503):
                    raise _BusyUpload(f'{method} {path}: HTTP {status}')
                if status in (408, 429) or 500 <= status < 600:
                    raise _Unconfirmed(f'{method} {path}: HTTP {status}')
                try:
                    body = response.json()
                except ValueError:
                    body = None
                detail = body.get('error') if isinstance(body, dict) else None
                if status == 400 and method == 'PUT' and isinstance(body, dict):
                    # Older Gate instances only provided a localized error.
                    if body.get('code') == 'short_body' or ('code' not in body and isinstance(detail, str) and
                            detail.startswith(('上传分块不完整', 'The incomplete chunk was not saved.'))):
                        raise _Unconfirmed('Incomplete upload chunk')
                if status == 400 and method == 'POST' and spec.get('sharing')=='binary':
                    raise ValueError('New projects require --sharing source for public reuse. Binary is for legacy jobs only.')
                reason = ' '+detail[:300] if isinstance(detail, str) else ''
                raise RuntimeError(f'VibeZoo {method} {path} returned HTTP {status}.{reason}')
            try:
                return response.json()
            except (json.JSONDecodeError, requests.exceptions.JSONDecodeError) as exc:
                raise _Unconfirmed(f'{method} {path}: incomplete receipt') from exc
        if src is None:
            return call('POST', endpoint, json=spec)
        ident, acknowledged, retries = None, 0, 0
        chunk_size = 8 * 1024**2
        pending = False
        while True:
            try:
                # A PUT can commit before the reply is lost. Reopen by phrase
                # and digest to recover the server's offset, never replay blindly.
                info = call('POST', endpoint, json=spec)
                first = True
                while True:
                    if (not isinstance(info, dict) or not isinstance(info.get('state'), str) or not info['state']
                            or not isinstance(info.get('id'), str) or not re.fullmatch('[0-9a-f]{48}', info['id'])
                            or (ident and info['id'] != ident)):
                        raise RuntimeError('Invalid upload receipt. Check My projects before resubmitting.')
                    ident = info['id']
                    if info['state'] != 'receiving':
                        return info
                    offset = info.get('offset')
                    if type(offset) is not int or not acknowledged <= offset <= spec['size']:
                        raise RuntimeError('Unexpected upload offset. Check My projects before resubmitting.')
                    if offset > acknowledged:
                        retries = 0
                    elif not first:
                        raise RuntimeError('No progress. Retry with the same file and phrase.')
                    elif pending:
                        # The previous PUT failed without advancing Gate's offset.
                        # Keep the smaller block for this connection, even after a successful PUT.
                        chunk_size = max(64 * 1024, min(1024**2, chunk_size // 4))
                    first, acknowledged = False, offset
                    src.seek(offset)
                    pending = True
                    info = call('PUT','/incoming/'+ident, data=src.read(chunk_size),
                                headers={'Offset':str(offset),'Content-Type':'application/octet-stream'})
                    pending = False
            except _Unconfirmed as exc:
                if isinstance(exc,_BusyUpload):
                    pending=False
                if retries >= 3:
                    raise RuntimeError(f'{exc}. Upload not confirmed. Check My projects or retry with the same file and phrase.') from exc
                sleep(0.5 * 2**retries)
                retries += 1
