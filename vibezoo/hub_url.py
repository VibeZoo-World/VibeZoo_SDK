"""Shared, offline parsing of public project ZIP links for the SDK, Gate and Compute."""
import re
from urllib.parse import quote, unquote, urlsplit


def github_revision(value):
    """Canonical full GitHub commit ID. Branches and short hashes are ambiguous."""
    if isinstance(value, str) and value.isascii():
        revision = value.strip().lower()
        if re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', revision):
            return revision
    raise ValueError('Expected a full 40- or 64-character GitHub commit hash')


def _check(ok):
    if not ok:
        raise ValueError('Expected a public ModelScope or Hugging Face repository or ZIP URL')


def _part(raw):
    # Decode components separately so an encoded separator cannot change the repo or path.
    value = unquote(raw, errors='strict')
    _check(value and value not in ('.', '..') and not value.endswith((' ', '.'))
           and not re.search(r'[%/\\:?#\x00-\x1f\x7f\ud800-\udfff]', value))
    return value


def parse_url(url):
    """Return a canonical repository, optional ref and decoded repo-relative ZIP path."""
    _check(isinstance(url, str) and 0 < len(url) <= 2048 and url == url.strip()
           and not re.search(r'[\x00-\x1f\\#]', url))
    link = urlsplit(url)
    _check(link.scheme == 'https' and link.query in ('', 'download=true', 'download=1'))
    host = link.netloc.lower().removeprefix('www.')
    _check(host in ('modelscope.cn', 'huggingface.co'))
    parts = [_part(p) for p in link.path.removeprefix('/').removesuffix('/').split('/')]
    kind = parts.pop(0) if parts[0] in ('models', 'datasets') else ''
    if host == 'modelscope.cn':
        _check(kind)
        provider, base = 'modelscope', f'https://www.modelscope.cn/{kind}'
    else:
        kind = kind or 'models'
        provider, base = 'huggingface', 'https://huggingface.co' + ('/datasets' if kind == 'datasets' else '')
    _check(len(parts) >= 2 and all(re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', p) for p in parts[:2]))
    repo = '/'.join(parts[:2])
    suffix = parts[2:]
    revision = path = ''
    if suffix:
        _check(len(suffix) >= 2 and re.fullmatch(r'[\w.-]{1,128}', suffix[1]))
        revision = suffix[1]
        if re.fullmatch(r'[0-9a-fA-F]{40}', revision):
            revision = revision.lower()
        if suffix[0] == 'tree':
            _check(len(suffix) == 2)
        else:
            _check(suffix[0] in ('blob', 'resolve') and len(suffix) >= 3
                   and suffix[-1].casefold().endswith('.zip') and not link.path.endswith('/'))
            path = '/'.join(suffix[2:])
    return dict(source=f'{base}/{repo}', provider=provider, kind=kind, repo=repo,
                revision=revision, path=path)


def download_url(source, revision, path):
    """Build a stable public link from the resolved commit and a decoded ZIP filename."""
    _check(isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{40}', revision) and isinstance(path, str))
    url = f'{source}/resolve/{revision}/{quote(path, safe="/")}'
    parsed = parse_url(url)
    _check(parsed['source'] == source and parsed['path'] == path)
    return url
