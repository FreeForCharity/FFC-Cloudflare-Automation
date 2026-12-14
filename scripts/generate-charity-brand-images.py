#!/usr/bin/env python3
"""Draw a charity's own clean logo, icons and section images.

Replaces Free For Charity's logo, photos and icons on a charity site with
images made from the CHARITY's name, colour and mission, instead of the plain
grey placeholders (Clarke, 2026-12-13: "a very clean replacement for each site
and they can also relate to the charity when possible based on the other
information about the charity that we have").

    python3 scripts/generate-charity-brand-images.py --public <site>/public \
        --name "Pantry for Adair County" [--color "#1F5A3D"] [--mission "..."] \
        [--initials PAC] [--manifest assets/site-placeholders/manifest.json] [--force]

What it draws (same paths and sizes as the template files it replaces):
  - logo: a round monogram in the brand colour plus the name as a wordmark;
  - icons/favicon: the monogram;
  - hero, volunteer, support images: a brand-colour gradient with a soft
    pattern and a motif picked from the mission (food, veterans, education,
    health, animals, youth, faith, environment, arts, sports; else a heart);
  - og-image: the same scene with the charity's name on it.

--mark: a PNG of the site's own header mark (scripts/capture-header-mark.mjs);
when given, the tab and app icons are made from it instead of the monogram.

Colour: --color when it is a 6-digit hex; otherwise a colour derived from the
name (stable across runs). Either way it is darkened until white text on it
meets WCAG AA (4.5:1), so the monogram and share image stay readable.

Only files still byte-identical to a Free For Charity original (the manifest's
sha256 list) or to the neutral placeholders in assets/site-placeholders are
replaced, so an image the charity supplied is never overwritten; --force skips
that check. Prints one line per file written. Needs Pillow; the font
(Inter, SIL OFL 1.1) is in assets/site-placeholders/fonts/.
"""
import argparse
import colorsys
import hashlib
import json
import math
import os
import re
import sys

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # the colour and motif helpers work without Pillow; drawing does not
    Image = ImageDraw = ImageFont = None

HERE = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(HERE, '..', 'assets', 'site-placeholders', 'fonts', 'Inter-Bold.otf')
PLACEHOLDER_DIR = os.path.join(HERE, '..', 'assets', 'site-placeholders')

MOTIFS = [
    ('heart', r'senior|elder|aging|older adult|grandparent'),
    ('food', r'food|pantry|meal|hunger|kitchen|nutrition|feed'),
    ('veterans', r'veteran|legion|military|service ?members?|vfw|post \d+|armed forces'),
    ('education', r'educat|research|policy|affairs|analysis|school|student|scholar|literacy|learn|tutor|pto|academ|stem|robotic|brain boost|booster club'),
    ('health', r'health|clinic|medical|wellness|care ?giver|hospice|mental|cancer|brain (injury|health|tumou?r|cancer|disease)'),
    ('animals', r'animal|\bpets?\b|\bdogs?\b|\bcats?\b|rescue|horse|equine|wildlife|rider'),
    ('youth', r'youth|child|kid|teen|famil|parent|baby|mother|father'),
    ('faith', r'church|ministr|faith|gospel|christ|yeshua|bible|pray|congregation'),
    ('environment', r'environment|water|planet|forest|ranch|garden|eco|climate|heritage|histor'),
    ('arts', r'\bart|music|danc|theat|band|choir|creative|film'),
    ('sports', r'sport|baseball|basketball|soccer|football|run\b|running|athlet|boost|team'),
]


def luminance(rgb):
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_with_white(rgb):
    return 1.05 / (luminance(rgb) + 0.05)


def hex_to_rgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def brand_colour(name, given=None):
    """The given colour, or one derived from the name, darkened to AA with white."""
    if given and re.fullmatch(r'#?[0-9A-Fa-f]{6}', given.strip()):
        rgb = hex_to_rgb(given.strip())
    else:
        hue = int(hashlib.sha256(name.lower().encode()).hexdigest()[:4], 16) / 0xFFFF
        rgb = tuple(int(c * 255) for c in colorsys.hls_to_rgb(hue, 0.36, 0.55))
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in rgb))
    while contrast_with_white(rgb) < 4.5 and l > 0.05:
        l -= 0.02
        rgb = tuple(int(round(c * 255)) for c in colorsys.hls_to_rgb(h, l, s))
    return rgb


def tint(rgb, t):
    """Mix toward white by t (0..1)."""
    return tuple(int(c + (255 - c) * t) for c in rgb)


