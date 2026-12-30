"""Original repeatable finishes, enamel shop signs and the hall clock."""

from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .academy_materials import _png, _tile

# The order of this table is independent of the shop layout.
TRADERS = {
    'citrus': ('柑橘', 'CITRUS', '#bd492d'),
    'bakery': ('烘焙', 'BAKERY', '#27605f'),
    'herbs': ('香草', 'HERBS', '#3e6a46'),
    'apples': ('苹果', 'APPLES', '#994042'),
    'pears': ('雪梨', 'PEARS', '#5b7347'),
    'tea': ('茶铺', 'TEA ROOM', '#36567a'),
    'flowers': ('花铺', 'FLOWERS', '#a94450'),
    'melons': ('瓜果', 'MELONS', '#af6623'),
}


def _finish(seed, style):
    """Map a repeat in surface space, with independent wear by tile."""
    rng = np.random.default_rng(seed)
    n = 512
    y, x = (np.indices((n, n), dtype=np.float32) + 0.5) / n
    a = np.sin(math.tau * (x * 5 - y * 3))
    b = np.sin(math.tau * (x * 2 + y * 5))
    cloud = 3.1 * a * b + 1.5 * np.sin(math.tau * (x * 18 - y * 9))
    grain = rng.normal(0, 2.6, (n, n)).astype(np.float32)
    if style == 'lime':
        pigment = np.array([230, 213, 180]) + ((cloud * 1.3 + grain)[..., None])
    elif style == 'weave':
        ridges = ((np.floor(n * x) % 3 - 1) + (np.floor(n * y) % 3 - 1)) * 3.2
        pigment = np.array([242, 237, 222]) + ((cloud * 0.5 + grain + ridges)[..., None])
    elif style == 'light':
        shade = (np.clip(y, 0, 1) ** 1.3 * 0.62 + 0.14)[..., None]
        pigment = np.array([121, 186, 210]) * (1 - shade) + np.array([255, 247, 212]) * shade
        pigment += (grain * 0.25 + cloud)[..., None]
    else:
        jade = style == 'jade'
        u, v = (8 * x + np.floor(12 * y) % 2 * 0.5, 12 * y) if jade else (8 * x, 8 * y)
        iu, iv = u.astype(np.int32), v.astype(np.int32)
        du, dv = u % 1 - 0.5, v % 1 - 0.5
        shade = rng.uniform(-12, 11, (12, 9))[iv, iu]
        minor = np.minimum(0.5 - np.abs(du), 0.5 - np.abs(dv))
        if jade:
            edge = minor
            pigment = np.array([35, 99, 92]) + ((grain * 0.6 + cloud + shade)[..., None])
            pigment += (18 * np.exp(-(((dv + 0.39) * 12) ** 2)))[..., None]
            pigment[edge < 0.026] = [159, 155, 132]
        else:
            bevel = 0.801 - np.abs(du) - np.abs(dv)
            edge = np.minimum(minor, np.abs(bevel) * 0.71)
            shade += cloud + grain
            warm = ((iu + iv) % 2 == 1)[..., None]
            pigment = (
                np.where(warm, np.array([210, 179, 141]), np.array([226, 202, 166]))
                + shade[..., None]
            )
            pigment[bevel < 0] = np.array([44, 89, 85]) + shade[bevel < 0, None]
            pigment[edge < 0.016] = [139, 122, 101]
        pigment += np.where(edge < 0.068, 7 * np.sign(du + dv), 0)[..., None]
    return _png(Image.fromarray(np.clip(np.rint(pigment), 0, 255).astype('uint8')))


def _lettering(image, word, box, color, spacing=0.0):
    # Use Pillow's embedded face. Even the fallback needs no system fonts.
    try:
        font = ImageFont.load_default(size=122)
    except TypeError:
        font = ImageFont.load_default()
    bounds = [font.getbbox(ch) for ch in word]
    space = round(max(b[3] - b[1] for b in bounds) * spacing)
    width = sum(b[2] - b[0] + space for b in bounds) + 6
    text = Image.new('L', (width, 165))
    pen = ImageDraw.Draw(text)
    x = 2
    for char, rect in zip(word, bounds, strict=True):
        pen.text((x, 0), char, font=font, fill=255)
        x += rect[2] - rect[0] + space
    mask = text.crop(text.getbbox()).resize(
        (box[2] - box[0], box[3] - box[1]), getattr(Image, 'Resampling', Image).LANCZOS
    )
    image.paste(color, box, mask)


