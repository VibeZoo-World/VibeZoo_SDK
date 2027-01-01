"""Line-delimited JSON-RPC over stdio, with authentication kept outside tool calls."""
import json
import re
import sys

import requests

from .auth import SITE, agent_authorization


_PRIVATE = re.compile(r'vz[ad]-[a-f0-9]{64}', re.I)
_CREDENTIALS = {'authorization', 'cookie', 'headers', 'phrase', 'token', 'access_token', 'device_code'}


def _error(ident, code, message):
    return {'jsonrpc': '2.0', 'id': ident, 'error': {'code': code, 'message': message}}


def _forward(session, line):
    try:
        request = json.loads(line)
    except (ValueError, RecursionError):
        return _error(None, -32700, 'Parse error')
    if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
        return _error(None, -32600, 'Invalid Request')
    ident = request.get('id')
    notify = 'id' not in request
    params = request.get('params', {})
    args = params.get('arguments', {}) if isinstance(params, dict) else {}
    # The URL in import_github/import_archive arguments is project data.
    # Transport destinations and auth are never taken from the request.
    if (any(isinstance(obj, dict) and _CREDENTIALS.intersection(k.lower() for k in obj)
            for obj in (request, params, args)) or {'url', 'site'} & request.keys()
            or _PRIVATE.search(json.dumps(request))):
        return None if notify else _error(ident, -32602, 'Use the configured device login')
    try:
        auth = agent_authorization()
    except (ValueError, OSError):
        return None if notify else _error(ident, -32001, 'Run vibezoo login first')
    try:
        response = session.post(SITE + '/mcp', headers={'Authorization': auth,
                                'Accept': 'application/json, text/event-stream'},
                                json=request, timeout=(10, 150), allow_redirects=False)
        if notify:
            return None
        if response.is_redirect or not response.ok:
            return _error(ident, -32000, f'VibeZoo HTTP {response.status_code}')
        data = response.json()
        if isinstance(data, dict) and data.get('jsonrpc') == '2.0' and data.get('id') == ident:
            return data
    except (requests.RequestException, ValueError, RecursionError):
        pass
    return None if notify else _error(ident, -32000, 'VibeZoo did not confirm the request')


def serve():
    """Run until the MCP host closes stdin. Stdout contains JSON-RPC responses only."""
    with requests.Session() as session:
        session.trust_env = False
        for line in getattr(sys.stdin, 'buffer', sys.stdin):
            if not line.strip():
                continue
            reply = _forward(session, line)
            if reply is not None:
                text = json.dumps(reply, ensure_ascii=True, separators=(',', ':'))
                print(_PRIVATE.sub('[redacted]', text), flush=True)
    return 0
