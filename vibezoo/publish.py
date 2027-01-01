"""Submit public projects to VibeZoo or request UE5 packages for Gallery scenes."""
import hashlib
import json
import os
from pathlib import Path
import re
from time import sleep
import zipfile

import requests

from .source_guard import check_archive, check_source_url, protected_digest
from .hub_url import github_revision, parse_url
from .platforms import platform_of
from .auth import SITE, authorization
from .metadata import details


MAX_DIRECT_BYTES = 2_000_000_000
UPLOAD_MIGRATION = ('Upload the project first. Once listed, use its Gallery ID and a new task phrase '
                    'with vibezoo package-ue5 or vibezoo.package_ue5(). No request was sent.')
__all__ = ['upload','export']


def _submit(src, spec, site, auth, request_id, endpoint='/api/intake', *, resume=True):
    if auth.startswith('Bearer '):
        if request_id is None:
            # A repeat run or a process restart must rediscover the same server receipt.
            identity = json.dumps([endpoint, spec], sort_keys=True, separators=(',', ':'), allow_nan=False)
            request_id = hashlib.sha256(identity.encode()).hexdigest()[:32]
        if not isinstance(request_id, str) or not re.fullmatch('[0-9a-f]{32}', request_id):
            raise ValueError('Use 32 lowercase hexadecimal characters for request_id')
        spec['request_id'] = request_id
    elif request_id is not None:
        raise ValueError('request_id requires an agent token')
    return _upload(src, spec, site, auth, endpoint, resume=resume)


def export(asset_id, *, platform, task='Tracking', request='', author='',
           site=SITE, phrase=None, token=None, request_id=None):
    """Request a UE5 package for a Gallery scene. Follow this task with MCP task_status."""
    if not isinstance(asset_id,str) or not re.fullmatch(r'[a-z0-9_-]{1,90}',asset_id):
        raise ValueError('Provide a Gallery asset ID')
    if platform is None:
        raise ValueError('Choose a target platform for this UE5 package')
    if task not in ('Tracking','Navigation'):
        raise ValueError('Choose Tracking or Navigation')
    spec = dict(asset_id=asset_id, platform=platform_of(platform), task=task, request=request, author=author)
    return _submit(None, spec, site, authorization(site, phrase, token), request_id, '/api/worlds')


def upload(archive, *, name='', sharing, source_url=None, kind='model', author='', revision='',
           site=SITE, phrase=None, token=None, request_id=None, parent_asset_id=None, description='',
           metadata=None, cover=None, photos=None, cover_index=None, role=None, scope=None,
           labels=None, location=None, license_note=None, title_en=None, description_en=None,
           entry='', license='', resume=True, **legacy):
    """Submit a project or a complete improved version of an existing Gallery asset.

    Use the current public Gallery ID for parent_asset_id. A GitHub revision
    pins the upstream commit and is independent of the Gallery version.
    Pass a local cover path, extra photos and Gallery role/labels in this call.
    Repeating an identical token-based submission reuses the receipt. Supply
    a new 32-character hexadecimal request_id for a deliberate duplicate.
    """
    # Older clients sent inactive options even for a listing-only submission.
    if legacy:
        unknown = legacy.keys() - {'sim_ready', 'task', 'request', 'platform'}
        if unknown:
            raise TypeError('Unexpected upload argument: ' + sorted(unknown)[0])
        if legacy.get('sim_ready') is not False:
            raise ValueError(UPLOAD_MIGRATION)
    auth = authorization(site, phrase, token)
    if sharing not in ('binary','source'):
        raise ValueError('Use sharing="source" or sharing="binary"')
    if kind not in ('model', 'blend', 'ue'):
        raise ValueError('Use model, blend or ue for kind')
    if not isinstance(name, str) or len(name) > 100 or not isinstance(author, str) or len(author) > 80:
        raise ValueError('Use up to 100 characters for name and 80 for author')
    if not isinstance(description, str) or len(description) > 500:
        raise ValueError('Use a description of up to 500 characters')
    spec = dict(name=name, kind=kind, description=description, sharing=sharing, sim_ready=False, author=author)
    presentation = details(metadata, cover=cover, photos=photos, cover_index=cover_index, role=role,
                           scope=scope, labels=labels, location=location, license_note=license_note,
                           title_en=title_en, description_en=description_en)
    if presentation:
        spec['metadata'] = presentation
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
        if entry:
            if (not isinstance(entry, str) or len(entry) > 500 or re.search(r'[:\\\x00-\x1f]', entry)
                    or any(part in ('', '.', '..') for part in entry.split('/'))):
                raise ValueError('Use a project-relative entry')
            spec['entry'] = entry
        if license:
            if not github or not isinstance(license, str) or len(license) > 300:
                raise ValueError('Only GitHub imports take a license of up to 300 characters')
            spec['license'] = license
        if github:
            endpoint = '/api/github'
        else:
            parse_url(archive)
            endpoint = '/api/import'
        return _submit(None, dict(spec, url=archive), site, auth, request_id, endpoint)
    if entry or license:
        raise ValueError('Use entry or license only with a repository import')
    if not name.strip():
        raise ValueError('A local ZIP requires --name')
    if sharing == 'source':
        spec['public_archive'] = True
    elif source_url:
        raise ValueError('Binary uploads cannot specify a public URL')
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
                spec['unpacked_size'] = check_archive(z, audit=set() if sharing=='binary' else None)
        except zipfile.BadZipFile as exc:
            raise ValueError('Cannot inspect the source ZIP') from exc
        src.seek(0)
        digest = hashlib.sha256()
        for block in iter(lambda: src.read(1024**2), b''):
            digest.update(block)
        spec.update(size=src.tell(), sha256=digest.hexdigest())
        if sharing=='source' and protected_digest(spec['sha256']):
            raise ValueError('Protected UnrealZoo package cannot be submitted as scene source')
        return _submit(src, spec, site, auth, request_id, resume=resume)