def _board(word, tint):
    art = Image.new('RGB', (768, 192), tint)
    pen = ImageDraw.Draw(art)
    ivory = '#fff2cf'
    pen.rounded_rectangle((11, 10, 756, 181), radius=18, outline=ivory, width=4)
    pen.rounded_rectangle((20, 19, 747, 172), radius=12, outline=ivory, width=1)
    for x in (54, 714):
        pen.polygon([(x - 9, 96), (x, 83), (x + 9, 96), (x, 109)], fill=ivory)
    width = min(586, int(len(word) * 86))
    _lettering(art, word, (384 - width // 2, 52, 384 + width // 2, 140), ivory, 0.19)
    return _png(art)


# Fictitious prices in hundredths of a market credit, left to right
# when facing the counter. A single texture covers all 24 small signs.
PRICES = dict(
    citrus=(220, 340, 245),
    bakery=(175, 310, 260),
    herbs=(145, 275, 190),
    apples=(355, 240, 215),
    pears=(205, 290, 270),
    tea=(550, 810, 680),
    flowers=(725, 590, 440),
    melons=(480, 370, 515),
)


def _tickets():
    sheet = Image.new('RGB', (3 * 256, 8 * 128), '#163534')
    pen = ImageDraw.Draw(sheet)
    for row, key in enumerate(TRADERS):
        for column, amount in enumerate(PRICES[key]):
            x, y = column * 256, row * 128
            color = '#fff4da'
            pen.rounded_rectangle(
                (x + 12, y + 10, x + 243, y + 117), radius=9, outline='#e3bd80', width=3
            )
            _lettering(
                sheet,
                f'{amount // 100}.{amount % 100:02d}',
                (x + 49, y + 27, x + 204, y + 96),
                color,
                0.082,
            )
    return _png(sheet)


def _seal():
    art = Image.new('RGB', (192, 128), '#fae5b2')
    pen = ImageDraw.Draw(art)
    ink = '#843d2b'
    pen.rounded_rectangle((5, 6, 186, 121), radius=15, outline=ink, width=4)
    pen.ellipse((74, 14, 118, 58), fill=ink)
    pen.polygon([(79, 42), (93, 44), (95, 21), (112, 42), (80, 42)], fill='#fff2cc')
    _lettering(art, 'TIDE', (43, 67, 149, 94), ink, 0.3)
    pen.line((52, 105, 140, 105), fill=ink, width=3)
    return _png(art)


def _clock():
    art = Image.new('RGB', (512, 512), '#fff3cf')
    pen = ImageDraw.Draw(art)
    ink = '#233432'
    for r, w in ((253, 8), (224, 2), (170, 2), (55, 2)):
        pen.ellipse((256 - r, 256 - r, 256 + r, 256 + r), outline=ink, width=w)

    def mark(a, r):
        return 256 + math.sin(a) * r, 256 - math.cos(a) * r

    for i in range(60):
        a = i * math.tau / 60
        main = i % 5 == 0
        pen.line((mark(a, 232), mark(a, 204 if main else 220)), fill=ink, width=8 if main else 2)
        if main:
            x, y = mark(a, 187)
            label = str(i // 5 or 12)
            delta = 13 if len(label) == 2 else 7
            _lettering(art, label, (int(x) - delta, int(y) - 11, int(x) + delta, int(y) + 11), ink)
    for minute, length, w, color in (
        (50.8, 126, 14, ink),
        (10, 165, 9, ink),
        (26, 198, 3, '#b43f2e'),
    ):
        a = minute * math.pi / 30
        pen.line((mark(a, -33), mark(a, length)), fill=color, width=w)
    pen.ellipse((242, 242, 270, 270), fill='#cd7d35', outline=ink, width=3)
    return _png(art)


def palette(seed):
    colors = dict(
        paving='#ffffff',
        jade='#ffffff',
        wood='#ffffff',
        brick='#d6b8ab',
        lime='#ffffff',
        skylight='#cde0ef',
        glass='#83afba',
        iron='#315751',
        ink='#142625',
        cream='#fff0c7',
        tile='#297066',
        plinth='#948068',
        cedar='#744236',
        honey='#bb713c',
        beam='#50645c',
        shade='#362e29',
        marble='#eddec8',
        gold='#dea34f',
        metal='#79867e',
        paper='#ffe7ad',
        chalk='#fffae7',
        porcelain='#ffefd0',
        pot='#b75732',
        soil='#3e2b22',
        lamp='#ffefb2',
        citrus='#fd8a20',
        lemon='#ffca26',
        peach='#f3b336',
        bread='#c27936',
        crust='#ffe0a1',
        apple='#cc3023',
        blush='#eb5135',
        pear='#bfce50',
        green='#468140',
        lettuce='#88ae45',
        dark_leaf='#2a5736',
        watermelon='#3b793d',
        stripe='#709842',
        poppy='#fc6040',
        lilac='#a571ac',
        butter='#ffd457',
        clay='#b76043',
        tea='#4c6446',
        navy='#2d4755',
        coral='#c45036',
        clock='#ffffff',
        sign='#ffffff',
    )
    m = {key: dict(color=v) for key, v in colors.items()}
    for i, (k, style, tile) in enumerate(
        (
            ('paving', 'stone', (2.4, 2.4)),
            ('jade', 'jade', (2.4, 1.8)),
            ('lime', 'lime', (2.9, 2.9)),
            ('skylight', 'light', (1, 1)),
        )
    ):
        m[k].update(png=_finish(seed + 101 + i, style), tile=tile)
    m['wood'].update(png=_tile('wood', seed + 203), tile=(1.38, 0.42))
    m['brick'].update(png=_tile('brick', seed + 204), tile=(3.08, 1.58))
    weave = _finish(seed + 110, 'weave')
    m['canvas'] = dict(color='#fff5d9', png=weave, two_sided=True, tile=(1.6, 2))
    m['tickets'] = dict(color='#ffffff', png=_tickets())
    m['seal'] = dict(color='#ffffff', png=_seal())
    m['clock'].update(png=_clock(), emission='#493a1e')
    m['sign'].update(png=_board('TIDE MARKET', '#154840'))
    for key, (_, name, color) in TRADERS.items():
        m['awning_' + key] = dict(color=color, png=weave, tile=(1.6, 2), two_sided=True)
        m['board_' + key] = dict(color='#ffffff', png=_board(name, color))
    for key in ('glass', 'jade', 'tile', 'marble', 'porcelain', 'paving', 'navy'):
        m[key].update(roughness=0.37, metal=0.06)
    for key in ('metal', 'iron', 'gold', 'beam'):
        m[key].update(roughness=0.4, metal=0.20)
    m['lamp'].update(emission='#ffe4a7')
    m['skylight'].update(emission='#8d9e9f', two_sided=True)
    m['glass'].update(emission='#789297')
    for key in ('lettuce', 'green', 'dark_leaf', 'poppy', 'lilac', 'butter', 'crust'):
        m[key].update(two_sided=True)
    return m
