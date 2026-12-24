#!/usr/bin/env python3
"""Dynamic Gemini model discovery via google-genai `client.models.list()`.

Never hardcodes deprecated/shut-down IDs (e.g. gemini-2.0-flash, imagen-3.0-*).
Queries the live account's available models, filters for `generateContent`
support, and ranks current Flash / image-generation models by version.

Curated fallback lists contain only CURRENT (Dec 2026) model IDs, used only if
`client.models.list()` is unavailable or returns an empty/unusable list.
"""
from __future__ import annotations

import re

# Current generateContent-capable Flash / general models (Dec 2026).
TEXT_FLASH_FALLBACK = [
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-helium",
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-3-flash-preview",
]

# Current native image-generation models (Nano Banana family, Dec 2026).
IMAGE_FALLBACK = [
    "gemini-3.1-flash-image",
    "gemini-nano-banana-2.1",
    "gemini-3-pro-image",
    "gemini-nano-banana-3",
    "gemini-3.1-flash-lite-image",
    "gemini-2.5-flash-image",
]

# Explicitly excluded substrings (deprecated, shut down, non-generateContent).
TEXT_EXCLUDE = (
    "tts", "live", "image", "embedding", "transcribe", "robotics", "decision",
    "computer-use", "deep-research", "antigravity", "lyria", "genie", "omni",
    "imagen", "2.0", "2.5-flash", "2.5-pro",
)
IMAGE_EXCLUDE = (
    "tts", "live", "embedding", "transcribe", "robotics", "decision",
    "computer-use", "deep-research", "antigravity", "lyria", "genie", "omni",
    "imagen-3", "imagen-4", "2.0",
)


def strip_prefix(name: str) -> str:
    s = str(name or "").strip()
    return s[len("models/"):] if s.startswith("models/") else s


def get_field(obj, *names, default=None):
    for n in names:
        if isinstance(obj, dict) and n in obj:
            return obj[n]
        if hasattr(obj, n):
            return getattr(obj, n)
    return default


def fetch_model_objects(client, log=None) -> list:
    """Call client.models.list() once and return model objects (or [])."""
    try:
        models_api = getattr(client, "models", None)
        lister = getattr(models_api, "list", None)
        if lister is None:
            return []
        resp = lister()
        return list(resp) if hasattr(resp, "__iter__") else []
    except Exception as e:
        if log:
            log(f"client.models.list() unavailable ({type(e).__name__}: {str(e)[:200]})")
        return []


def list_models(client, log=None) -> list[str]:
    """Return available model IDs from client.models.list(), or [] on failure."""
    items = fetch_model_objects(client, log=None)
    out: list[str] = []
    for m in items:
        name = strip_prefix(get_field(m, "name", "id", "model", default=""))
        if name and name not in out:
            out.append(name)
    if log:
        log(f"client.models.list() returned {len(out)} models")
    return out


def supports_generate_content(model_obj) -> bool:
    """Return True if supported_actions advertises generateContent (or unknown)."""
    actions = get_field(model_obj, "supported_actions", "supportedActions", "actions", default=None)
    if not actions:
        return True  # SDK/account did not publish actions; rely on name filter
    parts = []
    for a in actions:
        if isinstance(a, str):
            parts.append(a)
        else:
            parts.append(str(get_field(a, "name", "action", default="") or ""))
    joined = " ".join(parts).lower()
    return "generatecontent" in joined or "generate_content" in joined


def _version_key(name: str) -> tuple:
    """Parse model version like gemini-3.8-flash -> (3, 8)."""
    nums = re.findall(r"(?:gemini-|nano-banana-)?(\d+)(?:\.(\d+))?", name)
    if nums:
        return (int(nums[0][0]), int(nums[0][1] or 0))
    if "helium" in name:
        return (4, 5)
    if "neon" in name:
        return (4, 2)
    if "carbon" in name:
        return (4, 1)
    return (0, 0)


def _rank(name: str) -> tuple:
    """Higher is better: Flash/image family first, newest version, stable > preview."""
    low = name.lower()
    family = 1 if ("flash" in low or "nano-banana" in low) else 0
    ver = _version_key(name)
    stable = 0 if "preview" in name or "exp" in name else 1
    flash_kind = 2 if low.endswith("-flash") or "-flash-" in low else 1
    return (family, ver, stable, flash_kind, -len(name))


def choose_text_flash_models(client, log=None) -> list[str]:
    """Pick latest available Gemini Flash models supporting generateContent."""
    items = fetch_model_objects(client, log=log)
    action_map = {}
    discovered = []
    for m in items:
        n = strip_prefix(get_field(m, "name", "id", "model", default=""))
        if n:
            action_map[n] = m
            if n not in discovered:
                discovered.append(n)
    if log:
        log(f"client.models.list() returned {len(discovered)} models")

    candidates = []
    for name in discovered:
        low = name.lower()
        if not low.startswith("gemini-"):
            continue
        if any(x in low for x in TEXT_EXCLUDE):
            continue
        m_obj = action_map.get(name)
        if m_obj is not None and not supports_generate_content(m_obj):
            continue
        if "flash" in low or any(x in low for x in ("helium", "neon", "carbon")):
            candidates.append(name)

    candidates.sort(key=_rank, reverse=True)
    if log:
        log(f"available generateContent Gemini Flash models: {candidates[:6]}")
        if candidates:
            log(f"CHOSEN TEXT MODEL: {candidates[0]}")
        else:
            log(f"no Flash model discovered; CHOSEN FALLBACK TEXT MODEL: {TEXT_FLASH_FALLBACK[0]}")

    # Merge discovered (ranked) with curated current fallbacks, deduped.
    out = list(dict.fromkeys(candidates + TEXT_FLASH_FALLBACK))
    return out


def choose_image_models(client, log=None) -> list[str]:
    """Pick available Gemini native image-generation models supporting generateContent."""
    items = fetch_model_objects(client, log=log)
    action_map = {}
    discovered = []
    for m in items:
        n = strip_prefix(get_field(m, "name", "id", "model", default=""))
        if n:
            action_map[n] = m
            if n not in discovered:
                discovered.append(n)
    if log:
        log(f"client.models.list() returned {len(discovered)} models")

    candidates = []
    for name in discovered:
        low = name.lower()
        if not (low.startswith("gemini-") or "nano-banana" in low):
            continue
        if any(x in low for x in IMAGE_EXCLUDE):
            continue
        if not ("image" in low or "nano-banana" in low):
            continue
        m_obj = action_map.get(name)
        if m_obj is not None and not supports_generate_content(m_obj):
            continue
        candidates.append(name)

    candidates.sort(key=_rank, reverse=True)
    if log:
        log(f"available Gemini image models: {candidates[:6]}")
        if candidates:
            log(f"CHOSEN IMAGE MODEL: {candidates[0]}")
        else:
            log(f"no image model discovered; CHOSEN FALLBACK IMAGE MODEL: {IMAGE_FALLBACK[0]}")

    return list(dict.fromkeys(candidates + IMAGE_FALLBACK))
