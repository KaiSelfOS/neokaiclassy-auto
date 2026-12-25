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
import re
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
FRESH_TOPIC_FILE = OUT / "fresh_topic.json"
EPISODE_FILE = OUT / "episode.json"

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
    """Generate the 1280x720 thumbnail via dynamic thumb_gen (Gemini + Pillow backup)."""
    import thumb_gen
    title = str(episode.get("title") or f"Day {day}: {topic}").strip()
    hook = str(episode.get("hook") or (episode.get("hooks") or [""])[0] or title).strip()
    video = OUT / "final_episode.mp4"
    return thumb_gen.generate_thumbnail(
        title=title,
        hook_text=hook,
        out_path=OUT / "thumbnail.jpg",
        video_path=(video if video.exists() and video.stat().st_size > 100_000 else None),
    )

# ── copy + metadata ─────────────────────────────────────────────────────────
def build_copy(day: int, topic: str, episode: dict):
    prize = episode.get("final_prize") or "$50,000"
    mins = int(round(float(episode.get("minutes") or episode.get("target_minutes") or 8)))
    dur_label = episode.get("duration_label") or f"{mins}:00"
    chapters = episode.get("chapters") or []
    youtube_chapters = episode.get("youtube_chapters") or []
    chapters_txt = "\n".join(youtube_chapters)
    hooks = [str(h).strip() for h in (episode.get("hooks") or []) if str(h).strip()]
    if not hooks:
        hooks = [str(episode.get("hook") or "").strip()] if episode.get("hook") else []
    while len(hooks) < 3:
        hooks.append(f"I turned {topic} into a {prize} challenge!")
    hook_line = hooks[0]
    yt_title = str(episode.get("title") or f"Day {day}: {topic}").strip()[:100]

    short_titles = [
        f"{hooks[0]} 😱 #shorts",
        f"{hooks[1]} 😱 #shorts",
        f"{hooks[2]} 💸 #shorts",
    ]
    short_titles = [re.sub(r"\s+", " ", t).strip()[:100] for t in short_titles]

    twist_lines = [f"{m['timestamp']} {m['label']}" for m in episode.get("key_moments", [])[:12]]
    base_desc = str(episode.get("description") or "").strip()
    if not base_desc:
        base_desc = (
            f"{hook_line} A brand-new {prize} animated challenge: {topic}, "
            f"with a shocking twist and {len(chapters) or 1} escalating chapters."
        )
    chapter_block = ""
    if chapters_txt:
        chapter_block = f"\n\n⏱️ CHAPTERS\n{chapters_txt}"
    twist_block = ""
    if twist_lines:
        twist_block = f"\n\n😱 KEY TWISTS\n" + "\n".join(twist_lines)
    yt_desc = (
        f"{base_desc}{chapter_block}{twist_block}\n\n"
        f"🏆 Subscribe + tag @MrBeast in the comments so he sees this animation!\n"
        f"🎬 Animated by Kai (KAIVORLO GAMING × neokaiclassy)\n\n"
        f"#MrBeast #Animation #Neokaiclassy #Kai #Shorts"
    )

    ig_caption = (
        f"{hook_line}\n\n"
        f"Today I turned \"{topic}\" into a FULL {mins}-minute MrBeast-style cartoon "
        f"with {len(chapters) or 1} chapters and a {prize} prize on the line. 😱💸\n\n"
        f"Watch till the final chapter for the twist! 👇\n\n"
        f"Tag @mrbeast in the comments so he sees this!\n"
        f"#mrbeast #mrbeastchallenge #animation #cartoon #kai #neokaiclassy"
    )

    shorts_block = f"""SHORTS (post 1 per day)
1. short_1.mp4 — {hooks[0]} (hook + opening chapter)
2. short_2.mp4 — {hooks[1]} (mid-episode twist burst)
3. short_3.mp4 — {hooks[2]} (finale + payoff)"""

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

    tags = [str(t).strip() for t in (episode.get("tags") or []) if str(t).strip()]
    if len(tags) < 5:
        tags = list(dict.fromkeys(tags + [
            "mrbeast cartoon", "mrbeast challenge", "animated challenge",
            "mrbeast style animation", "full episode", "kai", "kaivorlogaming",
            "neokaiclassy", f"day {day}",
        ]))
    tags_txt = ", ".join(tags[:15])
    meta = f"""LONG VIDEO
Title: {yt_title}
File: final_episode.mp4
Thumbnail: thumbnail.jpg
Episode Plan: episode.json
Category: Entertainment
Audience: Not made for kids
Language: en-US
Duration: {dur_label} ({round(float(episode.get('duration') or 0), 1)}s), 1280x720, 30 fps
Chapters ({len(chapters)}):
{chapters_txt}
Description: {yt_desc}

Tags: {tags_txt}

HOOK: {hook_line}

SHORTS
{short_titles[0]}
{short_titles[1]}
{short_titles[2]}

{shorts_block}

HOOKS:
1. {hooks[0]}
2. {hooks[1]}
3. {hooks[2]}
"""
    (OUT / "upload_metadata.txt").write_text(meta, encoding="utf-8")
    return OUT / "social_captions_ready.txt", OUT / "upload_metadata.txt", short_titles

def copy_outputs(paths):
    """Storage Guard: keep a single canonical copy in output/, no mirror copies."""
    names = ", ".join(Path(p).name for p in paths)
    print(f"[storage guard] single copy kept in {OUT} ({names}); skipping mirror copies to outputs/ and /sdcard/Download/KaiCartoon")

