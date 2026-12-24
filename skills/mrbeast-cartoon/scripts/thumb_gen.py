#!/usr/bin/env python3
"""Generate a high-CTR anime-cartoon MrBeast-style 16:9 thumbnail via Gemini.

Graceful by design:
- missing GEMINI_API_KEY  -> warning + exit 0 (never blocks upload)
- generation/API failure  -> warning + exit 0
- output is always resized/compressed to <= 2 MB for YouTube API
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "output" / "thumbnail.jpg"

# Locked brand style (user-specified). {title} and {hook_text} are injected.
STYLE_PROMPT = (
    "High-CTR YouTube thumbnail in vibrant anime-cartoon style for a viral challenge video "
    "titled '{title}'. Expressive shocked anime characters in the foreground (center character "
    "reaching toward camera in panic, others reacting dramatically). Giant slanted 3D comic text "
    "at the top in bright yellow and fiery red with thick black outlines reading '{hook_text}'. "
    "Glowing yellow-red prize banner underneath reading '$50,000 PRIZE!'. Dramatic red/blue neon "
    "rim lighting, countdown timer, camera drones, high contrast, 16:9 widescreen."
)

# Dynamically discovered via client.models.list(); curated current (Dec 2026)
# Nano Banana / Gemini image model fallbacks only — no deprecated Imagen or
# gemini-2.0/2.5-preview IDs that return 404 NOT_FOUND.
MODEL_CANDIDATES = [
    "gemini-3.1-flash-image",
    "gemini-nano-banana-2.1",
    "gemini-3-pro-image",
    "gemini-nano-banana-3",
    "gemini-3.1-flash-lite-image",
    "gemini-2.5-flash-image",
]


def log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[thumb_gen] {ts} {msg}"
    print(line, flush=True)


def _clean_text(value: str, limit: int = 80) -> str:
    text = " ".join(str(value or "").replace("\n", " ").split()).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def build_prompt(title: str, hook_text: str) -> str:
    title = _clean_text(title, 100) or "Epic Cartoon Challenge"
    hook_text = _clean_text(hook_text or title, 42) or "LAST TO QUIT WINS"
    # keep hook punchy / thumbnail-readable
    hook_text = hook_text.upper()
    return STYLE_PROMPT.format(title=title, hook_text=hook_text)


def _save_under_2mb(image_bytes: bytes, out_path: Path) -> Path:
    """Save as JPG (preferred) or PNG, resized/compressed to <= 2MB."""
    try:
        from PIL import Image
    except Exception as e:
        # No Pillow: write raw bytes as-is (best effort).
        out_path = out_path.with_suffix(".png")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(image_bytes)
        log(f"Pillow unavailable ({e}); wrote raw image bytes to {out_path}")
        return out_path

    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    # Ensure 16:9 1280x720 (YouTube recommended) while preserving content.
    target = (1280, 720)
    img = img.resize(target, Image.LANCZOS)

    out_path = out_path.with_suffix(".jpg")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    limit = 2 * 1024 * 1024
    for quality in (92, 88, 84, 78, 72, 66, 60):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True, progressive=True)
        data = buf.getvalue()
        if len(data) <= limit:
            out_path.write_bytes(data)
            log(f"saved thumbnail {out_path} ({len(data)/1024:.0f} KB, q={quality})")
            return out_path
    # Last resort: smaller resolution.
    img = img.resize((960, 540), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=74, optimize=True, progressive=True)
    data = buf.getvalue()
    out_path.write_bytes(data)
    log(f"saved thumbnail {out_path} ({len(data)/1024:.0f} KB, resized fallback)")
    return out_path


def _extract_image_bytes_from_response(resp) -> bytes | None:
    # google-genai generate_content response may carry inline image parts.
    # Walk candidates/parts defensively across SDK shapes.
    for cand in getattr(resp, "candidates", []) or []:
        content = getattr(cand, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            inline = getattr(part, "inline_data", None) or getattr(part, "inlineData", None)
            if inline is None and isinstance(part, dict):
                inline = part.get("inline_data") or part.get("inlineData")
            if inline is None:
                continue
            data = getattr(inline, "data", None)
            if data is None and isinstance(inline, dict):
                data = inline.get("data")
            if not data:
                continue
            if isinstance(data, (bytes, bytearray)):
                return bytes(data)
            if isinstance(data, str):
                import base64
                try:
                    return base64.b64decode(data)
                except Exception:
                    continue
    # Some responses expose .generated_images / .images
    for attr in ("generated_images", "images"):
        items = getattr(resp, attr, None) or []
        for item in items:
            img = getattr(item, "image", None) or item
            for field in ("image_bytes", "data", "_image_bytes"):
                data = getattr(img, field, None)
                if isinstance(data, (bytes, bytearray)) and data:
                    return bytes(data)
            # PIL-like image with save()
            if hasattr(img, "save"):
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                return buf.getvalue()
    return None


def _try_generate_images(client, model: str, prompt: str) -> bytes | None:
    # Imagen-style API: client.models.generate_images(model=..., prompt=...)
    gen_images = getattr(getattr(client, "models", None), "generate_images", None)
    if gen_images is None:
        return None
    try:
        resp = gen_images(model=model, prompt=prompt)
    except TypeError:
        # some SDK variants use different arg names
        try:
            resp = gen_images(model=model, prompt=prompt, config={"number_of_images": 1})
        except Exception:
            raise
    data = _extract_image_bytes_from_response(resp)
    if data:
        return data
    # direct shapes
    imgs = getattr(resp, "generated_images", None) or []
    for gi in imgs:
        image = getattr(gi, "image", None)
        if image is None:
            continue
        b = getattr(image, "image_bytes", None)
        if isinstance(b, (bytes, bytearray)) and b:
            return bytes(b)
        if hasattr(image, "save"):
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            return buf.getvalue()
    return None


def _try_generate_content_image(client, model: str, prompt: str) -> bytes | None:
    # Gemini image-generation models via generate_content + IMAGE modality.
    gen = getattr(getattr(client, "models", None), "generate_content", None)
    if gen is None:
        return None
    # SDK shape varies; try a few config spellings.
    attempts = [
        dict(model=model, contents=prompt, config={"response_modalities": ["IMAGE", "TEXT"]}),
        dict(model=model, contents=prompt, config={"responseModalities": ["IMAGE", "TEXT"]}),
        dict(model=model, contents=prompt),
    ]
    last_err = None
    for kwargs in attempts:
        try:
            resp = gen(**kwargs)
            data = _extract_image_bytes_from_response(resp)
            if data:
                return data
        except Exception as e:
            last_err = e
            continue
    if last_err:
        raise last_err
    return None


def generate_thumbnail(title: str, hook_text: str, out_path: Path = DEFAULT_OUT,
                       model: str | None = None) -> Path | None:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        log("GEMINI_API_KEY missing — skipping thumbnail generation (video upload unaffected)")
        return None

    try:
        from google import genai  # type: ignore
    except Exception as e:
        log(f"google-genai SDK unavailable ({e}) — skipping thumbnail generation")
        return None

    prompt = build_prompt(title, hook_text)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import gemini_models as gm
    except Exception:
        gm = None

    client = genai.Client(api_key=api_key)
    if model:
        models = [model]
    elif gm is not None:
        models = gm.choose_image_models(client, log=log) or MODEL_CANDIDATES
    else:
        models = MODEL_CANDIDATES
    log(f"image model candidates: {models[:4]}")
    errors: list[str] = []

    for m in models:
        try:
            log(f"calling image generation with model={m}")
            data = None
            try:
                data = _try_generate_content_image(client, m, prompt)
            except Exception as e:
                msg = str(e)
                if "404" in msg or "NOT_FOUND" in msg.upper():
                    log(f"model={m} returned 404 NOT_FOUND — skipping to next candidate")
                errors.append(f"{m}:generate_content:{type(e).__name__}:{msg[:220]}")
                data = None
            if not data and m.startswith("imagen-"):
                # Legacy SDK path only if an Imagen model ever appears in list().
                try:
                    data = _try_generate_images(client, m, prompt)
                except Exception as e:
                    errors.append(f"{m}:generate_images:{type(e).__name__}:{str(e)[:220]}")
            if data:
                saved = _save_under_2mb(data, out_path)
                # verify size
                size = saved.stat().st_size
                if size > 2 * 1024 * 1024:
                    log(f"thumbnail still too large ({size} bytes) — skipping upload")
                    return None
                log(f"thumbnail ready: {saved} ({size/1024:.0f} KB)")
                return saved
            errors.append(f"{m}:no_image_data")
        except Exception as e:
            errors.append(f"{m}:{type(e).__name__}:{e}")
            continue

    log("thumbnail generation failed for all models — skipping (video upload unaffected)")
    for err in errors[-4:]:
        log(f"  - {err[:300]}")
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate a YouTube thumbnail via Gemini (graceful fallback).")
    ap.add_argument("--title", default="", help="Video title")
    ap.add_argument("--hook", default="", help="Short hook text shown on thumbnail")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="Output image path (.jpg/.png)")
    ap.add_argument("--model", default="", help="Gemini/Imagen model override")
    args = ap.parse_args(argv)

    try:
        out = generate_thumbnail(
            title=args.title,
            hook_text=args.hook,
            out_path=Path(args.out),
            model=(args.model or None),
        )
        if out:
            print(str(out))
        else:
            log("no thumbnail produced (graceful exit)")
        return 0
    except Exception as e:
        # Never fail the caller / video upload.
        log(f"unexpected error ({type(e).__name__}: {e}) — skipping thumbnail (graceful exit)")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
