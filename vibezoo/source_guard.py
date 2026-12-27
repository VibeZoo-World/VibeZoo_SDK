"""Prevent accidental inclusion of UnrealZoo runtime content in source submissions."""
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import struct
import sys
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
_OPAQUE_ARCHIVES = ('.7z', '.rar', '.tar', '.tar.gz', '.tgz', '.tar.xz', '.txz', '.tar.bz2', '.tbz2', '.tar.zst')

# Length is only a cheap filter. Check the actual bytes even if renamed. Sync
# these fingerprints when the authoring Blueprints, Tracking rigs or runtime change.
_KNOWN = {
    2794657: 'fe493dc309f81b601f5f147809a254622264d32ecbfab8ccd60b7a72dbd8e710',  # BP_Character
    234322: '77f422299935eaed2d625a75bb33755bab2203b08127a9b7ea04547081d04b7e',  # BP_MetaHuman
    598552: '296d39a3065d334842a5b75a75e7647f614aa7f9ab641a9f9b0d198d9e6ebb70',  # BP_Drone_customized
    42647: '200072e772e3997c808666c4fc8e313d7cab51c05b98d5af973b5eaf30b3d54c',   # BP_UnitreeGo1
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


def _reject_pak(tail, size):
    # UE 5.9 IPlatformFilePak.h, FPakInfo::Serialize. Inspect only the footer
    # signature, version and bounds. Do not read the index or any contents.
    for length in (44, 204, 205):
        if len(tail) < length:
            continue
        magic, version, offset, count = struct.unpack_from('<IIqq', tail, -length)
        if (magic == 0x5A6F12E1 and 1 <= version <= 12 and offset >= 0 and count > 0
                and offset + count <= size - length
                and length == (44 if version <= 7 else 205 if version == 9 else 204)):
            raise ValueError('Compiled Unreal Pak detected in editable scene source')


def check_pak_tail(path):
    """Finish deferred checks for large compressed members after normal intake."""
    with Path(path).open('rb') as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - 205))
        _reject_pak(stream.read(205), size)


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


def check_member(name, size, opener, *, nested=False, cheap_seek=True):
    if protected_path(name):
        raise ValueError(f'Protected UnrealZoo content or compiled package in scene source: {name}')
    if name.casefold().endswith(_OPAQUE_ARCHIVES):
        raise ValueError(f'Unpack embedded archive before submitting scene source: {name}')
    with opener() as stream:
        head = stream.read(512)
        if _opaque(head):
            raise ValueError(f'Unpack embedded archive before submitting scene source: {name}')
        candidate = size in _KNOWN or size in _PRIVATE_SIZES
        if candidate or (nested and not cheap_seek and size > 1024**2):
            # Nested archives will not be unpacked at intake. Finish their
            # tail checks here with a bounded streaming read.
            digest = hashlib.sha256(head) if candidate else None
            tail = head[-205:]
            for block in iter(lambda: stream.read(1024**2), b''):
                if digest is not None:
                    digest.update(block)
                tail = (tail + block[-205:])[-205:]
            if digest is not None and protected_digest(digest.hexdigest()):
                raise ValueError(f'Protected UnrealZoo asset in scene source: {name}')
            _reject_pak(tail, size)
        elif size <= len(head):
            _reject_pak(head, size)
        elif cheap_seek or size <= 1024**2:
            stream.seek(size - 205)
            _reject_pak(stream.read(205), size)
        if not (name.casefold().endswith('.zip') or head.startswith(b'PK\x03\x04')):
            return
        if nested or size > 128 * 1024**2:
            raise ValueError(f'Unpack embedded ZIP before submitting scene source: {name}')
        try:
            stream.seek(0)
            # Repeated seeking in a compressed parent would repeatedly inflate it.
            source = stream if cheap_seek else io.BytesIO(stream.read(size))
            with zipfile.ZipFile(source) as archive:
                check_archive(archive, nested=True)
        except zipfile.BadZipFile as exc:
            raise ValueError(f'Cannot inspect embedded ZIP: {name}') from exc


def check_archive(archive, *, nested=False):
    files = archive.infolist()
    expanded = sum(item.file_size for item in files)
    if expanded >= 30 * 1024**3:
        raise ValueError('Unpacked project must be under 30 GiB')
    if nested and expanded > 512 * 1024**2:
        raise ValueError('Unpack embedded ZIPs larger than 512 MiB expanded before submission')
    for item in files:
        if item.flag_bits & 1:
            raise ValueError('Cannot inspect encrypted scene source')
        if not item.is_dir() or item.file_size:
            cheap = item.compress_type == zipfile.ZIP_STORED and sys.version_info >= (3, 13)
            check_member(item.filename, item.file_size, lambda: archive.open(item),
                         nested=nested, cheap_seek=cheap)
    return expanded
