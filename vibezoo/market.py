"""A covered produce market for first-person observation and repeatable navigation."""

from __future__ import annotations

import hashlib
from math import pi, cos, sin, tau
import random

from .academy_materials import courtyard_ao
from .academy_mesh import Model
from .market_materials import PRICES, TRADERS, palette
from .market_props import cart, dial, front, planter, stall, turn

ORIGIN = 'Original procedural market hall, VibeZoo SDK'
SOUTH, NORTH = 4.0, -24.0
HALF = 9.65
PIER = 5.61


def floor(m):
    with m.frame('Terrazzo and mosaic'):
        m.box('paving', (0, -0.126, -10), (19.56, 0.252, 28.32))
        m.proxy('market-paving', 'paving', (0, -0.126, -10), (19.56, 0.252, 28.32), False)
        for i, c in enumerate((1.28, 1.474, 5.727, 8.2)):
            for s in (-1, 1):
                m.box('tile' if i != 1 else 'cream', (s * c, 0.001, -10), (0.091, 0.004, 27.95))
        for z in (1.8, -8.82, -11.21, -21.83):
            m.box('tile', (0, 0.003, z), (18.66, 0.006, 0.114))
        for s in (-1, 1):
            for k in range(87):
                with m.frame(None, (s * 1.382, 0.005, 3.81 - k * 0.32), pi / 4):
                    m.box('clay', (0, 0, 0), (0.083, 0.006, 0.083))
        # Circular floor compass in the central crossing.
        for i in range(32):
            a, b = i * tau / 32, (i + 1) * tau / 32
            pts = [
                (r * cos(t), 0.009, -10 + r * sin(t))
                for t, r in [(a, 1.11), (a, 0.949), (b, 0.949), (b, 1.11)]
            ]
            m.face('ink' if i % 2 == 0 else 'tile', pts)
        for i in range(8):
            a = i * pi / 4
            tip = 0.9 if i % 2 == 0 else 0.645
            for s in (-1, 1):
                pts = [
                    (0, 0.011, -10),
                    (tip * cos(a), 0.011, -10 + tip * sin(a)),
                    (0.249 * cos(a + s * pi / 8), 0.011, -10 + 0.249 * sin(a + s * pi / 8)),
                ]
                m.face('clay' if s < 0 else 'gold', pts if s < 0 else pts[::-1])


def _arch_window(m, width, sill, high, z):
    """Iron fanlight and transoms on the inside face of a wall."""
    r = width / 2
    spring = high - r
    m.box('iron', (0, (sill + spring) / 2, z), (width + 0.18, spring - sill + 0.14, 0.132))
    front(
        m,
        'skylight',
        (0, (sill + spring) / 2, z + 0.096),
        width,
        spring - sill,
        crop=(0, r / (high - sill), 1, 1),
    )
    for q in range(-2, 3):
        m.box('iron', (q * width / 6, (sill + spring) / 2, z + 0.116), (0.046, spring - sill, 0.088))
    for y in (sill, spring, (sill + spring) * 0.5):
        m.box('iron', (0, y, z + 0.131), (width + 0.13, 0.07, 0.142))
    m.box('cream', (0, sill - 0.124, z + 0.037), (width + 0.35, 0.158, 0.366))
    for i in range(20):
        a, b = i * pi / 20, (i + 1) * pi / 20
        p = lambda theta, rr, depth: (rr * cos(theta), spring + rr * sin(theta), z + depth)
        glass = [(0, spring, z + 0.096), p(a, r, 0.096), p(b, r, 0.096)]
        m.face(
            'skylight', glass, uv=[(x / width + 0.5, (high - y) / (high - sill)) for x, y, _ in glass]
        )
        m.face(
            'cream', [p(a, r, 0.084), p(a, r + 0.17, 0.084), p(b, r + 0.17, 0.084), p(b, r, 0.084)]
        )
        m.rod('iron', p(a, r, 0.135), p(b, r, 0.135), 0.057, sides=6, caps=False)
        if i % 2 == 0:
            m.rod('iron', p(a, 0.15, 0.119), p(a, r, 0.119), 0.024, sides=5, caps=False)
    m.box('cream', (0, high + 0.063, z + 0.131), (0.174, 0.315, 0.215))


