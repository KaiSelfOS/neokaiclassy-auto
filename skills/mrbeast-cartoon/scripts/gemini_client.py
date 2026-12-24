#!/usr/bin/env python3
"""Central Gemini client: dynamic model discovery via client.models.list() + cache.

Design rules
------------
* NEVER hardcodes model IDs (no legacy / shut-down IDs anywhere).
* Discovers every model available to the API key once per process, caches the
  result, and ranks current stable Flash / Flash-Lite text models and native
  Gemini image / Imagen image-output models.
* Logs the exact model chosen for every operation.
* Applies explicit HTTP timeouts and bounded retries; never hangs forever.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import socket
import threading
import time
from typing import Any

HTTP_TIMEOUT_MS = int(os.environ.get("GEMINI_HTTP_TIMEOUT_MS", "45000"))
MAX_MODEL_ATTEMPTS = 3
MAX_LIST_ATTEMPTS = 2

_CACHE_LOCK = threading.Lock()
_MODEL_CACHE: dict[str, list[dict]] = {}


def log_default(msg: str) -> None:
    print(f"[gemini_client] {time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def strip_prefix(name: str) -> str:
    s = str(name or "").strip()
    return s[len("models/"):] if s.startswith("models/") else s


def get_field(obj: Any, *names: str, default=None):
    for n in names:
        if isinstance(obj, dict) and n in obj:
            return obj[n]
        if hasattr(obj, n):
            return getattr(obj, n)
    return default


def _cache_key(client: Any, api_key: str | None = None) -> str:
    if api_key:
        return f"key:{api_key[-8:]}"
    env_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if env_key:
        return f"key:{env_key[-8:]}"
    try:
        api_client = getattr(client, "_api_client", None)
        k = getattr(api_client, "api_key", None) if api_client is not None else None
        if k:
            return f"key:{str(k)[-8:]}"
    except Exception:
        pass
    return f"id:{id(client)}"


def _actions_of(obj: Any) -> list[str]:
    actions = get_field(
        obj, "supported_actions", "supportedActions", "actions",
        "supported_generation_methods", "supportedGenerationMethods", default=None,
    )
    out: list[str] = []
    for a in actions or []:
        if isinstance(a, str):
            out.append(a)
        else:
            val = get_field(a, "name", "action", default="")
            if val:
                out.append(str(val))
    return out


def _supports(actions: list[str], wanted: tuple[str, ...]) -> bool:
    if not actions:
        return True  # API did not publish actions; rely on name filters
    joined = " ".join(actions).lower()
    return any(w.lower() in joined for w in wanted)


def fetch_model_descriptors(client: Any, log=None, force: bool = False) -> list[dict]:
    """Call client.models.list() once (cached), returning [{name, actions}]."""
    log = log or log_default
    key = _cache_key(client)
    with _CACHE_LOCK:
        if not force and key in _MODEL_CACHE:
            return list(_MODEL_CACHE[key])

    items: list = []
    last_err = None
    for attempt in range(1, MAX_LIST_ATTEMPTS + 1):
        try:
            models_api = getattr(client, "models", None)
            lister = getattr(models_api, "list", None)
            if lister is None:
                raise RuntimeError("client.models.list is unavailable in this SDK")
            resp = lister()
            items = list(resp) if hasattr(resp, "__iter__") else []
            last_err = None
            break
        except Exception as e:
            last_err = e
            if attempt < MAX_LIST_ATTEMPTS:
                time.sleep(1.5 * attempt)

    if last_err is not None:
        log(f"client.models.list() failed ({type(last_err).__name__}: {str(last_err)[:240]})")
        return []

    descs: list[dict] = []
    seen: set[str] = set()
    for m in items:
        name = strip_prefix(get_field(m, "name", "id", "model", default=""))
        if not name or name in seen:
            continue
        seen.add(name)
        descs.append({"name": name, "actions": _actions_of(m)})

    with _CACHE_LOCK:
        _MODEL_CACHE[key] = descs
    log(f"client.models.list() returned {len(descs)} models (cached)")
    return list(descs)


def _version_tuple(name: str) -> tuple[int, int]:
    low = str(name or "").lower()
    m = re.search(r"(?:gemini|imagen|nano-banana)[-_](\d+)(?:[._](\d+))?", low)
    if not m:
        return (0, 0)
    return (int(m.group(1)), int(m.group(2) or 0))


def _is_legacy_family(name: str) -> bool:
    """Reject old major generations (1.x / 2.x) using version math only."""
    major, _minor = _version_tuple(name)
    return 0 < major < 3


def _is_stable(name: str) -> int:
    low = name.lower()
    return 0 if any(x in low for x in ("preview", "exp", "experimental", "beta", "latest")) else 1


_TEXT_EXCLUDE = (
    "tts", "live", "image", "embedding", "embed", "transcribe", "robotics",
    "decision", "computer-use", "computer_use", "deep-research", "deep_research",
    "antigravity", "lyria", "genie", "omni", "audio", "native-audio", "veo",
    "video", "vision", "guard", "aqa",
)
_IMAGE_EXCLUDE = (
    "tts", "live", "embedding", "embed", "transcribe", "robotics", "decision",
    "computer-use", "computer_use", "deep-research", "deep_research",
    "antigravity", "lyria", "genie", "omni", "audio", "veo", "video",
)


def choose_text_models(client: Any, log=None) -> list[str]:
    """Rank discovered generateContent text models, preferring latest stable Flash/Flash-Lite."""
    log = log or log_default
    descs = fetch_model_descriptors(client, log=log)
    candidates: list[str] = []
    for d in descs:
        name = d["name"]
        low = name.lower()
        if not low.startswith("gemini-"):
            continue
        if any(x in low for x in _TEXT_EXCLUDE):
            continue
        if _is_legacy_family(name):
            continue
        if not _supports(d.get("actions") or [], ("generateContent", "generate_content")):
            continue
        candidates.append(name)

    def rank(name: str) -> tuple:
        low = name.lower()
        is_flash = 1 if "flash" in low else 0
        is_lite = 1 if "lite" in low else 0
        ver = _version_tuple(name)
        # stable first -> Flash/Flash-Lite -> newest version -> full Flash before Lite
        return (_is_stable(name), is_flash, ver[0], ver[1], 1 - is_lite, -len(name))

    candidates.sort(key=rank, reverse=True)
    log(f"available Gemini text models (ranked): {candidates[:8]}")
    if candidates:
        log(f"CHOSEN TEXT MODEL: {candidates[0]}")
    else:
        log("NO TEXT MODEL DISCOVERED via client.models.list()")
    return candidates


def choose_image_models(client: Any, log=None) -> list[str]:
    """Rank discovered Gemini image-generation / Imagen image-output models."""
    log = log or log_default
    descs = fetch_model_descriptors(client, log=log)
    candidates: list[str] = []
    for d in descs:
        name = d["name"]
        low = name.lower()
        is_imagen = low.startswith("imagen")
        is_gemini_image = low.startswith("gemini-") and ("image" in low or "nano-banana" in low)
        is_nano = "nano-banana" in low
        if not (is_imagen or is_gemini_image or is_nano):
            continue
        if any(x in low for x in _IMAGE_EXCLUDE):
            continue
        if _is_legacy_family(name):
            continue
        actions = d.get("actions") or []
        if is_imagen:
            if not _supports(actions, ("predict", "generateImages", "generate_images", "generateContent", "generate_content")):
                continue
        else:
            if not _supports(actions, ("generateContent", "generate_content")):
                continue
        candidates.append(name)

    def rank(name: str) -> tuple:
        low = name.lower()
        ver = _version_tuple(name)
        is_gemini_native = 1 if ("nano-banana" in low or ("gemini" in low and "image" in low)) else 0
        return (_is_stable(name), ver[0], ver[1], is_gemini_native, -len(name))

    candidates.sort(key=rank, reverse=True)
    log(f"available Gemini/Imagen image models (ranked): {candidates[:8]}")
    if candidates:
        log(f"CHOSEN IMAGE MODEL: {candidates[0]}")
    else:
        log("NO IMAGE MODEL DISCOVERED via client.models.list()")
    return candidates


def model_api_kind(model: str) -> str:
    return "imagen" if str(model or "").lower().startswith("imagen") else "gemini-image"


def make_client(api_key: str | None = None, timeout_ms: int | None = None):
    """Create a google-genai client with explicit HTTP timeout."""
    api_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY / GOOGLE_API_KEY is not set")
    try:
        socket.setdefaulttimeout(max(10.0, (timeout_ms or HTTP_TIMEOUT_MS) / 1000.0))
    except Exception:
        pass
    from google import genai  # type: ignore
    from google.genai import types  # type: ignore

    http_options = None
    try:
        http_options = types.HttpOptions(timeout=int(timeout_ms or HTTP_TIMEOUT_MS))
    except Exception:
        http_options = None
    if http_options is not None:
        return genai.Client(api_key=api_key, http_options=http_options)
    return genai.Client(api_key=api_key)


def _err_text(e: Exception) -> str:
    return f"{type(e).__name__}: {str(e)[:600]}"


def _is_not_found(msg: str) -> bool:
    low = msg.lower()
    return "404" in low or "not_found" in low or "not found" in low


def _is_transient(msg: str) -> bool:
    low = msg.lower()
    return any(x in low for x in (
        "429", "500", "502", "503", "504", "timeout", "timed out",
        "connection", "temporarily", "unavailable", "resource exhausted",
        "rate limit", "deadline exceeded",
    ))


def _is_quota_or_billing(msg: str) -> bool:
    """True for hard 429 RESOURCE_EXHAUSTED / quota / billing failures.

    These will not recover by retrying another request on the same API key, so
    image generation must fail fast into the Pillow backup path.
    """
    low = str(msg or "").lower()
    return any(x in low for x in (
        "429", "resource_exhausted", "resource exhausted", "quota",
        "billing", "rate limit",
    ))


def _extract_json_text(text: str) -> str:
    t = str(text or "").strip()
    t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.I)
    t = re.sub(r"\s*```$", "", t)
    return t.strip()


def generate_text(
    prompt: str,
    *,
    client: Any = None,
    api_key: str | None = None,
    models: list[str] | None = None,
    log=None,
    temperature: float = 1.0,
    json_mode: bool = True,
) -> tuple[str, str]:
    """Generate text with discovered models; returns (text, exact_model_used).

    Raises RuntimeError with all model errors if every candidate fails.
    """
    log = log or log_default
    client = client or make_client(api_key=api_key)
    model_list = list(models) if models else choose_text_models(client, log=log)
    if not model_list:
        raise RuntimeError(
            "No Gemini text model available via client.models.list() — check API key / permissions"
        )

    errors: list[str] = []
    for model in model_list[:4]:
        for attempt in range(1, MAX_MODEL_ATTEMPTS + 1):
            try:
                log(f"calling generate_content model={model} (attempt {attempt}/{MAX_MODEL_ATTEMPTS})")
                config: dict[str, Any] = {"temperature": float(temperature)}
                if json_mode:
                    config["response_mime_type"] = "application/json"
                resp = client.models.generate_content(model=model, contents=prompt, config=config)
                text = _extract_json_text(getattr(resp, "text", "") or "")
                if not text:
                    raise RuntimeError("empty response text")
                log(f"generate_content OK with exact model={model}")
                return text, model
            except Exception as e:
                msg = _err_text(e)
                errors.append(f"{model}: {msg}")
                log(f"generate_content model={model} failed: {msg}")
                if _is_not_found(msg):
                    break
                if _is_transient(msg) and attempt < MAX_MODEL_ATTEMPTS:
                    time.sleep(1.5 * attempt)
                    continue
                break
    raise RuntimeError("All Gemini text models failed: " + " | ".join(errors[-6:]))


def _extract_image_bytes(resp: Any) -> bytes | None:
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
                try:
                    return base64.b64decode(data)
                except Exception:
                    continue
    for attr in ("generated_images", "images"):
        items = getattr(resp, attr, None) or []
        for item in items:
            img = getattr(item, "image", None) or item
            for field in ("image_bytes", "data", "_image_bytes"):
                data = getattr(img, field, None)
                if isinstance(data, (bytes, bytearray)) and data:
                    return bytes(data)
            if hasattr(img, "save"):
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                return buf.getvalue()
    return None


def _generate_imagen_bytes(client: Any, model: str, prompt: str) -> bytes:
    gen_images = getattr(getattr(client, "models", None), "generate_images", None)
    if gen_images is None:
        raise RuntimeError("SDK has no models.generate_images")
    attempts = [
        dict(model=model, prompt=prompt),
        dict(model=model, prompt=prompt, config={"number_of_images": 1}),
    ]
    last_err = None
    for kwargs in attempts:
        try:
            resp = gen_images(**kwargs)
            data = _extract_image_bytes(resp)
            if data:
                return data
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
            raise RuntimeError("Imagen response contained no image bytes")
        except TypeError as e:
            last_err = e
            continue
        except Exception as e:
            last_err = e
            break
    raise RuntimeError(f"generate_images failed: {last_err}")


def _generate_gemini_image_bytes(client: Any, model: str, prompt: str) -> bytes:
    gen = getattr(getattr(client, "models", None), "generate_content", None)
    if gen is None:
        raise RuntimeError("SDK has no models.generate_content")
    attempts = [
        dict(model=model, contents=prompt, config={"response_modalities": ["IMAGE", "TEXT"]}),
        dict(model=model, contents=prompt, config={"responseModalities": ["IMAGE", "TEXT"]}),
        dict(model=model, contents=prompt),
    ]
    last_err = None
    for kwargs in attempts:
        try:
            resp = gen(**kwargs)
            data = _extract_image_bytes(resp)
            if data:
                return data
            last_err = RuntimeError("response contained no image bytes")
        except Exception as e:
            last_err = e
            msg = _err_text(e)
            if _is_not_found(msg) or _is_quota_or_billing(msg):
                break
    raise RuntimeError(f"generate_content image failed: {last_err}")


def generate_image_bytes(
    prompt: str,
    *,
    client: Any = None,
    api_key: str | None = None,
    models: list[str] | None = None,
    log=None,
) -> tuple[bytes | None, str | None, list[str]]:
    """Generate one image using discovered Gemini image / Imagen models.

    Returns (image_bytes, exact_model, errors). Never raises for model errors.
    """
    log = log or log_default
    errors: list[str] = []
    try:
        client = client or make_client(api_key=api_key)
    except Exception as e:
        msg = _err_text(e)
        log(f"Gemini client unavailable: {msg}")
        return None, None, [msg]

    model_list = list(models) if models else choose_image_models(client, log=log)
    if not model_list:
        return None, None, ["no image model discovered via client.models.list()"]

    for model in model_list[:5]:
        kind = model_api_kind(model)
        for attempt in range(1, 2 if kind == "imagen" else MAX_MODEL_ATTEMPTS + 1):
            try:
                log(f"calling image generation model={model} kind={kind} (attempt {attempt})")
                if kind == "imagen":
                    data = _generate_imagen_bytes(client, model, prompt)
                else:
                    data = _generate_gemini_image_bytes(client, model, prompt)
                if data:
                    log(f"image generation OK with exact model={model}")
                    return data, model, errors
                raise RuntimeError("empty image bytes")
            except Exception as e:
                msg = _err_text(e)
                errors.append(f"{model}: {msg}")
                if _is_quota_or_billing(msg):
                    log(
                        f"Gemini image 429 RESOURCE_EXHAUSTED/quota on {model} — "
                        "skipping retries and falling straight back to backup thumbnail"
                    )
                    return None, None, errors
                log(f"image generation model={model} failed: {msg}")
                if _is_not_found(msg):
                    break
                if _is_transient(msg) and attempt < MAX_MODEL_ATTEMPTS:
                    time.sleep(1.5 * attempt)
                    continue
                break
    return None, None, errors


__all__ = [
    "HTTP_TIMEOUT_MS",
    "choose_image_models",
    "choose_text_models",
    "fetch_model_descriptors",
    "generate_image_bytes",
    "generate_text",
    "is_quota_error",
    "make_client",
    "model_api_kind",
    "strip_prefix",
]
is_quota_error = _is_quota_or_billing
