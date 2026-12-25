#!/usr/bin/env python3
"""US audience copy normalizer + hook guard (American English, USD, imperial units).

Used by fresh_topic.py / shorts_story.py / episode_script.py so every title,
hook, script line, description and tag stays in natural US YouTube English:
  * American English spelling (color, favorite, center ...)
  * USD only ($)
  * US imperial units (feet, miles, pounds, °F)
  * zero generic intros ("Hey guys", "Welcome back", "In today's video")
"""
from __future__ import annotations

import re

BRITISH_TO_US = {
    "colour": "color", "colours": "colors", "coloured": "colored", "colouring": "coloring",
    "favourite": "favorite", "favourites": "favorites", "favourite": "favorite",
    "honour": "honor", "honours": "honors", "honoured": "honored",
    "humour": "humor", "humourous": "humorous", "labour": "labor", "labours": "labors",
    "neighbour": "neighbor", "neighbours": "neighbors", "neighbourhood": "neighborhood",
    "centre": "center", "centres": "centers", "centred": "centered",
    "metre": "meter", "metres": "meters", "litre": "liter", "litres": "liters",
    "realise": "realize", "realised": "realized", "realises": "realizes", "realising": "realizing",
    "organise": "organize", "organised": "organized", "organises": "organizes", "organising": "organizing",
    "recognise": "recognize", "recognised": "recognized", "recognises": "recognizes",
    "apologise": "apologize", "apologised": "apologized",
    "analyse": "analyze", "analysed": "analyzed", "analysing": "analyzing",
    "paralysed": "paralyzed", "prioritise": "prioritize", "specialised": "specialized",
    "defence": "defense", "offence": "offense", "licence": "license", "licences": "licenses",
    "travelled": "traveled", "travelling": "traveling", "traveller": "traveler",
    "cancelled": "canceled", "cancelling": "canceling", "modelling": "modeling",
    "labelled": "labeled", "labelling": "labeling", "signalled": "signaled",
    "grey": "gray", "programme": "program", "programmes": "programs",
    "catalogue": "catalog", "dialogue": "dialog", "jewellery": "jewelry",
    "cheque": "check", "kerb": "curb", "tyre": "tire", "tyres": "tires",
    "aluminium": "aluminum", "mum": "mom", "maths": "math", "whilst": "while",
    "amongst": "among", "sceptical": "skeptical", "storey": "story", "storeys": "stories",
}

BANNED_OPENER_PATTERNS = (
    r"hey\s+(?:guys|everyone|all)",
    r"welcome\s+back",
    r"welcome\s+to\s+(?:the\s+)?(?:show|video|channel)",
    r"in\s+today'?s\s+video",
    r"what'?s\s+up\s+(?:guys|everyone)",
    r"hello\s+everyone",
    r"hi\s+guys",
)

_BANNED_OPENER_RE = re.compile("|".join(BANNED_OPENER_PATTERNS), re.I)
_BRITISH_RE = re.compile(
    r"\b(" + "|".join(sorted(map(re.escape, BRITISH_TO_US), key=len, reverse=True)) + r")\b",
    re.I,
)
_KM_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:kilometers?|kilometres?|km)\b", re.I)
_M_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:meters?|metres?)\b", re.I)
_KG_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:kilograms?|kilogrammes?|kilos?|kg)\b", re.I)
_CELSIUS_RE = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:°\s*c|degrees?\s*celsius|degrees?\s*c)\b", re.I
)
_OTHER_CURRENCY_RE = re.compile(r"[₹€£¥]")


def _fmt_num(value: float) -> str:
    if abs(value - round(value)) < 0.05:
        return str(int(round(value)))
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _match_case(src: str, out: str) -> str:
    if src.isupper():
        return out.upper()
    if src[:1].isupper():
        return out[:1].upper() + out[1:]
    return out


def normalize_us_text(text: str) -> str:
    """Convert British spellings, metric units and non-USD symbols to US style."""
    t = str(text or "")
    if not t:
        return t

    def _spell(m: re.Match) -> str:
        word = m.group(1)
        return _match_case(word, BRITISH_TO_US.get(word.lower(), word))

    t = _BRITISH_RE.sub(_spell, t)

    def _km(m: re.Match) -> str:
        return f"{_fmt_num(float(m.group(1)) * 0.621371)} miles"

    def _m(m: re.Match) -> str:
        return f"{_fmt_num(float(m.group(1)) * 3.28084)} feet"

    def _kg(m: re.Match) -> str:
        return f"{_fmt_num(float(m.group(1)) * 2.20462)} pounds"

    def _c(m: re.Match) -> str:
        f = float(m.group(1)) * 9.0 / 5.0 + 32.0
        return f"{_fmt_num(f)}°F"

    t = _KM_RE.sub(_km, t)
    t = _M_RE.sub(_m, t)
    t = _KG_RE.sub(_kg, t)
    t = _CELSIUS_RE.sub(_c, t)
    t = _OTHER_CURRENCY_RE.sub("$", t)
    return re.sub(r"[ \t]+", " ", t).strip()


def find_banned_openers(text: str) -> list[str]:
    hits = [m.group(0) for m in _BANNED_OPENER_RE.finditer(str(text or ""))]
    # dict.fromkeys keeps order without duplicate noise
    return list(dict.fromkeys(h.strip() for h in hits if h.strip()))


def assert_us_copy(text: str, where: str = "copy") -> str:
    """Normalize to US style and reject generic intros; returns normalized text."""
    out = normalize_us_text(text)
    hits = find_banned_openers(out)
    if hits:
        raise ValueError(f"banned generic intro {hits[0]!r} in {where}")
    return out


def normalize_us_list(items: list[str]) -> list[str]:
    out: list[str] = []
    for item in items or []:
        s = normalize_us_text(str(item or ""))
        if s and s not in out:
            out.append(s)
    return out