def shade(rgb, t):
    return tuple(int(c * (1 - t)) for c in rgb)


def initials_for(name):
    stop = {'of', 'the', 'and', 'for', 'a', 'an', 'in', 'inc', 'inc.', 'llc', 'org', '&'}
    words = [w for w in re.split(r'[\s\-_/]+', name) if w and w.lower() not in stop]
    if not words:
        return '?'
    if len(words) == 1:
        return words[0][:2].upper()
    return ''.join(w[0] for w in words[:3]).upper()


def pick_motif(text, name=''):
    """The symbol for the charity: its NAME decides first (an American Legion
    post is veterans even when its page talks about fish fries), then its
    mission text. Short words match whole only ("dedicated" is not a cat:
    mitchellnchistory, 2026-12-14)."""
    for t in ((name or '').lower(), (text or '').lower()):
        for motif, pat in MOTIFS:
            if t and re.search(pat, t):
                return motif
    return 'heart'


def font(size):
    return ImageFont.truetype(FONT, size)


# ------------------------------------------------------------------ motifs
def draw_heart(d, cx, cy, s, fill):
    pts = []
    for i in range(240):
        t = 2 * math.pi * i / 240
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((cx + x * s / 16, cy - y * s / 16))
    d.polygon(pts, fill=fill)


def draw_star(d, cx, cy, s, fill):
    pts = []
    for i in range(10):
        r = s if i % 2 == 0 else s * 0.42
        a = -math.pi / 2 + i * math.pi / 5
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    d.polygon(pts, fill=fill)


def draw_motif(d, motif, cx, cy, s, fill, bg):
    w = max(2, int(s * 0.12))
    if motif == 'food':  # bowl with steam
        d.chord([cx - s, cy - s * 0.6, cx + s, cy + s * 0.9], 0, 180, fill=fill)
        d.rectangle([cx - s * 1.1, cy + s * 0.12, cx + s * 1.1, cy + s * 0.22], fill=fill)
        for dx in (-0.45, 0, 0.45):
            x = cx + dx * s
            d.arc([x - s * 0.18, cy - s * 0.95, x + s * 0.18, cy - s * 0.55], 90, 270, fill=fill, width=w)
            d.arc([x - s * 0.18, cy - s * 0.55, x + s * 0.18, cy - s * 0.15], 270, 90, fill=fill, width=w)
    elif motif == 'veterans':
        draw_star(d, cx, cy, s, fill)
    elif motif == 'education':  # open book
        d.polygon([(cx, cy - s * 0.45), (cx - s, cy - s * 0.7), (cx - s, cy + s * 0.55), (cx, cy + s * 0.8)], fill=fill)
        d.polygon([(cx, cy - s * 0.45), (cx + s, cy - s * 0.7), (cx + s, cy + s * 0.55), (cx, cy + s * 0.8)], fill=fill)
        d.line([(cx, cy - s * 0.45), (cx, cy + s * 0.8)], fill=bg, width=w)
    elif motif == 'health':  # rounded cross
        a = s * 0.33
        d.rounded_rectangle([cx - a, cy - s, cx + a, cy + s], radius=a * 0.4, fill=fill)
        d.rounded_rectangle([cx - s, cy - a, cx + s, cy + a], radius=a * 0.4, fill=fill)
    elif motif == 'animals':  # paw
        d.ellipse([cx - s * 0.55, cy - s * 0.05, cx + s * 0.55, cy + s * 0.85], fill=fill)
        for dx, dy in ((-0.75, -0.35), (-0.28, -0.8), (0.28, -0.8), (0.75, -0.35)):
            r = s * 0.24
            d.ellipse([cx + dx * s - r, cy + dy * s - r, cx + dx * s + r, cy + dy * s + r], fill=fill)
    elif motif == 'youth':  # adult and child
        for dx, k in ((-0.45, 1.0), (0.55, 0.7)):
            x = cx + dx * s
            r = s * 0.28 * k
            hy = cy - s * 0.55 * k + (1 - k) * s * 0.5
            d.ellipse([x - r, hy - r, x + r, hy + r], fill=fill)
            bw = s * 0.55 * k
            d.pieslice([x - bw, hy + r * 1.3, x + bw, hy + r * 1.3 + bw * 2.2], 180, 360, fill=fill)
    elif motif == 'faith':  # dove-free: a simple flame/light
        d.ellipse([cx - s * 0.55, cy - s * 0.1, cx + s * 0.55, cy + s * 0.9], fill=fill)
        d.polygon([(cx, cy - s), (cx - s * 0.55, cy + s * 0.35), (cx + s * 0.55, cy + s * 0.35)], fill=fill)
    elif motif == 'environment':  # leaf
        d.chord([cx - s, cy - s, cx + s * 0.6, cy + s * 0.6], 315, 135, fill=fill)
        d.chord([cx - s * 0.6, cy - s * 0.6, cx + s, cy + s], 135, 315, fill=fill)
        d.line([(cx - s * 0.7, cy + s * 0.7), (cx + s * 0.55, cy - s * 0.55)], fill=bg, width=w)
    elif motif == 'arts':  # music note
        d.ellipse([cx - s * 0.75, cy + s * 0.25, cx - s * 0.05, cy + s * 0.85], fill=fill)
        d.rectangle([cx - s * 0.17, cy - s * 0.9, cx - s * 0.05, cy + s * 0.55], fill=fill)
        d.polygon([(cx - s * 0.17, cy - s * 0.9), (cx + s * 0.6, cy - s * 0.6), (cx + s * 0.6, cy - s * 0.3), (cx - s * 0.17, cy - s * 0.6)], fill=fill)
    elif motif == 'sports':  # ball
        d.ellipse([cx - s, cy - s, cx + s, cy + s], fill=fill)
        d.arc([cx - s * 1.6, cy - s, cx - s * 0.2, cy + s], 300, 60, fill=bg, width=w)
        d.arc([cx + s * 0.2, cy - s, cx + s * 1.6, cy + s], 120, 240, fill=bg, width=w)
    else:
        draw_heart(d, cx, cy, s, fill)


