"""Small-scale geometry for Tide Market, drawn in metres, with Y up."""

from __future__ import annotations

from itertools import pairwise
from math import cos, sin, pi, tau

from .academy_mesh import unit
from .market_materials import TRADERS


def front(m, mat, center, width, height, *, tone=1.0, crop=(0, 0, 1, 1)):
    """An upright sign facing positive Z. Map one rectangle of the texture."""
    x, y, z = center
    w, h = width / 2, height / 2
    u0, v0, u1, v1 = crop
    m.face(
        mat,
        [(x - w, y - h, z), (x + w, y - h, z), (x + w, y + h, z), (x - w, y + h, z)],
        uv=[(u0, v1), (u1, v1), (u1, v0), (u0, v0)],
        tone=tone,
    )


def dial(m, x, y, z, r):
    """A correctly mapped clock face, viewed from the main aisle."""
    for i in range(48):
        a, b = tau * i / 48, tau * (i + 1) / 48
        points = [(0, 0), (cos(a), sin(a)), (cos(b), sin(b))]
        m.face(
            'clock',
            [(x + r * u, y + r * v, z) for u, v in points],
            uv=[(0.5 + 0.5 * u, 0.5 - 0.5 * v) for u, v in points],
        )


def turn(m, mat, center, profile, n=10, *, tone=1.0, depth=1.0, cap=True, flute=0.0):
    """Turn a profile of (height, radius) pairs. Bands have smooth normals."""
    x, y, z = center
    bands = []
    for i, (h, r) in enumerate(profile):
        h0, r0 = profile[max(0, i - 1)]
        h1, r1 = profile[min(i + 1, len(profile) - 1)]
        rise = h1 - h0
        if rise <= 0 or r <= 0:
            raise ValueError('Lathe profile should go from bottom to top')
        band = []
        for j in range(n):
            a = j * tau / n
            cosa, sina = cos(a), sin(a)
            rad = r * (1 + flute * (2 * (j % 2) - 1))
            p = x + rad * cosa, y + h, z + rad * depth * sina
            normal = unit((cosa * rise, r0 - r1, sina * rise / depth))
            shade = min(
                1.0, tone * (0.63 + 0.41 * (h - profile[0][0]) / (profile[-1][0] - profile[0][0]))
            )
            band.append((p, normal, (shade, shade, shade)))
        bands.append(band)
    for lo, hi in pairwise(bands):
        for i in range(n):
            j = (i + 1) % n
            points, normals, tints = zip(lo[i], hi[i], hi[j], lo[j], strict=True)
            m.face(mat, points, normals=normals, colors=tints)
    if cap:
        for i in range(n):
            j = (i + 1) % n
            m.face(mat, [(x, y + profile[-1][0], z), bands[-1][j][0], bands[-1][i][0]], tone=tone)
            m.face(mat, [(x, y + profile[0][0], z), bands[0][i][0], bands[0][j][0]], tone=tone * 0.55)


def leaf(m, mat, base, angle, length, rise, width, tone=1.0):
    """Crease a blade along its midrib, and bend the tip outwards."""
    x, y, z = base
    s, c = sin(angle), cos(angle)
    mid = (x + c * length * 0.44, y + rise * 0.78, z + s * length * 0.44)
    end = (x + c * length, y + rise, z + s * length)
    for f in (-1, 1):
        edge = (mid[0] - s * width * f, mid[1] - width * 0.43, mid[2] + c * width * f)
        m.face(mat, [base, mid, edge], tone=tone * 0.82)
        m.face(mat, [mid, end, edge], tone=tone)


def planter(m, rng, key, x, z, h=0.69):
    with m.frame(key, (x, 0, z)):
        turn(
            m, 'pot', (0, 0, 0), [(0.015, 0.22), (h * 0.82, 0.315), (h * 0.86, 0.354), (h, 0.35)], 16
        )
        for y in (h * 0.65, h * 0.79):
            m.rod('cream', (0, y, 0), (0, y + 0.025, 0), 0.32, sides=16, caps=False)
        m.rod('soil', (0, h, 0), (0, h + 0.02, 0), 0.31, sides=14)
        for i in range(21):
            a = i * 2.4
            k = rng.uniform(0.45, 1.14)
            leaf(
                m,
                rng.choice(('dark_leaf', 'green', 'lettuce')),
                (0, h, 0),
                a,
                length=0.68 / k * 0.54,
                rise=0.97 * k,
                width=0.06 + 0.045 * rng.random(),
            )
        m.proxy(key, 'pot', (0, h * 0.65, 0), (0.77, h * 1.3, 0.77))


