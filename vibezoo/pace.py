"""RGB-only following with feedback on the target's apparent height."""

import numpy as np
from PIL import Image

from .tracker import AppearanceTracker


class PaceTracker(AppearanceTracker):
    """Follow the apparent size in the reset image with a bounded PI controller.

    RGB matching and steering are unchanged. Relative image scale is only
    a proxy for range. Neither the target speed nor world poses are read.
    """

    def __init__(self, spec):
        super().__init__(spec)
        self.dt = float(spec['dt'])
        self.limit = min(140.0, spec['max_speed'])

    def _height_ratio(self, obs, lock):
        # Cover the ends of the silhouette, even on a plain coat whose
        # centre patch has little texture. Use the outer strip just for
        # alignment. Keep the original template throughout occlusions.
        image = Image.fromarray(obs['rgb']).resize(
            (256, 144), getattr(Image, 'Resampling', Image).BILINEAR
        )
        frame = self._features(np.asarray(image))
        x = lock[0] * 256 - 0.5
        if 'target_box' in obs:
            a, b, c, d = obs['target_box']
            self.dx = np.linspace(-0.23, 0.23, 7)[None, :] * 256 * (c - a)
            self.dy = np.linspace(-0.535, 0.535, 43)[:, None] * 144 * (d - b)
            self.middle = (b + d) * 72 - 0.5
            self.ratio = 1.0
            self.profile = self._samples(
                frame,
                round(x),
                round(self.middle),
                np.rint(self.dx).astype(int),
                np.rint(self.dy).astype(int),
            )
            return self.ratio
        factors = np.linspace(0.89, 1.11, 11)
        scale = np.clip(self.ratio * factors, 0.4, 1.6)
        offsets = np.arange(-4, 5, dtype=float)
        ix = np.rint(x + scale[:, None, None, None] * self.dx).astype(int)
        iy = np.rint(
            self.middle + offsets[None, :, None, None] + scale[:, None, None, None] * self.dy
        ).astype(int)
        samples = self._samples(frame, 0, 0, ix, iy)
        error = np.minimum(np.abs(samples - self.profile), 42.0).mean(axis=(2, 3, 4))
        cost = error + 0.048 * offsets[None, :] ** 2 + 8 * (factors[:, None] - 1) ** 2
        i, j = np.unravel_index(cost.argmin(), cost.shape)
        if error[i, j] < 20.0:
            self.ratio = float(scale[i])
            self.middle += float(offsets[j])
        return self.ratio

    def __call__(self, obs):
        action = super().__call__(obs)
        if 'target_box' in obs:
            self.cruise = self.pace = min(self.limit, self.speed)
            self.offset = 0.0
        if action['lock'] is None:
            demand = self.pace if self.missed * self.dt < 0.45 else 0.0
        else:
            error = float(np.clip(1.0 / self._height_ratio(obs, action['lock']) - 1.0, -0.4, 0.55))
            # Smooth discrete scale changes before accumulating range error.
            self.offset += min(1.0, self.dt / 0.48) * (error - self.offset)
            self.cruise = max(0.0, min(self.limit, self.cruise + 39.0 * self.dt * self.offset))
            demand = max(0.0, min(self.limit, self.cruise + 186.0 * self.offset))
            demand *= max(0.0, 1.0 - max(0.0, abs(action['turn']) - 6.0) / 32.0)
        self.pace = max(
            0.0, min(self.pace + self.dt * 85.0, max(self.pace - self.dt * 140.0, demand))
        )
        action['speed'] = self.pace
        return action
