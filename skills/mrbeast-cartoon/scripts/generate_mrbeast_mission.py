#!/usr/bin/env python3
"""MrBeast-style full-episode mission kit.

Builds a dynamic 20-40+ minute multi-act episode script, an original-style
high-CTR animated MrBeast host thumbnail, dynamic YouTube chapter timestamps,
social captions and upload metadata.

Outputs
-------
output/scenes.json                  full multi-act beat list (canvas 3.0s / card 2.0s)
output/episode.json                 chapter plan, durations, YouTube chapters, short windows
output/thumbnail.jpg                (1280x720) giant expressive MrBeast host + stakes prop + 3-word hook
output/social_captions_ready.txt    YouTube + Reels copy-and-paste captions with timestamps
output/upload_metadata.txt          long video / Shorts metadata pointing at final_episode.mp4
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from episode_script import build_episode  # noqa: E402

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE.parents[1]
OUT = BASE / "output"
FONT = BASE / "assets" / "fonts" / "LilitaOne-Regular.ttf"
STRATEGY_FILE = OUT / "strategy.json"

INK = (8, 9, 13)
YELLOW = (255, 230, 0)
WHITE = (255, 255, 255)
CYAN = (0, 240, 255)
GREEN = (30, 224, 124)
RED = (255, 43, 43)
ORANGE = (255, 128, 24)
BLUE = (28, 125, 255)
BLUE_D = (11, 67, 201)
BLUE_L = (84, 166, 255)
SKIN = (242, 178, 127)
SKIN_D = (217, 143, 95)
SKIN_L = (255, 208, 164)
HAIR = (74, 44, 26)
BEARD = (56, 34, 20)
BEARD_HI = (95, 62, 38)

W, H = 1920, 1080  # design canvas, exported at 1280x720
EXPORT_W, EXPORT_H = 1280, 720


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT), size)


def hgrad(width, height, stops):
    """Horizontal multi-stop gradient."""
    img = Image.new("RGB", (width, 1))
    px = img.load()
    for x in range(width):
        k = x / max(1, width - 1)
        for i in range(len(stops) - 1):
            a, ca = stops[i]
            b, cb = stops[i + 1]
            if a <= k <= b:
                u = (k - a) / max(1e-6, b - a)
                px[x, 0] = tuple(int(ca[j] * (1 - u) + cb[j] * u) for j in range(3))
                break
    return img.resize((width, height))


def vgrad(width, height, top, bottom):
    img = Image.new("RGB", (1, height))
    px = img.load()
    for y in range(height):
        k = y / max(1, height - 1)
        px[0, y] = tuple(int(top[i] * (1 - k) + bottom[i] * k) for i in range(3))
    return img.resize((width, height))


def paste_text(canvas: Image.Image, text: str, fnt, xy, fill, stroke_w=18, stroke_fill=INK,
               shadow=(14, 16), angle=0.0, anchor="mm", outline_extra=None, max_w=None):
    """Draw stroked + shadowed + optionally rotated text onto an RGBA canvas."""
    if max_w:
        tw = fnt.getlength(text)
        if tw > max_w:
            fnt = font(max(24, int(fnt.size * max_w / tw)))
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    bbox = probe.textbbox((0, 0), text, font=fnt, stroke_width=stroke_w)
    pad = 46 + stroke_w
    tw = bbox[2] - bbox[0] + pad * 2
    th = bbox[3] - bbox[1] + pad * 2
    layer = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ox, oy = pad - bbox[0], pad - bbox[1]

    sh = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ds = ImageDraw.Draw(sh)
    ds.text((ox + shadow[0], oy + shadow[1]), text, font=fnt, fill=(0, 0, 0, 215),
            stroke_width=stroke_w, stroke_fill=(0, 0, 0, 215))
    layer = Image.alpha_composite(layer, sh)
    dl = ImageDraw.Draw(layer)

    dl.text((ox, oy), text, font=fnt, fill=stroke_fill + (255,), stroke_width=stroke_w,
            stroke_fill=stroke_fill + (255,))
    if outline_extra:
        dl.text((ox, oy), text, font=fnt, fill=outline_extra + (255,),
                stroke_width=max(2, stroke_w - 12), stroke_fill=outline_extra + (255,))
    dl.text((ox, oy), text, font=fnt, fill=fill + (255,))
    if angle:
        layer = layer.rotate(angle, resample=Image.BICUBIC, expand=True)

    lw, lh = layer.size
    px, py = xy
    if anchor == "lm":
        pos = (int(px - pad), int(py - lh / 2))
    elif anchor == "rm":
        pos = (int(px - lw + pad), int(py - lh / 2))
    else:
        pos = (int(px - lw / 2), int(py - lh / 2))
    canvas.alpha_composite(layer, pos)
    return fnt.size


def starburst(draw: ImageDraw.ImageDraw, cx, cy, r_out, r_in, points, fill, outline=INK, width=14, rot=0.0):
    pts = []
    for i in range(points * 2):
        ang = rot + i * math.pi / points
        r = r_out if i % 2 == 0 else r_in
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    draw.polygon(pts, fill=fill)
    draw.line(pts + [pts[0]], fill=outline, width=width, joint="curve")
    for i in range(len(pts)):
        draw.line([pts[i], pts[(i + 1) % len(pts)]], fill=outline, width=width)


def radial_glow(canvas: Image.Image, cx, cy, r, color, alpha, blur=55):
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    steps = 7
    for i in range(steps, 0, -1):
        k = i / steps
        rr = r * k
        a = int(alpha * (1 - k * 0.78))
        gd.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=color + (a,))
    glow = glow.filter(ImageFilter.GaussianBlur(blur))
    return Image.alpha_composite(canvas, glow)


def build_host_layer() -> Image.Image:
    """Draw the giant expressive animated MrBeast host (blue hoodie, beard, shock face)."""
    lw, lh = 1060, 1220
    layer = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    OUTW = 28

    # ── blue hoodie shoulders ───────────────────────────────────────────────
    d.ellipse([55, 770, 1005, 1600], fill=BLUE, outline=INK, width=OUTW)
    # darker hoodie fold shading on the right
    d.pieslice([620, 820, 1120, 1600], 250, 20, fill=BLUE_D)
    d.ellipse([55, 770, 1005, 1600], outline=INK, width=OUTW)
    # bright left shoulder highlight
    d.arc([86, 802, 974, 1570], 196, 252, fill=BLUE_L, width=24)
    # hood collar behind neck
    d.polygon([(300, 690), (382, 838), (530, 892), (678, 838), (760, 690),
               (670, 640), (530, 760), (390, 640)], fill=BLUE_D, outline=INK, width=24)
    # drawstrings
    for sx in (-34, 34):
        x0 = 530 + sx
        d.line([(x0, 760), (x0 + sx * 1.5, 900)], fill=INK, width=20)
        d.line([(x0, 760), (x0 + sx * 1.5, 900)], fill=WHITE, width=9)
        d.ellipse([x0 + sx * 1.5 - 15, 892, x0 + sx * 1.5 + 15, 922], fill=YELLOW, outline=INK, width=7)
    # chest $ badge
    d.ellipse([438, 930, 622, 1114], fill=YELLOW, outline=INK, width=20)
    paste_text(layer, "$", font(132), (530, 1024), INK, stroke_w=8, stroke_fill=INK,
               shadow=(0, 0), anchor="mm")

    # ── neck + ears ─────────────────────────────────────────────────────────
    d.rounded_rectangle([418, 600, 642, 790], radius=42, fill=SKIN_D, outline=INK, width=24)
    for sx in (-1, 1):
        cx = 530 + sx * 272
        d.ellipse([cx - 52, 330, cx + 52, 505], fill=SKIN, outline=INK, width=24)
        d.arc([cx - 24, 366, cx + 24, 470], 0 if sx > 0 else 180, 180 if sx > 0 else 360,
              fill=SKIN_D, width=10)

    # ── head / face ─────────────────────────────────────────────────────────
    d.ellipse([248, 104, 812, 724], fill=SKIN, outline=INK, width=30)
    # warm cheek / forehead highlight
    d.ellipse([318, 222, 486, 368], fill=SKIN_L)
    for sx in (-1, 1):
        d.ellipse([530 + sx * 196 - 56, 540, 530 + sx * 196 + 56, 610],
                  fill=(255, 180, 130, 130))

    # ── hair cap + sideburns ────────────────────────────────────────────────
    d.ellipse([238, 46, 822, 342], fill=HAIR, outline=INK, width=28)
    for sx in (-1, 1):
        if sx < 0:
            pts = [(244, 250), (322, 284), (314, 442), (252, 424)]
        else:
            pts = [(816, 250), (738, 284), (746, 442), (808, 424)]
        d.polygon(pts, fill=HAIR, outline=INK, width=20)
    # hair swoop highlights + fringe tufts
    d.arc([292, 80, 770, 300], 198, 252, fill=(132, 86, 48), width=20)
    d.arc([348, 104, 700, 268], 205, 246, fill=(132, 86, 48), width=11)
    d.line([(310, 318), (380, 250), (432, 310), (508, 236), (566, 306), (648, 246), (744, 318)],
           fill=INK, width=20, joint="curve")
    d.line([(322, 306), (382, 262), (430, 302), (506, 252), (564, 298), (646, 260), (732, 306)],
           fill=HAIR, width=10, joint="curve")

    # ── beard + moustache ───────────────────────────────────────────────────
    beard_pts = [(260, 398), (272, 530), (332, 654), (416, 732), (530, 762), (644, 732),
                 (728, 654), (788, 530), (800, 398), (752, 470), (704, 556),
                 (632, 606), (530, 624), (428, 606), (356, 556), (308, 470)]
    d.polygon(beard_pts, fill=BEARD, outline=INK, width=26)
    for x0, y0, x1, y1 in [(330, 545, 392, 654), (410, 618, 454, 716), (500, 650, 520, 742),
                           (590, 618, 640, 704), (668, 545, 724, 646)]:
        d.line([(x0, y0), (x1, y1)], fill=BEARD_HI, width=13)

    # ── eyes: huge shocked eyes ─────────────────────────────────────────────
    for ex, px in ((412, 424), (648, 660)):
        d.ellipse([ex - 96, 338, ex + 96, 524], fill=WHITE, outline=INK, width=24)
        d.ellipse([px - 37, 390, px + 37, 468], fill=(24, 31, 50))
        d.ellipse([px - 24, 396, px - 2, 420], fill=WHITE)
        d.ellipse([px + 8, 440, px + 20, 452], fill=WHITE)
    # raised eyebrows
    d.line([(306, 306), (350, 246), (406, 240), (470, 286)], fill=INK, width=34, joint="curve")
    d.line([(590, 286), (654, 240), (710, 246), (754, 306)], fill=INK, width=34, joint="curve")
    d.line([(320, 294), (356, 258), (402, 254), (454, 286)], fill=(58, 34, 18), width=18, joint="curve")
    d.line([(606, 286), (658, 254), (704, 258), (740, 294)], fill=(58, 34, 18), width=18, joint="curve")

    # ── nose ────────────────────────────────────────────────────────────────
    d.line([(530, 464), (492, 532), (530, 554), (568, 532)], fill=INK, width=22, joint="curve")
    d.line([(530, 466), (498, 526), (530, 542)], fill=(170, 100, 66), width=12, joint="curve")
    d.ellipse([510, 520, 532, 548], fill=(255, 255, 255, 110))

    # ── big open shocked mouth ──────────────────────────────────────────────
    d.ellipse([402, 586, 658, 782], fill=(42, 12, 18), outline=INK, width=28)
    d.rounded_rectangle([432, 604, 628, 668], radius=18, fill=WHITE, outline=INK, width=12)
    d.line([(486, 604), (486, 668)], fill=INK, width=5)
    d.line([(540, 604), (540, 668)], fill=INK, width=5)
    d.line([(588, 604), (588, 668)], fill=INK, width=5)
    d.ellipse([464, 704, 600, 766], fill=(255, 109, 125), outline=INK, width=14)
    # moustache over mouth
    d.polygon([(408, 600), (464, 562), (530, 584), (596, 562), (652, 600),
               (596, 632), (530, 612), (464, 632)], fill=(38, 24, 13), outline=INK, width=20)

    # ── sweat drops (shock!) ────────────────────────────────────────────────
    for dx, dy, s in ((266, 196, 1.0), (790, 160, 0.82)):
        drop = Image.new("RGBA", (90, 120), (0, 0, 0, 0))
        dd = ImageDraw.Draw(drop)
        dd.polygon([(45, 8), (74, 62), (45, 110), (16, 62)], fill=(170, 236, 255), outline=(46, 127, 181))
        dd.ellipse([22, 52, 68, 104], fill=(170, 236, 255), outline=(46, 127, 181), width=6)
        dd.ellipse([34, 68, 48, 86], fill=(255, 255, 255, 200))
        drop = drop.resize((int(90 * s), int(120 * s)), Image.LANCZOS)
        layer.alpha_composite(drop, (int(dx - 45 * s), int(dy - 60 * s)))

    # ── rim lighting: yellow right edge + cyan left arc ─────────────────────
    rim = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rd.arc([248, 104, 812, 724], -56, 46, fill=YELLOW + (255,), width=24)
    rd.arc([238, 46, 822, 342], -48, 22, fill=YELLOW + (240,), width=20)
    rd.arc([55, 770, 1005, 1600], -34, 24, fill=YELLOW + (255,), width=26)
    rd.arc([248, 104, 812, 724], 128, 196, fill=CYAN + (210,), width=13)
    rd.arc([55, 770, 1005, 1600], 122, 182, fill=CYAN + (190,), width=16)
    glow = rim.filter(ImageFilter.GaussianBlur(10))
    layer = Image.alpha_composite(layer, glow)
    layer = Image.alpha_composite(layer, rim)

    # slight tilt for attitude
    return layer.rotate(-4.5, resample=Image.BICUBIC, center=(530, 470))


def draw_prop_stopwatch(canvas: Image.Image, cx=242, cy=914, r=128):
    layer = Image.new("RGBA", (360, 390), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    c = 180, 192
    # crown + side button
    d.rounded_rectangle([c[0] - 38, 8, c[0] + 38, 64], radius=14, fill=YELLOW, outline=INK, width=16)
    d.rounded_rectangle([c[0] - 60, 26, c[0] + 60, 52], radius=12, fill=YELLOW, outline=INK, width=12)
    d.polygon([(c[0] + 104, 70), (c[0] + 146, 42), (c[0] + 166, 84), (c[0] + 122, 108)],
              fill=YELLOW, outline=INK, width=12)
    # body
    d.ellipse([c[0] - r - 8, c[1] - r - 8, c[0] + r + 8, c[1] + r + 8], fill=RED, outline=INK, width=24)
    d.ellipse([c[0] - r + 30, c[1] - r + 30, c[0] + r - 30, c[1] + r - 30],
              fill=(248, 251, 255), outline=INK, width=16)
    # ticks
    for i in range(12):
        a = i * math.tau / 12
        r0 = r - 64 if i % 3 == 0 else r - 54
        r1 = r - 40
        d.line([(c[0] + math.cos(a) * r0, c[1] + math.sin(a) * r0),
                (c[0] + math.cos(a) * r1, c[1] + math.sin(a) * r1)],
               fill=INK, width=12 if i % 3 == 0 else 6)
    # hand pointing urgent
    d.line([(c[0], c[1]), (c[0] + 70, c[1] - 88)], fill=RED, width=20)
    d.line([(c[0], c[1]), (c[0] - 54, c[1] - 42)], fill=INK, width=14)
    d.ellipse([c[0] - 22, c[1] - 22, c[0] + 22, c[1] + 22], fill=YELLOW, outline=INK, width=10)
    layer = layer.rotate(7, resample=Image.BICUBIC, expand=True)
    canvas.alpha_composite(layer, (int(cx - layer.width / 2), int(cy - layer.height / 2) + 8))


def draw_prop_briefcase(canvas: Image.Image, cx=640, cy=928):
    layer = Image.new("RGBA", (520, 420), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    # handle
    d.arc([170, 16, 350, 150], 180, 360, fill=INK, width=34)
    d.arc([170, 16, 350, 150], 180, 360, fill=YELLOW, width=16)
    d.rounded_rectangle([78, 76, 442, 366], radius=44, fill=GREEN, outline=INK, width=24)
    d.rounded_rectangle([102, 100, 418, 342], radius=30, outline=(10, 100, 52), width=12)
    # yellow bands
    for x0 in (160, 318):
        d.rounded_rectangle([x0, 80, x0 + 42, 362], radius=8, fill=YELLOW, outline=INK, width=12)
    # clasp
    d.ellipse([224, 186, 296, 258], fill=WHITE, outline=INK, width=14)
    # $ sign
    paste_text(layer, "$", font(118), (260, 228), YELLOW, stroke_w=12, stroke_fill=INK,
               shadow=(0, 0), anchor="mm")
    d.rounded_rectangle([78, 76, 442, 366], radius=44, outline=INK, width=24)
    layer = layer.rotate(-7, resample=Image.BICUBIC, expand=True)
    canvas.alpha_composite(layer, (int(cx - layer.width / 2), int(cy - layer.height / 2)))


def build_thumbnail(day: int, topic: str, episode: dict):
    random.seed(1403 + day)
    prize = episode.get("final_prize", "$1,000,000")
    mins = int(round(float(episode.get("minutes", 30))))

    # ── saturated background: cool left, hot right, radial glows ────────────
    bg = hgrad(W, H, [
        (0.0, (6, 20, 58)), (0.36, (12, 44, 100)), (0.58, (40, 12, 34)),
        (0.78, (150, 18, 22)), (1.0, (255, 74, 18)),
    ]).convert("RGBA")
    canvas = radial_glow(bg, 1380, 470, 620, (255, 214, 40), 125, blur=70)
    canvas = radial_glow(canvas, 280, 580, 460, (0, 230, 255), 75, blur=70)

    # sunburst rays from behind the host
    rays = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rays)
    cx, cy = 1340, 520
    for i in range(44):
        a0 = i * (math.tau / 44)
        a1 = a0 + (math.tau / 88)
        col = (255, 255, 255, 26) if i % 2 == 0 else (255, 230, 0, 20)
        rd.polygon([(cx, cy),
                    (cx + math.cos(a0) * 2400, cy + math.sin(a0) * 2400),
                    (cx + math.cos(a1) * 2400, cy + math.sin(a1) * 2400)], fill=col)
    canvas = Image.alpha_composite(canvas, rays)

    # speed streaks + halftone dots on the left panel
    fx = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fx)
    for i in range(26):
        y = random.randint(20, H - 20)
        x = random.randint(-200, 450)
        ln = random.randint(120, 540)
        col = random.choice([(0, 240, 255, 55), (255, 230, 0, 48), (255, 255, 255, 28)])
        fd.line([(x, y), (x + ln, y - ln * 0.16)], fill=col, width=random.randint(4, 11))
    for gy in range(0, H, 44):
        for gx in range(0, 1080, 44):
            ox = gx + (22 if (gy // 44) % 2 else 0)
            k = gy / H
            r = 3 + 8 * k
            if gx < 1040:
                fd.ellipse([ox - r, gy - r, ox + r, gy + r], fill=(255, 255, 255, 20))
    canvas = Image.alpha_composite(canvas, fx)

    # diagonal hazard stripe footer
    foot = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fdd = ImageDraw.Draw(foot)
    fdd.rectangle([0, H - 58, W, H], fill=(8, 9, 13, 235))
    for x in range(-80, W + 80, 90):
        fdd.polygon([(x, H - 58), (x + 40, H - 58), (x + 74, H), (x + 34, H)], fill=(255, 230, 0, 235))
    fdd.rectangle([0, H - 70, W, H - 58], fill=(255, 230, 0, 255))
    canvas = Image.alpha_composite(canvas, foot)

    # ── LEFT: day badge + full episode tag ──────────────────────────────────
    d = ImageDraw.Draw(canvas)
    # slanted DAY badge
    d.polygon([(66, 48), (432, 40), (404, 178), (34, 186)], fill=RED, outline=INK)
    d.line([(66, 48), (432, 40), (404, 178), (34, 186), (66, 48)], fill=INK, width=18, joint="curve")
    paste_text(canvas, f"DAY {day}", font(116), (226, 110), WHITE, stroke_w=16,
               shadow=(8, 10), angle=1.5, anchor="mm")
    # full length tag
    d = ImageDraw.Draw(canvas)
    d.polygon([(128, 206), (724, 206), (700, 288), (104, 288)], fill=YELLOW, outline=INK)
    d.line([(128, 206), (724, 206), (700, 288), (104, 288), (128, 206)], fill=INK, width=14, joint="curve")
    paste_text(canvas, f"FULL {mins}-MIN EPISODE", font(60), (404, 248), INK, stroke_w=6,
               stroke_fill=YELLOW, shadow=(0, 0), anchor="mm", max_w=540)

    # ── giant 2-3 word hook ─────────────────────────────────────────────────
    paste_text(canvas, "BEAT", font(232), (420, 382), YELLOW, stroke_w=28,
               outline_extra=(255, 130, 0), shadow=(15, 18), angle=-2.5, anchor="mm", max_w=620)
    paste_text(canvas, "THE PRO!", font(186), (460, 556), WHITE, stroke_w=26,
               outline_extra=YELLOW, shadow=(15, 18), angle=-2.0, anchor="mm", max_w=780)

    # ── stakes ribbon ───────────────────────────────────────────────────────
    d = ImageDraw.Draw(canvas)
    ribbon_y = 706
    d.polygon([(92, ribbon_y - 62), (842, ribbon_y - 70), (812, ribbon_y + 66), (62, ribbon_y + 74)],
              fill=GREEN, outline=INK)
    d.line([(92, ribbon_y - 62), (842, ribbon_y - 70), (812, ribbon_y + 66), (62, ribbon_y + 74),
            (92, ribbon_y - 62)], fill=INK, width=18, joint="curve")
    paste_text(canvas, prize, font(98), (452, ribbon_y + 2), YELLOW, stroke_w=14,
               outline_extra=WHITE, shadow=(8, 10), angle=-1.8, anchor="mm", max_w=620)

    # ── stakes props: countdown stopwatch + cash briefcase ──────────────────
    draw_prop_stopwatch(canvas, cy=962, r=116)
    draw_prop_briefcase(canvas, cx=640, cy=976)

    # ── RIGHT: giant expressive animated MrBeast host ───────────────────────
    host = build_host_layer()
    host = host.resize((int(host.width * 1.02), int(host.height * 1.02)), Image.LANCZOS)
    # soft shadow behind host
    sh = host.split()[3].filter(ImageFilter.GaussianBlur(30))
    shadow = Image.new("RGBA", host.size, (0, 0, 0, 0))
    shadow.putalpha(sh.point(lambda a: int(a * 0.55)))
    canvas.alpha_composite(shadow, (854, 42))
    canvas.alpha_composite(host, (830, 14))

    # ── top-right NEW EPISODE tag ───────────────────────────────────────────
    d = ImageDraw.Draw(canvas)
    d.polygon([(1560, 34), (1888, 26), (1900, 118), (1572, 126)], fill=INK, outline=YELLOW)
    d.line([(1560, 34), (1888, 26), (1900, 118), (1572, 126), (1560, 34)], fill=YELLOW, width=12, joint="curve")
    paste_text(canvas, "NEW EPISODE", font(46), (1730, 78), YELLOW, stroke_w=5,
               stroke_fill=INK, shadow=(0, 0), angle=-1.0, anchor="mm", max_w=320)

    # footer mini label (clear of props)
    paste_text(canvas, f"MRBEAST STYLE CARTOON  •  DAY {day} FULL EPISODE", font(34),
               (1204, H - 34), WHITE, stroke_w=5, shadow=(0, 0), anchor="rm", max_w=900)

    # ── contrast/saturation punch + export 1280x720 ─────────────────────────
    out = canvas.convert("RGB")
    out = ImageEnhance.Color(out).enhance(1.22)
    out = ImageEnhance.Contrast(out).enhance(1.10)
    out = ImageEnhance.Brightness(out).enhance(1.02)
    out = out.resize((EXPORT_W, EXPORT_H), Image.LANCZOS)
    out = out.filter(ImageFilter.UnsharpMask(radius=1.6, percent=115, threshold=2))
    thumb_path = OUT / "thumbnail.jpg"
    out.save(thumb_path, quality=94, subsampling=0, optimize=True)
    return thumb_path


# ── copy + metadata ─────────────────────────────────────────────────────────
def build_copy(day: int, topic: str, episode: dict):
    prize = episode["final_prize"]
    mins = int(round(float(episode["minutes"])))
    dur_label = episode["duration_label"]
    chapters = episode["youtube_chapters"]
    chapters_txt = "\n".join(chapters)
    hook_line = "I'm Kai — animating EVERY MrBeast challenge until he meets me!"
    yt_title = f"Day {day}: Beat The Pro, Win {prize}! (Full {mins}-Min MrBeast Challenge Cartoon)"

    hooks = episode.get("short_hooks", {})
    h1 = " ".join(hooks.get("short_1", ["BEAT THE PRO!", f"WIN {prize}!"]))
    h2 = " ".join(hooks.get("short_2", ["PLOT TWIST!", "NO WAY!"]))
    h3 = " ".join(hooks.get("short_3", ["CASH MOUNTAIN!", f"{prize} FINALE!"]))
    short_titles = [
        f"{h1} 😱 #shorts",
        f"{h2} 😱 #shorts",
        f"{h3} 💸 #shorts",
    ]

    ch_titles = [c["title"] for c in episode["chapters"]]
    twist_lines = [f"{m['timestamp']} {m['label']}" for m in episode.get("key_moments", [])[:12]]
    yt_desc = f"""Day {day} of animating EVERY MrBeast challenge until MrBeast actually meets me! 🔥
