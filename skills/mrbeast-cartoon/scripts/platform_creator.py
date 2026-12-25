#!/usr/bin/env python3
"""A2Z Platform Creator — strategy.json -> native YouTube / Instagram / Facebook packages.

Reads output/strategy.json (+ output/episode.json / scenes.json when present) and
builds three separate, platform-native packages under output/packages/<run_id>/:

  youtube/   9:16 clip (720x1280 H.264 CRF24, 30-60s) + curiosity title <60 chars,
             SEO description, 12-15 tags, #Shorts
  instagram/ 9:16 Reel clip + 4 clean 1080x1350 carousel PNG slides + hook caption,
             5-8 niche hashtags, save/share CTA
  facebook/  9:16 Reel clip + shareable text post ending with a comment-driving question

Storage Guard
  * Single copy only inside output/packages/<run_id>/ (never mirrored to outputs/ or sdcard).
  * Clips are lightweight 720p CRF24, 30-60s.
  * --dry-run builds metadata + carousel PNGs only and prints planned clip specs;
    it never renders full/large videos.
  * Temp work dir is output/tmp_a2z and is removed immediately after rendering.

Usage:
  python3 scripts/platform_creator.py --dry-run
  python3 scripts/platform_creator.py                    # renders 3 lightweight 9:16 clips
  python3 scripts/platform_creator.py --source /path/to/episode.mp4 --min-free-mb 400
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import shorts_render as sr
import shorts_story as ss
import storage_guard as sg

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE.parents[1]
OUT = BASE / "output"
PACKAGES = OUT / "packages"
TMP_A2Z = OUT / "tmp_a2z"
FONT_PATH = BASE / "assets" / "fonts" / "LilitaOne-Regular.ttf"
STRATEGY_PATH = OUT / "strategy.json"
EPISODE_PATH = OUT / "episode.json"
SCENES_PATH = OUT / "scenes.json"
STYLE_CONFIG_REL = "config/shorts_style.json"
STYLE_CONFIG_PATH = BASE / STYLE_CONFIG_REL
LATEST_POINTER = PACKAGES / "latest_run.json"

# Palette
NAVY = (8, 13, 30)
NAVY2 = (25, 22, 58)
CARD = (19, 27, 58)
CARD2 = (27, 37, 78)
GOLD = (255, 209, 42)
YELLOW = (255, 231, 0)
WHITE = (249, 247, 240)
MUTED = (178, 187, 214)
RED = (255, 82, 64)
LINE = (48, 60, 108)


def now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def log(msg: str) -> None:
    print(f"[platform_creator] {msg}", flush=True)


def load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def title_word_fix(s: str) -> str:
    keep_upper = {"vs", "vs.", "vip", "ai", "usa", "uk", "tv", "ok"}
    out = []
    for w in str(s).strip().split():
        lw = w.lower()
        if lw in keep_upper:
            out.append(w.upper() if lw in {"vs", "vs."} else w)
        elif w.isupper() and len(w) > 1:
            out.append(w.capitalize())
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


def clean_hook(h: str) -> str:
    h = str(h or "").strip()
    h = re.sub(r"\s*…\s*", " ", h)
    return h


def fit_single_line(draw: ImageDraw.ImageDraw, text: str, max_width: float, start: int, minimum: int = 28) -> int:
    size = start
    while size > minimum:
        f = ImageFont.truetype(str(FONT_PATH), size)
        if draw.textlength(text, font=f) <= max_width:
            return size
        size -= 2
    return minimum


def wrap_lines(draw: ImageDraw.ImageDraw, text: str, fnt: ImageFont.FreeTypeFont, max_width: float) -> list[str]:
    words = str(text).split()
    lines, cur = [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if cur and draw.textlength(test, font=fnt) > max_width:
            lines.append(cur)
            cur = w
        else:
            cur = test
    if cur:
        lines.append(cur)
    return lines


def fit_wrapped(draw: ImageDraw.ImageDraw, text: str, max_width: float, max_lines: int,
                start: int = 56, minimum: int = 26) -> tuple[int, list[str]]:
    size = start
    while size > minimum:
        f = ImageFont.truetype(str(FONT_PATH), size)
        lines = wrap_lines(draw, text, f, max_width)
        if len(lines) <= max_lines:
            return size, lines
        size -= 2
    f = ImageFont.truetype(str(FONT_PATH), minimum)
    return minimum, wrap_lines(draw, text, f, max_width)


def draw_wrapped(draw, text, max_width, x, y, fill, start=50, max_lines=3, spacing=1.08,
                 minimum=26, align="left") -> int:
    size, lines = fit_wrapped(draw, text, max_width, max_lines, start=start, minimum=minimum)
    f = ImageFont.truetype(str(FONT_PATH), size)
    lh = int(size * spacing)
    for line in lines:
        if align == "center":
            w = draw.textlength(line, font=f)
            draw.text((x + (max_width - w) / 2, y), line, font=f, fill=fill)
        else:
            draw.text((x, y), line, font=f, fill=fill)
        y += lh
    return y


def draw_pill(draw, x, y, text, size=30, fill=GOLD, text_fill=NAVY, pad_x=26, pad_y=14,
              align_right=False) -> tuple[int, int, int, int]:
    f = ImageFont.truetype(str(FONT_PATH), size)
    tw = draw.textlength(text, font=f)
    w = int(tw + pad_x * 2)
    h = int(size + pad_y * 2)
    if align_right:
        x = x - w
    draw.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=fill)
    draw.text((x + w / 2, y + h / 2 - 1), text, font=f, fill=text_fill, anchor="mm")
    return (x, y, x + w, y + h)


def make_bg(accent=GOLD) -> Image.Image:
    w, h = 1080, 1350
    img = Image.new("RGB", (w, h), NAVY)
    d = ImageDraw.Draw(img)
    top, bot = NAVY, NAVY2
    for y in range(h):
        t = y / (h - 1)
        c = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3))
        d.line((0, y, w, y), fill=c)
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.ellipse((700, -260, 1360, 400), fill=accent + (28,))
    od.ellipse((-300, 980, 460, 1740), fill=(70, 100, 255, 30))
    # subtle diagonal texture lines
    for i in range(-h, w, 96):
        od.line((i, 0, i + h, h), fill=(255, 255, 255, 7), width=14)
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    return img


def draw_footer(draw, idx: int, total: int, handle: str) -> None:
    y = 1276
    draw.rectangle((72, 1248, 1008, 1250), fill=LINE)
    draw.text((72, y), handle, font=ImageFont.truetype(str(FONT_PATH), 27), fill=MUTED)
    x = 1008 - (total - 1) * 30
    for i in range(total):
        color = GOLD if i == idx else (70, 82, 130)
        draw.ellipse((x - 8, y + 8, x + 8, y + 24), fill=color)
        x += 30


# ─────────────────────────────────────────────────────────────────────────────
# Carousel slide renderers (clean 1080x1350 PNGs)
def render_cover_slide(content: dict, path: Path) -> None:
    img = make_bg()
    d = ImageDraw.Draw(img)
    draw_pill(d, 72, 72, f"DAY {content['day']}  •  MRBEAST STYLE ANIMATION", 29, GOLD, NAVY)
    d.text((1008, 86), "1/4", font=ImageFont.truetype(str(FONT_PATH), 34), fill=MUTED, anchor="ra")
    d.text((72, 236), "THE CHALLENGE", font=ImageFont.truetype(str(FONT_PATH), 38), fill=GOLD)

    raw_title = content["clean_title"].rstrip("!")
    parts = [p.strip() for p in re.split(r",\s+", raw_title) if p.strip()]
    y = 306
    for i, part in enumerate(parts[:3]):
        up = part.upper()
        size = fit_single_line(d, up, 936, 128, 62)
        f = ImageFont.truetype(str(FONT_PATH), size)
        d.text((72, y), up, font=f, fill=WHITE if i == 0 else GOLD)
        y += int(size * 1.04)
    y += 16
    d.rounded_rectangle((72, y, 292, y + 12), radius=6, fill=RED)
    y += 68
    hook = content["cover_sub"]
    draw_wrapped(d, hook, max_width=900, x=72, y=min(max(y, 690), 800), fill=WHITE,
                 start=54, max_lines=3, spacing=1.12, minimum=34)

    # Bottom swipe card
    card_y = 1036
    d.rounded_rectangle((72, card_y, 1008, card_y + 156), radius=34, fill=GOLD)
    f = ImageFont.truetype(str(FONT_PATH), 54)
    d.text((540, card_y + 56), "SWIPE FOR THE 7 TWISTS", font=f, fill=NAVY, anchor="mm")
    d.text((540, card_y + 112), "SAVE THIS POST  •  SHARE IT", font=ImageFont.truetype(str(FONT_PATH), 30),
           fill=(70, 52, 0), anchor="mm")
    draw_footer(d, 0, 4, content["handle"])
    img.save(path, "PNG", optimize=True)


def render_chapters_slide(content: dict, path: Path) -> None:
    img = make_bg(accent=(255, 120, 64))
    d = ImageDraw.Draw(img)
    draw_pill(d, 72, 72, "THE GAUNTLET", 30, GOLD, NAVY)
    d.text((1008, 86), "2/4", font=ImageFont.truetype(str(FONT_PATH), 34), fill=MUTED, anchor="ra")
    title = f"{len(content['chapters'])} CHAPTERS. ONE SHOT."
    size = fit_single_line(d, title, 936, 82, 48)
    d.text((72, 186), title, font=ImageFont.truetype(str(FONT_PATH), size), fill=WHITE)
    d.rounded_rectangle((72, 286, 232, 296), radius=5, fill=RED)

    rows = content["chapters"][:8]
    n = max(1, len(rows))
    top, bottom = 344, 1210
    row_h = min(120, (bottom - top) // n)
    card_h = row_h - 14
    for i, ch in enumerate(rows):
        y = top + i * row_h
        d.rounded_rectangle((72, y, 1008, y + card_h), radius=24, fill=CARD, outline=LINE, width=2)
        cy = y + card_h // 2
        r = min(31, card_h // 3)
        d.ellipse((106 - r, cy - r, 106 + r, cy + r), fill=GOLD)
        d.text((106, cy - 1), str(ch.get("index", i + 1)), font=ImageFont.truetype(str(FONT_PATH), 34),
               fill=NAVY, anchor="mm")
        name = title_word_fix(ch.get("title", f"Chapter {i + 1}")).upper()
        stake = str(ch.get("stake") or "")
        stake_f = ImageFont.truetype(str(FONT_PATH), 34)
        stake_w = d.textlength(stake, font=stake_f)
        name_max = 1008 - 170 - stake_w - 48
        nsize = fit_single_line(d, name, name_max, 42, 24)
        d.text((164, cy - 1), name, font=ImageFont.truetype(str(FONT_PATH), nsize), fill=WHITE, anchor="lm")
        d.text((978, cy - 1), stake, font=stake_f, fill=GOLD, anchor="rm")
    draw_footer(d, 1, 4, content["handle"])
    img.save(path, "PNG", optimize=True)


def render_twists_slide(content: dict, path: Path) -> None:
    img = make_bg(accent=(255, 82, 64))
    d = ImageDraw.Draw(img)
    draw_pill(d, 72, 72, "THE TWISTS", 30, RED, WHITE)
    d.text((1008, 86), "3/4", font=ImageFont.truetype(str(FONT_PATH), 34), fill=MUTED, anchor="ra")
    title = "NOBODY SAW THESE COMING"
    size = fit_single_line(d, title, 936, 76, 44)
    d.text((72, 186), title, font=ImageFont.truetype(str(FONT_PATH), size), fill=WHITE)
    d.rounded_rectangle((72, 282, 232, 292), radius=5, fill=GOLD)

    twists = content["twists"][:7] or ["THE FINAL TWIST CHANGES EVERYTHING!"]
    n = len(twists)
    top, bottom = 340, 1130
    row_h = (bottom - top) // n
    for i, twist in enumerate(twists):
        y = top + i * row_h
        cy = y + row_h // 2
        d.text((72, cy), f"{i + 1:02d}", font=ImageFont.truetype(str(FONT_PATH), 46), fill=GOLD, anchor="lm")
        text = str(twist).upper()
        lines = wrap_lines(d, text, ImageFont.truetype(str(FONT_PATH), 34), 770)
        if len(lines) > 2:
            text_size = 30
            f2 = ImageFont.truetype(str(FONT_PATH), text_size)
            lines = wrap_lines(d, text, f2, 770)[:2]
        else:
            text_size = 34
            f2 = ImageFont.truetype(str(FONT_PATH), text_size)
        line_h = int(text_size * 1.08)
        ty = cy - (len(lines) * line_h) // 2
        for line in lines:
            d.text((176, ty), line, font=f2, fill=WHITE)
            ty += line_h
        if i < n - 1:
            d.rectangle((176, y + row_h - 1, 1008, y + row_h), fill=LINE)
    # Bottom question pill
    q = "WHICH TWIST WOULD END YOU?"
    qsize = fit_single_line(d, q, 820, 42, 28)
    draw_pill(d, 72, 1148, q, qsize, CARD2, GOLD, pad_x=32, pad_y=18)
    draw_footer(d, 2, 4, content["handle"])
    img.save(path, "PNG", optimize=True)


def render_cta_slide(content: dict, path: Path) -> None:
    img = make_bg(accent=GOLD)
    d = ImageDraw.Draw(img)
    draw_pill(d, 72, 72, "YOUR TURN", 30, GOLD, NAVY)
    d.text((1008, 86), "4/4", font=ImageFont.truetype(str(FONT_PATH), 34), fill=MUTED, anchor="ra")
    head = "WHO SURVIVES?"
    hsize = fit_single_line(d, head, 936, 152, 80)
    d.text((72, 196), head, font=ImageFont.truetype(str(FONT_PATH), hsize), fill=GOLD)
    d.text((72, 372), "SAVE  •  SHARE  •  COMMENT", font=ImageFont.truetype(str(FONT_PATH), 36), fill=MUTED)

    cards = [
        ("1", "SAVE THIS POST", "So you can rewatch every twist"),
        ("2", "SHARE WITH A FRIEND", "Bet they quit at Chapter 1"),
        ("3", "COMMENT YOUR FAVORITE TWIST", "I read every answer"),
    ]
    y = 470
    for num, title, sub in cards:
        d.rounded_rectangle((72, y, 1008, y + 166), radius=28, fill=CARD, outline=LINE, width=2)
        d.ellipse((104, y + 45, 180, y + 121), fill=GOLD)
        d.text((142, y + 82), num, font=ImageFont.truetype(str(FONT_PATH), 46), fill=NAVY, anchor="mm")
        tsize = fit_single_line(d, title, 750, 46, 30)
        d.text((214, y + 62), title, font=ImageFont.truetype(str(FONT_PATH), tsize), fill=WHITE, anchor="lm")
        d.text((214, y + 114), sub, font=ImageFont.truetype(str(FONT_PATH), 30), fill=MUTED, anchor="lm")
        y += 190

    pill_text = f"FOLLOW FOR DAY {content['day'] + 1}"
    psize = fit_single_line(d, pill_text, 700, 52, 34)
    draw_pill(d, 72, 1084, pill_text, psize, GOLD, NAVY, pad_x=36, pad_y=20)
    draw_footer(d, 3, 4, content["handle"])
    img.save(path, "PNG", optimize=True)


# ─────────────────────────────────────────────────────────────────────────────
# Video helpers
def probe_media(path: Path) -> dict:
    info = {"duration": None, "width": None, "height": None, "has_audio": False, "pix_fmt": None, "codec": None}
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,codec_name,width,height,pix_fmt",
             "-of", "json", str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30,
        )
        data = json.loads(r.stdout or "{}")
        dur = (data.get("format") or {}).get("duration")
        if dur is not None:
            info["duration"] = round(float(dur), 3)
        for st in data.get("streams") or []:
            if st.get("codec_type") == "video" and info["width"] is None:
                info.update({"width": st.get("width"), "height": st.get("height"),
                             "pix_fmt": st.get("pix_fmt"), "codec": st.get("codec_name")})
            if st.get("codec_type") == "audio":
                info["has_audio"] = True
    except Exception:
        pass
    return info


def find_source(explicit: str | None, needed_end: float) -> tuple[Path | None, dict]:
    cands: list[Path] = []
    if explicit:
        p = Path(explicit).expanduser()
        cands.append(p)
    else:
        cands += [
            OUT / "final_episode.mp4",
            Path("/sdcard/Download/KaiCartoon/final_episode.mp4"),
            ROOT / "outputs" / "final_episode.mp4",
            ROOT / "outputs" / "final_5min.mp4",
            OUT / "quality_test_20s.mp4",
        ]
        cands += sorted(OUT.glob("music_brain_test_*s.mp4"))
        # cloud/CI fallback: any rendered mp4 in output (excluding tmp/packages)
        cands += sorted([p for p in OUT.glob("*.mp4") if "tmp" not in p.name.lower()])
        cands += sorted((OUT / "smoke").glob("*.mp4")) if (OUT / "smoke").exists() else []
    seen = set()
    existing = []
    for p in cands:
        rp = str(p)
        if rp in seen:
            continue
        seen.add(rp)
        if p.exists() and p.is_file():
            existing.append(p)
    if explicit and not existing:
        raise RuntimeError(f"source video not found: {explicit}")
    if not existing:
        return None, {}

    probed = [(Path(p).resolve(), probe_media(p)) for p in existing]
    for p, info in probed:
        if (info.get("duration") or 0) >= needed_end - 1.0:
            return p, info
    # Otherwise use the longest available source.
    p, info = max(probed, key=lambda x: x[1].get("duration") or 0)
    return p, info


def plan_window(first: int, last: int, times: dict, src_dur: float | None,
                min_dur: float = 30.0, max_dur: float = 58.0) -> dict:
    start = float(times.get(first, (0.0, 0.0))[0])
    end = float(times.get(last, (start, start))[1])
    if end <= start:
        end = start + min_dur
    dur = end - start
    trimmed = False
    if dur > max_dur:
        dur = max_dur
        trimmed = True
    if dur < min_dur:
        dur = min(min_dur + 2.0, max(min_dur, (src_dur or min_dur) - start))
    if src_dur and src_dur > 0:
        if dur > src_dur:
            dur = max(5.0, src_dur)
        if start + dur > src_dur:
            start = max(0.0, src_dur - dur)
        dur = min(dur, max(5.0, src_dur - start))
    return {
        "start": round(start, 3),
        "duration": round(dur, 3),
        "end": round(start + dur, 3),
        "requested": [round(float(times.get(first, (0.0, 0.0))[0]), 2),
                      round(float(times.get(last, (0.0, 0.0))[1]), 2)],
        "trimmed_to_60s": trimmed,
    }


def render_vertical_clip(src: Path, start: float, dur: float, out_path: Path,
                         src_info: dict, work_dir: Path, crf: int = 24) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    vf = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,"
        "gblur=sigma=18,eq=brightness=-0.18:saturation=1.35[b];"
        "[fg]scale=720:405:flags=lanczos,setsar=1[f];"
        "[b][f]overlay=0:(H-h)/2,format=yuv420p,"
        "scale=out_color_matrix=bt709:out_range=tv[v]"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(src),
        "-filter_complex", vf, "-map", "[v]",
    ]
    if src_info.get("has_audio"):
        cmd += ["-map", "0:a:0"]
    cmd += [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709",
        "-profile:v", "high", "-level", "4.0", "-r", "30",
    ]
    if src_info.get("has_audio"):
        cmd += [
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
            "-af", f"afade=t=in:st=0:d=0.08,afade=t=out:st={max(0.0, dur - 0.3):.2f}:d=0.3",
        ]
    else:
        cmd += ["-an"]
    cmd += ["-t", f"{dur:.3f}", "-movflags", "+faststart", str(out_path)]
    log(f"rendering 9:16 clip {out_path.name}: {start:.1f}s + {dur:.1f}s @720x1280 crf{crf} ...")
    t0 = time.time()
    r = subprocess.run(cmd, cwd=str(work_dir), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=420)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed for {out_path.name}: {(r.stderr or '')[-1200:]}")
    info = probe_media(out_path)
    if info["width"] != 720 or info["height"] != 1280:
        raise RuntimeError(f"clip {out_path.name} wrong resolution: {info['width']}x{info['height']}")
    if info["codec"] != "h264" or info["pix_fmt"] != "yuv420p":
        raise RuntimeError(f"clip {out_path.name} wrong codec/pix_fmt: {info['codec']}/{info['pix_fmt']}")
    if info["duration"] is None or abs(info["duration"] - dur) > 0.35:
        raise RuntimeError(f"clip {out_path.name} duration mismatch: {info['duration']} vs {dur:.2f}")
    log(f"clip ok: {out_path.relative_to(PACKAGES)} {info['duration']:.2f}s "
        f"{out_path.stat().st_size / 1_000_000:.2f} MB in {time.time() - t0:.1f}s")
    # tiny per-clip spec file (kept after media cleanup)
    spec_path = out_path.with_suffix(".spec.json")
    spec_path.write_text(json.dumps({
        "path": str(out_path), "start": start, "duration": dur, "resolution": "720x1280",
        "crf": crf, "codec": info["codec"], "pix_fmt": info["pix_fmt"],
        "bytes": out_path.stat().st_size,
    }, indent=2) + "\n", encoding="utf-8")


def render_platform_soul_clip(source_path: Path, platform: str, out_path: Path, work_dir: Path,
                              strategy: dict, episode: dict, scenes: list[dict], style_cfg: dict,
                              crf: int = 24, min_free_mb: float = 300.0,
                              run_id: str | None = None, story: dict | None = None) -> dict:
    """Render one platform clip through the config-driven Shorts soul pipeline."""
    # ffmpeg in shorts_render.py runs with cwd=work_dir, so every path handed
    # down must be absolute (a relative --source like output/foo.mp4 would fail).
    source_path = Path(source_path).resolve()
    if not source_path.is_file():
        raise RuntimeError(f"source video missing: {source_path}")
    out_path = Path(out_path).resolve()
    work_dir = Path(work_dir).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    target = float((style_cfg.get("story") or {}).get("target_duration_sec") or 35.0)
    reused = story is not None
    if story is None:
        story = ss.generate_emotional_story(
            strategy, episode, platform=platform, config=style_cfg,
            target_duration=target, record_history=True, run_id=run_id,
        )
    log(f"soul clip [{platform}]: spine={story['spine']} hook=\"{story['hook']}\" "
        f"story_source={'shared_package_story' if reused else 'fresh_rotation'} "
        f"story_history={'reused' if reused else 'fresh_rotation'} "
        f"style={STYLE_CONFIG_REL} speed=1.0x")
    res = sr.render_soul_short(
        source=source_path, out_path=out_path, work_dir=work_dir, cfg=style_cfg,
        strategy=strategy, episode=episode, scenes=scenes, platform=platform, story=story,
        crf=crf, min_free_mb=min_free_mb, cleanup_temp=False,
    )
    spec = {
        "path": str(out_path), "mode": "soul_story", "style_config": STYLE_CONFIG_REL,
        "style_version": style_cfg.get("version"), "platform": platform,
        "resolution": f"{res['width']}x{res['height']}", "fps": res["fps"],
        "duration": res["duration"], "frames": res["frames"], "crf": crf,
        "codec": res["codec"], "pix_fmt": res["pix_fmt"],
        "color_range": res["color_range"], "color_space": res["color_space"],
        "color_primaries": res["color_primaries"], "color_transfer": res["color_transfer"],
        "speed": res["speed"], "loudness_lufs": res["loudness_lufs"],
        "true_peak_db": res["true_peak_db"], "lra": res["lra"],
        "bytes": res["size_bytes"],
        "story": {k: res["story"].get(k) for k in ("spine", "day", "hook", "ending", "script_text", "word_count")},
        "captions": res["captions"], "scenes": res["scenes"],
        "audio": {k: res["audio"].get(k) for k in ("lufs", "true_peak_db", "lra", "target_lufs",
                                                    "sfx_enabled", "bgm_moods", "sidechain")},
        "banned_cliches_checked": True,
    }
    out_path.with_suffix(".spec.json").write_text(
        json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    res["spec_file"] = str(out_path.with_suffix(".spec.json").relative_to(PACKAGES))
    return res


# ─────────────────────────────────────────────────────────────────────────────
# Copywriting helpers
def build_yt_title(episode: dict, hooks: list[str], prize: str, day: int) -> str:
    h0 = clean_hook(hooks[0] if hooks else "Beat The Challenge").rstrip(".")
    h1 = clean_hook(hooks[1] if len(hooks) > 1 else "").rstrip(".")
    h0_short = h0.title() if h0.isupper() else h0
    h1_short = h1.title() if h1.isupper() else h1
    candidates = []
    if prize and prize not in h0:
        candidates.append(f"{h0_short} {prize}?! #Shorts")
    candidates += [
        f"{h0_short} #Shorts",
        f"{h1_short}?! {prize} #Shorts" if prize and prize not in h1 else f"{h1_short}?! #Shorts",
        f"Day {day}: {h0_short}?! #Shorts",
        f"{h0_short}, {prize}?! #Shorts",
    ]
    for c in candidates:
        c = re.sub(r"\s+", " ", c).strip()
        if 10 <= len(c) <= 59 and "#Shorts" in c:
            return c
    # Guaranteed <60 fallback
    base = f"Day {day}: {prize} Twist?! #Shorts"
    return base[:59] if len(base) >= 60 else base


def build_hashtags(day: int) -> dict:
    return {
        "youtube": ["#Shorts", "#MrBeast", "#Animation", "#Kai", "#Neokaiclassy"],
        "instagram": [
            "#mrbeast", "#mrbeastchallenge", "#animatedcartoon", "#cartoonchallenge",
            "#kaivorlogaming", "#neokaiclassy", "#reels",
        ],
        "facebook": ["#MrBeast", "#Animation", "#Kai"],
    }


def make_ig_hashtags(chosen: list[str], pool: list[str], min_n: int = 5, max_n: int = 8) -> list[str]:
    out = []
    for h in list(chosen) + list(pool):
        h = h.strip()
        if not h:
            continue
        if not h.startswith("#"):
            h = "#" + h
        if h.lower() not in {x.lower() for x in out}:
            out.append(h)
        if len(out) >= max_n:
            break
    return out[:max(5, min(len(out), max_n))] if len(out) >= min_n else out


def build_content(strategy: dict, episode: dict, style_cfg: dict | None = None) -> dict:
    style_cfg = style_cfg or ss.load_style_config()
    active = strategy.get("active_episode") or {}
    day = int(episode.get("day") or active.get("day") or strategy.get("mission_day") or 1)
    raw_title = str(episode.get("title") or active.get("title") or strategy.get("next_title")
                    or f"Day {day}: MrBeast Challenge")
    clean_title = re.sub(r"^Day\s+\d+:\s*", "", raw_title, flags=re.I).strip() or raw_title
    prize = str(episode.get("final_prize") or active.get("final_prize") or "$1,000,000")
    chapters = episode.get("chapters") or []
    # Prefer the freshly generated Gemini twist so copy never contradicts the fresh story.
    fresh_twist = str(episode.get("twist") or "").strip()
    twists = [fresh_twist] if fresh_twist else []
    if not twists:
        twists = [str(c.get("twist")) for c in chapters if c.get("twist")]
    if not twists:
        twists = [str(m.get("label")) for m in (episode.get("key_moments") or []) if m.get("label")]
    if not twists:
        twists = [str(x) for x in (active.get("twists") or []) if x]
    if not twists:
        twists = ["THE FLOOR IS GLUE!", "THE FINAL TWIST CHANGES EVERYTHING!"]
    # Hooks: fresh story hooks first, then strategy/episode hooks; policy-filtered by config.
    short_hooks = episode.get("short_hooks") or {}
    hooks: list[str] = []

    def add_hook(raw: str) -> None:
        h = re.sub(r"\s+", " ", clean_hook(raw)).strip()
        if not h:
            return
        letters = [c for c in h if c.isalpha()]
        if letters and all(c.isupper() for c in letters):
            h = h.lower()
            h = h[:1].upper() + h[1:]
        if ss.find_banned_cliches(h, style_cfg):
            return
        if h not in hooks:
            hooks.append(h)

    for h in ss.human_hooks(strategy, episode, style_cfg, limit=6):
        add_hook(h)
    for key in ("shorts_hooks", "hooks"):
        for h in (strategy.get(key) or [])[:4]:
            add_hook(str(h))
    for x in (short_hooks.get("short_1") or []):
        add_hook(str(x))
    if not hooks:
        hooks = ["I almost quit before the first bell.", f"Everyone thought I would leave with nothing."]
    topic = str(active.get("topic") or clean_title.rstrip("!"))
    retention = strategy.get("retention_rules") or {}
    rules = retention.get("rules") or strategy.get("self_correction_rules") or []
    handle = "@kaivorlogaming"
    fresh_title = str(episode.get("title") or active.get("title") or strategy.get("next_title") or raw_title)
    fresh_hook = str(episode.get("hook") or strategy.get("next_hook") or (hooks[0] if hooks else ""))
    fresh_hooks = episode.get("hooks") or strategy.get("next_hooks") or hooks
    fresh_description = str(episode.get("description") or strategy.get("next_description") or "")
    fresh_tags = [str(t).strip() for t in (episode.get("tags") or strategy.get("next_tags") or []) if str(t).strip()]
    return {
        "day": day,
        "raw_title": raw_title,
        "clean_title": clean_title,
        "fresh_title": fresh_title,
        "fresh_hook": fresh_hook,
        "fresh_hooks": [str(h) for h in (fresh_hooks or []) if str(h).strip()],
        "fresh_description": fresh_description,
        "fresh_tags": fresh_tags,
        "gemini_model": episode.get("gemini_model") or strategy.get("gemini_model"),
        "topic_source": episode.get("topic_source") or strategy.get("topic_source"),
        "topic": topic,
        "prize": prize,
        "chapters": chapters,
        "twists": twists,
        "hooks": hooks,
        "topic_word": clean_title.replace(prize, "").strip(" ,!?-") or topic,
        "handle": handle,
        "rules": rules,
        "style_config": STYLE_CONFIG_REL,
        "strategy_updated_at": strategy.get("updated_at"),
        "cover_sub": f"{len(chapters) or 7} CHAPTERS. {len(twists) or 7} TWISTS. ONE {prize} FINALE.",
    }


def build_packages_copy(content: dict, strategy: dict) -> dict:
    day = content["day"]
    prize = content["prize"]
    chapters = content["chapters"]
    n_ch = len(chapters) or 7
    hooks = content["hooks"]
    h0 = clean_hook(hooks[0]).title() if hooks[0].isupper() else clean_hook(hooks[0])
    h1 = clean_hook(hooks[1]).title() if len(hooks) > 1 and hooks[1].isupper() else (clean_hook(hooks[1]) if len(hooks) > 1 else "")
    twist0 = content["twists"][0].lower().rstrip("!") if content["twists"] else "the floor turns to glue"
    twist_last = content["twists"][-1].lower().rstrip("!") if content["twists"] else "the final twist"
    hashtags = build_hashtags(day)
    top_topic = content["topic"]

    fresh_title = clean_hook(content.get("fresh_title") or "").strip()
    yt_title = ""
    if fresh_title:
        tclean = re.sub(r"^Day\s+\d+:\s*", "", fresh_title, flags=re.I).strip()
        tclean = re.sub(r"\s*#Shorts?\s*$", "", tclean, flags=re.I).strip()
        cand = tclean if "#Shorts" in tclean else f"{tclean} #Shorts"
        cand = re.sub(r"\s+", " ", cand)
        if len(cand) <= 59:
            yt_title = cand
    if not yt_title:
        yt_title = build_yt_title({}, hooks, prize, day)
    h0_core = h0.rstrip(".")
    fresh_hook = content.get("fresh_hook") or h0
    fresh_desc = content.get("fresh_description") or ""
    # ---- YouTube Shorts ----
    if fresh_desc:
        yt_desc = (
            f"{fresh_desc}\n\n"
            f"⚡ Today's challenge: {top_topic} — {n_ch} chapters, {len(content['twists'])} twists, one {prize} finale.\n"
            f"💥 Finale twist: {twist_last}\n\n"
            f"💬 Comment your favorite twist and tag @MrBeast so he sees it!\n"
            f"Follow along for Day {day + 1} if you want to see what happens next.\n"
            f"💼 Collabs: DM {content['handle']} or email neokaiclassy@gmail.com\n"
            f"🎬 Animated by Kai (KAIVORLO GAMING × neokaiclassy)\n\n"
            f"{' '.join(hashtags['youtube'])}"
        )
    else:
        yt_desc = (
            f"{h0} {prize} is on the line — and the first turn hits fast. 😱\n"
            f"Day {day} of animating EVERY MrBeast challenge until he meets me! Today: {top_topic}.\n\n"
            f"One rookie. One pro. {n_ch} escalating chapters, trap doors, moving walls and a {prize} finale "
            f"that changes everything. The last line is the one I still think about.\n\n"
            f"⏱️ 0:00 {h0} — the challenge starts\n"
            f"⚡ Mid-video: {', '.join(content['twists'][1:4]).lower()}\n"
            f"💥 Finale: {twist_last}\n\n"
            f"💬 Comment your favorite twist and tag @MrBeast so he sees it!\n"
            f"Follow along for Day {day + 1} if you want to see what happens next.\n"
            f"💼 Collabs: DM {content['handle']} or email neokaiclassy@gmail.com\n"
            f"🎬 Animated by Kai (KAIVORLO GAMING × neokaiclassy)\n\n"
            f"{' '.join(hashtags['youtube'])}"
        )
    topic_tags = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", content["topic"])][:4]
    yt_tags = list(content.get("fresh_tags") or []) + [
        "mrbeast", "mrbeast challenge", "animated cartoon", "mrbeast style animation",
        "animated story", f"{prize} challenge", "mrbeast animation", "cartoon challenge",
        "kai animation", "kaivorlogaming", "neokaiclassy", "emotional story",
        f"day {day}", "money challenge", "shorts",
    ] + topic_tags
    yt_tags = list(dict.fromkeys(t.strip() for t in yt_tags if t.strip()))[:15]
    yt_meta = {
        "platform": "youtube_shorts",
        "format": "shorts",
        "title": yt_title,
        "title_length": len(yt_title),
        "hook": fresh_hook,
        "description": yt_desc,
        "tags": yt_tags,
        "hashtags": hashtags["youtube"],
        "visibility": "public",
        "category_id": "24",
        "made_for_kids": False,
        "language": "en-US",
        "default_audio_language": "en-US",
        "gemini_model": content.get("gemini_model"),
        "topic_source": content.get("topic_source"),
        "retention_notes": content["rules"][:4],
    }

    # ---- Instagram Reel + Carousel ----
    ig_hashtags = make_ig_hashtags(hashtags["instagram"], [
        "#mrbeast", "#mrbeastchallenge", "#animatedcartoon", "#cartoonchallenge",
        "#kaivorlogaming", "#neokaiclassy", "#reels", "#viralreels", "#2danimation",
    ], 5, 8)
    ig_reel_caption = (
        f"{h0} {prize} on the line — then the floor turned to glue. 😱\n\n"
        f"Day {day} of animating every @mrbeast challenge until he notices me — and this one is intense: "
        f"{n_ch} chapters, {len(content['twists'])} escalating twists and a {prize} cash mountain finale. "
        f"The last line is the one that stayed with me.\n\n"
        f"WHO WOULD SURVIVE CHAPTER 1? Comment below 👇\n"
        f"🔖 Save this post if you want to see the payoff later\n"
        f"📲 Share it with a friend who would quit early\n\n"
        f"Tag @mrbeast if you want him to see it. 💼 Collabs: DM {content['handle']} or email neokaiclassy@gmail.com\n\n"
        f"{' '.join(ig_hashtags)}"
    )
    ig_carousel_caption = (
        f"SWIPE FOR ALL {n_ch} CHAPTERS & TWISTS ➡️\n\n"
        f"{h0} — {prize} on the line. {n_ch} chapters. {len(content['twists'])} twists nobody saw coming "
        f"(including {twist_last}).\n\n"
        f"Which twist would have ended you? Comment your answer 👇\n"
        f"🔖 Save this carousel for later  •  📲 Share it with your challenge partner\n\n"
        f"Tag @mrbeast! Animated by Kai — Day {day} of animating every MrBeast challenge.\n\n"
        f"{' '.join(ig_hashtags)}"
    )
    ig_reel_meta = {
        "platform": "instagram",
        "format": "reel",
        "caption": ig_reel_caption,
        "hashtags": ig_hashtags,
        "hashtag_count": len(ig_hashtags),
        "cta": "Save this post + share it with a friend who'd quit early. Comment your answer below.",
        "share_to_feed": True,
        "cover_timestamp_ms": 1500,
    }
    ig_carousel_meta = {
        "platform": "instagram",
        "format": "carousel",
        "caption": ig_carousel_caption,
        "hashtags": ig_hashtags,
        "hashtag_count": len(ig_hashtags),
        "cta": "Save + share this carousel; comment your favorite twist.",
        "slide_count": 4,
        "slides": [
            "instagram/carousel/slide_01.png",
            "instagram/carousel/slide_02.png",
            "instagram/carousel/slide_03.png",
            "instagram/carousel/slide_04.png",
        ],
    }

    # ---- Facebook Reel + Text Post ----
    fb_reel_caption = (
        f"{h0_core} — {prize} on the line, then the floor turned to glue. 😱\n\n"
        f"Day {day} of animating every MrBeast challenge until he meets me! The Rookie vs The Pro Athlete: "
        f"{n_ch} chapters, {len(content['twists'])} escalating twists and a {prize} cash mountain finale.\n\n"
        f"Which chapter would YOU survive? Comment 1–{n_ch} below! 👇\n"
        f"If you know someone who would quit at Chapter 1, tag them."
    )
    twist_bullets = "\n".join(f"• {t.capitalize()}" for t in content["twists"][:4])
    fb_post_text = (
        f"Okay, be honest: could you survive this?\n\n"
        f"The Rookie just went head-to-head with a pro athlete for {prize}:\n"
        f"{twist_bullets}\n\n"
        f"{n_ch} chapters. {len(content['twists'])} twists. One winner.\n\n"
        f"QUESTION: which twist would have ended you? Drop your answer below — I'm reading every comment 👇\n\n"
        f"(Animated by Kai — Day {day} of animating every MrBeast challenge. Follow {content['handle']} for Day {day + 1}!)"
    )
    fb_reel_meta = {
        "platform": "facebook",
        "format": "reel",
        "caption": fb_reel_caption,
        "hashtags": hashtags["facebook"],
        "cta": "Comment which chapter you'd survive; tag a friend.",
        "video_state": "PUBLISHED",
    }
    fb_post_meta = {
        "platform": "facebook",
        "format": "text_post",
        "text": fb_post_text,
        "hashtags": hashtags["facebook"],
        "comment_question": "Which twist would have ended you?",
        "cta": "Drop your answer below — I'm reading every comment.",
        "visibility": "public",
    }
    return {
        "youtube": yt_meta,
        "instagram": {"reel": ig_reel_meta, "carousel": ig_carousel_meta},
        "facebook": {"reel": fb_reel_meta, "post": fb_post_meta},
    }


# ─────────────────────────────────────────────────────────────────────────────
# Main build
def compute_windows(scenes: list[dict], episode: dict, src_dur: float | None) -> dict:
    times, total = {}, 0.0
    for b in scenes:
        d = 2.0 if b.get("kind") == "card" else 3.0
        times[int(b["id"])] = (total, total + d)
        total += d
    sw = episode.get("short_windows") or {}
    if not sw:
        n = len(scenes)
        sw = {"short_1": [0, min(15, n - 1)], "short_2": [n // 2, min(n - 1, n // 2 + 15)],
              "short_3": [max(0, n - 16), n - 1]}
    specs = {
        "youtube": sw.get("short_1") or [0, 15],
        "instagram": sw.get("short_2") or [0, 15],
        "facebook": sw.get("short_3") or [max(0, len(scenes) - 16), len(scenes) - 1],
    }
    out = {}
    for name, (a, b) in specs.items():
        a, b = int(a), int(b)
        if a not in times:
            a = 0
        if b not in times:
            b = min(times.keys(), key=lambda k: abs(k - b)) if times else 0
        out[name] = plan_window(a, b, times, src_dur)
    return out


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip("\n") + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="A2Z Platform Creator (YouTube Shorts / Instagram / Facebook)")
    ap.add_argument("--strategy", default=str(STRATEGY_PATH))
    ap.add_argument("--episode", default=str(EPISODE_PATH))
    ap.add_argument("--scenes", default=str(SCENES_PATH))
    ap.add_argument("--source", default="", help="source video for 9:16 clips (default auto-detect)")
    ap.add_argument("--dry-run", action="store_true", help="build metadata + carousel PNGs, plan clips, no video render")
    ap.add_argument("--run-id", default="", help="package run id (default dayN_YYYYmmdd_HHMMSS)")
    ap.add_argument("--crf", type=int, default=24, help="x264 CRF for 720p clips (default 24)")
    ap.add_argument("--min-free-mb", type=float, default=300.0, help="Storage Guard free-space reserve")
    ap.add_argument("--max-package-mb", type=float, default=150.0, help="warn if package media exceeds this")
    ap.add_argument("--legacy-clips", action="store_true",
                    help="rollback: use old fixed-window clip renderer instead of config/shorts_style.json soul pipeline")
    ap.add_argument("--platforms", default="youtube,instagram,facebook",
                    help="comma list of platforms to render clips for: youtube,instagram,facebook")
    args = ap.parse_args()

    selected_platforms = []
    for raw in str(args.platforms or "").split(","):
        p = raw.strip().lower()
        if p in ("youtube", "youtube_shorts", "yt"):
            p = "youtube"
        elif p in ("ig", "insta"):
            p = "instagram"
        elif p in ("fb",):
            p = "facebook"
        if p in ("youtube", "instagram", "facebook") and p not in selected_platforms:
            selected_platforms.append(p)
    if not selected_platforms:
        raise SystemExit("no valid --platforms selected (use youtube,instagram,facebook)")
    log(f"clip platforms: {','.join(selected_platforms)}")

    strategy = load_json(Path(args.strategy), {}) or {}
    if not strategy:
        raise SystemExit(f"missing/empty strategy: {args.strategy} (run scripts/trend_brain.py first)")
    episode = load_json(Path(args.episode), {}) or {}
    scenes = load_json(Path(args.scenes), []) or []
    if not isinstance(episode, dict):
        episode = {}
    if not isinstance(scenes, list):
        scenes = []

    style_cfg = ss.load_style_config()  # config lock: every cron run reads this file
    style_target = float((style_cfg.get("story") or {}).get("target_duration_sec") or 35.0)
    render_mode = "legacy" if args.legacy_clips else "soul_story"
    log(f"shorts style: {STYLE_CONFIG_REL} (v{style_cfg.get('version')}) | render_mode={render_mode} "
        f"| speed={(style_cfg.get('pacing') or {}).get('speed')}x "
        f"| target_lufs={(style_cfg.get('audio') or {}).get('target_lufs')}")
    content = build_content(strategy, episode, style_cfg)
    copy = build_packages_copy(content, strategy)
    day = content["day"]
    run_id = args.run_id or f"day{day}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    run_dir = PACKAGES / run_id
    if run_dir.exists():
        shutil.rmtree(run_dir) if not args.dry_run else None
    (run_dir / "youtube").mkdir(parents=True, exist_ok=True)
    (run_dir / "instagram" / "carousel").mkdir(parents=True, exist_ok=True)
    (run_dir / "facebook").mkdir(parents=True, exist_ok=True)

    # Compute windows against best source
    prelim_windows = compute_windows(scenes, episode, None)
    needed_end = max(w["end"] for w in prelim_windows.values())
    source_path, source_info = find_source(args.source or None, needed_end)
    if source_path is not None:
        source_path = Path(source_path).resolve()
    src_dur = source_info.get("duration") if source_info else None
    windows = compute_windows(scenes, episode, src_dur)

    planned_clips = [
        (p, rel, windows[p], label)
        for p, rel, label in (
            ("youtube", "youtube/clip.mp4", "YouTube Shorts"),
            ("instagram", "instagram/reel.mp4", "Instagram Reel"),
            ("facebook", "facebook/reel.mp4", "Facebook Reel"),
        )
        if p in selected_platforms
    ]
    est_seconds = lambda w: float(w["duration"]) if args.legacy_clips else style_target
    est_total_mb = sum(sg.estimate_short_mb(est_seconds(w), 1280, args.crf) for _, _, w, _ in planned_clips) + 4.0
    disk_before = sg.disk_info()
    if disk_before["free_mb"] < args.min_free_mb + (2.0 if args.dry_run else est_total_mb):
        raise RuntimeError(
            f"Storage Guard: free {disk_before['free_mb']:.1f} MB < required "
            f"{args.min_free_mb + (2.0 if args.dry_run else est_total_mb):.1f} MB "
            f"(reserve {args.min_free_mb:.0f} MB + need {2.0 if args.dry_run else est_total_mb:.1f} MB)"
        )
    log(f"run_id={run_id} dry_run={args.dry_run} day={day} free_before={disk_before['free_mb']:.1f} MB")
    log(f"source: {source_path if source_path else 'NONE FOUND'} "
        f"({source_info.get('duration') if source_info else '?'}s) | est clips {est_total_mb:.1f} MB")

    # ── Write copy + metadata (tiny text files)
    yt = copy["youtube"]
    write_text(run_dir / "youtube" / "title.txt", yt["title"])
    write_text(run_dir / "youtube" / "description.txt", yt["description"])
    write_text(run_dir / "youtube" / "tags.txt", ", ".join(yt["tags"]))
    (run_dir / "youtube" / "metadata.json").write_text(json.dumps(yt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    ig = copy["instagram"]
    write_text(run_dir / "instagram" / "caption.txt", ig["reel"]["caption"])
    write_text(run_dir / "instagram" / "carousel_caption.txt", ig["carousel"]["caption"])
    (run_dir / "instagram" / "reel_metadata.json").write_text(json.dumps(ig["reel"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (run_dir / "instagram" / "carousel_post.json").write_text(json.dumps(ig["carousel"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    fb = copy["facebook"]
    write_text(run_dir / "facebook" / "reel_caption.txt", fb["reel"]["caption"])
    write_text(run_dir / "facebook" / "post.txt", fb["post"]["text"])
    (run_dir / "facebook" / "reel_metadata.json").write_text(json.dumps(fb["reel"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (run_dir / "facebook" / "post_metadata.json").write_text(json.dumps(fb["post"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # ── Carousel slides (always generated: tiny PNGs)
    for idx, fn in enumerate([render_cover_slide, render_chapters_slide, render_twists_slide, render_cta_slide], 1):
        fn(content, run_dir / "instagram" / "carousel" / f"slide_{idx:02d}.png")

    # ── One fresh story for the whole package run (shared across all platforms)
    # Selecting a new spine per platform exhausted the strict unused-spine pool
    # and produced StoryPolicyError on the 2nd platform. Generate once, record
    # history once, then reuse the exact same story for every platform variant.
    shared_story = None
    dry_run_env = os.environ.get("DRY_RUN", "").strip().lower() == "true"
    if not args.dry_run and not args.legacy_clips and planned_clips:
        shared_story = ss.generate_emotional_story(
            strategy, episode, platform=selected_platforms[0], config=style_cfg,
            target_duration=style_target, record_history=not dry_run_env, run_id=run_id,
        )
        log(f"shared package story: spine={shared_story['spine']} hook=\"{shared_story['hook']}\" "
            f"platforms={','.join(selected_platforms)}")

    # ── Clips
    assets_by_platform: dict[str, list[dict]] = {"youtube": [], "instagram": [], "facebook": []}
    tmp_dir = TMP_A2Z / run_id
    try:
        for platform, rel, win, label in planned_clips:
            out_path = run_dir / rel
            planned_rec = {
                "id": f"{platform}_clip",
                "kind": "video",
                "label": label,
                "path": rel,
                "window": win,
                "resolution": "720x1280",
                "fps": 30,
                "codec": "h264",
                "crf": args.crf,
                "render_mode": render_mode,
                "style_config": STYLE_CONFIG_REL if not args.legacy_clips else None,
                "estimated_mb": sg.estimate_short_mb(est_seconds(win), 1280, args.crf),
                "uploaded": False,
            }
            if args.dry_run:
                planned_rec.update({"exists": False, "planned": True, "status": "planned_dry_run"})
                assets_by_platform[platform].append(planned_rec)
                continue
            if not source_path:
                raise RuntimeError("no source video found for real render; pass --source")
            if args.legacy_clips:
                if win["duration"] < 25:
                    raise RuntimeError(f"{label}: source too short for 30–60s short ({win['duration']:.1f}s); "
                                       f"provide a longer --source")
                render_vertical_clip(source_path, win["start"], win["duration"], out_path,
                                     source_info, tmp_dir, crf=args.crf)
                rec = dict(planned_rec)
                rec.update({
                    "exists": True, "planned": False, "status": "rendered",
                    "bytes": out_path.stat().st_size,
                    "duration": probe_media(out_path).get("duration"),
                    "spec_file": str(out_path.with_suffix(".spec.json").relative_to(run_dir)),
                })
            else:
                res = render_platform_soul_clip(
                    source_path=source_path, platform=platform, out_path=out_path,
                    work_dir=tmp_dir / platform, strategy=strategy, episode=episode,
                    scenes=scenes, style_cfg=style_cfg, crf=args.crf,
                    min_free_mb=args.min_free_mb, run_id=run_id, story=shared_story,
                )
                anchor = float(res["scenes"][0]["source_start"])
                actual_win = {
                    "start": round(anchor, 3),
                    "duration": round(float(res["duration"]), 3),
                    "end": round(anchor + float(res["duration"]), 3),
                    "requested": win.get("requested"),
                    "trimmed_to_60s": False,
                    "mode": "story_montage",
                }
                windows[platform] = actual_win
                rec = dict(planned_rec)
                rec.update({
                    "exists": True, "planned": False, "status": "rendered",
                    "bytes": out_path.stat().st_size,
                    "duration": res["duration"],
                    "window": actual_win,
                    "render_mode": "soul_story",
                    "style_config": STYLE_CONFIG_REL,
                    "pacing_speed": res["speed"],
                    "loudness_lufs": res["loudness_lufs"],
                    "true_peak_db": res["true_peak_db"],
                    "story_spine": res["story"]["spine"],
                    "story_hook": res["story"]["hook"],
                    "story_script": res["story"]["script_text"],
                    "captions": res["captions"],
                    "banned_cliches_checked": True,
                    "spec_file": str(out_path.with_suffix(".spec.json").relative_to(run_dir)),
                })
            assets_by_platform[platform].append(rec)
    finally:
        if not args.dry_run:
            sg.cleanup_temp_dirs([tmp_dir], log_fn=log)
            if not any(tmp_dir.parent.iterdir() if tmp_dir.parent.exists() else []):
                try:
                    tmp_dir.parent.rmdir()
                except Exception:
                    pass

    # Add carousel slides as assets (Instagram)
    for idx in range(1, 5):
        rel = f"instagram/carousel/slide_{idx:02d}.png"
        p = run_dir / rel
        assets_by_platform["instagram"].append({
            "id": f"carousel_slide_{idx:02d}",
            "kind": "image",
            "label": f"Carousel slide {idx}/4",
            "path": rel,
            "exists": p.exists(),
            "planned": False,
            "status": "generated",
            "bytes": p.stat().st_size if p.exists() else 0,
            "width": 1080,
            "height": 1350,
            "uploaded": False,
            "group": "ig_carousel",
        })
    # FB text post has no media asset; metadata kept in upload_plan
    assets_flat = [a for arr in assets_by_platform.values() for a in arr]
    asset_map = {a["id"]: a["path"] for a in assets_flat}
    clip_map = {p: f"{p}_clip" for p in ("youtube", "instagram", "facebook")}

    status = "dry_run_ready" if args.dry_run else "ready"
    platforms = {
        "youtube_shorts": {
            "label": "YouTube Shorts",
            "package_dir": "youtube",
            "status": status,
            "metadata": yt,
            "metadata_file": "youtube/metadata.json",
            "files": ["youtube/title.txt", "youtube/description.txt", "youtube/tags.txt", "youtube/metadata.json"],
            "upload_plan": [{
                "id": "yt_short",
                "kind": "youtube_video",
                "asset_ids": ["youtube_clip"],
                "media": ["youtube/clip.mp4"],
                "metadata_file": "youtube/metadata.json",
                "title": yt["title"],
            }],
        },
        "instagram": {
            "label": "Instagram Reels + Post",
            "package_dir": "instagram",
            "status": status,
            "reel_metadata": ig["reel"],
            "carousel_metadata": ig["carousel"],
            "metadata_files": ["instagram/reel_metadata.json", "instagram/carousel_post.json"],
            "files": ["instagram/caption.txt", "instagram/carousel_caption.txt",
                      "instagram/reel_metadata.json", "instagram/carousel_post.json",
                      "instagram/carousel/slide_01.png", "instagram/carousel/slide_02.png",
                      "instagram/carousel/slide_03.png", "instagram/carousel/slide_04.png"],
            "upload_plan": [
                {
                    "id": "ig_reel",
                    "kind": "instagram_reel",
                    "asset_ids": ["instagram_clip"],
                    "media": ["instagram/reel.mp4"],
                    "metadata_file": "instagram/reel_metadata.json",
                },
                {
                    "id": "ig_carousel",
                    "kind": "instagram_carousel",
                    "asset_ids": [f"carousel_slide_{i:02d}" for i in range(1, 5)],
                    "media": [f"instagram/carousel/slide_{i:02d}.png" for i in range(1, 5)],
                    "metadata_file": "instagram/carousel_post.json",
                },
            ],
        },
        "facebook": {
            "label": "Facebook Reels + Post",
            "package_dir": "facebook",
            "status": status,
            "reel_metadata": fb["reel"],
            "post_metadata": fb["post"],
            "metadata_files": ["facebook/reel_metadata.json", "facebook/post_metadata.json"],
            "files": ["facebook/reel_caption.txt", "facebook/post.txt",
                      "facebook/reel_metadata.json", "facebook/post_metadata.json"],
            "upload_plan": [
                {
                    "id": "fb_reel",
                    "kind": "facebook_reel",
                    "asset_ids": ["facebook_clip"],
                    "media": ["facebook/reel.mp4"],
                    "metadata_file": "facebook/reel_metadata.json",
                },
                {
                    "id": "fb_post",
                    "kind": "facebook_post",
                    "asset_ids": [],
                    "media": [],
                    "metadata_file": "facebook/post_metadata.json",
                },
            ],
        },
    }
    # attach assets per platform
    platforms["youtube_shorts"]["assets"] = assets_by_platform["youtube"]
    platforms["instagram"]["assets"] = assets_by_platform["instagram"]
    platforms["facebook"]["assets"] = assets_by_platform["facebook"]

    disk_after = sg.disk_info()
    media_files = sg.media_files_in(run_dir)
    media_bytes = sum(p.stat().st_size for p in media_files)
    manifest = {
        "run_id": run_id,
        "created_at": now_iso(),
        "dry_run": bool(args.dry_run),
        "day": day,
        "episode_title": content["raw_title"],
        "topic": content["topic"],
        "gemini_model": content.get("gemini_model"),
        "topic_source": content.get("topic_source"),
        "fresh_hook": content.get("fresh_hook"),
        "strategy_updated_at": strategy.get("updated_at"),
        "strategy_next_topic": strategy.get("next_topic"),
        "source": {
            "path": str(source_path) if source_path else None,
            "exists": bool(source_path and source_path.exists()),
            "duration": src_dur,
            "resolution": f"{source_info.get('width')}x{source_info.get('height')}" if source_info else None,
        },
        "retention_rules": content["rules"],
        "shorts_style": {
            "config": STYLE_CONFIG_REL,
            "version": style_cfg.get("version"),
            "render_mode": render_mode,
            "pacing_speed": (style_cfg.get("pacing") or {}).get("speed", 1.0),
            "target_lufs": (style_cfg.get("audio") or {}).get("target_lufs", -14.0),
            "target_duration_sec": style_target,
            "banned_cliches_checked": True,
        },
        "storage_guard": {
            "single_copy": True,
            "mirror_copies": False,
            "clip_spec": ("720x1280 9:16 h264/yuv420p TV-range bt709 CRF24 30fps 30-60s"
                          if args.legacy_clips else
                          f"720x1280 9:16 h264/yuv420p TV-range bt709 CRF24 30fps ~{style_target:.0f}s soul story, 1.0x, -14 LUFS"),
            "media_delete_after_upload": True,
            "free_mb_before": disk_before["free_mb"],
            "free_mb_after_build": disk_after["free_mb"],
            "media_bytes": media_bytes,
            "media_mb": round(media_bytes / 1_000_000, 2),
            "estimated_clips_mb": round(sum(sg.estimate_short_mb(est_seconds(w), 1280, args.crf) for _, _, w, _ in planned_clips), 1),
        },
        "platforms": platforms,
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    LATEST_POINTER.parent.mkdir(parents=True, exist_ok=True)
    LATEST_POINTER.write_text(json.dumps({
        "run_id": run_id,
        "run_dir": str(run_dir),
        "manifest": str(run_dir / "manifest.json"),
        "dry_run": bool(args.dry_run),
        "updated_at": now_iso(),
    }, indent=2) + "\n", encoding="utf-8")

    # ── Summary
    lines = []
    lines.append(f"A2Z PLATFORM PACKAGES {'(DRY RUN)' if args.dry_run else ''} — {run_id}")
    lines.append(f"package_dir: {run_dir}")
    lines.append(f"source: {source_path} ({src_dur}s)" if source_path else "source: NONE")
    lines.append(f"shorts style: {STYLE_CONFIG_REL} (v{style_cfg.get('version')}) | mode={render_mode} | "
                 f"speed={(style_cfg.get('pacing') or {}).get('speed')}x | "
                 f"target={(style_cfg.get('audio') or {}).get('target_lufs')} LUFS")
    lines.append("")
    lines.append("[YOUTUBE SHORTS]")
    lines.append(f"  title ({len(yt['title'])} chars <60): {yt['title']}")
    lines.append(f"  clip: youtube/clip.mp4 | 720x1280 | CRF{args.crf} | {windows['youtube']['start']:.1f}s + {windows['youtube']['duration']:.1f}s"
                 + (" (planned dry-run)" if args.dry_run else ""))
    lines.append(f"  description: {yt['description'].splitlines()[0]}")
    lines.append(f"  tags ({len(yt['tags'])}): {', '.join(yt['tags'][:8])} ...")
    lines.append(f"  hashtags: {' '.join(yt['hashtags'])}")
    lines.append("")
    lines.append("[INSTAGRAM REELS + POST]")
    lines.append(f"  reel clip: instagram/reel.mp4 | 720x1280 | {windows['instagram']['start']:.1f}s + {windows['instagram']['duration']:.1f}s"
                 + (" (planned dry-run)" if args.dry_run else ""))
    ig_reel = ig["reel"]
    ig_carousel = ig["carousel"]
    lines.append(f"  reel caption hook: {ig_reel['caption'].splitlines()[0]}")
    lines.append(f"  hashtags ({len(ig_reel['hashtags'])}): {' '.join(ig_reel['hashtags'])}")
    lines.append(f"  carousel: 4 PNG slides (1080x1350) -> instagram/carousel/slide_01..04.png")
    lines.append(f"  carousel caption hook: {ig_carousel['caption'].splitlines()[0]}")
    lines.append("")
    lines.append("[FACEBOOK REELS + POST]")
    lines.append(f"  reel clip: facebook/reel.mp4 | 720x1280 | {windows['facebook']['start']:.1f}s + {windows['facebook']['duration']:.1f}s"
                 + (" (planned dry-run)" if args.dry_run else ""))
    lines.append(f"  reel hook: {fb['reel']['caption'].splitlines()[0]}")
    lines.append(f"  post question: {fb['post']['comment_question']}")
    lines.append(f"  post preview: {fb['post']['text'].splitlines()[0]}")
    lines.append("")
    lines.append(f"storage: free_before={disk_before['free_mb']:.1f} MB -> free_after={disk_after['free_mb']:.1f} MB | "
                 f"package_media={media_bytes / 1_000_000:.2f} MB ({len(media_files)} files) | "
                 f"est_clips={manifest['storage_guard']['estimated_clips_mb']:.1f} MB")
    lines.append(f"strategy next_topic: {strategy.get('next_topic')}")
    summary = "\n".join(lines)
    print(summary, flush=True)
    write_text(run_dir / "PACKAGE_SUMMARY.txt", summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