def _gallery(m, rng, s):
    """The long side elevations, including doors and recessed produce shelves."""
    side = 'West' if s < 0 else 'East'
    with m.frame(side + ' gallery', (s * HALF, 0, -10), -s * pi / 2):
        m.box('brick', (0, 3.13, -0.143), (28.2, 6.26, 0.32))
        # Include the pilasters and projecting window sills in the wall envelope.
        m.proxy(side + '-wall', 'brick', (0, 3.13, 0.025), (28.50, 6.26, 0.66))
        m.box('jade', (0, 0.772, 0.044), (28.02, 1.55, 0.086))
        for y, mat, h in (
            (0.16, 'ink', 0.32),
            (1.54, 'cream', 0.155),
            (4.941, 'cream', 0.176),
            (5.201, 'iron', 0.093),
        ):
            m.box(mat, (0, y, 0.104), (28.1, h, 0.22))
        for i in range(7):
            x = -12 + 4 * i
            with m.frame(None, (x, 0, 0.085)):
                _arch_window(m, 2.86, 1.807, 4.63, 0)
                if i in (1, 4, 6):
                    m.box('cedar', (0, 0.408, 0.329), (2.49, 0.812, 0.59))
                    m.box('marble', (0, 0.854, 0.331), (2.623, 0.12, 0.686))
                    m.proxy(f'{side}-shelf-{i}', 'wood', (0, 0.75, 0.33), (2.64, 1.50, 0.713))
                    for j in range(7):
                        h = rng.uniform(0.24, 0.51)
                        turn(
                            m,
                            rng.choice(('pot', 'navy', 'jade', 'porcelain')),
                            (0.347 * (j - 3), 0.914, 0.29),
                            [(0, 0.086), (0.52 * h, 0.138), (0.88 * h, 0.075), (h, 0.082)],
                            8,
                        )
        for i in range(8):
            x = -14 + 4 * i
            m.box('lime', (x, 2.56, 0.112), (0.41, 5.13, 0.22))
            m.box('plinth', (x, 0.493, 0.217), (0.49, 0.986, 0.235))
            m.box('iron', (x, 5.33, 0.097), (0.18, 0.637, 0.431))


def _pier(m, x, z, i):
    with m.frame('Cast iron post ' + str(i), (x, 0, z)):
        m.box('ink', (0, 0.105, 0), (0.644, 0.21, 0.644))
        m.box('jade', (0, 0.524, 0), (0.467, 0.749, 0.467))
        m.box('cream', (0, 0.966, 0), (0.569, 0.149, 0.569))
        turn(
            m,
            'iron',
            (0, 1.04, 0),
            [(0, 0.241), (0.21, 0.218), (0.34, 0.135), (4.05, 0.114), (4.22, 0.195), (4.36, 0.223)],
            12,
            flute=0.031,
        )
        for y, r in ((1.37, 0.156), (4.82, 0.14), (5.31, 0.233)):
            m.rod('gold', (0, y, 0), (0, y + 0.068, 0), r, sides=12)
        m.box('iron', (0, 5.462, 0), (0.61, 0.176, 0.624))
        m.proxy('post-' + str(i), 'iron', (0, 2.73, 0), (0.656, 5.46, 0.656))

        def curve(t, side):
            radius = 0.979
            return 0, 5.36 - radius + radius * sin(t), side * (radius + 0.095 - radius * cos(t))

        for s in (-1, 1):
            for j in range(6):
                a, b = j * pi / 12, (j + 1) * pi / 12
                m.rod('iron', curve(a, s), curve(b, s), 0.051, sides=5, caps=False)
            m.rod('iron', (0, 4.43, 0), (1.18 * s, 5.514, 0), 0.073, sides=6)
            m.rod('gold', (0, 4.98, 0), (0.58 * s, 5.51, 0), 0.027, sides=5)