Today's challenge: {topic}

A rookie goes head-to-head with a pro legend across {len(ch_titles)} insane chapters for {prize}. Escalating rounds, glue floors, laser vaults, moving mazes, a fake bell, robot relays, a cash volcano... and a brand-new twist in every single chapter!
Full episode length: {dur_label} ({mins}+ minutes of animated MrBeast-style chaos).

⏱️ CHAPTERS
{chapters_txt}

😱 KEY TWISTS
{chr(10).join(twist_lines) if twist_lines else "Plot twists in every chapter!"}

🏆 Subscribe + tag @MrBeast in the comments so he sees this animation!
💼 Business / collabs: My boss Kai is busy animating — DM @kaivorlo on Instagram or email neokaiclassy@gmail.com
🎬 Animated by Kai (KAIVORLO GAMING × neokaiclassy)

#MrBeast #Animation #Neokaiclassy #Kai #Shorts"""

    ig_caption = f"""Day {day} of animating EVERY @mrbeast video until MrBeast meets me! 🔥🎬

I'm Kai, and today I turned "{topic}" into a FULL {mins}-minute MrBeast-style cartoon: {len(ch_titles)} chapters, escalating rounds, and a {prize} prize on the line. Glue floor traps, laser vaults, fake bells, cash volcanoes... and a new plot twist in every chapter! 😱💸

Chapters:
{chr(10).join(f"• {c['title']} ({c['stake']})" for c in episode['chapters'])}

Watch till the final chapter for the twist! 👇

Tag @mrbeast in the comments so he sees this!
💼 My boss is busy building the next episode — DM us or email (neokaiclassy@gmail.com) for collabs, sponsors & custom animations!

#mrbeast #mrbeastchallenge #animation #cartoon #kai #kaivorlogaming #neokaiclassy #viralreels #reels #animated"""

    shorts_block = f"""SHORTS (post 1 per day)
1. short_1.mp4 — {h1} (hook + opening chapter)
2. short_2.mp4 — {h2} (mid-episode twist burst)
3. short_3.mp4 — {h3} (finale + CTA)"""

    social = f"""=== YOUTUBE TITLE ===
{yt_title}

=== YOUTUBE DESCRIPTION ===
{yt_desc}

=== INSTAGRAM & FACEBOOK REELS CAPTION ===
{ig_caption}

=== SHORTS TITLES ===
{short_titles[0]}
{short_titles[1]}
{short_titles[2]}

{shorts_block}
"""
    (OUT / "social_captions_ready.txt").write_text(social, encoding="utf-8")

    has_auth = (BASE / "auth" / "browser_profile").exists() and any((BASE / "auth" / "browser_profile").iterdir())
    status = ("Auth profile found — run scripts/multi_platform_upload.py to publish."
              if has_auth else
              "Pending one-time social login in auth/browser_profile. Run scripts/multi_platform_upload.py to queue/upload.")
    meta = f"""LONG VIDEO
Title: {yt_title}
File: final_episode.mp4
Thumbnail: thumbnail.jpg
Episode Plan: episode.json
Category: Entertainment
Audience: Not made for kids
Language: English
Duration: {dur_label} ({round(float(episode['duration']), 1)}s), 1920x1080, 30 fps
Chapters ({len(chapters)}):
{chapters_txt}
Description: {yt_desc}

Tags: mrbeast cartoon, mrbeast challenge, beat the pro, {prize.lower()} challenge, animated challenge, funny cartoon, mrbeast style animation, full episode, kai, kaivorlogaming, neokaiclassy, day {day}

SHORTS
{short_titles[0]}
{short_titles[1]}
{short_titles[2]}

{shorts_block}

HOOKS:
1. {hook_line} Today: 1 pro vs a rookie for {prize}!
2. {hook_line} {h2}
3. {hook_line} {h3}

UPLOAD STATUS: {status}
"""
    (OUT / "upload_metadata.txt").write_text(meta, encoding="utf-8")
    return OUT / "social_captions_ready.txt", OUT / "upload_metadata.txt", short_titles