def _produce(m, rng, kind, x, y, z, r):
    shade = rng.uniform(0.85, 1.0)
    if kind == 'herbs':
        m.rod('pot', (x, y, z), (x, y + 0.125, z), r * 0.71, tip=r, sides=8, tone=shade)
        for i in range(8):
            leaf(
                m,
                rng.choice(('green', 'lettuce', 'dark_leaf')),
                (x, y + 0.11, z),
                i * 2.4,
                rng.uniform(0.06, 0.155),
                rng.uniform(0.09, 0.26),
                0.034,
            )
        return
    if kind == 'tea':
        top = y + r * 2.7
        m.rod(rng.choice(('tea', 'navy', 'coral')), (x, y, z), (x, top, z), r, sides=10, tone=shade)
        for level, mat in ((y + r * 0.33, 'gold'), (y + r * 1.35, 'cream'), (top, 'gold')):
            m.rod(
                mat,
                (x, level, z),
                (x, level + r * (0.48 if mat == 'cream' else 0.19), z),
                r * 1.04,
                sides=10,
                caps=level == top,
            )
        return
    if kind == 'flowers':
        m.rod('metal', (x, y, z), (x, y + 0.175, z), r * 0.62, tip=r, sides=9, tone=shade)
        petals = rng.choice(('poppy', 'lilac', 'butter', 'cream'))
        for j in range(7):
            a = 2.4 * j
            cx, cy, cz = x + 0.096 * cos(a), y + rng.uniform(0.32, 0.52), z + 0.096 * sin(a)
            m.rod('green', (x, y + 0.163, z), (cx, cy, cz), 0.004, sides=3, caps=False)
            leaf(m, 'green', (x, y + 0.19, z), a, 0.11, 0.16, 0.025)
            for l in range(5):
                leaf(m, petals, (cx, cy, cz), a + l * tau / 5, 0.059, 0.022, 0.021, shade)
            m.rod('gold', (cx, cy, cz), (cx, cy + 0.027, cz), 0.018, sides=5)
        return
    if kind == 'bakery':
        with m.frame(None, (x, y, z), rng.uniform(-0.1, 0.1)):
            turn(
                m,
                'bread',
                (0, 0, 0),
                [(0.001, r * 0.5), (r * 0.65, r), (r * 1.33, r * 0.78), (r * 1.56, r * 0.37)],
                9,
                depth=1.57,
                tone=shade,
            )
            for d in (-0.49, 0, 0.49):
                m.rod(
                    'crust',
                    (-r * 0.41, r * 1.47, (d + 0.11) * r),
                    (r * 0.41, r * 1.47, (d - 0.11) * r),
                    0.012,
                    sides=4,
                    caps=False,
                )
        return
    color = {
        'apples': ('apple', 'blush'),
        'citrus': ('citrus', 'lemon'),
        'melons': ('watermelon', 'green'),
        'pears': ('pear', 'pear'),
    }[kind][rng.random() < 0.17]
    tall = kind == 'pears'
    h = r * (2.87 if tall else 1.96)
    profile = [(0.025, 0.43), (0.23, 0.94), (0.49, 1), (0.84, 0.56 if tall else 0.78), (0.98, 0.3)]
    n = 10 if kind == 'melons' else 7
    turn(m, color, (x, y, z), [(h * a, r * b) for a, b in profile], n, tone=shade)
    if kind == 'melons':
        for j in range(5):
            a = tau * j / 5
            tmp = [
                (x + r * b * cos(a) * 1.036, y + h * l, z + r * b * sin(a) * 1.036)
                for l, b in profile
            ]
            for p, q in pairwise(tmp):
                m.rod('stripe', p, q, r * 0.044, sides=3, caps=False)
    if kind != 'melons' and rng.random() < 0.58:
        m.rod(
            'cedar', (x, y + h * 0.95, z), (x + 0.012, y + h + 0.032, z), 0.005, sides=4, caps=False
        )
        leaf(m, 'dark_leaf', (x, y + h, z), rng.random() * tau, 0.067, 0.021, 0.021)