def _truss(m, z, tag):
    with m.frame('Riveted truss ' + str(tag), (0, 0, z)):
        m.box('iron', (0, 5.56, 0), (2 * HALF, 0.174, 0.186))
        m.box('gold', (0, 5.459, 0), (2 * PIER, 0.036, 0.201))
        for s in (-1, 1):
            for top, depth, mat in ((0.0, 0.078, 'iron'), (-0.235, 0.045, 'beam')):
                m.rod(mat, (0.0, 8.359 + top, 0), (PIER * s, 5.67 + top, 0), depth, sides=6)
            for i in range(5):
                x = PIER * i / 5
                y = 8.105 - 2.69 * i / 5
                if i or s < 0:
                    m.rod('iron', (x * s, 5.57, 0), (x * s, y, 0), 0.041, sides=6)
                    m.rod('gold', (x * s, 5.564, -0.12), (x * s, 5.564, 0.12), 0.065, sides=8)
                m.rod('beam', (x * s, y, 0), ((x + PIER / 5) * s, 5.6, 0), 0.044, sides=6)
            m.rod('iron', (PIER * s, 5.678, 0), (HALF * s, 6.149, 0), 0.108, sides=6)
        m.ring('iron', (0, 6.815, 0), 0.481, 0.047, sides=16)
        m.ring('gold', (0, 6.815, 0.021), 0.32, 0.022, sides=16)


def _canopy(m):
    """Glass planes admit sunlight. Only the supporting bars cast shadows."""
    with m.frame('Clerestory glazing'):
        for s in (-1, 1):

            def ridge(f, z, height=0, s=s):
                return s * PIER * f, 8.482 - 2.716 * f + height, z

            def side(f, z, s=s):
                return s * (PIER + (HALF - PIER) * f), 5.749 + 0.481 * f, z

            m.box('iron', (s * PIER, 5.694, -10), (0.241, 0.237, 28.41))
            for i in range(1, 6):
                p = ridge(i / 6, 0)
                m.box('iron', (p[0], p[1] - 0.038, -10), (0.081, 0.093, 28.12))
            for i in range(28):
                z = NORTH + i
                a = [ridge(0, z), ridge(1, z), ridge(1, z + 1), ridge(0, z + 1)]
                m.face('skylight', a, uv=[(0, 0), (0, 1), (1, 1), (1, 0)])
                m.rod('beam', ridge(0, z, -0.037), ridge(1, z, -0.037), 0.059, sides=5, caps=False)
                b = [side(0, z), side(1, z), side(1, z + 1), side(0, z + 1)]
                m.face('canvas', b)
                m.rod('cedar', side(0, z), side(1, z), 0.091, sides=6, caps=False)
        m.box('iron', (0, 8.442, -10), (0.185, 0.22, 28.24))


def _pendant(m, x, z, level):
    start = 8.19 - abs(x) * 0.482
    with m.frame(None, (x, level, z)):
        m.rod('iron', (0, 0.178, 0), (0, start - level, 0), 0.014, sides=5)
        turn(m, 'iron', (0, 0, 0), [(0.008, 0.4), (0.057, 0.408), (0.336, 0.125), (0.42, 0.073)], 16)
        m.rod('gold', (0, -0.014, 0), (0, 0.017, 0), 0.416, sides=16)
        m.rod('lamp', (0, -0.041, 0), (0, -0.017, 0), 0.387, sides=16)
        turn(m, 'lamp', (0, 0, 0), [(-0.18, 0.051), (-0.087, 0.117), (-0.027, 0.1)], 10)


