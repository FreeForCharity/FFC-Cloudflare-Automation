#!/usr/bin/env python3
"""Draw the neutral placeholder images in assets/site-placeholders/.

A charity site built from an FFC template shows these until the charity sends
its own logo and photos, instead of Free For Charity's logo and pictures
(Clarke, 2026-12-12). No text and no FFC colours: slate-grey illustrations of a
group of people under a heart, and a round heart mark for the logo and icons.

The pictures come from the same drawing code as the branded ones
(scripts/generate-charity-brand-images.py), so the two cannot drift apart. The
hero is ROUND with transparent corners: the site shows it in a round frame, and
a square one sat in that circle on live sites until 2027-01-01.

    python3 scripts/generate-site-placeholders.py assets/site-placeholders

Sizes match the template files they replace. Needs Pillow. The manifest
(assets/site-placeholders/manifest.json) is maintained by hand: when an image
here changes, add the OLD file's sha256 to its list, so sites that still show
the old placeholder get the new one.
"""
import importlib.util
import os
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('brand_images', os.path.join(HERE, 'generate-charity-brand-images.py'))
art = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(art)

OUT = sys.argv[1]
INK, ACCENT = (100, 116, 139), (148, 163, 184)


def mark(w, h, transparent=True):
    S = 4
    im = Image.new('RGBA', (w * S, h * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    u = min(w, h) * S
    d.ellipse([w * S / 2 - u * 0.48, h * S / 2 - u * 0.48, w * S / 2 + u * 0.48, h * S / 2 + u * 0.48], fill=INK + (255,))
    # 400 steps: regenerating must not change the marks already on sites
    art.draw_heart(d, w * S / 2, h * S / 2 + u * 0.02, u * 0.27, (255, 255, 255, 255), steps=400)
    im = im.resize((w, h), Image.LANCZOS)
    if not transparent:
        bg = Image.new('RGBA', (w, h), (255, 255, 255, 255))
        bg.alpha_composite(im)
        im = bg.convert('RGB')
    return im


os.makedirs(OUT + '/Images', exist_ok=True)
art.hero_art(890, INK, 'heart', ACCENT).save(OUT + '/Images/figma-hero-img.webp', quality=88)
art.volunteer_art(1083, 607, INK, 'heart', ACCENT).save(OUT + '/Images/Volunteer-with-Us.webp', quality=88)
art.support_art(578, 386, INK, ACCENT).save(OUT + '/Images/support-free-for-charity.webp', quality=88)
art.volunteer_art(1200, 630, INK, 'heart', ACCENT).save(OUT + '/Images/og-image.png', optimize=True)
# logo: neutral round mark on a transparent 686x234 canvas (left-aligned like a logo)
lg = Image.new('RGBA', (686, 234), (0, 0, 0, 0))
lg.alpha_composite(mark(234, 234), (0, 0))
lg.save(OUT + '/Images/logo.webp', quality=90)
mark(32, 32).save(OUT + '/icon.png')
mark(180, 180, False).save(OUT + '/apple-icon.png')
mark(192, 192).save(OUT + '/android-chrome-192x192.png')
mark(512, 512).save(OUT + '/android-chrome-512x512.png')
mark(512, 512).save(OUT + '/web-app-manifest-512x512.png')
mark(48, 48).save(OUT + '/favicon.ico', sizes=[(16, 16), (32, 32), (48, 48)])
