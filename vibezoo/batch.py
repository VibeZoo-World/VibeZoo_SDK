"""Concurrent, independently resumable uploads using server-held receipts."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets

from .auth import SITE, authorization
from .publish import upload


def _resolve(item, base):
    if not isinstance(item, dict) or not {'archive', 'sharing'} <= item.keys():
        raise ValueError('Each manifest item needs archive and sharing')
    if {'site', 'token', 'phrase', 'resume'} & item.keys():
        raise ValueError('Set credentials, site and resume on the batch, never in manifest entries')
    entry = dict(item)
    if not isinstance(entry['archive'], (str, os.PathLike)):
        raise ValueError('Expected a local ZIP path or repository URL')
    if '://' not in str(entry['archive']):
        entry['archive'] = base / entry['archive']

    def photo(value):
        if isinstance(value, (str, os.PathLike)):
            return base / value
        if isinstance(value, dict) and 'path' in value:
            return dict(value, path=base / value['path'])
        return value

    if 'cover' in entry:
        entry['cover'] = photo(entry['cover'])
    if isinstance(entry.get('photos'), (list, tuple)):
        entry['photos'] = [photo(value) for value in entry['photos']]
    return entry


def upload_batch(manifest, *, concurrency=None, workers=None, resume=True,
                 skip_submitted=True, token=None, site=SITE):
    """Submit a JSON manifest path or list of upload arguments. Return results in input order.

    Files in JSON manifests resolve relative to the manifest. Re-running the same
    entries reuses their original server receipts, even after a client crash.
    Use explicit request_id values to distinguish intentional copies.
    """
    if concurrency is not None and workers is not None:
        raise ValueError('Choose either concurrency or workers')
    n = concurrency if concurrency is not None else workers
    n = 2 if n is None else n
    if type(n) is not int or not 1 <= n <= 20:
        raise ValueError('Choose between 1 and 20 workers')
    if type(resume) is not bool or type(skip_submitted) is not bool:
        raise ValueError('resume and skip_submitted must be booleans')
    base = Path.cwd()
    if isinstance(manifest, (str, os.PathLike)):
        path = Path(manifest).absolute()
        base = path.parent
        manifest = json.loads(path.read_text(encoding='utf-8-sig'))
    if isinstance(manifest, dict) and set(manifest) == {'items'}:
        manifest = manifest['items']
    if not isinstance(manifest, (list, tuple)) or not manifest:
        raise ValueError('Provide a nonempty JSON array of upload arguments')
    auth = authorization(site, token=token)
    if not auth.startswith('Bearer '):
        raise ValueError('Batch uploads require an agent token. Unset VIBEZOO_PHRASE and run vibezoo login.')
    key = auth.removeprefix('Bearer ')

    def submit(pair):
        index, item = pair
        try:
            entry = _resolve(item, base)
            if not skip_submitted:
                entry.setdefault('request_id', secrets.token_hex(16))
            receipt = upload(**entry, site=site, token=key, resume=resume)
            ok = receipt['state'] not in ('failed', 'cancelled', 'needs_input', 'rejected', 'receiving')
            return dict(receipt, index=index, ok=ok)
        except (OSError, RuntimeError, TypeError, ValueError, KeyError) as exc:
            return dict(index=index, ok=False, error=str(exc).replace(key, '<redacted>'))

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(submit, enumerate(manifest)))
