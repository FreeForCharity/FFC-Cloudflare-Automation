#!/usr/bin/env python3
"""Draw the neutral placeholder images in assets/site-placeholders/.

A charity site built from an FFC template shows these until the charity sends
its own logo and photos, instead of Free For Charity's logo and pictures
(Clarke, 2026-12-12). No text and no FFC colours: a slate-grey gradient with a
heart and three people, and a round heart mark for the logo and icons.

    python3 scripts/generate-site-placeholders.py assets/site-placeholders

Sizes match the template files they replace. Needs Pillow. The manifest
(assets/site-placeholders/manifest.json) is maintained by hand.
"""
import math
import os
import sys

from PIL import Image, ImageDraw
OUT=sys.argv[1]
TOP=(241,245,249); BOT=(203,213,225); INK=(100,116,139)
def grad(w,h):
    im=Image.new('RGB',(w,h)); d=ImageDraw.Draw(im)
    for y in range(h):
        t=y/max(1,h-1); d.line([(0,y),(w,y)],fill=tuple(int(a+(b-a)*t) for a,b in zip(TOP,BOT)))
    return im
def heart(d,cx,cy,s,fill):
    pts=[]
    for i in range(400):
        t=2*math.pi*i/400
        x=16*math.sin(t)**3; y=13*math.cos(t)-5*math.cos(2*t)-2*math.cos(3*t)-math.cos(4*t)
        pts.append((cx+x*s/16, cy-y*s/16))
    d.polygon(pts,fill=fill)
def people(d,cx,cy,s,fill,bg):
    # three simple figures (head + shoulders), the middle one larger
    for dx,k in ((-1.15,0.8),(1.15,0.8),(0,1.0)):
        x=cx+dx*s; r=0.32*s*k; hy=cy-0.35*s*k
        d.ellipse([x-r,hy-r,x+r,hy+r],fill=fill,outline=bg,width=max(1,int(s*0.06)))
        bw=0.7*s*k; d.pieslice([x-bw,cy+0.05*s*k,x+bw,cy+1.45*s*k],180,360,fill=fill,outline=bg,width=max(1,int(s*0.06)))
def scene(w,h,mark=True):
    S=2; im=grad(w*S,h*S); d=ImageDraw.Draw(im)
    u=min(w,h)*S
    people(d,w*S/2,h*S/2+u*0.12,u*0.16,INK,BOT)
    heart(d,w*S/2,h*S/2-u*0.2,u*0.11,INK)
    return im.resize((w,h),Image.LANCZOS)
def mark(w,h,transparent=True):
    S=4; im=Image.new('RGBA',(w*S,h*S),(0,0,0,0)); d=ImageDraw.Draw(im)
    u=min(w,h)*S
    d.ellipse([w*S/2-u*0.48,h*S/2-u*0.48,w*S/2+u*0.48,h*S/2+u*0.48],fill=INK+(255,))
    heart(d,w*S/2,h*S/2+u*0.02,u*0.27,(255,255,255,255))
    im=im.resize((w,h),Image.LANCZOS)
    if not transparent:
        bg=Image.new('RGBA',(w,h),(255,255,255,255)); bg.alpha_composite(im); im=bg.convert('RGB')
    return im
os.makedirs(OUT+'/Images',exist_ok=True)
scene(890,890).save(OUT+'/Images/figma-hero-img.webp',quality=82)
scene(1083,607).save(OUT+'/Images/Volunteer-with-Us.webp',quality=82)
scene(578,386).save(OUT+'/Images/support-free-for-charity.webp',quality=82)
scene(1200,630).save(OUT+'/Images/og-image.png',optimize=True)
# logo: neutral round mark on a transparent 686x234 canvas (left-aligned like a logo)
lg=Image.new('RGBA',(686,234),(0,0,0,0)); lg.alpha_composite(mark(234,234),(0,0)); lg.save(OUT+'/Images/logo.webp',quality=90)
mark(32,32).save(OUT+'/icon.png'); mark(180,180,False).save(OUT+'/apple-icon.png')
mark(192,192).save(OUT+'/android-chrome-192x192.png'); mark(512,512).save(OUT+'/android-chrome-512x512.png')
mark(512,512).save(OUT+'/web-app-manifest-512x512.png')
mark(48,48).save(OUT+'/favicon.ico',sizes=[(16,16),(32,32),(48,48)])
