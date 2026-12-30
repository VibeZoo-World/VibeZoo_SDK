"""Prevent accidental inclusion of UnrealZoo runtime content in source submissions."""
import hashlib
import io
import json
import lzma
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import sys
import tarfile
import tempfile
from urllib.parse import parse_qsl, unquote, urlsplit
import zipfile
import zlib


# Use complete directory components. A user project may have its own BP_Character.
_ACTOR_DIRS = frozenset({
    'smartlocomotion', 'humancharacter', 'animal_pack_ultra_2', 'dogrobot',
    'robot-biped-microduck', 'robot-humanoid-unitree-g1', 'robot-dog-unitree-go1',
})
_CONTAINERS = {'.pak', '.utoc', '.ucas'}
_RUNTIME_FILES = {'unrealzoo.uproject', 'unrealzoo.exe', 'unrealzoo_ue5_9_win64.zip', 'protected-assets.json'}
_OPAQUE_ARCHIVES = ('.7z', '.rar', '.tar', '.tar.bz2', '.tbz2', '.tar.zst')
_TAR_GZ = ('.tar.gz', '.tgz')
_TAR_XZ = ('.tar.xz', '.txz')
_XZ_MAGIC = b'\xfd7zXZ\x00'
_PACKED_LIMIT = 128 * 1024**2
_EXPANDED_LIMIT = 512 * 1024**2
_MAX_LINK_BYTES = 4096  # Same bound as Compute's ZIP link resolver.

# Length is only a cheap filter. Check the actual bytes even if renamed. Sync
# these fingerprints when the authoring Blueprints, Tracking rigs or runtime change.
_KNOWN = {
    2794657: 'fe493dc309f81b601f5f147809a254622264d32ecbfab8ccd60b7a72dbd8e710',  # BP_Character
    234322: '77f422299935eaed2d625a75bb33755bab2203b08127a9b7ea04547081d04b7e',  # BP_MetaHuman
    598552: '296d39a3065d334842a5b75a75e7647f614aa7f9ab641a9f9b0d198d9e6ebb70',  # BP_Drone_customized
    42647: '200072e772e3997c808666c4fc8e313d7cab51c05b98d5af973b5eaf30b3d54c',   # BP_UnitreeGo1
    42069: '05ee0f3a862f73381cd2f6543d4602a63f6f2ed356a0d1770aae5b491ec675bc',   # BP_UnitreeG1
    42891: '79db9c32522ec63a65e1a58585573f36eb2f2463d0f945b350639f7e2ea37c82',   # ABP_Zoo_MH
    263999: '45b7394337af80795debb1575ae73d342759944db55677fd55e2e205ae45837f',  # IK_MH
    58413: 'cd509ea65585461be192cfbb5aeac09b84e17804474d41e97ab58081df4d995d',   # IK_Zoo
    23974: '6da7ac1168350298e6ada4bcee0fecd4042b02d06723fc7b6e823338e66fa22c',   # RTG_Zoo_MH
    6507481961: 'd7d9fb9bac7d64f0f2a4365e7d72dd23a1d23d9984c94974d8cbb98e41bc6a52',  # Core
    5718692112: '16e3671f8d8250e42281d665ce1240b01668710ae128a57dda580c1036ee3e23',
    75646321: '13211c5ea0901140e383a323571f541bed24c0734ed8238fac006754a8cd4ba2',
    2551733857: '2ef331166051d161ce6cbe3c9dca017ceefcf786efcadaf8365515c2c767c2ec',  # Actor overlay
}
_PRIVATE_SIZES = set()
_PRIVATE_DIGESTS = set()


def _valid(size, sha256):
    return (type(size) is int and size > 0 and isinstance(sha256, str)
            and re.fullmatch('[a-fA-F0-9]{64}', sha256))


def register_protected(size, sha256):
    """Add a deployment-specific digest without overriding another of the same size."""
    if not _valid(size, sha256):
        raise ValueError('Invalid protected asset fingerprint')
    _PRIVATE_SIZES.add(size)
    _PRIVATE_DIGESTS.add(sha256.casefold())


