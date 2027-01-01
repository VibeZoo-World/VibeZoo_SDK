"""Obtain the selected Gallery original, without submitting a simulation task."""
import hashlib
import io
import json
import posixpath
from pathlib import Path
import re
import time
from urllib.parse import unquote, urlsplit
import zipfile

import requests

from .hub_url import github_revision


def _verified_html(data):
    """Only a reviewed, byte-pinned HTML release can be saved as a web scene."""
    file = data.get('verified_entry')
    if (data.get('download_kind') != 'repository_file' or data.get('original_status') != 'entry_verified'
            or not isinstance(file, dict) or not re.fullmatch('[a-f0-9]{64}', data.get('sha256') or '')
            or type(data.get('download_bytes')) is not int or data['download_bytes'] <= 0
            or file.get('size') != data['download_bytes'] or file.get('sha256') != data['sha256']):
        return False
    project = r'https://github\.com/([\w-][\w.-]*/[\w-][\w.-]*)'
    page = re.fullmatch(project + r'(?:/tree/[a-f0-9]{40}(?:[a-f0-9]{24})?|/releases/tag/([\w.-]+))?',
                        data.get('source_url') or '', re.ASCII)
    asset = re.fullmatch(project + r'/releases/download/([\w.-]+)/([a-zA-Z0-9][\w.-]*\.html)',
                         data.get('download_url') or '', re.ASCII)
    return bool(page and asset and page[1] == asset[1] and page[2] in (None, asset[2])
                and asset[2] not in ('.', '..') and '..' not in asset[3] and file.get('path') == asset[3])


def _check_type(dest, head, expected, *, verified_html=False):
    ext = dest.suffix.lower()
    if verified_html and expected == ext == '.html':
        if not head.removeprefix(b'\xef\xbb\xbf').lstrip().lower().startswith((b'<!doctype html', b'<html')):
            raise ValueError('The reviewed web scene must contain an HTML document')
        return
    zipped = head.startswith((b'PK\x03\x04', b'PK\x05\x06'))
    if ext in ('.html','.htm','.xhtml'):
        raise ValueError('A web scene needs a verified HTML release')
    if not head or head.removeprefix(b'\xef\xbb\xbf').lstrip().lower().startswith(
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


def _stream(url, stream, digest, *, size=None, checksum=None, retries=0, pinned=False, verified_html=False):
    """Roll back a failed part before retrying. Never execute repository code."""
    if not isinstance(url, str) or urlsplit(url).scheme != 'https':
        raise ValueError('Expected a public HTTPS file URL')
    offset = stream.tell()
    for attempt in range(retries + 1):
        total = digest.copy()
        part = hashlib.sha256()
        try:
            with requests.get(url, stream=True, timeout=(15, 180), allow_redirects=not pinned) as download:
                download.raise_for_status()
                if download.status_code != 200 or (not verified_html and
                        'text/html' in download.headers.get('Content-Type', '').lower()):
                    raise ValueError('Expected a complete file, received a partial response or web page')
                for chunk in download.iter_content(256 * 1024):
                    if size is not None and stream.tell() - offset + len(chunk) > size:
                        raise ValueError('File size differs from the Gallery record')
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


def _verify_github_revision(data, code_only, comment):
    """Match a commit-pinned GitHub ZIP to its own URL and any pinned project page."""
    url = data.get('source_archive_url' if code_only else 'download_url')
    if not url:
        return
    link = urlsplit(url)
    if link.hostname == 'github.com':
        pin = re.fullmatch(r'/([^/]+/[^/]+)/archive/([0-9a-fA-F]+)\.zip', link.path)
    elif link.hostname == 'codeload.github.com':
        pin = re.fullmatch(r'/([^/]+/[^/]+)/(?:legacy\.)?zip/([0-9a-fA-F]+)', link.path)
    else:
        return
    if not pin or len(pin[2]) not in (40, 64):
        return  # An ordinary branch, tag or release is not a commit pin.
    expected = github_revision(pin[2])
    if comment.strip().lower() != expected.encode('ascii'):
        raise ValueError('Source archive revision differs from the requested project')
    page = urlsplit(data.get('source_url') or '')
    tree = re.match(r'/([^/]+/[^/]+)/(?:tree|commit)/([0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?)(?:/|$)', page.path)
    if page.hostname == 'github.com' and tree and (
            tree[1].lower() != pin[1].lower() or github_revision(tree[2]) != expected):
        raise ValueError('Source archive does not match the GitHub project page')


def _verify_archive(stream, data, code_only):
    stream.seek(0)
    try:
        with zipfile.ZipFile(stream) as z:
            if not z.namelist():
                raise ValueError('Empty archive')
            _verify_github_revision(data, code_only, z.comment)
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


def _texture_sources(data):
    """Keep the complete repository ZIP as the default for JSON glTF."""
    entry, related = data.get('verified_entry'), data.get('dependencies')
    bundle = data.get('download_kind') == 'project_bundle'
    direct = data.get('model_entry_url' if bundle else 'download_url')
    pin = re.fullmatch(r'https://raw\.githubusercontent\.com/([\w-][\w.-]*/[\w-][\w.-]*)/([0-9a-f]{40})/(.+)',
                       direct, re.ASCII) if isinstance(direct, str) else None
    if (not pin or data.get('original_status') != 'entry_verified'
            or not isinstance(entry, dict) or entry.get('path') != pin[3]
            or not isinstance(related, list) or not 1 <= len(related) <= 64
            or data.get('dependency_count') != len(related)):
        raise ValueError('No verified model dependency set for this asset')
    if bundle:
        if (not pin[3].lower().endswith('.gltf')
                or data.get('download_url') != f'https://codeload.github.com/{pin[1]}/zip/{pin[2]}'):
            raise ValueError('Model and project archive must use the same revision')
    elif (data.get('download_kind') != 'repository_file' or data.get('model_entry_url') is not None
          or entry.get('sha256') != data.get('sha256') or entry.get('size') != data.get('download_bytes')):
        raise ValueError('Invalid model source')
    allowed = ('.png', '.jpg', '.jpeg', '.webp', '.ktx2')
    if pin[3].lower().endswith('.gltf'):
        allowed += ('.bin',)
    root = direct[:-len(pin[3])]
    files = [dict(entry, url=direct), *related]
    budget = 64 * 1024 ** 2
    names = set()
    for i, file in enumerate(files):
        if not isinstance(file, dict):
            raise ValueError('Invalid dependency manifest')
        path, size, checksum = file.get('path'), file.get('size'), file.get('sha256')
        if (not isinstance(path, str) or len(path) > 320
                or not re.fullmatch(r'(?:[\w-][\w.-]*/)*[\w-][\w.-]*', path, re.ASCII)
                or any(p.endswith('.') or re.fullmatch(r'(?:aux|con|nul|prn|com[0-9]|lpt[0-9])(?:\..*)?', p, re.I)
                       for p in path.split('/'))
                or not path.lower().endswith(allowed if i else ('.glb', '.gltf'))
                or path.lower() in names or file.get('url') != root + path
                or not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum)
                or type(size) is not int or not 0 < size <= budget):
            raise ValueError('Invalid path, origin, size or checksum in model dependencies')
        names.add(path.lower())
        budget -= size
    return files