def crate(m, rng, kind, x, y, z):
    """Open slatted trays. The first course sits on the tray, with a staggered crown."""
    w, d = 0.878, 0.631
    with m.frame(None, (x, y, z)):
        m.box('shade', (0, 0.021, 0), (w, 0.042, d))
        for side in (-1, 1):
            for offset in (0.069, 0.155):
                m.box('wood', (0, offset, side * d / 2), (w, 0.068, 0.028))
                m.box('wood', (side * w / 2, offset, 0), (0.028, 0.068, d))
            for front_side in (-1, 1):
                m.box('honey', (side * w / 2, 0.105, front_side * d / 2), (0.055, 0.207, 0.051))
        cols, rows = dict(melons=(3, 2), bakery=(4, 2), flowers=(3, 2), herbs=(4, 3)).get(
            kind, (5, 3)
        )
        r = min((w - 0.05) / cols, (d - 0.06) / rows) * 0.48
        for a in range(cols):
            for b in range(rows):
                px = (a - (cols - 1) / 2) * (w - 0.065) / cols
                pz = (b - (rows - 1) / 2) * (d - 0.068) / rows
                _produce(m, rng, kind, px, 0.042, pz, r * rng.uniform(0.93, 1.03))
        if kind in ('citrus', 'apples', 'pears'):
            for a in range(cols - 1):
                for b in range(rows - 1):
                    px = (a - (cols - 2) / 2) * (w - 0.065) / cols
                    pz = (b - (rows - 2) / 2) * (d - 0.068) / rows
                    _produce(
                        m,
                        rng,
                        kind,
                        px,
                        0.042 + 1.31 * r * (1.53 if kind == 'pears' else 1),
                        pz,
                        r * 0.97,
                    )


def scale(m, x, y, z, paint):
    """A counter scale with dial, stem, lip and shallow weighing bowl."""
    with m.frame(None, (x, y, z)):
        m.box('ink', (0, 0.026, 0), (0.426, 0.052, 0.40))
        m.box(paint, (0, 0.114, 0), (0.38, 0.164, 0.35))
        m.rod('metal', (0, 0.247, -0.082), (0, 0.247, 0.154), 0.209, sides=22)
        m.rod('cream', (0, 0.247, 0.154), (0, 0.247, 0.168), 0.183, sides=22)
        for i in range(13):
            a = (i - 6) * pi / 9
            m.rod(
                'ink',
                (0.125 * sin(a), 0.247 + 0.125 * cos(a), 0.168),
                (0.155 * sin(a), 0.247 + 0.155 * cos(a), 0.168),
                0.006,
                sides=4,
            )
        m.rod('coral', (0, 0.247, 0.171), (0.044, 0.371, 0.171), 0.011, tip=0.004, sides=6)
        m.rod('gold', (0, 0.41, -0.01), (0, 0.5, -0.01), 0.047, sides=8)
        turn(m, 'metal', (0, 0.49, -0.01), [(0, 0.096), (0.065, 0.243), (0.078, 0.25)], 16)


