"""Obtain the selected Gallery original, without submitting a simulation task."""
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import unquote, urlsplit
import zipfile

import requests


def _check_type(dest, head, expected):
    ext = dest.suffix.lower()
    zipped = head.startswith((b'PK\x03\x04', b'PK\x05\x06'))
    if not head or head.lstrip().lower().startswith(
            (b'<!doctype html', b'<html', b'version https://git-lfs.github.com')):
        raise ValueError('Received an empty file, a web page or a Git LFS pointer')
    if zipped and ext not in ('.zip', '.sog', '.usdz', '.kmz', '.npz', '.3mf', '.jar', '.xapk', '.apk'):
        raise ValueError('The response is a ZIP archive. Save it with --output project.zip and inspect its contents.')
    if ext == '.zip' and not zipped:
        raise ValueError('Expected a ZIP archive. Choose the correct output extension.')
    if expected and ext != expected:
        raise ValueError(f'Use a {expected} output filename for the selected file.')
    if ext == '.blend' and not head.startswith((b'BLENDER', b'\x28\xb5\x2f\xfd', b'\x1f\x8b')):
        raise ValueError('The response is not a Blender file. Check the project source and version.')
    if ext == '.glb' and not head.startswith(b'glTF'):
        raise ValueError('Expected a binary glTF model.')


def _stream(url, stream, digest, *, size=None, checksum=None, retries=0):
    """Roll back a failed part before retrying. Never execute repository code."""
    if not isinstance(url, str) or urlsplit(url).scheme != 'https':
        raise ValueError('Expected a public HTTPS file URL')
    offset = stream.tell()
    for attempt in range(retries + 1):
        total = digest.copy()
        part = hashlib.sha256()
        try:
            with requests.get(url, stream=True, timeout=(15, 180)) as download:
                download.raise_for_status()
                if download.status_code != 200 or 'text/html' in download.headers.get('Content-Type', '').lower():
                    raise ValueError('Expected a complete file, received a partial response or web page')
                for chunk in download.iter_content(256 * 1024):
                    stream.write(chunk)
                    part.update(chunk)
                    total.update(chunk)
            received = stream.tell() - offset
            if not received or (size is not None and received != size):
                raise ValueError('File size differs from the Gallery record')
            if checksum and checksum.lower() != part.hexdigest():
                raise ValueError('File checksum differs from the Gallery record')
            return total
        except (requests.RequestException, ValueError):
            if attempt == retries:
                raise
            stream.seek(offset)
            stream.truncate()
            time.sleep(attempt + 1)


def _verify_archive(stream, data, code_only):
    stream.seek(0)
    try:
        with zipfile.ZipFile(stream) as z:
            if not z.namelist():
                raise ValueError('Empty archive')
            if code_only:
                commit = re.search(r'/archive/([a-f0-9]{40}(?:[a-f0-9]{24})?)\.zip$', data['source_archive_url'])
                if commit and z.comment != commit[1].encode():
                    raise ValueError('Source archive revision differs from the requested project')
            member = None if code_only else data.get('verified_entry')
            if member:
                matches = [e for e in z.infolist() if e.filename == member['path']]
                if not matches:
                    matches = [e for e in z.infolist() if e.filename.partition('/')[2] == member['path']]
                if len(matches) != 1 or matches[0].file_size != member['size']:
                    raise ValueError('The ZIP does not contain the selected project entry')
                with z.open(matches[0]) as src:
                    sha = hashlib.sha256()
                    while block := src.read(1024 * 1024):
                        sha.update(block)
                if sha.hexdigest() != member['sha256']:
                    raise ValueError('Archive entry differs from the selected version')
    except zipfile.BadZipFile as exc:
        raise ValueError('Invalid project ZIP') from exc