def _end(m, s):
    label = 'South doors' if s == 1 else 'Terminal clock'
    with m.frame(label, (0, 0, SOUTH if s == 1 else NORTH), pi if s == 1 else 0):
        m.box('lime', (0, 2.914, -0.192), (2 * HALF, 5.826, 0.411))
        # Keep bodies clear of the door pulls, even at the extreme edge of a floor cell.
        m.proxy(label, 'lime', (0, 2.914, -0.005), (2 * HALF + 0.16, 5.826, 0.79))
        for dx in (-1, 1):
            points = [(0, 5.80, 0.009), (dx * PIER, 5.8, 0.009), (0, 8.53, 0.009)]
            m.face('lime', points if dx > 0 else points[::-1])
            m.box('jade', (dx * (HALF / 2 + 1.21), 1.022, 0.031), (HALF - 2.39, 2.04, 0.162))
            m.box('cream', (dx * (HALF / 2 + 1.21), 2.045, 0.107), (HALF - 2.28, 0.122, 0.257))
            m.box('plinth', (dx * (HALF / 2 + 1.21), 0.157, 0.104), (HALF - 2.32, 0.314, 0.301))
            for a in (3.857, 7.579):
                with m.frame(None, (a * dx, 0, 0.111)):
                    _arch_window(m, 2.481, 2.347, 4.94, 0)
            m.box('iron', (dx * 2.296, 2.68, 0.146), (0.332, 5.36, 0.337))
            m.box('gold', (dx * 2.296, 2.462, 0.164), (0.357, 0.162, 0.349))
        m.box('iron', (0, 1.774, 0.114), (4.33, 3.548, 0.229))
        for i in range(4):
            x = (i - 1.5) * 1.026
            m.box('tile', (x, 0.725, 0.235), (0.94, 1.352, 0.081))
            m.box('glass', (x, 2.386, 0.197), (0.94, 1.933, 0.116))
            for j in range(1, 4):
                m.box('iron', (x, 1.387 + 0.50 * j, 0.27), (0.94, 0.041, 0.041))
            m.box('iron', (x, 2.336, 0.269), (0.042, 1.916, 0.043))
            m.box(
                'gold', (x + 0.308 * (1 if i % 2 == 0 else -1), 1.288, 0.315), (0.065, 0.394, 0.103)
            )
        m.box('gold', (0, 3.736, 0.284), (4.526, 0.935, 0.14))
        front(m, 'sign', (0, 3.736, 0.362), 4.412, 0.865)
        for x in (-1, 1):
            for k in range(3):
                m.box(
                    'tile',
                    (x * (1.73 + 0.24 * k), 4.832 + 0.012 * k, 0.165),
                    (0.091, 1.123 + 0.431 * k, 0.125),
                )
        m.rod('iron', (0, 5.697, 0.022), (0, 5.697, 0.448), 1.407, sides=44)
        m.rod('gold', (0, 5.697, 0.448), (0, 5.697, 0.521), 1.324, sides=44)
        dial(m, 0, 5.697, 0.532, 1.237)
        m.ring('ink', (0, 5.697, 0.54), 1.254, 0.036, sides=40)


def _architecture(m, rng):
    floor(m)
    _canopy(m)
    for s in (-1, 1):
        _end(m, s)
        _gallery(m, rng, s)
    for i in range(8):
        z = SOUTH - 4 * i
        _truss(m, z, i)
        for j, s in enumerate((-1, 1)):
            _pier(m, s * PIER, z, 2 * i + j)
    with m.frame('Pendant lights'):
        for i in range(7):
            z = 2 - i * 4
            if i in (2, 3, 4):
                _pendant(m, 0, z, 5.026)
            for s in (-1, 1):
                _pendant(m, 3.11 * s, z, 4.15)


