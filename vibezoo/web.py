"""Trusted Web scene adapter. Only files in the selected project are served."""
import base64
from io import BytesIO
import mimetypes
from urllib.parse import unquote, urlsplit

import numpy as np
from PIL import Image

from .env import local


class Web:
    def __init__(self, root, cfg, spec):
        if spec['clock'] != 'fixed':
            raise ValueError('Web bridge requires fixed stepping')
        from playwright.sync_api import sync_playwright
        self.spec = spec
        self.root = root
        self.manager = sync_playwright().start()
        self.browser = None
        try:
            self.browser = self.manager.chromium.launch(headless=True, chromium_sandbox=True,
                                                       args=['--enable-unsafe-swiftshader'])
            context = self.browser.new_context(service_workers='block', accept_downloads=False)
            context.route('**/*', self.serve)
            self.page = context.new_page()
            self.page.set_default_timeout(15000)
            self.page.goto('https://scene.invalid/' + cfg['entry'])
            self.page.wait_for_function('() => window.vibezoo && !!window.vibezoo.step')
        except BaseException:
            self.close()
            raise

    def serve(self, route):
        u = urlsplit(route.request.url)
        if u.scheme != 'https' or u.netloc != 'scene.invalid' or route.request.method != 'GET':
            return route.abort()
        name = unquote(u.path[1:])
        if any(x.startswith('.') for x in name.split('/')) or '\\' in name:
            return route.abort()
        try:
            source = local(self.root, name)
        except ValueError:
            return route.abort()
        mime = 'text/javascript' if name.endswith(('.js','.mjs')) else mimetypes.guess_type(name)[0]
        return route.fulfill(path=source, content_type=mime or 'application/octet-stream',
                             headers={'Content-Security-Policy': "default-src 'self' blob: data:; connect-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'"})

    def call(self, cmd, args):
        data = self.page.evaluate("""async ([method, args]) => {
            const bridge = window.vibezoo
            const result = await bridge[method](...args) || await bridge.observe()
            const png = result.image || document.querySelector('canvas').toDataURL('image/png')
            return {...result, image: png.split(',').pop()}
        }""", [cmd, args])
        with Image.open(BytesIO(base64.b64decode(data.pop('image')))) as image:
            frame = np.asarray(image.convert('RGB'))
        return frame, data

    def reset(self, seed, options):
        return self.call('reset', [seed, {**options, **self.spec}])

    def step(self, action):
        return self.call('step', [action])

    def close(self):
        try:
            if self.browser:
                self.browser.close()
        finally:
            self.manager.stop()