# ------------------------------------------------------------------ images
def monogram(size, colour, initials, transparent=True):
    S = 4
    W = size * S
    im = Image.new('RGBA', (W, W), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([W * 0.02, W * 0.02, W * 0.98, W * 0.98], fill=colour + (255,))
    text = initials[:3]
    fs = int(W * (0.46 if len(text) <= 2 else 0.36))
    f = font(fs)
    box = d.textbbox((0, 0), text, font=f)
    tw, th = box[2] - box[0], box[3] - box[1]
    d.text(((W - tw) / 2 - box[0], (W - th) / 2 - box[1]), text, font=f, fill=(255, 255, 255, 255))
    im = im.resize((size, size), Image.LANCZOS)
    if not transparent:
        bg = Image.new('RGBA', (size, size), (255, 255, 255, 255))
        bg.alpha_composite(im)
        im = bg.convert('RGB')
    return im


def pixels(im):
    """An image's pixels as tuples (getdata is deprecated from Pillow 12)."""
    get = getattr(im, 'get_flattened_data', None)
    return list(get() if get else im.getdata())


def load_mark(mark_path):
    """The header mark cropped to its visible pixels, or None when it is empty."""
    m = Image.open(mark_path).convert('RGBA')
    box = m.getchannel('A').point(lambda a: 255 if a > 24 else 0).getbbox()
    return m.crop(box) if box else None


def is_light(m):
    """A mark drawn mostly in white or near-white (made for a dark header)."""
    px = [p for p in pixels(m) if p[3] > 128]
    if not px:
        return False
    return sum(luminance(p[:3]) for p in px) / len(px) > 0.75


def mark_colour(m):
    """The mark's main saturated colour, or None (a black or grey mark)."""
    counts = {}
    for r, g, b, a in pixels(m.resize((64, max(1, int(64 * m.size[1] / m.size[0]))), Image.LANCZOS)):
        if a < 200:
            continue
        h, l, sat = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        if sat < 0.35 or l < 0.12 or l > 0.85:
            continue
        key = (r // 32, g // 32, b // 32)
        counts[key] = counts.get(key, 0) + 1
    if not counts or sum(counts.values()) < 20:
        return None
    r, g, b = max(counts, key=counts.get)
    return '#%02X%02X%02X' % (r * 32 + 16, g * 32 + 16, b * 32 + 16)


# A wordmark or a header banner squashed into a 32px square is unreadable
# (hclwellness 277x44, shawspousesclub 1280x320, 2026-12-14): only a mark
# roughly as tall as it is wide becomes the tab and app icons.
ICON_MAX_ASPECT = 2.0


def icon_ready(m):
    if m is None:
        return False
    w, h = m.size
    return 1 / ICON_MAX_ASPECT <= w / h <= ICON_MAX_ASPECT


def mark_icon(m, size, colour, transparent=True):
    """The site's own header mark, centred on a square with a little margin."""
    side = int(max(m.size) * 1.12)
    bg = shade(colour, 0.2) + (255,) if is_light(m) else (0, 0, 0, 0)
    sq = Image.new('RGBA', (side, side), bg)
    sq.alpha_composite(m, ((side - m.size[0]) // 2, (side - m.size[1]) // 2))
    im = sq.resize((size, size), Image.LANCZOS)
    if not transparent:
        bg = Image.new('RGBA', (size, size), (255, 255, 255, 255))
        bg.alpha_composite(im)
        im = bg.convert('RGB')
    return im


def mark_logo(m, colour, w=686, h=234):
    """The site's own header logo, fitted into the template logo's box."""
    S = 2
    im = Image.new('RGBA', (w * S, h * S), (0, 0, 0, 0))
    pad = int(h * S * 0.06)
    if is_light(m):
        ImageDraw.Draw(im).rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=int(h * S * 0.12), fill=shade(colour, 0.2) + (255,))
        pad = int(h * S * 0.14)
    k = min((w * S - 2 * pad) / m.size[0], (h * S - 2 * pad) / m.size[1])
    mm = m.resize((max(1, int(m.size[0] * k)), max(1, int(m.size[1] * k))), Image.LANCZOS)
    im.alpha_composite(mm, ((w * S - mm.size[0]) // 2, (h * S - mm.size[1]) // 2))
    return im.resize((w, h), Image.LANCZOS)


def round_hero(im):
    """The hero sits in a round white frame: a round image fits it, a square tile does not."""
    im = im.convert('RGBA')
    S = 4
    w, h = im.size
    mask = Image.new('L', (w * S, h * S), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, w * S - 1, h * S - 1], fill=255)
    im.putalpha(mask.resize((w, h), Image.LANCZOS))
    return im


def wrap(d, text, f, width):
    words, lines, cur = text.split(), [], ''
    for w in words:
        t = (cur + ' ' + w).strip()
        if d.textlength(t, font=f) <= width or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def logo(colour, name, initials, w=686, h=234):
    S = 2
    im = Image.new('RGBA', (w * S, h * S), (0, 0, 0, 0))
    m = monogram(h * S, colour, initials)
    im.alpha_composite(m, (0, 0))
    d = ImageDraw.Draw(im)
    x0 = h * S + int(28 * S)
    avail = w * S - x0
    for fs in range(int(h * S * 0.36), 10, -2):
        f = font(fs)
        lines = wrap(d, name, f, avail)
        if len(lines) <= 3 and all(d.textlength(l, font=f) <= avail for l in lines):
            lh = int(fs * 1.12)
            if lh * len(lines) <= h * S * 0.92:
                break
    y = (h * S - lh * len(lines)) / 2
    for l in lines:
        d.text((x0, y), l, font=f, fill=shade(colour, 0.15) + (255,))
        y += lh
    return im.resize((w, h), Image.LANCZOS)


def scene(w, h, colour, motif, title=None):
    S = 2
    W, H = w * S, h * S
    top, bot = tint(colour, 0.88), tint(colour, 0.62)
    im = Image.new('RGB', (W, H))
    d = ImageDraw.Draw(im)
    for y in range(H):
        t = y / max(1, H - 1)
        d.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bot)))
    # soft circles pattern
    rnd = int(hashlib.sha256(f'{w}x{h}{colour}'.encode()).hexdigest()[:8], 16)
    for i in range(7):
        rnd = (rnd * 1103515245 + 12345) & 0x7FFFFFFF
        cx = rnd % W
        rnd = (rnd * 1103515245 + 12345) & 0x7FFFFFFF
        cy = rnd % H
        r = int(min(W, H) * (0.12 + (i % 3) * 0.08))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=tint(colour, 0.78 - (i % 2) * 0.06))
    u = min(W, H)
    if title:
        cx, cy, s = W * 0.5, H * 0.36, u * 0.16
    else:
        cx, cy, s = W * 0.5, H * 0.5, u * 0.22
    r = s * 1.75
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=colour)
    draw_motif(d, motif, cx, cy, s, (255, 255, 255), colour)
    if title:
        f = None
        for fs in range(int(H * 0.11), 12, -2):
            f = font(fs)
            lines = wrap(d, title, f, W * 0.86)
            if len(lines) <= 2:
                break
        y = H * 0.66
        for l in lines:
            tw = d.textlength(l, font=f)
            d.text(((W - tw) / 2, y), l, font=f, fill=shade(colour, 0.25))
            y += fs * 1.15
    return im.resize((w, h), Image.LANCZOS)