def awning(m, kind, width):
    """Sloping striped canvas with a scalloped valance and a timber fascia."""
    # A spline sampled in the support direction, with the lower portion
    # nearly vertical. The fabric surfaces are double-sided.
    rim = [(-1.46, 3.37), (-0.6, 3.18), (0.28, 2.916), (1.10, 2.72), (1.67, 2.59), (1.71, 2.37)]
    count = 15
    for i in range(count):
        left = width * (i / count - 0.5)
        right = width * ((i + 1) / count - 0.5)
        mat = 'awning_' + kind if i % 2 == 0 else 'canvas'
        for (z, y), (z2, y2) in pairwise(rim):
            m.face(mat, [(left, y, z), (left, y2, z2), (right, y2, z2), (right, y, z)])
        r = (right - left) / 2
        for j in range(6):
            a, b = pi * j / 6, pi * (j + 1) / 6
            m.face(
                mat,
                [
                    (left + r, 2.37, 1.71),
                    (left + r + r * cos(b), 2.37 - r * 0.52 * sin(b), 1.71),
                    (left + r + r * cos(a), 2.37 - r * 0.52 * sin(a), 1.71),
                ],
            )
    for z, y in [rim[0], rim[-2]]:
        m.rod('iron', (-width / 2 - 0.07, y - 0.065, z), (width / 2 + 0.07, y - 0.065, z), 0.041)
    m.box('cedar', (0, 2.515, 1.735), (1.8, 0.49, 0.07))
    front(m, 'board_' + kind, (0, 2.515, 1.775), 1.755, 0.454)


def stall(m, rng, key, kind, center, yaw, width):
    """A walk-around stall. The collision proxy includes both counter ends."""
    depth = 2.77
    with m.frame(key, center, yaw):
        m.proxy(key, 'wood', (0, 1.04, 0), (width + 0.08, 2.08, depth + 0.1))
        for s in (-1, 1):
            x = s * (width / 2 - 0.085)
            m.box('iron', (x, 1.34, 1.23), (0.098, 2.68, 0.098))
            m.box('gold', (x, 1.63, 1.23), (0.134, 0.087, 0.134))
            m.box('iron', (x, 1.67, -1.25), (0.12, 3.34, 0.12))
            m.rod('cedar', (x, 3.3, -1.395), (x, 2.53, 1.61), 0.053, sides=6)
            for j in range(3):
                m.box('wood', (x, 0.255 + j * 0.233, 0.048), (0.11, 0.198, 2.6), tone=0.78)
            m.box('marble', (x, 0.88, 0.048), (0.188, 0.101, 2.64))
        # Shelving and the enclosed lower counter. Keep distinct material
        # borders visible even from the back of the stand.
        m.box('jade', (0, 1.295, -1.30), (width - 0.075, 2.59, 0.13))
        m.box('cedar', (0, 2.705, -1.30), (width, 0.24, 0.18))
        for h in (0.72, 1.27, 1.806, 2.322):
            m.box('wood', (0, h, -1.026), (width - 0.14, 0.065, 0.473))
            m.box('gold', (0, h, -0.782), (width - 0.12, 0.025, 0.02))
        for shelf in range(3):
            for i in range(9):
                x = (i - 4) * 0.432
                mat = rng.choice(('pot', 'tea', 'navy', 'cream', 'honey'))
                y = 0.753 + shelf * 0.54
                h = rng.uniform(0.205, 0.368)
                if (i + shelf) % 4 == 0:
                    m.box(
                        'wood',
                        (x, y + 0.14, -1.04),
                        (0.372, 0.28, 0.276),
                        tone=rng.uniform(0.67, 0.90),
                    )
                    front(m, 'seal', (x, y + 0.153, -0.899), 0.158, 0.106)
                else:
                    m.rod(mat, (x, y, -1.04), (x, y + h, -1.04), 0.120, sides=9)
                    m.rod('gold', (x, y + h, -1.04), (x, y + h + 0.036, -1.04), 0.128, sides=9)
                    front(m, 'seal', (x, y + h * 0.52, -0.917), 0.144, 0.096)
        m.box('shade', (0, 0.405, 0.862), (width - 0.13, 0.818, 0.945))
        m.box('wood', (0, 0.417, 1.312), (width - 0.08, 0.747, 0.093))
        for i in range(7):
            x = (i - 3) * (width - 0.20) / 7
            w = (width - 0.20) / 7 - 0.065
            m.box('cedar', (x, 0.422, 1.36), (w, 0.57, 0.032))
            m.box('wood', (x, 0.43, 1.378), (w - 0.071, 0.471, 0.012), tone=rng.uniform(0.68, 0.96))
        m.box('iron', (0, 0.1, 1.34), (width, 0.12, 0.086))
        m.box('gold', (0, 0.791, 1.364), (width, 0.033, 0.045))
        m.box('marble', (0, 0.871, 0.9), (width, 0.127, 1.022))
        m.box('wood', (0, 0.944, 0.886), (width + 0.014, 0.04, 1.09))
        for i in range(3):
            a = -1.47 + 0.982 * i
            crate(m, rng, kind, a, 0.965, 0.926)
            m.box('ink', (a, 1.074, 1.266), (0.289, 0.147, 0.023))
            row = tuple(TRADERS).index(kind)
            front(
                m,
                'tickets',
                (a, 1.074, 1.282),
                0.287,
                0.145,
                crop=((i + 0.012) / 3, (row + 0.023) / 8, (i + 0.988) / 3, (row + 0.977) / 8),
            )
        scale(m, 1.484, 0.966, 0.82, 'navy' if kind in ('citrus', 'pears', 'herbs') else 'coral')
        awning(m, kind, width + 0.088)
        with m.frame(None, (0, 0, 0), pi):
            m.box('cedar', (0, 1.635, 1.386), (2.17, 0.612, 0.069))
            front(m, 'board_' + kind, (0, 1.635, 1.425), 2.112, 0.561)
            for x in (-1.71, 1.71):
                m.rod('gold', (x, 1.20, 1.374), (x, 2.1, 1.374), 0.016, sides=6)
        # The perpendicular marquee faces shoppers approaching either way.
        with m.frame(None, (-0.13 * width, 0, 2.16), pi / 2):
            m.rod('iron', (0.98, 3.56, 0), (-0.69, 3.56, 0), 0.034)
            m.rod('iron', (0.94, 2.595, 0), (0.94, 3.56, 0), 0.042)
            for dx in (-0.436, 0.436):
                m.rod('gold', (dx, 3.30, 0), (dx, 3.56, 0), 0.016, sides=6)
            m.box('gold', (0, 3.08, 0), (1.34, 0.421, 0.073))
            for a in (0, pi):
                with m.frame(None, (0, 0, 0), a):
                    front(m, 'board_' + kind, (0, 3.08, 0.041), 1.314, 0.394)