def copy_outputs(paths):
    targets = [ROOT / "outputs", Path("/sdcard/Download/KaiCartoon")]
    for dst_dir in targets:
        try:
            if dst_dir.exists() and os.access(dst_dir, os.W_OK):
                for p in paths:
                    shutil.copy2(p, dst_dir / p.name)
                print(f"[copy] -> {dst_dir}")
            else:
                print(f"[skip copy] {dst_dir} not writable/present")
        except Exception as e:
            print(f"[warn] copy to {dst_dir} failed: {e}")


def build_mission_kit(target_minutes: float | None = None, force_day: int | None = None,
                      script_only: bool = False):
    strat = json.loads(STRATEGY_FILE.read_text(encoding="utf-8")) if STRATEGY_FILE.exists() else {}
    day = int(force_day if force_day is not None else strat.get("mission_day", 3))
    topic = strat.get("next_topic", "Beat Professional Athlete, Win $100,000")
    minutes = float(target_minutes if target_minutes is not None else strat.get("episode_minutes", 30))

    OUT.mkdir(parents=True, exist_ok=True)
    built = build_episode(day, minutes)
    scenes, episode = built["scenes"], built["episode"]
    (OUT / "scenes.json").write_text(json.dumps(scenes, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "episode.json").write_text(json.dumps(episode, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[EPISODE PLAN] Day {day} — {episode['duration_label']} ({episode['minutes']} min), "
          f"{episode['total_beats']} beats, {episode['chapter_count']} chapters, final prize {episode['final_prize']}")
    for ch in episode["chapters"]:
        print(f"  ch{ch['index']:02d} {ch['start']/60:5.2f}-{ch['end']/60:5.2f} min  "
              f"{ch['title']}  ({ch['stake']}, {ch['rounds']} rounds)")
    if script_only:
        print(f"[script-only] scenes -> {OUT / 'scenes.json'}")
        print(f"[script-only] episode -> {OUT / 'episode.json'}")
        return scenes, episode

    thumb = build_thumbnail(day, topic, episode)
    social, meta, short_titles = build_copy(day, topic, episode)
    print(f"[MISSION KIT READY] Day {day} — {topic}")
    print(f"  thumbnail : {thumb} ({thumb.stat().st_size/1024:.0f} KB)")
    print(f"  captions  : {social}")
    print(f"  metadata  : {meta}")
    copy_outputs([thumb, social, meta, OUT / "episode.json"])
    return scenes, episode


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Build dynamic MrBeast full-episode plan + thumbnail kit")
    ap.add_argument("--minutes", type=float, default=None,
                    help="target full-episode minutes (default: strategy episode_minutes or 30)")
    ap.add_argument("--day", type=int, default=None, help="override mission day")
    ap.add_argument("--script-only", action="store_true",
                    help="only rebuild output/scenes.json + output/episode.json (skip thumbnail/copy)")
    args = ap.parse_args()
    build_mission_kit(args.minutes, args.day, args.script_only)