def load_inventory(data):
    """Load a private inventory before processing submissions. No asset names required."""
    if not (isinstance(data, dict) and type(data.get('schema')) is int and data['schema'] == 1
            and isinstance(data.get('assets'), list) and data['assets']
            and all(isinstance(row, list) and len(row) == 2 and _valid(*row) for row in data['assets'])):
        raise ValueError('Invalid protected asset inventory')
    for size, sha256 in data['assets']:
        register_protected(size, sha256)


_inventory = Path(__file__).with_name('protected-assets.json')
if _inventory.is_file():
    load_inventory(json.loads(_inventory.read_bytes()))


def protected_path(name):
    path = name.replace('\\', '/').casefold()
    parts = [part.rstrip(' .') for part in path.split('/') if part.rstrip(' .')]
    normalized = '/' + '/'.join(parts) + '/'
    leaf = PurePosixPath(normalized)
    return (leaf.suffix in _CONTAINERS or leaf.name in _RUNTIME_FILES
            or any(part.startswith('vibezoocore_') for part in parts)
            or bool(_ACTOR_DIRS.intersection(parts))
            or '/metahumans/tracking/' in normalized or '/drone_pack/drone_bp/' in normalized
            or '/unrealzoo/content/' in normalized or '/unrealzoo/source/' in normalized)


def check_source_url(url):
    # Check explicit destinations locally. Do not resolve redirects or fetch user links.
    link = urlsplit(url)
    paths = [unquote(link.path)]
    paths.extend(value for key, value in parse_qsl(link.query)
                 if key.casefold() in ('file', 'filename', 'filepath', 'path'))
    core_repo = ((link.hostname or '').casefold() in ('www.modelscope.cn', 'modelscope.cn', 'modelscope.com')
                 and '/datasets/unrealzoo/vibezoo/' in paths[0].casefold().rstrip('/') + '/')
    if core_repo or any(protected_path(path) for path in paths):
        raise ValueError('Use the original scene source URL, not an UnrealZoo runtime or actor package')


def protected_digest(sha256):
    return isinstance(sha256, str) and (
        sha256.casefold() in _PRIVATE_DIGESTS or sha256.casefold() in _KNOWN.values())


def _restricted(audit, kind, message):
    # Only non-downloadable originals pass a per-scan set. Never relax structural checks.
    if audit is None:
        raise ValueError(message)
    audit.add(kind)


def _reject_pak(tail, size, audit=None):
    # UE 5.9 IPlatformFilePak.h, FPakInfo::Serialize. Inspect only the footer
    # signature, version and bounds. Do not read the index or any contents.
    for length in (44, 204, 205):
        if len(tail) < length:
            continue
        magic, version, offset, count = struct.unpack_from('<IIqq', tail, -length)
        if (magic == 0x5A6F12E1 and 1 <= version <= 12 and offset >= 0 and count > 0
                and offset + count <= size - length
                and length == (44 if version <= 7 else 205 if version == 9 else 204)):
            _restricted(audit, 'pak', 'Compiled Unreal Pak detected in editable scene source')


def check_pak_tail(path, *, audit=None):
    """Finish deferred checks for large compressed members after normal intake."""
    with Path(path).open('rb') as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - 205))
        _reject_pak(stream.read(205), size, audit)


def _opaque(head):
    if head.startswith((b'7z\xbc\xaf\x27\x1c', b'Rar!\x1a\x07')):
        return True
    # Gzip also appears in ordinary authoring formats. Only reject a tar header.
    if head.startswith(b'\x1f\x8b\x08'):
        try:
            head = zlib.decompressobj(31).decompress(head, 512)
        except zlib.error:
            return False
    return head[257:263] in (b'ustar\0', b'ustar ')