def build(seed, defaults):
    """Produce one model, collision layout and list of merchant positions."""
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError('Choose an integer layout seed between 0 and 4294967295')
    layout = random.Random(seed)
    rng = random.Random(seed ^ 0xCCE790)
    m = Model(palette(seed))
    _architecture(m, rng)
    traders = list(TRADERS)
    layout.shuffle(traders)
    stations = {}
    for side in (-1, 1):
        for base in (-0.61, -6.0, -14.0, -19.42):
            trader = traders.pop()
            shift = layout.choice((-0.23, -0.08, 0.08, 0.23))
            z = base + shift
            x = side * layout.choice((3.378, 3.535, 3.768))
            width = layout.choice((4.18, 4.37, 4.49))
            yaw = -side * pi / 2
            stall(m, rng, 'Stand ' + trader, trader, (x, 0, z), yaw, width)
            stations[trader] = dict(
                name=TRADERS[trader][1].title(),
                name_zh=TRADERS[trader][0],
                location=[x, z],
                width_m=width,
                customer=[x - 2.49 * side, z],
                back=[side * 6.74, z],
                yaw=side * 90,
                prices=list(PRICES[trader]),
            )
        for j, z in enumerate((2.406, -22.369)):
            planter(m, rng, f'Fern {side} {j}', 3.99 * side, z, 0.72)
        planter(m, rng, f'Crossing {side}', 5.614 * side, -10.0, 0.59)
        dock = layout.choice((-0.7, -5.75, -14.1, -19.26))
        cart(m, rng, f'Trolley {side}', (side * 7.934, 0, dock), 0)
        cart(m, rng, f'Crates {side}', (side * 7.418, 0, 2.848 if side == 1 else -22.671), pi / 2)
    m.materials['paving']['occlusion'] = courtyard_ao(m.boxes)
    glb = m.binary(seed, title='Tide Market')
    key = next(k for k in stations if stations[k]['location'][0] < 0)
    opposite = next(
        k for k in stations if stations[k]['location'][0] > 0 and stations[k]['location'][1] < -8
    )
    close = stations[key]
    other = stations[opposite]
    cfg = dict(defaults)
    cfg.update(
        name='Tide Market',
        name_zh='潮汐市集',
        origin=ORIGIN,
        layout_seed=seed,
        scene='level.glb',
        license='Set your license before sharing',
        geometry=m.boxes,
        walls_cm=m.walls,
        merchants=stations,
        rng='Layout seed controls trades, counter lengths, placement, carts and finishes. Episode seed varies daylight.',
        collision_model='Conservative rectangles for the perimeter, stalls, trolley wheels, shelves, planters and posts',
        safe_start=[[0, 0, 86], [290, 0, 86], [1910, 0, 86]],
        navigation=dict(goal=[1750, 0, 86], tolerance_cm=40),
        horizon=dict(defaults['horizon'], person_following=129, visual_navigation=144),
        crowd=[
            dict(position=[910, -190, 86], speed=46, heading=90),
            dict(position=[1090, 815, 86], speed=49, heading=-90),
        ],
        # Reuse the measured near-side crossing as a repeatable stress test.
        # Both tracks stay inside the building for the full 20.16 second run.
        scenarios={
            'crossing': dict(
                crowd=[
                    dict(position=[910, -190, 86], speed=46, heading=90),
                    dict(position=[1090, 815, 86], speed=59, heading=-90),
                ]
            ),
            'quiet': dict(crowd=[]),
        },
        prices_unit='0.01 market credit',
        merchant_axes='GLB (x, z) in metres, positive yaw turns right from -Z',
        layout_info=dict(merchants=len(stations), width_m=2 * HALF, length_m=SOUTH - NORTH),
        views=[
            dict(
                name='Main hall',
                name_zh='主廊',
                eye=[-0.067, 1.534, 0.319],
                look=[0.048, 2.52, -12.38],
            ),
            dict(
                name=close['name'],
                name_zh=close['name_zh'],
                eye=[0.055, 1.657, close['location'][1] + 1.708],
                look=[-2.73, 1.706, close['location'][1] - 0.47],
            ),
            dict(
                name='Crossing', name_zh='中庭', eye=[-4.51, 1.63, -9.92], look=[4.78, 1.855, -13.516]
            ),
            dict(
                name=other['name'],
                name_zh=other['name_zh'],
                eye=[-0.51, 1.574, other['location'][1] + 2.275],
                look=[2.6, 1.451, other['location'][1] - 0.17],
            ),
        ],
    )
    cfg['dependencies'] = dict(
        defaults['dependencies'], **{'level.glb': hashlib.sha256(glb).hexdigest()}
    )
    return cfg, glb