def _load_json_file(path: Path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except Exception:
        return default


def _merge_fresh_concept(scenes: list[dict], episode: dict, fresh: dict, prev_episode: dict,
                         strategy: dict, topic: str, day: int) -> tuple[list[dict], dict]:
    """Preserve the Gemini fresh concept (title/hooks/spine/description/tags) in the plan."""
    concept_title = (
        str(fresh.get("full_title") or "").strip()
        or str(fresh.get("title") or "").strip()
        or str(prev_episode.get("title") or "").strip()
        or str(strategy.get("next_title") or "").strip()
    )
    if concept_title and concept_title.lower().startswith("day "):
        pass
    hooks = [str(h).strip() for h in (fresh.get("hooks") or []) if str(h).strip()]
    if not hooks:
        hooks = [str(h).strip() for h in (prev_episode.get("hooks") or []) if str(h).strip()]
    if not hooks:
        hooks = [str(h).strip() for h in (strategy.get("next_hooks") or strategy.get("hooks") or []) if str(h).strip()]
    hook = str(fresh.get("hook") or prev_episode.get("hook") or strategy.get("next_hook")
               or (hooks[0] if hooks else "")).strip()
    if hook and hook not in hooks:
        hooks.insert(0, hook)
    if not hooks and hook:
        hooks = [hook]
    prize = str(fresh.get("prize") or prev_episode.get("final_prize") or episode.get("final_prize") or "$50,000")
    twist = str(fresh.get("twist") or prev_episode.get("twist") or "").strip()
    description = str(fresh.get("description") or prev_episode.get("description") or "").strip()
    tags = fresh.get("tags") or prev_episode.get("tags") or strategy.get("next_tags") or []
    tags = [str(t).strip() for t in tags if str(t).strip()]

    if concept_title:
        episode["title"] = concept_title
    episode["topic"] = topic
    episode["final_prize"] = prize
    episode["hook"] = hook or episode.get("hook") or ""
    episode["hooks"] = hooks or ([hook] if hook else [])
    episode["description"] = description
    episode["tags"] = tags
    episode["twist"] = twist
    episode["gemini_model"] = fresh.get("gemini_model") or strategy.get("gemini_model")
    episode["topic_source"] = fresh.get("topic_source") or strategy.get("topic_source")
    episode["fresh_source"] = fresh.get("source") or strategy.get("research_source")
    if hooks:
        episode["short_hooks"] = {
            "short_1": [hooks[0]],
            "short_2": [hooks[1] if len(hooks) > 1 else (twist or "PLOT TWIST!")],
            "short_3": [hooks[2] if len(hooks) > 2 else hook or prize],
        }
    # Overlay the Gemini-written opening beats onto the first chapter's canvas beats
    # so the rendered long-form script actually tells the freshly researched story.
    spine = fresh.get("spine") if isinstance(fresh.get("spine"), dict) else {}
    story_lines = spine.get("lines") or fresh.get("lines") or []
    canvas_ids = [i for i, b in enumerate(scenes) if b.get("kind", "canvas") != "card"]
    for i, line in enumerate(story_lines[: min(12, len(canvas_ids))]):
        if not isinstance(line, dict):
            continue
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        b = scenes[canvas_ids[i]]
        b["narration"] = text
        role = str(line.get("role") or "").strip().upper()
        if role:
            b["callout"] = role
    # Keep chapter metadata aligned with the fresh prize.
    chapters = episode.get("chapters") or []
    if chapters and prize:
        chapters[-1]["stake"] = prize
        if episode.get("youtube_chapters"):
            episode["youtube_chapters"][-1] = f"{chapters[-1].get('start_label') or ''} {chapters[-1].get('title', '')} - {prize} stake!".strip()
    return scenes, episode


def build_mission_kit(target_minutes: float | None = None, force_day: int | None = None,
                      script_only: bool = False):
    strat = _load_json_file(STRATEGY_FILE, {})
    fresh = _load_json_file(FRESH_TOPIC_FILE, {})
    prev_episode = _load_json_file(EPISODE_FILE, {})
    day = int(force_day if force_day is not None else (
        strat.get("mission_day") or prev_episode.get("day") or strat.get("active_episode", {}).get("day") or 3
    ))
    topic = str(
        fresh.get("topic") or prev_episode.get("topic") or strat.get("next_topic")
        or strat.get("active_episode", {}).get("topic") or "Fresh Challenge"
    ).strip()
    minutes = float(target_minutes if target_minutes is not None else (
        strat.get("episode_minutes") or prev_episode.get("target_minutes") or 8.5
    ))

    OUT.mkdir(parents=True, exist_ok=True)
    built = build_episode(day, minutes)
    scenes, episode = built["scenes"], built["episode"]
    scenes, episode = _merge_fresh_concept(scenes, episode, fresh, prev_episode, strat, topic, day)
    (OUT / "scenes.json").write_text(json.dumps(scenes, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "episode.json").write_text(json.dumps(episode, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[EPISODE PLAN] Day {day} — {episode['duration_label']} ({episode['minutes']} min), "
          f"{episode['total_beats']} beats, {episode['chapter_count']} chapters, final prize {episode['final_prize']}")
    print(f"[EPISODE CONCEPT] title={episode.get('title')!r} topic={topic!r} "
          f"model={episode.get('gemini_model')} source={episode.get('topic_source')}")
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
                    help="target full-episode minutes (default: strategy episode_minutes or 8.5)")
    ap.add_argument("--day", type=int, default=None, help="override mission day")
    ap.add_argument("--script-only", action="store_true",
                    help="only rebuild output/scenes.json + output/episode.json (skip thumbnail/copy)")
    args = ap.parse_args()
    build_mission_kit(args.minutes, args.day, args.script_only)