def _inspect_compressed(name, stream, gzip_budget=None, *, audit=None):
    """Inspect one XZ stream or declared TAR.GZ, without extracting any paths."""
    gzip_tar = gzip_budget is not None
    codec = 'GZIP' if gzip_tar else 'XZ'
    decoder = (zlib.decompressobj(31) if gzip_tar else
               lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=_PACKED_LIMIT))
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024**2) as decoded:
        while not decoder.eof:
            if gzip_tar:
                block = decoder.unconsumed_tail or stream.read(1024**2)
            else:
                block = stream.read(1024**2) if decoder.needs_input else b''
            if not block and (gzip_tar or decoder.needs_input):
                raise ValueError(f'Incomplete {codec} stream: {name}')
            data = decoder.decompress(block, max_length=1024**2)
            if gzip_tar:
                gzip_budget[0] -= len(data)
            if decoded.tell() + len(data) > _EXPANDED_LIMIT or (gzip_tar and gzip_budget[0] < 0):
                raise ValueError(f'Unpack embedded {codec} larger than 512 MiB expanded: {name}')
            decoded.write(data)
        if decoder.unused_data or stream.read(1):
            raise ValueError(f'Unexpected data after {codec} stream: {name}')
        length = decoded.tell()
        decoded.seek(0)
        try:
            archive = tarfile.open(fileobj=decoded, mode='r:')
        except tarfile.ReadError:
            if gzip_tar or name.casefold().endswith(_TAR_XZ):
                raise
            # A standalone compressed data file (e.g. roads.pkl.xz). Inspect
            # its raw contents too, even when the outer name has been changed.
            decoded.seek(0)
            inner = name[:-3] if name.casefold().endswith('.xz') else name
            check_member(inner, length, lambda: decoded, nested=True, audit=audit)
            return
        with archive:
            for item in archive:
                path = item.name.replace('\\', '/')
                if (path.startswith('/') or ':' in path or '..' in path.split('/')
                        or item.issparse()):
                    raise ValueError(f'Invalid or protected TAR path: {item.name}')
                if protected_path(path):
                    _restricted(audit, 'path', f'Invalid or protected TAR path: {item.name}')
                # Embedded TARs stay packed. A link header has no file bytes
                # of its own. Never ask tarfile to follow its target. Every
                # real member is inspected independently, in archive order.
                if not item.size and (item.isdir() or item.issym() or item.islnk()):
                    continue
                if (item.type not in (tarfile.REGTYPE, tarfile.AREGTYPE)
                        or item.size < 0 or item.offset_data + item.size > length):
                    raise ValueError(f'Expected a regular TAR file: {item.name}')
                check_member(path, item.size, lambda: archive.extractfile(item), nested=True, audit=audit)
            # tarfile can stop at the first invalid header. Never silently
            # accept a truncated archive or a second archive after the footer.
            decoded.seek(archive.offset)
            if length - archive.offset < 1024 or any(
                    chunk.strip(b'\0') for chunk in iter(lambda: decoded.read(1024**2), b'')):
                raise ValueError(f'Invalid TAR trailer: {name}')


def _link_text(data):
    # A relative, external or dangling path is just text here. Never resolve it.
    try:
        target = data.decode('utf-8')
    except UnicodeDecodeError:
        return False
    return not re.search(r'[\x00-\x1f\x7f-\x9f]', target)