def _check_references(raw, files):
    """Compare relative file references to the manifest before any sibling fetch."""
    main = files[0]['path']
    binary = main.lower().endswith('.glb')
    if binary:
        if (raw[:8] != b'glTF\x02\0\0\0' or int.from_bytes(raw[8:12], 'little') != len(raw)
                or raw[16:20] != b'JSON'):
            raise ValueError('Invalid GLB header')
        end = 20 + int.from_bytes(raw[12:16], 'little')
        if not 20 < end <= len(raw):
            raise ValueError('Invalid GLB JSON length')
        raw = raw[20:end]
    doc = json.loads(raw.decode('utf-8-sig'))
    if (not isinstance(doc, dict) or not isinstance(doc.get('asset'), dict)
            or doc['asset'].get('version') != '2.0'):
        raise ValueError('Expected a glTF 2.0 model')
    sizes = {f['path']:f['size'] for f in files[1:]}
    needed = set()
    for kind in ('buffers','images'):
        entries = doc.get(kind, [])
        if not isinstance(entries, list):
            raise ValueError('Invalid model resources')
        for part in entries:
            if not isinstance(part, dict):
                raise ValueError('Invalid model resource')
            buffer = kind == 'buffers'
            uri = part.get('uri')
            if binary and buffer and 'uri' in part:
                raise ValueError('External GLB buffers are not supported')
            if 'uri' not in part:
                if binary or not buffer:
                    continue
                # Meshopt allocates decoded bytes in a virtual fallback buffer.
                # Its compressed views point at a separate, real buffer.
                ext = 'EXT_meshopt_compression'
                extensions = part.get('extensions')
                fallback = extensions.get(ext) if isinstance(extensions, dict) else None
                required = doc.get('extensionsRequired')
                if (isinstance(required, list) and ext in required and isinstance(fallback, dict)
                        and fallback.get('fallback') is True and type(part.get('byteLength')) is int
                        and part['byteLength'] > 0):
                    continue
            if not isinstance(uri, str) or not uri:
                raise ValueError('Missing model resource URI')
            if uri.startswith('data:'):
                continue
            if not re.fullmatch(r'(?:[\w.-]+/)*[\w.-]+', uri, re.ASCII):
                raise ValueError('Expected a relative model resource path')
            path = posixpath.normpath(posixpath.join(posixpath.dirname(main), uri))
            if path not in sizes or path.lower().endswith('.bin') != buffer:
                raise ValueError('Model reference differs from the verified dependencies')
            if buffer and (type(part.get('byteLength')) is not int or part['byteLength'] != sizes[path]):
                raise ValueError('External buffer length differs from glTF declaration')
            needed.add(path)
    if needed != sizes.keys():
        raise ValueError('Model references differ from the verified dependencies')


