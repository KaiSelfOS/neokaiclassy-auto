#!/usr/bin/env python3
"""Backward-compatible wrapper around scripts/gemini_client.py.

All model discovery is dynamic via `client.models.list()` + process cache in
gemini_client.py; no model IDs are hardcoded here.
"""
from __future__ import annotations

from gemini_client import (  # noqa: F401
    choose_image_models,
    choose_text_models,
    fetch_model_descriptors,
    strip_prefix,
)


def list_models(client, log=None) -> list[str]:
    return [d["name"] for d in fetch_model_descriptors(client, log=log)]


def supports_generate_content(model_obj) -> bool:
    from gemini_client import _actions_of, _supports
    return _supports(_actions_of(model_obj), ("generateContent", "generate_content"))


__all__ = [
    "choose_image_models",
    "choose_text_models",
    "fetch_model_descriptors",
    "list_models",
    "strip_prefix",
    "supports_generate_content",
]