# Preserve imports in scripts written before the upload command.
publish = upload


class _Unconfirmed(RuntimeError):
    """The server may have accepted a request whose receipt did not arrive."""


class _BusyUpload(_Unconfirmed):
    """Back off and refresh the receipt without shrinking the next PUT."""


def _upload(src, spec, site, auth, endpoint='/api/intake', *, resume=True):
    with requests.Session() as session:
        session.trust_env = False
        session.headers['Authorization'] = auth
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
                reason = ' '+detail[:300] if isinstance(detail, str) else ''
                raise RuntimeError(f'VibeZoo {method} {path} returned HTTP {status}.{reason}')
            try:
                return response.json()
            except (json.JSONDecodeError, requests.exceptions.JSONDecodeError) as exc:
                raise _Unconfirmed(f'{method} {path}: incomplete receipt') from exc
        ident, acknowledged, retries = None, 0, 0
        chunk_size = 8 * 1024**2
        pending = False
        while True:
            try:
                # The registration and each PUT may commit before a reply is lost.
                # Reopen with the same request ID or phrase and same metadata.
                info = call('POST', endpoint, json=spec)
                if src is None:
                    return info
                first = True
                while True:
                    if (not isinstance(info, dict) or not isinstance(info.get('state'), str) or not info['state']
                            or not isinstance(info.get('id'), str) or not re.fullmatch('[0-9a-f]{48}', info['id'])
                            or (ident and info['id'] != ident)):
                        raise RuntimeError('Invalid upload receipt. Check My projects before resubmitting.')
                    if ident is None and not resume and info['state'] == 'receiving' and info.get('offset'):
                        raise RuntimeError('Partial upload found. Use resume=True to continue it.')
                    ident = info['id']
                    if info['state'] != 'receiving':
                        return info
                    offset = info.get('offset')
                    if type(offset) is not int or not acknowledged <= offset <= spec['size']:
                        raise RuntimeError('Unexpected upload offset. Check My projects before resubmitting.')
                    if offset > acknowledged:
                        retries = 0
                    elif not first:
                        raise RuntimeError('No progress. Retry the same submission.')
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
                    raise RuntimeError(f'{exc}. Upload not confirmed. Check My projects or retry the same submission.') from exc
                sleep(0.5 * 2**retries)
                retries += 1