def _save_texture_zip(data, dest):
    if dest.suffix.lower() != '.zip':
        raise ValueError('Use a .zip filename for --with-dependencies')
    files = _texture_sources(data)
    with dest.open('x+b') as stream:
        try:
            with zipfile.ZipFile(stream, 'w') as archive:
                for i, file in enumerate(files):
                    buf = io.BytesIO()
                    _stream(file['url'], buf, hashlib.sha256(), size=file['size'],
                            checksum=file['sha256'], pinned=True)
                    payload = buf.getvalue()
                    if i == 0:
                        _check_references(payload, files)
                    # Stable names, order and timestamp across operating systems and the browser.
                    member = zipfile.ZipInfo(file['path'])
                    member.create_system = 0
                    member.external_attr = 0o600 << 16
                    archive.writestr(member, payload)
            size = stream.tell()
            stream.seek(0)
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(256 * 1024), b''):
                digest.update(chunk)
        except BaseException:
            stream.close()
            dest.unlink(missing_ok=True)
            raise
    return dict(data, saved_to=str(dest), saved_bytes=size, saved_sha256=digest.hexdigest(),
                saved_kind='model_with_dependencies' if files[0]['path'].lower().endswith('.gltf') else 'model_with_textures',
                original_verified=True, saved_entry=files[0]['path'])


def source(asset_id, *, output=None, source_archive=False, with_dependencies=False):
    """Look up an original, save it, or save a verified GLB or glTF with its dependencies in a new ZIP."""
    if with_dependencies and source_archive:
        raise ValueError('Choose either the model with dependencies or the separate source archive')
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
    if with_dependencies:
        return _save_texture_zip(data, dest)
    original = data.get('original_file') if not source_archive else None
    status = data.get('original_status')
    url = data.get('download_url')
    expected = None
    size, checksum = data.get('download_bytes'), data.get('sha256')
    licensed_bundle = not source_archive and data.get('download_kind') == 'licensed_bundle'
    local_restore = not licensed_bundle and original and status in ('verified_recipe', 'verified_parts')
    if licensed_bundle and data.get('download_transport') != 'proxy':
        raise ValueError('A licensed bundle must be served by the site proxy')
    if (not source_archive and data.get('download_transport') == 'proxy' and not local_restore
            and (data.get('proxy_download') != 'allowed' or data.get('decision') is not True)):
        raise ValueError('The site cannot provide this download. Check the author source page.')
    if source_archive:
        url = data.get('source_archive_url')
        if not url:
            raise ValueError('There is no separate source code ZIP for this asset.')
        expected, size, checksum = '.zip', None, None
    elif licensed_bundle:
        filename = data.get('download_filename')
        if (not isinstance(filename, str) or len(filename) > 255
                or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename)
                or re.fullmatch(r'(?:aux|con|nul|prn|com[1-9]|lpt[1-9])(?:\..*)?', filename, re.I)
                or filename.endswith((' ', '.')) or not filename.lower().endswith('.zip') or not url):
            raise ValueError('Invalid licensed bundle download filename or URL')
        # Original file hashes and sizes describe its contents, not the ZIP.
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
    verified_html = expected == '.html' and not source_archive and _verified_html(data)
    if dest.suffix.lower() in ('.html','.htm','.xhtml') and not verified_html:
        raise ValueError('A web scene needs a verified HTML release')
    digest = hashlib.sha256()
    with dest.open('x+b') as stream:
        try:
            if not licensed_bundle and original and status == 'verified_recipe':
                from .recipe import restore
                digest = restore(original, stream)
            elif not licensed_bundle and original and status == 'verified_parts':
                for part in original['parts']:
                    digest = _stream(part['url'], stream, digest, size=part['size'],
                                     checksum=part['sha256'], retries=2)
            else:
                digest = _stream(url, stream, digest, size=size, checksum=checksum, verified_html=verified_html)
            received = stream.tell()
            if size is not None and size != received or checksum and checksum.lower() != digest.hexdigest():
                raise ValueError('Original file failed the final size or SHA-256 check')
            stream.seek(0)
            _check_type(dest, stream.read(4096), expected, verified_html=verified_html)
            if dest.suffix.lower() == '.zip':
                _verify_archive(stream, {} if licensed_bundle else data, source_archive)
        except BaseException:
            stream.close()
            dest.unlink(missing_ok=True)
            raise
    saved_kind = 'source_code' if source_archive else data.get('download_kind', 'file')
    verified = bool(not source_archive and not licensed_bundle and (checksum or data.get('verified_entry')))
    if not source_archive and status == 'unverified_bundle':
        saved_kind = 'unverified_bundle'
        verified = False
    return dict(data, saved_to=str(dest), saved_bytes=received, saved_sha256=digest.hexdigest(),
                saved_kind=saved_kind, original_verified=verified)
