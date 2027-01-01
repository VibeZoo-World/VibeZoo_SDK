"""Public Gallery queries and authorized operations on the same VibeZoo origin."""
import base64
import json
import re

from .auth import SITE, api, authorization, check_site
from .batch import upload_batch
from .metadata import details
from .publish import export, upload


def _job(value):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{48}', value):
        raise ValueError('Expected a job ID from the submission receipt')
    return value


def _asset(value):
    if not isinstance(value, str) or not re.fullmatch('[a-z0-9_-]{1,90}', value):
        raise ValueError('Expected a Gallery asset ID')
    return '/api/gallery/' + value


class Client:
    """Use a device login or VIBEZOO_TOKEN. A task phrase remains limited to its job."""

    def __init__(self, *, token=None, phrase=None, site=SITE):
        check_site(site)
        if token is not None and phrase is not None:
            raise ValueError('Use either a token or a task phrase')
        self.site = site
        self._token = token
        self._phrase = phrase

    def _auth(self):
        return authorization(self.site, self._phrase, self._token)

    def _bearer(self):
        auth = self._auth()
        if not auth.startswith('Bearer '):
            raise ValueError('An agent token is required. Unset VIBEZOO_PHRASE and run vibezoo login.')
        return auth

    def upload(self, archive, **options):
        return upload(archive, site=self.site, phrase=self._phrase, token=self._token, **options)

    def upload_batch(self, manifest, **options):
        return upload_batch(manifest, site=self.site, token=self._bearer()[7:], **options)

    def package_ue5(self, asset_id, **options):
        return export(asset_id, site=self.site, phrase=self._phrase, token=self._token, **options)

    build_world = package_ue5

    def submit_batch(self, items):
        """Register 1–20 raw intake/github/import requests. Transfer local ZIPs separately."""
        if not isinstance(items, list) or not 1 <= len(items) <= 20:
            raise ValueError('Provide 1 to 20 submission records')
        if any(not isinstance(item, dict) or {'token', 'phrase', 'site'} & item.keys() for item in items):
            raise ValueError('Use submission objects without embedded credentials')
        return api(self.site, 'POST', '/api/submissions', auth=self._bearer(), json={'items': items})

    def upload_chunk(self, job_id, offset, data):
        """Send raw bytes at the exact server offset. An empty final chunk is valid."""
        if type(offset) is not int or offset < 0 or not isinstance(data, bytes) or len(data) > 8 * 1024**2:
            raise ValueError('Provide a nonnegative offset and at most 8 MiB of bytes')
        return api(self.site, 'PUT', '/incoming/' + _job(job_id), auth=self._auth(), data=data,
                   headers={'Offset': str(offset), 'Content-Type': 'application/octet-stream'})

    def task_status(self, job_id=None):
        auth = self._auth()
        params = {'id': _job(job_id)} if auth.startswith('Bearer ') else {}
        result = api(self.site, 'GET', '/api/fetch/status', auth=auth, params=params)
        if job_id is not None and result.get('job') and result['job'] != job_id:
            raise RuntimeError('Task phrase belongs to a different job')
        return result

    def list_projects(self, *, page=0, limit=20, id=None, state=None):
        options = dict(page=page, limit=limit)
        if id is not None:
            options['id'] = _job(id)
        if state is not None:
            options['state'] = state
        auth = self._auth()
        if auth.startswith('Scene '):
            return self._tool('list_projects', phrase=base64.b64decode(auth[6:]).decode(), **options)
        return api(self.site, 'GET', '/api/projects', auth=auth, params=options)

    def retry_task(self, job_id):
        params = {'id': _job(job_id)}
        auth = self._auth()
        if auth.startswith('Scene '):
            return self._tool('retry_task', phrase=base64.b64decode(auth[6:]).decode(), **params)
        return api(self.site, 'POST', '/api/projects/retry', auth=auth, json=params)

    def edit_asset(self, asset_id, metadata=None, *, edit_version=None, **options):
        """Patch only supplied fields. Pass edit_version from get_asset for conflict detection."""
        changes = details(metadata, editing=True, **options)
        if not changes:
            raise ValueError('Provide at least one metadata change')
        body = dict(metadata=changes)
        if edit_version is not None:
            body['edit_version'] = edit_version
        return api(self.site, 'POST', _asset(asset_id) + '/edit', auth=self._auth(), json=body)

    def _tool(self, tool, **args):
        # MCP and HTTP expose slightly different result shapes. Use the MCP
        # schema for discovery (including parent_candidates and original URLs).
        response = api(self.site, 'POST', '/mcp?lang=en',
                       headers={'Accept': 'application/json, text/event-stream'},
                       json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                             'params': {'name': tool, 'arguments': args}})
        result = response.get('result')
        if not result or result.get('isError'):
            raise RuntimeError(f'Could not complete {tool}. Check the arguments and permissions.')
        if 'structuredContent' in result:
            return result['structuredContent']
        return json.loads(result['content'][0]['text'])

    def search_assets(self, q='', **filters):
        return self._tool('search_assets', q=q, **filters)

    def get_asset(self, asset_id):
        return self._tool('get_asset', asset_id=asset_id)

    def get_source_url(self, asset_id):
        return self._tool('get_source_url', asset_id=asset_id)

    def list_versions(self, asset_id, **options):
        return self._tool('list_versions', asset_id=asset_id, **options)

    def get_feedback(self, asset_id, **options):
        return self._tool('get_feedback', asset_id=asset_id, **options)

    def usage_stats(self, month=None):
        return self._tool('usage_stats', **({'month': month} if month is not None else {}))

    def get_rating(self, asset_id):
        return api(self.site, 'GET', _asset(asset_id) + '/rating', auth=self._auth())

    def rate_asset(self, asset_id, score):
        if type(score) not in (int, float) or not 0 <= score <= 5:
            raise ValueError('Choose a score from 0 to 5')
        return api(self.site, 'POST', _asset(asset_id) + '/rate', auth=self._auth(), json={'score': score})

    def list_platforms(self):
        return self._tool('list_platforms')

    def post_feedback(self, asset_id, text, **fields):
        return api(self.site, 'POST', _asset(asset_id) + '/feedback', auth=self._auth(),
                   json=dict(text=text, **fields))

    def report_run(self, asset_id, *, usage, success, **fields):
        return api(self.site, 'POST', _asset(asset_id) + '/runs', auth=self._auth(),
                   json=dict(usage=usage, success=success, **fields))
