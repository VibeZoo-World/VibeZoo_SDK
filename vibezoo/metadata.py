"""Build Gallery metadata without including local file names in requests."""
import base64
import io
import json
import os
from pathlib import Path

from PIL import Image


ROLES = ('scene', 'animal', 'human', 'robot', 'subject', 'object', 'other')
SCOPES = ('real', 'realistic', 'stylized', 'component', 'other')
LABELS = ('campus', 'indoor')
_TEXT = dict(name=100, description=500, author=80, title_en=120,
             description_en=500, license_note=300)
_FIELDS = set(_TEXT) | {'role', 'scope', 'labels', 'location', 'photos', 'cover_index'}
_MAX_IMAGE = 5 * 1024**2


def _photo(value, *, local, editing):
    if local and isinstance(value, (str, os.PathLike)):
        value = {'path': value}
    if not isinstance(value, dict) or value.keys() - {'path', 'data', 'preview_url', 'kind', 'caption'}:
        raise ValueError('Provide a photo path or an object with data, kind and optional caption')
    photo = dict(value)
    if photo.get('kind', 'project') not in ('project', 'reference'):
        raise ValueError('A photo kind must be project or reference')
    if not isinstance(photo.get('caption', ''), str) or len(photo.get('caption', '')) > 180:
        raise ValueError('Photo captions must be at most 180 characters')
    if len(photo.keys() & {'path', 'data', 'preview_url'}) != 1:
        raise ValueError('Each photo needs exactly one source')
    if 'preview_url' in photo:
        if not editing or not isinstance(photo['preview_url'], str):
            raise ValueError('preview_url can only keep an existing photo during an edit')
        return photo, 0
    if 'path' in photo:
        if not local:
            raise ValueError('Use cover or photos for local files, not metadata paths')
        with Path(photo.pop('path')).open('rb') as stream:
            raw = stream.read(_MAX_IMAGE + 1)
        photo['data'] = base64.b64encode(raw).decode('ascii')
    else:
        data = photo['data']
        if not isinstance(data, str) or len(data) > 4 * ((_MAX_IMAGE + 2) // 3):
            raise ValueError('Expected a Base64 image up to 5 MiB')
        raw = base64.b64decode(data, validate=True)
    if not 0 < len(raw) <= _MAX_IMAGE:
        raise ValueError('Each photo must be nonempty and at most 5 MiB')
    try:
        with Image.open(io.BytesIO(raw), formats=('JPEG', 'PNG', 'WEBP')) as image:
            if image.width * image.height > 24_000_000 or getattr(image, 'is_animated', False):
                raise ValueError('Use still images of at most 24 megapixels')
            image.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError('Use a valid JPEG, PNG or WebP photo') from exc
    photo.setdefault('kind', 'project')
    return photo, len(raw)


def details(metadata=None, *, cover=None, photos=None, cover_index=None, role=None,
            scope=None, labels=None, location=None, license_note=None, title_en=None,
            description_en=None, editing=False):
    """Normalize direct arguments and the HTTP metadata object. Never mutate the inputs."""
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    if metadata is not None and (not isinstance(metadata, dict) or metadata.keys() - _FIELDS):
        raise ValueError('Expected a Gallery metadata object containing only editable fields')
    result = dict(metadata or {})
    for key, value in dict(role=role, scope=scope, labels=labels, location=location,
                           cover_index=cover_index, license_note=license_note,
                           title_en=title_en, description_en=description_en).items():
        if value is not None:
            if key in result and result[key] != value:
                raise ValueError(f'Conflicting metadata field {key}')
            result[key] = value
    for key, limit in _TEXT.items():
        if key in result and (not isinstance(result[key], str) or len(result[key]) > limit):
            raise ValueError(f'Use at most {limit} characters for {key}')
    role = result.get('role')
    scope = result.get('scope')
    if ('role' in result and role not in ROLES) or ('scope' in result and scope not in SCOPES):
        raise ValueError('Unknown Gallery role or scope')
    if role and scope and not ((role == 'scene' and scope in SCOPES[:3]) or
                               (role in ROLES[1:-1] and scope == 'component') or role == scope == 'other'):
        raise ValueError('Gallery role and scope are incompatible')
    labels = result.get('labels', [])
    if (not isinstance(labels, (list, tuple)) or any(label not in LABELS for label in labels)
            or len(set(labels)) != len(labels)):
        raise ValueError('Use a list of distinct scene labels (campus, indoor)')
    if labels and (role not in (None, 'scene') or scope in ('component', 'other')):
        raise ValueError('Only scenes can have labels')
    if 'labels' in result:
        result['labels'] = [label for label in LABELS if label in labels]
    if result.get('location') is not None:
        if role not in (None, 'scene') or scope not in (None, 'real'):
            raise ValueError('Locations require a real scene')
        place = result['location']
        if not isinstance(place, dict) or not {'name', 'region', 'lat', 'lon'} <= place.keys():
            raise ValueError('A location needs name, region, lat and lon')
        for key, bound in (('lat', 90), ('lon', 180)):
            if type(place[key]) not in (int, float) or not -bound <= place[key] <= bound:
                raise ValueError(f'Invalid location {key}')
    if photos is not None and 'photos' in result:
        raise ValueError('Supply photos only once')
    if cover is not None and 'cover_index' in result:
        raise ValueError('Use either cover or cover_index')
    if cover is not None or photos is not None or 'photos' in result:
        values = photos if photos is not None else result.get('photos', [])
        if not isinstance(values, (list, tuple)) or len(values) + int(cover is not None) > 6:
            raise ValueError('Provide a list of at most 6 photos including the cover')
        items = []
        total = 0
        if cover is not None:
            image, total = _photo(cover, local=True, editing=editing)
            items.append(image)
            result['cover_index'] = 0
        for value in values:
            image, size = _photo(value, local=photos is not None, editing=editing)
            total += size
            if total > 8 * 1024**2:
                raise ValueError('All photos together must be at most 8 MiB')
            items.append(image)
        result['photos'] = items
    if 'cover_index' in result:
        index = result['cover_index']
        items = result.get('photos', [])
        if index is None and not any(p.get('kind') == 'project' for p in items):
            return result
        if (type(index) is not int or not 0 <= index < 6 or
                (not editing or 'photos' in result) and
                (index >= len(items) or items[index].get('kind') == 'reference')):
            raise ValueError('cover_index must select a project photo (zero-based)')
    return result