def source(asset_id, *, output=None, source_archive=False):
    """Look up the original or save it to a new file. Opt in separately for code-only ZIPs."""
    if not isinstance(asset_id, str) or not re.fullmatch(r'[a-z0-9_-]{1,90}', asset_id):
        raise ValueError('Provide a Gallery asset ID')
    response = requests.post(
        'https://vibezoo.world/mcp?lang=en',
        headers={'Accept': 'application/json, text/event-stream'},
        json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
              'params': {'name': 'get_source_url', 'arguments': {'asset_id': asset_id}}},
        timeout=(12, 75), allow_redirects=False)
    response.raise_for_status()
    result = response.json().get('result', {})
    if not result or result.get('isError'):
        raise ValueError('No public source is available for this asset. Verify the ID and access terms.')
    data = result.get('structuredContent') or json.loads(result['content'][0]['text'])
    if data.get('id') != asset_id:
        raise ValueError('Unexpected Gallery response')
    if output is None:
        return data
    dest = Path(output)
    if dest.exists():
        raise FileExistsError(dest)
    original = data.get('original_file') if not source_archive else None
    status = data.get('original_status')
    url = data.get('download_url')
    expected = None
    size, checksum = data.get('download_bytes'), data.get('sha256')
    if source_archive:
        url = data.get('source_archive_url')
        if not url:
            raise ValueError('There is no separate source code ZIP for this asset.')
        expected, size, checksum = '.zip', None, None
    elif original and status == 'verified_recipe':
        expected = Path(original['name']).suffix.lower()
        size, checksum = original['size'], original['sha256']
    elif original and status == 'verified_parts':
        expected = '.blend'
        size, checksum = original['size'], original['sha256']
        if not original.get('parts') or sum(p['size'] for p in original['parts']) != size:
            raise ValueError('Incomplete split-file manifest')
    elif data.get('download_kind') == 'project_source' or status in ('generator_only', 'different_release'):
        why = {'different_release': 'The author offers a different version. The submitted .blend is unavailable.',
               'generator_only': 'The repository has scripts only. The submitted .blend is unavailable.'
               }.get(status, 'The source ZIP contains code only. The original model is unavailable.')
        raise ValueError(why + ' To save code only, use '
                         '--source-archive --output code.zip or source_archive=True.')
    elif not url:
        raise ValueError('Original download unavailable. Check the source page and usage terms.')
    elif data.get('download_kind') == 'project_bundle':
        expected = '.zip'
    elif data.get('download_kind') == 'repository_file':
        expected = Path(unquote(urlsplit(url).path)).suffix.lower()
    if expected and dest.suffix.lower() != expected:
        raise ValueError(f'This download requires a {expected} filename. The file will not be converted.')
    digest = hashlib.sha256()
    with dest.open('x+b') as stream:
        try:
            if original and status == 'verified_recipe':
                from .recipe import restore
                digest = restore(original, stream)
            elif original and status == 'verified_parts':
                for part in original['parts']:
                    digest = _stream(part['url'], stream, digest, size=part['size'],
                                     checksum=part['sha256'], retries=2)
            else:
                digest = _stream(url, stream, digest, size=size, checksum=checksum)
            received = stream.tell()
            if size is not None and size != received or checksum and checksum.lower() != digest.hexdigest():
                raise ValueError('Original file failed the final size or SHA-256 check')
            stream.seek(0)
            _check_type(dest, stream.read(4096), expected)
            if dest.suffix.lower() == '.zip':
                _verify_archive(stream, data, source_archive)
        except BaseException:
            stream.close()
            dest.unlink(missing_ok=True)
            raise
    saved_kind = 'source_code' if source_archive else data.get('download_kind', 'file')
    verified = bool(not source_archive and (checksum or data.get('verified_entry')))
    if not source_archive and status == 'unverified_bundle':
        saved_kind = 'unverified_bundle'
        verified = False
    return dict(data, saved_to=str(dest), saved_bytes=received, saved_sha256=digest.hexdigest(),
                saved_kind=saved_kind, original_verified=verified)