TARGETS = {
    'Images/logo.webp': lambda c, n, i, m: logo(c, n, i),
    'Images/figma-hero-img.webp': lambda c, n, i, m: round_hero(scene(890, 890, c, m)),
    'Images/Volunteer-with-Us.webp': lambda c, n, i, m: scene(1083, 607, c, m),
    'Images/support-free-for-charity.webp': lambda c, n, i, m: scene(578, 386, c, m),
    'Images/og-image.png': lambda c, n, i, m: scene(1200, 630, c, m, title=n),
    'icon.png': lambda c, n, i, m: monogram(32, c, i),
    'apple-icon.png': lambda c, n, i, m: monogram(180, c, i, transparent=False),
    'favicon.ico': lambda c, n, i, m: monogram(48, c, i),
    'android-chrome-192x192.png': lambda c, n, i, m: monogram(192, c, i),
    'android-chrome-512x512.png': lambda c, n, i, m: monogram(512, c, i),
    'web-app-manifest-512x512.png': lambda c, n, i, m: monogram(512, c, i),
}


ICON_SIZES = {
    'icon.png': (32, True),
    'apple-icon.png': (180, False),
    'favicon.ico': (48, True),
    'android-chrome-192x192.png': (192, True),
    'android-chrome-512x512.png': (512, True),
    'web-app-manifest-512x512.png': (512, True),
}