def cart(m, rng, key, center, yaw):
    """Delivery trolley with paired wire wheels and stacked slatted boxes."""
    with m.frame(key, center, yaw):
        m.proxy(key, 'wood', (0, 0.55, 0), (1.18, 1.13, 2.04))
        m.box('iron', (0, 0.392, 0), (0.91, 0.105, 1.728))
        for side in (-1, 1):
            m.rod('iron', (side * 0.401, 0.412, 0.773), (side * 0.401, 1.072, 0.93), 0.031)
            for z in (-0.582, 0.582):
                with m.frame(None, (side * 0.465, 0.186, z), pi / 2):
                    m.ring('ink', (0, 0, 0), 0.157, 0.028, sides=12)
                    for j in range(4):
                        a = j * pi / 4
                        m.rod(
                            'metal',
                            (-0.156 * cos(a), -0.156 * sin(a), 0),
                            (0.156 * cos(a), 0.156 * sin(a), 0),
                            0.01,
                            sides=4,
                            caps=False,
                        )
                    m.rod('gold', (0, 0, -0.062), (0, 0, 0.059), 0.045)
        m.rod('iron', (-0.41, 1.072, 0.93), (0.41, 1.072, 0.93), 0.034)
        for i in (-1, 1):
            for j in range(2 if i == -1 else 1):
                base = 0.447 + j * 0.38
                m.box('cedar', (0, base + 0.179, i * 0.39), (0.73, 0.356, 0.624))
                for y in (0.056, 0.18, 0.308):
                    m.box('wood', (0, base + y, i * 0.39), (0.766, 0.099, 0.681))
                for x in (-0.332, 0.332):
                    for s in (-1, 1):
                        m.box('honey', (x, base + 0.18, i * 0.39 + s * 0.335), (0.075, 0.38, 0.046))
                with m.frame(None, (0, base + 0.179, i * (0.39 + 0.345)), pi if i < 0 else 0):
                    front(m, 'seal', (0, 0, 0), 0.245, 0.158)
