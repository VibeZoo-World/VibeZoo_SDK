"""Restore one Gallery entry from a pinned author recipe, without running repository code."""
from array import array
from bisect import bisect_right
from collections import defaultdict
import hashlib
from io import BytesIO
from itertools import accumulate
import json
import re
import sys
import time
import zlib

import requests

try:
    from compression import zstd  # Python 3.14+
except ImportError:
    try:
        import zstandard as zstd
    except ImportError:
        zstd = None


_MIB = 1024 * 1024
_PACK_LIMIT = 130 * _MIB
_META_LIMIT = 16 * _MIB


def _check(condition, message='Invalid original file recipe'):
    if not condition:
        raise ValueError(message)


def _token(value):
    _check(isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_-][a-zA-Z0-9_.-]*', value),
           'Invalid repository, tag or recipe file name')
    return value


def _validate(meta, limit):
    _check(type(meta['size']) is int and 0 < meta['size'] <= limit
           and re.fullmatch('[a-f0-9]{64}', meta['sha256']), 'Invalid file size or SHA-256')


def _fetch(url, meta, limit=_META_LIMIT):
    """Bound each response while reading it. Each retry starts with an empty buffer."""
    _validate(meta, limit)
    for attempt in range(3):
        body = bytearray()
        try:
            with requests.get(url, stream=True, timeout=(15, 180)) as response:
                response.raise_for_status()
                _check(response.status_code == 200, 'Expected a complete recipe file')
                for piece in response.iter_content(256 * 1024):
                    _check(len(body) + len(piece) <= meta['size'], 'Oversized recipe file')
                    body.extend(piece)
            _check(len(body) == meta['size'] and hashlib.sha256(body).hexdigest() == meta['sha256'],
                   'Recipe file size or SHA-256 mismatch')
            return body
        except (requests.RequestException, ValueError):
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def _decode(data, limit):
    try:
        with zstd.open(BytesIO(data), 'rb') as reader:
            raw = reader.read(limit + 1)
    except (zstd.ZstdError, EOFError, OSError) as exc:
        raise ValueError('Invalid Zstandard recipe frame') from exc
    _check(0 < len(raw) <= limit, 'Excessive or empty Zstandard recipe data')
    return raw


def _json_blocks(base, recipe, manifest, name):
    """An ordered list of block IDs into a shared [pack, start, length] table."""
    _check(manifest['format'] == 1 and manifest['repository'] == recipe['repository']
           and manifest['tag'] == recipe['tag']
           and manifest['layout_sha256'] == recipe['layout']['sha256'])
    encoded = _fetch(base + 'layout.zlib', recipe['layout'])
    decoder = zlib.decompressobj()
    raw = decoder.decompress(encoded, _META_LIMIT + 1)
    _check(decoder.eof and not decoder.unused_data and len(raw) <= _META_LIMIT,
           'Invalid compressed JSON layout')
    layout = json.loads(raw)
    blocks = layout['blocks']
    for index in layout['files'][name]:
        _check(type(index) is int and 0 <= index < len(blocks), 'Unknown recipe block')
        yield blocks[index]


def _uints(base, name, meta):
    raw = _decode(_fetch(base + _token(name), meta), _META_LIMIT)
    _check(len(raw) % 4 == 0, 'Misaligned recipe array')
    values = array('I')
    _check(values.itemsize == 4, 'Requires a 32-bit unsigned integer array')
    values.frombytes(raw)
    if sys.byteorder != 'little':
        values.byteswap()
    return values