def replaceable_hashes(manifest):
    ok = {}
    if manifest and os.path.exists(manifest):
        with open(manifest, encoding='utf-8') as fh:
            for rel, hashes in json.load(fh).get('files', {}).items():
                ok.setdefault(rel, set()).update(hashes)
    # the neutral placeholders this script supersedes are replaceable too
    for rel in TARGETS:
        p = os.path.join(PLACEHOLDER_DIR, rel)
        if os.path.exists(p):
            with open(p, 'rb') as fh:
                ok.setdefault(rel, set()).add(hashlib.sha256(fh.read()).hexdigest())
    return ok


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--public', required=True, help="the site's public/ folder")
    ap.add_argument('--name', required=True)
    ap.add_argument('--color', default='')
    ap.add_argument('--mission', default='')
    ap.add_argument('--initials', default='')
    ap.add_argument('--mark', default='', help="PNG of the site's own header mark (scripts/capture-header-mark.mjs); icons are made from it")
    ap.add_argument('--manifest', default=os.path.join(PLACEHOLDER_DIR, 'manifest.json'))
    ap.add_argument('--force', action='store_true', help='replace even files the charity changed')
    a = ap.parse_args(argv)
    if Image is None:
        print('Pillow is not installed (python -m pip install pillow); no images drawn.', file=sys.stderr)
        return 3
    mark = load_mark(a.mark) if a.mark and os.path.exists(a.mark) else None
    given = a.color or (mark_colour(mark) if mark is not None else None)
    colour = brand_colour(a.name, given)
    initials = (a.initials or initials_for(a.name))[:3]
    motif = pick_motif(a.mission, a.name)
    ok = replaceable_hashes(a.manifest)
    written = 0
    used = set()
    for rel, make in TARGETS.items():
        path = os.path.join(a.public, rel)
        if not os.path.exists(path):
            continue
        if not a.force:
            with open(path, 'rb') as fh:
                if hashlib.sha256(fh.read()).hexdigest() not in ok.get(rel, set()):
                    continue
        if mark is not None and rel in ICON_SIZES and icon_ready(mark):
            size, transparent = ICON_SIZES[rel]
            im = mark_icon(mark, size, colour, transparent)
            used.add('icons')
        elif mark is not None and rel == 'Images/logo.webp':
            im = mark_logo(mark, colour)
            used.add('logo')
        else:
            im = make(colour, a.name, initials, motif)
        if rel.endswith('.ico'):
            im.save(path, sizes=[(16, 16), (32, 32), (48, 48)])
        elif rel.endswith('.webp'):
            im.save(path, quality=88)
        else:
            im.save(path, optimize=True)
        print(f'{rel}: {a.name} ({"#%02X%02X%02X" % colour}, {motif}, {initials})')
        written += 1
    for what in sorted(used):
        print(f'{what}: header mark')
    print(f'{written} file(s) written')
    return 0


if __name__ == '__main__':
    sys.exit(main())