def check_member(name, size, opener, *, nested=False, cheap_seek=True, gzip_budget=None, symlink=False, audit=None):
    if protected_path(name):
        _restricted(audit, 'path', f'Protected UnrealZoo content or compiled package in scene source: {name}')
    content_name = name.casefold()
    link_data = None
    if symlink and 0 < size <= _MAX_LINK_BYTES:
        # A ZIP symlink named e.g. backup.zip stores the target path. Only
        # suppress suffix hints for path text. Inspect the same bytes below.
        with opener() as stream:
            link_data = stream.read(_MAX_LINK_BYTES + 1)
        if len(link_data) != size:
            raise ValueError(f'Incorrect ZIP link size: {name}')
        if _link_text(link_data):
            content_name = ''
    if content_name.endswith(_OPAQUE_ARCHIVES):
        raise ValueError(f'Unpack embedded archive before submitting scene source: {name}')
    with (opener() if link_data is None else io.BytesIO(link_data)) as stream:
        head = stream.read(512)
        gzip_tar = content_name.endswith(_TAR_GZ)
        if gzip_tar:
            # A repository ZIP can include a reproduction ZIP containing a
            # snapshot. TAR members never inherit the ZIP's unpacking budget.
            if (not head.startswith(b'\x1f\x8b\x08') or size > _PACKED_LIMIT
                    or (nested and gzip_budget is None)):
                raise ValueError(f'Unpack embedded archive before submitting scene source: {name}')
        elif _opaque(head):
            raise ValueError(f'Unpack embedded archive before submitting scene source: {name}')
        candidate = size in _KNOWN or size in _PRIVATE_SIZES
        if candidate or ((nested or symlink) and not cheap_seek and size > 1024**2):
            # Nested members and discarded links won't be unpacked at intake.
            # Finish their tail checks here with a bounded streaming read.
            digest = hashlib.sha256(head) if candidate else None
            tail = head[-205:]
            for block in iter(lambda: stream.read(1024**2), b''):
                if digest is not None:
                    digest.update(block)
                tail = (tail + block[-205:])[-205:]
            if digest is not None and protected_digest(digest.hexdigest()):
                _restricted(audit, 'fingerprint', f'Protected UnrealZoo asset in scene source: {name}')
            _reject_pak(tail, size, audit)
        elif size <= len(head):
            _reject_pak(head, size, audit)
        elif cheap_seek or size <= 1024**2:
            stream.seek(size - 205)
            _reject_pak(stream.read(205), size, audit)
        if gzip_tar:
            stream.seek(0)
            try:
                _inspect_compressed(name, stream, gzip_budget or [_EXPANDED_LIMIT], audit=audit)
            except (zlib.error, tarfile.TarError, EOFError) as exc:
                raise ValueError(f'Cannot inspect embedded TAR.GZ: {name}') from exc
            return
        if head.startswith(_XZ_MAGIC) or content_name.endswith(_TAR_XZ):
            if nested or size > _PACKED_LIMIT:
                raise ValueError(f'Unpack embedded XZ before submitting scene source: {name}')
            stream.seek(0)
            try:
                _inspect_compressed(name, stream, audit=audit)
            except (lzma.LZMAError, tarfile.TarError, EOFError) as exc:
                raise ValueError(f'Cannot inspect embedded XZ: {name}') from exc
            return
        if not (content_name.endswith('.zip') or head.startswith(b'PK\x03\x04')):
            return
        if nested or size > _PACKED_LIMIT:
            raise ValueError(f'Unpack embedded ZIP before submitting scene source: {name}')
        try:
            stream.seek(0)
            # Repeated seeking in a compressed parent would repeatedly inflate it.
            source = stream if cheap_seek else io.BytesIO(stream.read(size))
            with zipfile.ZipFile(source) as archive:
                check_archive(archive, nested=True, gzip_budget=gzip_budget, audit=audit)
        except zipfile.BadZipFile as exc:
            raise ValueError(f'Cannot inspect embedded ZIP: {name}') from exc


def check_archive(archive, *, nested=False, gzip_budget=None, audit=None):
    if gzip_budget is None:
        gzip_budget = [_EXPANDED_LIMIT]
    files = archive.infolist()
    expanded = sum(item.file_size for item in files)
    if expanded >= 30 * 1024**3:
        raise ValueError('Unpacked project must be under 30 GiB')
    if nested and expanded > _EXPANDED_LIMIT:
        raise ValueError('Unpack embedded ZIPs larger than 512 MiB expanded before submission')
    for item in files:
        if item.flag_bits & 1:
            raise ValueError('Cannot inspect encrypted scene source')
        if not item.is_dir() or item.file_size:
            cheap = item.compress_type == zipfile.ZIP_STORED and sys.version_info >= (3, 13)
            check_member(item.filename, item.file_size, lambda: archive.open(item),
                         nested=nested, cheap_seek=cheap, gzip_budget=gzip_budget,
                         audit=audit, symlink=stat.S_ISLNK(item.external_attr >> 16))
    return expanded