def _length_blocks(base, recipe, manifest, name):
    """Shared little-endian block lengths, with each pack owning a contiguous range."""
    lengths = _uints(base, 'lengths.zst', recipe['layout'])
    _check(min(lengths) > 0, 'Zero-length recipe block')
    offsets = array('Q', accumulate(lengths, initial=0))
    starts = []
    end = 0
    for pack in manifest['packs']:
        start, stop = pack['begin'], pack['end']
        _check(type(start) is int and type(stop) is int and start == end
               and start < stop <= len(lengths) and offsets[stop] - offsets[start] == pack['raw'],
               'Invalid recipe pack range')
        starts.append(start)
        end = stop
    _check(end == len(lengths), 'Incomplete recipe lengths')
    sequence = _uints(base, manifest['files'][name]['recipe'], recipe['sequence'])
    for index in sequence:
        _check(index < end, 'Unknown recipe block')
        pack = bisect_right(starts, index) - 1
        yield pack, offsets[index] - offsets[starts[pack]], lengths[index]


def _plan(original):
    """Group writes by input pack so only one decompressed pack is needed at a time."""
    _validate(original, 16 * 1024 * _MIB)
    recipe = original['recipe']
    owner, repo = recipe['repository'].split('/')
    project = _token(owner) + '/' + _token(repo)
    tag = _token(recipe['tag'])
    name = original['path']
    _check(name.split('/')[-1] == original['name'] and name.lower().endswith(('.blend', '.obj'))
           and not any(part in ('', '.', '..') for part in name.split('/')) and '\\' not in name)
    formats = {'zlib_json_blocks': _json_blocks, 'zstd_uint32le_lengths': _length_blocks}
    _check(recipe['format'] in formats, 'Unknown original file recipe format')
    base = f'https://raw.githubusercontent.com/{project}/{tag}/recipes/'
    manifest = json.loads(_fetch(base + 'index.json', recipe['index']))
    entry = manifest['files'][name]
    _check(entry['size'] == original['size'] and entry['sha256'] == original['sha256'],
           'Recipe does not match the selected original')
    packs = manifest['packs']
    _check(isinstance(packs, list) and 0 < len(packs) <= 4096)
    spans = defaultdict(list)
    offset = 0
    for pack, start, length in formats[recipe['format']](base, recipe, manifest, name):
        _check(type(pack) is int and 0 <= pack < len(packs)
               and type(start) is int and type(length) is int
               and 0 <= start < start + length <= packs[pack]['raw']
               and offset + length <= original['size'], 'Invalid recipe block range')
        spans[pack].append((offset, start, length))
        offset += length
    _check(offset == original['size'], 'Recipe does not cover the selected original')
    total = 0
    for i in spans:
        pack = packs[i]
        _validate(pack, _PACK_LIMIT)
        _check(_token(pack['name']).endswith('.zst') and type(pack['raw']) is int
               and 0 < pack['raw'] <= _PACK_LIMIT)
        total += pack['size']
    _check(len(spans) == recipe['pack_count'] and total == recipe['download_bytes'],
           'Recipe pack count or byte total mismatch')
    return f'https://github.com/{project}/releases/download/{tag}/', packs, spans


def restore(original, stream):
    """Write the exact selected entry into an empty seekable binary stream and return its SHA-256."""
    if zstd is None:
        raise RuntimeError('Use Python 3.14+ or install the optional decoder: python -m pip install zstandard')
    _check(stream.seek(0, 2) == 0, 'Recipe output must be empty')
    try:
        base, packs, spans = _plan(original)
    except (KeyError, AttributeError, IndexError, TypeError, zlib.error) as exc:
        raise ValueError('Malformed original file recipe') from exc
    try:
        for index, writes in spans.items():
            pack = packs[index]
            raw = memoryview(_decode(_fetch(base + pack['name'], pack, _PACK_LIMIT), pack['raw']))
            _check(len(raw) == pack['raw'], 'Invalid decompressed pack size')
            for offset, start, length in writes:
                stream.seek(offset)
                _check(stream.write(raw[start:start + length]) == length, 'Incomplete recipe write')
            del raw
        stream.seek(0)
        digest = hashlib.sha256()
        while block := stream.read(_MIB):
            digest.update(block)
        _check(stream.tell() == original['size'] and digest.hexdigest() == original['sha256'],
               'Restored original size or SHA-256 mismatch')
        return digest
    except BaseException:
        stream.seek(0)
        stream.truncate()
        raise
