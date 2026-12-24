#!/usr/bin/env python3
"""Generate a high-CTR 1280x720 YouTube thumbnail.

Primary path: dynamically discovered Gemini image / Imagen model via
scripts/gemini_client.py (exact model logged).
Fallback path (404 / quota / billing / SDK / missing key): NEVER silently skips.
Builds a crisp Pillow backup thumbnail from a dramatic frame of the rendered
MP4 (when --video is provided) with bold yellow/red outlined 2–3 word hook text
and a red arrow + badge.

Every output is strictly 1280x720 RGB JPG or PNG and <= 2 MB.
A sidecar `<out>.meta.json` records the exact source/model/size/API status.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SCRIPTS = BASE / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

DEFAULT_OUT = BASE / "output" / "thumbnail.jpg"
WIDTH, HEIGHT = 1280, 720
MAX_BYTES = 2 * 1024 * 1024
FONT_DIRS = [BASE / "assets" / "fonts", Path("/usr/share/fonts/truetype/dejavu")]

STYLE_PROMPT = (
    "High-CTR YouTube thumbnail in vibrant anime-cartoon style for a viral challenge video "
    "titled '{title}'. Expressive shocked anime characters in the foreground (center character "
    "reaching toward camera in panic, others reacting dramatically). Giant slanted 3D comic text "
    "at the top in bright yellow and fiery red with thick black outlines reading '{hook_text}'. "
    "Glowing yellow-red prize banner underneath. Dramatic red/blue neon rim lighting, countdown "
    "timer, camera drones, high contrast, 16:9 widescreen, no watermark."
)

STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "in", "on", "to", "for", "with", "at",
    "by", "from", "as", "is", "are", "was", "were", "be", "been", "it", "its",
    "this", "that", "these", "those", "i", "you", "he", "she", "we", "they",
    "my", "your", "our", "his", "her", "their", "me", "him", "us", "them",
    "will", "would", "can", "could", "did", "do", "does", "not", "no", "but",
    "if", "then", "than", "so", "very", "just", "about", "after", "before",
}


def log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[thumb_gen] {ts} {msg}", flush=True)


def _clean_text(value: str, limit: int = 100) -> str:
    text = " ".join(str(value or "").replace("\n", " ").split()).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def derive_hook_words(hook_text: str, title: str = "") -> str:
    """Return a punchy 2-4 word uppercase hook for the thumbnail."""
    raw = _clean_text(hook_text or title, 120)
    # Keep money tokens like $100,000 as one word.
    words = re.findall(r"\$?\d[\d,.]*[KMB]?|[A-Za-z][A-Za-z0-9$'’\-]*", raw)
    # If the explicit hook is already a short 2-3 word phrase, keep it as-is.
    if 2 <= len(words) <= 3 and len(raw) <= 28:
        return " ".join(w.upper() for w in words)
    scored: list[tuple[int, int, str]] = []
    for idx, w in enumerate(words):
        low = w.lower().strip(".,!?:;")
        if not low or low in STOPWORDS:
            continue
        score = 0
        if any(ch.isdigit() for ch in low) or "$" in low:
            score += 4
        if len(low) >= 5:
            score += 2
        if low in ("wins", "win", "last", "quit", "locked", "trapped", "escape", "survive", "insane", "twist"):
            score += 3
        scored.append((score, -idx, re.sub(r"[^A-Za-z0-9$,]", "", w).upper()))
    scored.sort(reverse=True)
    picked: list[tuple[int, str]] = []
    for _score, neg_idx, word in scored:
        if word and all(word != p[1] for p in picked):
            picked.append((-neg_idx, word))
        if len(picked) >= 3:
            break
    picked.sort(key=lambda t: t[0])
    out = [p[1] for p in picked if p[1]]
    if len(out) < 2:
        for w in words:
            word = re.sub(r"[^A-Za-z0-9$]", "", w).upper()
            if word and word not in out:
                out.append(word)
            if len(out) >= 2:
                break
    return " ".join(out[:3]) or "WATCH THIS"


def build_prompt(title: str, hook_text: str) -> str:
    title = _clean_text(title, 100) or "Epic Cartoon Challenge"
    hook = derive_hook_words(hook_text or title, title)
    return STYLE_PROMPT.format(title=title, hook_text=hook)


# ─────────────────────────────────────────────────────────────────────────────
# strict image save (1280x720, <=2MB, JPG/PNG)
def _normalize_image(img):
    from PIL import ImageOps
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    return ImageOps.fit(img.convert("RGB"), (WIDTH, HEIGHT), method=0, centering=(0.5, 0.5))


def save_strict_thumbnail(img, out_path: Path) -> Path:
    """Save image strictly as 1280x720 JPG/PNG <= 2 MB; verifies dimensions."""
    from PIL import Image
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = _normalize_image(img)
    want_png = out_path.suffix.lower() == ".png"
    if want_png:
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        data = buf.getvalue()
        if len(data) <= MAX_BYTES:
            out_path.write_bytes(data)
            return _verify_saved(out_path)
        # Fall back to JPG filename if PNG cannot fit under 2MB at 1280x720.
        out_path = out_path.with_suffix(".jpg")
    for quality in (92, 88, 84, 78, 72, 66, 60, 54, 48, 42, 36):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True, progressive=True)
        data = buf.getvalue()
        if len(data) <= MAX_BYTES:
            out_path.write_bytes(data)
            log(f"saved strict thumbnail {out_path} ({len(data)/1024:.0f} KB, q={quality}, {WIDTH}x{HEIGHT})")
            return _verify_saved(out_path)
    raise RuntimeError("could not compress thumbnail under 2 MB at 1280x720")


def _verify_saved(path: Path) -> Path:
    from PIL import Image
    if not path.exists() or path.stat().st_size <= 0:
        raise RuntimeError(f"thumbnail missing after save: {path}")
    size = path.stat().st_size
    if size > MAX_BYTES:
        raise RuntimeError(f"thumbnail exceeds 2 MB ({size} bytes): {path}")
    with Image.open(path) as im:
        if im.size != (WIDTH, HEIGHT):
            raise RuntimeError(f"thumbnail dimensions {im.size} != {(WIDTH, HEIGHT)}")
        fmt = (im.format or "").upper()
        if fmt not in ("JPEG", "PNG"):
            raise RuntimeError(f"thumbnail format {fmt} not JPG/PNG")
    return path


# ─────────────────────────────────────────────────────────────────────────────
# backup renderer (Pillow, from rendered video frame when available)
def _font(size: int, bold: bool = True):
    from PIL import ImageFont
    names = ["LilitaOne-Regular.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans.ttf"] if bold else [
        "DejaVuSans-Bold.ttf", "DejaVuSans.ttf"]
    for d in FONT_DIRS:
        for n in names:
            p = d / n
            if p.exists():
                try:
                    return ImageFont.truetype(str(p), size)
                except Exception:
                    continue
    return ImageFont.load_default()


def probe_duration(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=45,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {(r.stderr or '')[-200:]}")
    return float((r.stdout or "0").strip() or 0.0)


def extract_dramatic_frame(video_path: Path, out_png: Path) -> bool:
    """Extract a dramatic mid-video frame using bounded ffmpeg timeout."""
    video_path = Path(video_path)
    if not video_path.exists() or video_path.stat().st_size <= 0:
        return False
    try:
        dur = probe_duration(video_path)
    except Exception as e:
        log(f"backup frame probe failed: {e}")
        dur = 0.0
    points = []
    for frac in (0.42, 0.55, 0.25, 0.7, 0.1):
        if dur > 0:
            points.append(max(0.0, dur * frac))
    points.extend([0.0])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    for ts in points:
        try:
            if out_png.exists():
                out_png.unlink()
            r = subprocess.run(
                ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                 "-ss", f"{ts:.3f}", "-i", str(video_path),
                 "-frames:v", "1", "-q:v", "2", str(out_png)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60,
            )
            if r.returncode == 0 and out_png.exists() and out_png.stat().st_size > 2000:
                log(f"backup frame extracted at {ts:.2f}s -> {out_png.name}")
                return True
        except subprocess.TimeoutExpired:
            log(f"backup frame extraction timed out at {ts:.2f}s")
        except Exception as e:
            log(f"backup frame extraction error: {e}")
    return False


def _badge_text(title: str, hook_text: str) -> str:
    """Pick a punchy bright-red badge label (money hook if present, else NEW!)."""
    m = re.search(r"\$\s?\d[\d,.]*\s?[KMB]?", f"{hook_text} {title}", flags=re.I)
    if m:
        raw = re.sub(r"\s+", "", m.group(0)).upper()
        # Compact $100,000 -> $100K for a chunky readable corner badge.
        m2 = re.fullmatch(r"\$(\d{1,3}),(\d{3})(?:[.,]\d+)?", raw)
        if m2:
            return f"${m2.group(1)}K"
        return raw[:10]
    return "NEW!"


def _punch_background(img):
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter
    img = _normalize_image(img)
    # Crisp, punchy MP4 frame: boosted saturation, contrast, brightness + sharpness.
    img = ImageEnhance.Color(img).enhance(1.36)
    img = ImageEnhance.Contrast(img).enhance(1.24)
    img = ImageEnhance.Brightness(img).enhance(1.04)
    img = ImageEnhance.Sharpness(img).enhance(1.35)
    # dark gradient on left + bottom for bold yellow/red text readability
    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for x in range(0, WIDTH, 8):
        alpha = int(210 * max(0.0, 1.0 - x / (WIDTH * 0.68)))
        od.rectangle([x, 0, x + 8, HEIGHT], fill=(4, 6, 20, alpha))
    for y in range(HEIGHT - 190, HEIGHT, 8):
        alpha = int(190 * ((y - (HEIGHT - 190)) / 190.0))
        od.rectangle([0, y, WIDTH, y + 8], fill=(2, 4, 12, alpha))
    overlay = overlay.filter(ImageFilter.GaussianBlur(3))
    return Image.alpha_composite(img.convert("RGBA"), overlay)


def _fallback_background():
    from PIL import Image, ImageDraw, ImageFilter
    img = Image.new("RGB", (WIDTH, HEIGHT), (10, 18, 44))
    d = ImageDraw.Draw(img)
    for y in range(HEIGHT):
        k = y / HEIGHT
        col = (int(8 + 90 * k), int(18 + 30 * (1 - k)), int(50 + 20 * (1 - k)))
        d.line([(0, y), (WIDTH, y)], fill=col)
    # bright radial burst behind center-right
    glow = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for rad, col in ((520, (110, 30, 12)), (340, (210, 70, 15)), (200, (255, 170, 30))):
        gd.ellipse([960 - rad, 420 - rad, 960 + rad, 420 + rad], fill=col)
    glow = glow.filter(ImageFilter.GaussianBlur(60))
    from PIL import ImageChops
    img = ImageChops.add(img, glow)
    return img.convert("RGBA")


def _draw_fancy_text(canvas, text: str, center: tuple[int, int], size: int, fill):
    from PIL import ImageDraw
    d = ImageDraw.Draw(canvas)
    font = _font(size, bold=True)
    # shrink to fit 72% width so the arrow/badge stay clear
    max_w = int(WIDTH * 0.72)
    while size > 46:
        bbox = d.textbbox((0, 0), text, font=font, stroke_width=20)
        if bbox[2] - bbox[0] <= max_w:
            break
        size -= 8
        font = _font(size, bold=True)
    x, y = center
    # hard comic shadow -> thick black outline -> bright yellow/red fill
    d.text((x + 12, y + 14), text, font=font, fill=(0, 0, 0, 240), anchor="mm",
           stroke_width=24, stroke_fill=(0, 0, 0, 245))
    d.text((x, y), text, font=font, fill=fill, anchor="mm",
           stroke_width=20, stroke_fill=(0, 0, 0, 255))
    d.text((x, y), text, font=font, fill=fill, anchor="mm",
           stroke_width=6, stroke_fill=fill)
    return size


def build_backup_thumbnail(title: str, hook_text: str, out_path: Path,
                           video_path: Path | None = None) -> tuple[Path, dict]:
    """Build a crisp Pillow backup thumbnail from a rendered frame + hook + arrow/badge."""
    from PIL import Image, ImageDraw, ImageFilter

    tmp_frame = Path(out_path).parent / f".frame_{os.getpid()}.png"
    used_frame = False
    base_img = None
    if video_path:
        try:
            used_frame = extract_dramatic_frame(Path(video_path), tmp_frame)
            if used_frame:
                base_img = Image.open(tmp_frame).convert("RGB")
        except Exception as e:
            log(f"backup frame load failed: {e}")
    try:
        canvas = _punch_background(base_img) if base_img is not None else _fallback_background()
    finally:
        if base_img is not None:
            try:
                base_img.close()
            except Exception:
                pass
        try:
            if tmp_frame.exists():
                tmp_frame.unlink()
        except Exception:
            pass

    hook_words = derive_hook_words(hook_text or title, title)
    parts = hook_words.split()
    if len(parts) >= 4:
        line1, line2 = " ".join(parts[:2]), " ".join(parts[2:4])
    elif len(parts) == 3:
        line1 = " ".join(parts[:2])
        line2 = parts[2]
    elif len(parts) == 2:
        line1, line2 = parts[0], parts[1]
    else:
        line1, line2 = parts[0] if parts else "WATCH", "THIS"

    # big two-line comic hook: yellow + red fills with thick black outlines
    _draw_fancy_text(canvas, line1, (WIDTH // 2 - 125, 245), 152, (255, 232, 0, 255))
    _draw_fancy_text(canvas, line2, (WIDTH // 2 - 125, 420), 178, (255, 58, 42, 255))

    # bright red corner badge with yellow border (rotated slightly for comic energy)
    from PIL import Image as _PILImage
    badge_txt = _badge_text(title, hook_text)
    badge_layer = _PILImage.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    bd = ImageDraw.Draw(badge_layer)
    bfont = _font(58, bold=True)
    bb = bd.textbbox((0, 0), badge_txt, font=bfont, stroke_width=5)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    bx, by = 46, 42
    px, py = 26, 16
    rect = [bx, by, bx + tw + px * 2, by + th + py * 2 + 10]
    bd.rounded_rectangle([rect[0] + 7, rect[1] + 9, rect[2] + 7, rect[3] + 9],
                         radius=26, fill=(0, 0, 0, 175))
    bd.rounded_rectangle(rect, radius=26, fill=(232, 22, 28, 250),
                         outline=(255, 232, 0, 255), width=8)
    bd.text((bx + px + tw / 2, by + py + th / 2 + 3), badge_txt, font=bfont,
            fill=(255, 248, 225, 255), anchor="mm", stroke_width=5,
            stroke_fill=(20, 8, 6, 255))
    badge_layer = badge_layer.rotate(-4, resample=_PILImage.BICUBIC,
                                     center=((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2))
    canvas = Image.alpha_composite(canvas, badge_layer)

    # bright red comic arrow with yellow edge pointing at the hook
    arrow_layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    ad = ImageDraw.Draw(arrow_layer)
    pts = [(1185, 585), (845, 500), (845, 455), (705, 545), (845, 635), (845, 590), (1185, 675)]
    ad.polygon([(x + 9, y + 11) for x, y in pts], fill=(0, 0, 0, 170))
    ad.polygon(pts, fill=(242, 26, 32, 255))
    ad.line(pts + [pts[0]], fill=(0, 0, 0, 255), width=17, joint="curve")
    ad.line(pts + [pts[0]], fill=(255, 232, 0, 255), width=8, joint="curve")
    arrow_layer = arrow_layer.filter(ImageFilter.GaussianBlur(0.4))
    canvas = Image.alpha_composite(canvas, arrow_layer)

    # subtle bottom strip with cleaned title
    strip = Image.new("RGBA", (WIDTH, 74), (4, 8, 20, 215))
    canvas.alpha_composite(strip, (0, HEIGHT - 74))
    d = ImageDraw.Draw(canvas)
    title_line = _clean_text(title, 78) or "Neokaiclassy Challenge"
    d.text((40, HEIGHT - 37), title_line, font=_font(34, bold=True),
           fill=(255, 255, 255, 245), anchor="lm", stroke_width=4, stroke_fill=(0, 0, 0, 255))

    saved = save_strict_thumbnail(canvas.convert("RGB"), Path(out_path))
    meta = {"source": "backup", "model": None, "frame_from_video": bool(used_frame),
            "video_path": str(video_path) if video_path else None,
            "hook_text": hook_words}
    return saved, meta


# ─────────────────────────────────────────────────────────────────────────────
def _write_meta(saved_path: Path, meta: dict) -> Path:
    from PIL import Image
    meta = dict(meta)
    meta["path"] = str(saved_path)
    meta["bytes"] = saved_path.stat().st_size
    try:
        with Image.open(saved_path) as im:
            meta["width"], meta["height"] = im.size
            meta["mime"] = "image/png" if (im.format or "").upper() == "PNG" else "image/jpeg"
    except Exception:
        meta.setdefault("mime", "image/jpeg")
    meta["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    sidecar = Path(str(saved_path) + ".meta.json")
    sidecar.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return sidecar


def sidecar_meta(image_path: Path) -> dict:
    p = Path(str(image_path) + ".meta.json")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def generate_thumbnail(title: str, hook_text: str, out_path: Path = DEFAULT_OUT,
                       model: str | None = None, video_path: Path | None = None) -> Path:
    """Generate Gemini thumbnail or documented Pillow backup. Never silently skips."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    prompt = build_prompt(title, hook_text)
    api_errors: list[str] = []
    chosen_model = model or None
    data = None

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        api_errors.append("GEMINI_API_KEY missing")
        log("GEMINI_API_KEY missing — building Pillow backup thumbnail instead of skipping")
    else:
        try:
            import gemini_client as gc
            client = gc.make_client(api_key=api_key)
            models = [model] if model else gc.choose_image_models(client, log=log)
            data, chosen_model, errs = gc.generate_image_bytes(
                prompt, client=client, models=models, log=log,
            )
            api_errors.extend(errs)
            if not data:
                quota_hit = any(
                    getattr(gc, "is_quota_error", lambda s: "429" in str(s).lower()
                            or "resource_exhausted" in str(s).lower())(e)
                    for e in errs
                )
                if quota_hit:
                    # gemini_client already logged one crisp 429 warning; fall straight through.
                    pass
                else:
                    log("Gemini image generation failed for all discovered models — building Pillow backup")
                    for e in errs[-4:]:
                        log(f"  gemini error: {e}")
        except Exception as e:
            msg = f"{type(e).__name__}: {str(e)[:400]}"
            api_errors.append(msg)
            log(f"Gemini image pipeline error: {msg} — building Pillow backup")

    frame_note = ""
    if data:
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(data))
            saved = save_strict_thumbnail(img, out_path)
            _write_meta(saved, {
                "source": "gemini",
                "model": chosen_model,
                "prompt": prompt,
                "api_errors": api_errors,
                "frame_from_video": False,
            })
            log(f"THUMBNAIL_SOURCE=gemini model={chosen_model} path={saved}")
            return saved
        except Exception as e:
            msg = f"{type(e).__name__}: {str(e)[:400]}"
            api_errors.append(f"gemini image save failed: {msg}")
            log(f"Gemini image could not be saved ({msg}) — building Pillow backup")
    frame_note = "frame" if video_path and Path(video_path).exists() else "no-frame"

    saved, meta = build_backup_thumbnail(title, hook_text, out_path, video_path=video_path)
    meta["api_errors"] = api_errors
    meta["gemini_error"] = api_errors[-1] if api_errors else None
    meta["prompt"] = prompt
    meta["fallback_reason"] = api_errors[-1] if api_errors else "gemini_unavailable"
    meta["backup_mode"] = f"pillow_{frame_note}"
    _write_meta(saved, meta)
    log(f"THUMBNAIL_SOURCE=backup mode=pillow_{frame_note} path={saved} bytes={saved.stat().st_size}")
    return saved


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate a strict 1280x720 YouTube thumbnail (Gemini + Pillow backup).")
    ap.add_argument("--title", default="", help="Video title")
    ap.add_argument("--hook", default="", help="Short hook text shown on thumbnail")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="Output image path (.jpg/.png)")
    ap.add_argument("--model", default="", help="Optional image model override (dynamic discovery otherwise)")
    ap.add_argument("--video", default="", help="Rendered MP4 path for dramatic backup frame")
    args = ap.parse_args(argv)

    try:
        out = generate_thumbnail(
            title=args.title,
            hook_text=args.hook,
            out_path=Path(args.out),
            model=(args.model or None),
            video_path=(Path(args.video) if args.video else None),
        )
        meta = sidecar_meta(out)
        print(json.dumps({"ok": True, "path": str(out), "meta": meta}, ensure_ascii=False))
        return 0
    except Exception as e:
        log(f"FATAL thumbnail failure: {type(e).__name__}: {e}")
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
