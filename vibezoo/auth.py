"""One-time device approval and origin-bound, per-user agent credentials."""
import base64
import hashlib
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
import time

import requests


SITE = 'https://vibezoo.world'
SCOPES = ('submission', 'public', 'projects', 'build', 'community')


def check_site(site):
    if site != SITE and not re.fullmatch(r'https?://(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?', site):
        raise ValueError('Use https://vibezoo.world or a local test instance')


def _path(site):
    # Keep support for disposable localhost instances separate from production.
    name = 'agent' if site == SITE else 'local-' + hashlib.sha256(site.encode()).hexdigest()[:16]
    return Path.home() / '.vibezoo' / name


def _dpapi(raw, *, decrypt):
    """Windows Data Protection API, current user only, no dialog."""
    import ctypes as c
    from ctypes import wintypes as w

    class Blob(c.Structure):
        _fields_ = [('size', w.DWORD), ('data', c.c_void_p)]

    buffer = c.create_string_buffer(raw)
    src, dest = Blob(len(raw), c.addressof(buffer)), Blob()
    api = c.WinDLL('crypt32', use_last_error=True)
    protect = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not protect(c.byref(src), None, None, None, None, 1, c.byref(dest)):
        raise c.WinError(c.get_last_error())
    try:
        return c.string_at(dest.data, dest.size)
    finally:
        c.windll.kernel32.LocalFree(c.c_void_p(dest.data))


def _save(site, token):
    path = _path(site)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    raw = token.encode('ascii')
    if os.name == 'nt':
        raw = _dpapi(raw, decrypt=False)
    # A named temporary file is created with mode 0600 even with a permissive umask.
    temp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(raw)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _stored(site):
    path = _path(site)
    if not path.exists():
        return None
    if os.name != 'nt' and path.stat().st_mode & 0o077:
        raise ValueError('Agent credentials must be private. Run vibezoo login again.')
    raw = path.read_bytes()
    if os.name == 'nt':
        raw = _dpapi(raw, decrypt=True)
    return raw.decode('ascii')


def _bearer(token):
    if not isinstance(token, str) or not re.fullmatch('vza-[0-9a-f]{64}', token):
        raise ValueError('Invalid VIBEZOO_TOKEN. Run vibezoo login again.')
    return 'Bearer ' + token


def agent_authorization(site=SITE, token=None):
    """Resolve only an agent credential, even if a legacy phrase is set."""
    check_site(site)
    if token is None and site == SITE:
        token = os.environ.get('VIBEZOO_TOKEN')
    if token is None or token == '':
        token = _stored(site)
    if not token:
        raise ValueError('Run vibezoo login or set VIBEZOO_TOKEN')
    return _bearer(token)


def authorization(site, phrase=None, token=None):
    check_site(site)
    if token is not None and phrase is not None:
        raise ValueError('Use either a token or a task phrase')
    if token is None:
        phrase = phrase or os.environ.get('VIBEZOO_PHRASE')
        if phrase:
            return 'Scene ' + base64.b64encode(phrase.encode()).decode('ascii')
    return agent_authorization(site, token)


def api(site, method, path, *, auth=None, **kwargs):
    check_site(site)
    with requests.Session() as session:
        session.trust_env = False
        if auth:
            session.headers['Authorization'] = auth
        try:
            reply = session.request(method, site + path, timeout=(10, 60), allow_redirects=False, **kwargs)
        except requests.RequestException as exc:
            raise RuntimeError(f'{method} {path}: {type(exc).__name__}') from None
        if reply.is_redirect or not reply.ok:
            raise RuntimeError(f'{method} {path}: HTTP {reply.status_code}')
        try:
            return reply.json()
        except ValueError:
            raise RuntimeError(f'{method} {path}: invalid server response') from None


def login(*, name='VibeZoo SDK', scopes=None, site=SITE, notify=None):
    """Pair once. notify(url, code) may display the approval link in a custom UI."""
    scopes = ['submission'] if scopes is None else list(scopes)
    if not scopes or any(scope not in SCOPES for scope in scopes) or (
            'public' in scopes and 'submission' not in scopes):
        raise ValueError('Choose valid scopes. Include submission when requesting public.')
    start = api(site, 'POST', '/api/auth/agent/start', json=dict(name=name, scopes=scopes))
    url = start.get('verification_uri_complete') or start['verification_uri']
    if not url.startswith(site + '/') or any(ord(c) < 32 for c in url + start['user_code']):
        raise RuntimeError('Invalid authorization URL or code')
    deadline = time.monotonic() + min(start['expires_in'], 600)
    if notify:
        notify(url, start['user_code'])
    else:
        print(f"Approve VibeZoo access at {url} (code {start['user_code']})", file=sys.stderr, flush=True)
    interval = max(1, start['interval'])
    while time.monotonic() + interval <= deadline:
        time.sleep(interval)
        result = api(site, 'POST', '/api/auth/agent/poll', json={'device_code': start['device_code']})
        status = result['status']
        if status == 'approved':
            token = result['access_token']
            _bearer(token)
            _save(site, token)
            return {k: result[k] for k in ('status', 'id', 'scopes', 'expires') if k in result}
        if status not in ('pending', 'slow_down'):
            raise RuntimeError('Device authorization denied or expired')
        interval = max(interval + (5 if status == 'slow_down' else 0), result.get('interval', 1))
    raise RuntimeError('Device authorization expired')


def logout(*, site=SITE, token=None):
    """Revoke the selected agent token. Never revoke another local login."""
    check_site(site)
    selected = token or (os.environ.get('VIBEZOO_TOKEN') if site == SITE else None) or _stored(site)
    if not selected:
        return {'revoked': False}
    result = api(site, 'POST', '/api/auth/agent/logout', auth=_bearer(selected), json={})
    if result.get('revoked') and _stored(site) == selected:
        _path(site).unlink(missing_ok=True)
    return result
