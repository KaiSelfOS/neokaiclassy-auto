#!/usr/bin/env python3
"""Trend Brain — 48-hour autonomous strategy engine (zero-cost tools only).

Every 48h (cron: 0 4 */2 * *):
  1. Best-effort reads YouTube Studio analytics from the saved Playwright session
     in auth/browser_profile (if logged in).
  2. Fetches trending topics from Google Trends RSS and viral/outlier videos from
     YouTube search via yt-dlp.
  3. Extracts curiosity title patterns + viral signals and applies the human
     storytelling rules locked in config/shorts_style.json (0–2s emotional hook,
     open loops every 8–10s, 1.0x pacing, 1–3 word captions, -14 LUFS audio).
  4. Overwrites output/strategy.json atomically (keeping mission_day aligned with
     the active episode and planning next_topic for the next cycle).

Usage:
  python3 scripts/trend_brain.py                # online run, overwrites strategy.json
  python3 scripts/trend_brain.py --offline      # local vault/episode fallback only
  python3 scripts/trend_brain.py --dry-run      # print plan, do not write
  python3 scripts/trend_brain.py --no-studio    # skip Playwright analytics
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import shorts_story as shorts_style

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "output"
AUTH_DIR = BASE / "auth" / "browser_profile"
STRATEGY_PATH = OUT / "strategy.json"
EPISODE_PATH = OUT / "episode.json"
VAULT_PATH = OUT / "offline_vault.json"
INSPIRATION_PATH = OUT / "inspiration.json"
HISTORY_PATH = OUT / "trend_brain_history.jsonl"

TRENDS_RSS = "https://trends.google.com/trending/rss?geo={geo}&hl={hl}&gl={gl}"
# Pinned to United States trends for the US audience pipeline.
TREND_GEO = "US"
TREND_HL = "en-US"
TREND_GL = "US"
UA = ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36")
NICHE_WORDS = [
    "mrbeast", "challenge", "last to leave", "survive", "win", "prize", "money",
    "dollar", "100 people", "100 days", "24 hours", "vs", "escape", "trap",
    "cartoon", "animation", "reality", "competition", "giveaway", "trap",
]
INTEREST_WORDS = [
    "challenge", "game", "win", "prize", "money", "food", "sport", "sports",
    "movie", "film", "anime", "cartoon", "youtube", "viral", "tiktok", "gift",
    "holiday", "christmas", "summer", "winter", "toy", "phone", "iphone",
    "stream", "gaming", "million", "billion", "world", "record", "competition",
]
STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "in", "on", "to", "for", "with", "at",
    "by", "from", "as", "is", "are", "was", "were", "be", "been", "it", "its",
    "this", "that", "these", "those", "new", "now", "today", "live", "update",
    "news", "video", "youtube", "shorts", "short", "official", "full", "episode",
}


def now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def log(msg: str) -> None:
    print(f"[trend_brain] {msg}", flush=True)


def load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_url(url: str, timeout: float = 12.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml,application/xml,text/xml,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


# ─────────────────────────────────────────────────────────────────────────────
# 1. Signals: Google Trends RSS
def fetch_trends(geo: str = TREND_GEO, hl: str = TREND_HL, gl: str = TREND_GL,
                 timeout: float = 12.0) -> dict:
    geo = TREND_GEO if not geo else geo
    hl = hl or TREND_HL
    gl = gl or TREND_GL
    url = TRENDS_RSS.format(geo=geo, hl=hl, gl=gl)
    out = {"ok": False, "geo": geo, "hl": hl, "gl": gl, "url": url, "topics": [], "error": None}
    log(f"US trends pinned: geo=US hl=en-US gl=US (request geo={geo} hl={hl} gl={gl})")
    try:
        raw = read_url(url, timeout=timeout)
        root = ET.fromstring(raw)
        ht_ns = "{https://trends.google.com/trending/rss}"
        items = root.findall(".//item")
        topics = []
        for it in items[:14]:
            title = (it.findtext("title") or "").strip()
            if not title:
                continue
            traffic = (it.findtext(f"{ht_ns}approx_traffic") or "").strip()
            pub = (it.findtext("pubDate") or "").strip()
            news = []
            for ni in it.findall(f"{ht_ns}news_item")[:2]:
                nt = (ni.findtext(f"{ht_ns}news_item_title") or "").strip()
                if nt:
                    news.append(nt[:120])
            topics.append({"topic": title[:120], "traffic": traffic, "pub_date": pub[:60], "headlines": news})
        out.update({"ok": bool(topics), "topics": topics})
        log(f"Google Trends ({geo}): {len(topics)} topics")
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
        log(f"Google Trends unavailable: {out['error']}")
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 2. Signals: YouTube search via yt-dlp (viral/outlier videos + Shorts hooks)
DEFAULT_QUERIES = [
    "mrbeast challenge",
    "mrbeast shorts challenge",
    "viral shorts challenge 2026",
    "last to leave wins challenge",
]


def fetch_youtube_videos(queries: list[str], per_query: int = 8, timeout: float = 45.0) -> dict:
    out = {"ok": False, "hl": TREND_HL, "gl": TREND_GL, "queries": [], "videos": [], "errors": []}
    seen = {}
    for q in queries[:5]:
        cmd = [
            "yt-dlp", "--flat-playlist", "--dump-json", "--no-warnings",
            "--geo-bypass-country", TREND_GEO,
            f"ytsearch{max(3, min(12, per_query))}:{q}",
        ]
        try:
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
            count = 0
            for line in (r.stdout or "").splitlines():
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                vid = d.get("id")
                title = (d.get("title") or "").strip()
                if not vid or not title or vid in seen:
                    continue
                views = d.get("view_count")
                if isinstance(views, str):
                    try:
                        views = int(views)
                    except Exception:
                        views = None
                dur = d.get("duration")
                try:
                    dur = float(dur) if dur is not None else None
                except Exception:
                    dur = None
                seen[vid] = {
                    "id": vid,
                    "title": title[:160],
                    "views": int(views) if isinstance(views, (int, float)) else None,
                    "duration": round(dur, 1) if dur is not None else None,
                    "channel": (d.get("channel") or d.get("uploader") or "")[:80],
                    "url": d.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}",
                    "query": q,
                }
                count += 1
            out["queries"].append({"query": q, "returned": count, "rc": r.returncode})
        except subprocess.TimeoutExpired:
            out["errors"].append(f"yt-dlp timeout: {q}")
        except FileNotFoundError:
            out["errors"].append("yt-dlp not installed")
            break
        except Exception as e:
            out["errors"].append(f"{q}: {type(e).__name__}: {e}")
    vids = list(seen.values())
    # Rank by views, keeping both long-form outliers and Shorts-format hooks.
    vids.sort(key=lambda v: (v.get("views") or 0), reverse=True)
    out["videos"] = vids[:24]
    out["ok"] = bool(vids)
    log(f"YouTube/yt-dlp signals: {len(vids)} unique videos from {len(out['queries'])} queries")
    return out


def offline_signals() -> dict:
    vault = load_json(VAULT_PATH, []) or []
    insp = load_json(INSPIRATION_PATH, {}) or {}
    videos, topics = [], []
    if isinstance(vault, list):
        for i, row in enumerate(vault[:16]):
            if isinstance(row, dict) and row.get("title"):
                videos.append({
                    "id": f"vault_{i}", "title": str(row["title"])[:160],
                    "views": int(row.get("views") or 0), "duration": None,
                    "channel": "offline_vault", "url": "", "query": "offline_vault",
                })
    if isinstance(insp, dict):
        for key in ("trending_topics", "topics", "ideas"):
            val = insp.get(key)
            if isinstance(val, list):
                for x in val[:12]:
                    if isinstance(x, str):
                        topics.append({"topic": x[:120], "traffic": "", "pub_date": "", "headlines": []})
                    elif isinstance(x, dict) and x.get("title"):
                        topics.append({"topic": str(x["title"])[:120], "traffic": str(x.get("traffic", "")),
                                       "pub_date": "", "headlines": []})
    return {"trends": {"ok": bool(topics), "geo": "offline", "topics": topics, "error": "offline mode"},
            "youtube": {"ok": bool(videos), "videos": videos, "queries": [], "errors": ["offline mode"]}}


# ─────────────────────────────────────────────────────────────────────────────
# 3. YouTube Studio metrics from saved Playwright session (best effort)
def fetch_studio_metrics(auth_dir: Path = AUTH_DIR, timeout_ms: int = 25000) -> dict:
    result = {
        "available": False,
        "logged_in": False,
        "metrics": {},
        "top_titles": [],
        "note": "",
        "checked_at": now_iso(),
    }
    if not auth_dir.exists() or not any(auth_dir.iterdir()):
        result["note"] = "auth/browser_profile empty or missing — skipped YouTube Studio analytics"
        log("YouTube Studio: no saved browser session (skipped)")
        return result
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        result["note"] = f"playwright unavailable: {e}"
        return result

    def _num(text: str):
        try:
            return float(text.replace(",", ""))
        except Exception:
            return None

    try:
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(auth_dir),
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
                viewport={"width": 1280, "height": 900},
            )
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.set_default_timeout(timeout_ms)
                page.goto("https://studio.youtube.com", wait_until="domcontentloaded", timeout=timeout_ms + 10000)
                page.wait_for_timeout(3500)
                url = page.url
                title = page.title()
                body = page.inner_text("body")[:20000]
                if "accounts.google.com" in url or "Sign in" in title or "Sign in" in body[:1000]:
                    result["note"] = "saved session is not logged into YouTube Studio"
                    log("YouTube Studio: session not logged in")
                    return result
                result["logged_in"] = True
                result["url"] = url
                result["page_title"] = title
                # Prefer the Analytics view when reachable.
                try:
                    link = page.locator('a[href*="/analytics"]').first
                    if link.count() > 0:
                        link.click(timeout=8000)
                        page.wait_for_timeout(4500)
                        body = page.inner_text("body")[:24000]
                        url = page.url
                except Exception:
                    pass
                metrics = {}
                patterns = {
                    "views": r"Views\s*\n?\s*([\d\.,]+[KMB]?)",
                    "impressions": r"Impressions\s*\n?\s*([\d\.,]+[KMB]?)",
                    "impressions_ctr": r"(?:Impressions click-through rate|CTR)\s*\n?\s*([\d\.,]+%)",
                    "avg_view_duration": r"Average view duration\s*\n?\s*([\d:\.]+)",
                    "watch_time_hours": r"Watch time \(hours\)\s*\n?\s*([\d\.,]+[KMB]?)",
                    "subscribers": r"Subscribers\s*\n?\s*([+\-]?[\d\.,]+[KMB]?)",
                }
                for key, pat in patterns.items():
                    m = re.search(pat, body, re.I)
                    if m:
                        metrics[key] = m.group(1).strip()
                top_titles = []
                for m in re.finditer(r'href="(/video/[^"]+|https://studio\.youtube\.com/video/[^"]+)"[^>]*>(.*?)</a>', page.content()[:400000], re.S):
                    txt = re.sub(r"<[^>]+>", " ", m.group(2))
                    txt = re.sub(r"\s+", " ", txt).strip()
                    if 8 <= len(txt) <= 140 and txt not in top_titles:
                        top_titles.append(txt)
                    if len(top_titles) >= 8:
                        break
                result.update({
                    "available": True,
                    "url": url,
                    "metrics": metrics,
                    "top_titles": top_titles,
                    "note": "parsed from YouTube Studio analytics view",
                })
                log(f"YouTube Studio: logged in, metrics={list(metrics.keys())}, titles={len(top_titles)}")
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    except Exception as e:
        result["note"] = f"studio scrape failed: {type(e).__name__}: {e}"
        log(f"YouTube Studio: {result['note']}")
    return result


# ─────────────────────────────────────────────────────────────────────────────
# 4. Analysis: title patterns, hooks, topic selection, retention rules
def extract_title_patterns(titles: list[str]) -> list[dict]:
    tests = {
        "money_stake": r"\$\s?[\d][\d,\.]*\s?(?:k|m|b|million|billion|thousand)?",
        "extreme_superlative": r"\b(last|most|biggest|world'?s|never|impossible|ultimate|insane)\b",
        "challenge_verb": r"\b(survive|win|beat|escape|leave|vs\.?|versus|race|build|spend)\b",
        "curiosity_gap": r"\b(why|what happens|nobody|secret|truth|actually|really|shocking|unexpected|but)\b",
        "time_constraint": r"\b(\d+\s*(?:hours?|days?|minutes?)|24 hours|overnight|week)\b",
        "second_person": r"\byou\b",
    }
    out = []
    for name, pat in tests.items():
        hits = [t for t in titles if re.search(pat, t, re.I)]
        if hits:
            out.append({"pattern": name, "count": len(hits), "examples": hits[:3]})
    out.sort(key=lambda x: x["count"], reverse=True)
    return out


def clean_phrase(text: str, max_words: int = 8) -> str:
    t = re.sub(r"[#@][\w_]+", " ", str(text or ""))
    t = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", t)
    t = re.sub(r"[^\w\s$'!?.,:\-]", " ", t)
    words = [w for w in re.split(r"\s+", t.strip()) if w and w.lower() not in STOPWORDS]
    if not words:
        words = [w for w in re.split(r"\s+", t.strip()) if w]
    return " ".join(words[:max_words]).strip(" -:,")


STRONG_INTEREST = {
    "challenge", "game", "gaming", "food", "holiday", "christmas", "anime",
    "cartoon", "movie", "film", "youtube", "tiktok", "viral", "gift", "toy",
    "competition", "record", "million", "billion", "stream", "giveaway", "festival",
}
CONCEPT_KEYWORDS = [
    "grocery store", "laser maze", "cash mountain", "glue floor", "moving maze",
    "laser vault", "mansion", "wilderness", "island", "bunker", "giant trap",
    "video game", "tunnel", "desert", "jungle", "volcano", "castle", "hotel",
    "mall", "underwater", "ocean", "sky", "circle", "train", "prison",
]


def score_trend_topic(topic: str) -> float:
    t = str(topic or "").lower()
    # Skip sports fixtures / hard news / weather noise — unusable for a cartoon challenge.
    if re.search(r"\b(vs\.?|versus|fc|united|league|airport|charges|scheme|forecast|weather|storm|election|senate|court)\b", t):
        return -5.0
    score = 0.0
    for w in STRONG_INTEREST:
        if w in t:
            score += 2.5
    for w in NICHE_WORDS:
        if w != "vs" and w in t:
            score += 0.8
    if len(t) > 80:
        score -= 2.0
    if not re.search(r"[a-zA-Z]", t):
        return -10.0
    return score


def pick_concept_phrase(videos: list[dict], active_topic: str) -> str:
    """Pick a proven high-performing concept phrase from top outlier titles."""
    corpus = " ".join(str(v.get("title") or "").lower() for v in videos[:14])
    active_low = str(active_topic or "").lower()
    for concept in CONCEPT_KEYWORDS:
        if concept in corpus and concept not in active_low:
            return title_word_fix(concept)
    for concept in CONCEPT_KEYWORDS:
        if concept not in active_low:
            return title_word_fix(concept)
    return "Giant Gauntlet"


def title_word_fix(s: str) -> str:
    keep_upper = {"vs", "vs.", "vip", "ai", "usa", "uk", "tv", "24", "100", "x"}
    out = []
    for w in str(s).split():
        lw = w.lower()
        if lw in keep_upper or any(ch.isdigit() for ch in w):
            out.append(w.upper() if lw in {"vs", "vs."} else w)
        elif w.isupper() and len(w) > 1:
            out.append(w.capitalize())
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


def build_next_topic(episode: dict, trends: list[dict], videos: list[dict], prev_strategy: dict) -> tuple[str, str, list[dict]]:
    """Pick a fresh standalone challenge concept.

    Trend rows are used ONLY as ranked inspiration signals. Raw Google Trends
    headlines are never stitched into title templates like
    'Survive 24 Hours In The <news headline>'. Real fresh concepts are written
    by Gemini in scripts/fresh_topic.py; this legacy path uses only clean
    high-performing challenge concept nouns from YouTube outliers / a curated
    concept pool.
    """
    active_title = str(episode.get("title") or prev_strategy.get("next_topic") or "Challenge").strip()
    active_clean = re.sub(r"^Day\s+\d+:\s*", "", active_title, flags=re.I)
    final_prize = str(episode.get("final_prize") or "$1,000,000")

    # Trend signals: only log/collect which topics scored, never put them into titles.
    trend_signal_notes = []
    for row in trends:
        topic = str(row.get("topic") or "").strip()
        sc = score_trend_topic(topic)
        if sc >= 2.0:
            trend_signal_notes.append({"trend_signal": topic[:80], "score": round(sc, 2)})

    # Concept noun always comes from proven challenge concepts / outlier corpus.
    concept_phrase = pick_concept_phrase(videos, active_clean)
    phrase_source = "youtube_outlier_concept" if videos else "curated_concept_pool"
    tp = title_word_fix(re.sub(r"^the\s+", "", concept_phrase.strip(), flags=re.I))
    stake = "$1,000,000"
    if final_prize in ("$500,000", "$10,000,000"):
        stake = final_prize if final_prize != "$10,000,000" else "$1,000,000"

    ideas = [
        f"Beat The {tp} Win {stake}",
        f"Last One Standing Wins {stake}",
        f"7 Days In The {tp} For {stake}",
        f"Escape The {tp} Win {stake}",
        f"100 Players Vs The {tp} For {stake}",
        f"One Rule. {stake}. No Second Chances.",
    ]
    scored = []
    for idea in ideas:
        sc = 0.0
        low = idea.lower()
        for w in NICHE_WORDS:
            if w in low:
                sc += 2.0
        if "$" in idea:
            sc += 2.5
        if 28 <= len(idea) <= 62:
            sc += 1.5
        if idea.lower() != active_clean.lower():
            sc += 1.0
        prev_next = str(prev_strategy.get("next_topic") or "").lower()
        if prev_next and idea.lower() == prev_next:
            sc -= 4.0
        scored.append((sc, idea))
    scored.sort(key=lambda x: x[0], reverse=True)
    chosen = scored[0][1]
    next_title = f"Day {int(episode.get('day') or prev_strategy.get('mission_day') or 1) + 1}: {chosen}!"
    scored_out = [{"idea": i, "score": round(s, 2)} for s, i in scored[:5]]
    scored_out.append({"phrase_source": phrase_source, "phrase": tp, "selected": chosen})
    if trend_signal_notes:
        scored_out.append({"trend_signals_used_as_inspiration_only": True,
                           "top_trend_signals": trend_signal_notes[:3]})
    return chosen, next_title, scored_out

def _humanize_hook(text: str) -> str:
    """Make hooks sound like a person talking, not an ALL-CAPS thumbnail."""
    t = re.sub(r"\s*…\s*", " ", str(text or "")).strip()
    t = re.sub(r"\s+", " ", t).strip(" -–—")
    if not t:
        return ""
    letters = [c for c in t if c.isalpha()]
    if letters and all(c.isupper() for c in letters):
        t = t.lower()
        t = t[:1].upper() + t[1:]
    return t


def derive_hooks(episode: dict, videos: list[dict], titles: list[str],
                 strategy: dict | None = None) -> list[str]:
    """Return cliché-free human hooks driven by config/shorts_style.json."""
    cfg = shorts_style.load_style_config()
    strategy = strategy or {}
    hooks: list[str] = []

    def add(raw: str) -> None:
        h = _humanize_hook(raw)
        if not h or len(h) < 10:
            return
        if shorts_style.find_banned_cliches(h, cfg):
            return
        if h not in hooks:
            hooks.append(h)

    # 1) Fresh emotional hooks from the human story spines (config policy enforced).
    for h in shorts_style.human_hooks(strategy, episode, cfg, limit=6):
        add(h)

    # 2) Strategy hooks (already generated from the same style config on earlier runs).
    for key in ("shorts_hooks", "hooks"):
        for h in (strategy.get(key) or [])[:4]:
            add(str(h))

    # 3) Episode short hooks, stripped of ALL-CAPS + banned clichés.
    for k in ("short_1", "short_2", "short_3"):
        for h in ((episode.get("short_hooks") or {}).get(k) or [])[:2]:
            add(str(h))
    for ch in episode.get("chapters") or []:
        if ch.get("twist"):
            add(str(ch["twist"]))

    # 4) High-performing short titles become hook inspiration (never copied verbatim).
    shorts = [v for v in videos if v.get("duration") and v["duration"] <= 90 and v.get("title")]
    for v in shorts[:3]:
        add(clean_phrase(v["title"], 9))

    if not hooks:
        hooks = [
            "I almost quit before the first bell.",
            "Nobody thought I would reach the final door.",
            "Everyone laughed, until the floor turned to glue.",
        ]
    # Final policy pass (dedupe, keep 8).
    out = shorts_style.filter_policy_texts(hooks, cfg)
    return out[:8]


def build_retention_rules(episode: dict, patterns: list[dict], hooks: list[str],
                          config: dict | None = None) -> dict:
    cfg = config or shorts_style.load_style_config()
    story_cfg = cfg.get("story") or {}
    pacing = cfg.get("pacing") or {}
    pauses = cfg.get("pauses") or {}
    captions = cfg.get("captions") or {}
    audio = cfg.get("audio") or {}
    bgm = audio.get("bgm") or {}
    prize = str(episode.get("final_prize") or "$1,000,000")
    hook0 = hooks[0] if hooks else "I almost quit before the first bell."
    min_hold = pacing.get("min_scene_hold_sec") or 3.5
    target_hold = pacing.get("target_scene_hold_sec") or 3.9
    speed = pacing.get("speed") or 1.0
    lufs = audio.get("target_lufs") or -14.0
    banned = story_cfg.get("banned_cliches") or []
    log_window = story_cfg.get("open_loop_every_sec") or [8, 10]
    hook_window = story_cfg.get("hook_window_sec") or [0, 2]
    normal_ms = pauses.get("normal_range_ms") or [250, 400]
    dramatic_ms = pauses.get("dramatic_range_ms") or [500, 800]
    max_words = captions.get("max_words") or 3
    return {
        "style_config": "config/shorts_style.json",
        "hook_3s": (
            f"{hook_window[0]:.0f}–{hook_window[1]:.0f}s: open mid-emotion or mid-stakes with a human line: "
            f"“{hook0}”. No robotic intro, no cliché, no forced hype."
        ),
        "hook_window_sec": hook_window,
        "pattern_interrupt_every_s": 9,
        "open_loop_every_sec": log_window,
        "scene_hold_sec": [min_hold, target_hold],
        "pacing_speed": speed,
        "open_loop": (
            "Keep an honest conversational body; plant an unanswered emotional question "
            f"before {log_window[0]}s and keep gentle tension/open loops every {log_window[0]}–{log_window[1]}s. "
            "Delay the emotional payoff until the last beat."
        ),
        "emotional_payoff": (
            f"Earn a heartwarming or thought-provoking payoff tied to the {prize} stakes; "
            "one honest closing line, no forced Like & Subscribe spam."
        ),
        "audio_rules": {
            "target_lufs": lufs,
            "speed": speed,
            "normal_pause_ms": normal_ms,
            "dramatic_pause_ms": dramatic_ms,
            "sfx": "gentle whoosh on scene changes, subtle pop on key moments, soft riser before the emotional twist",
            "bgm": {
                "moods": bgm.get("moods") or ["mystery_curiosity", "payoff_triumph"],
                "ducked_with_voice": True,
                "sidechain": audio.get("sidechain") or {},
            },
        },
        "caption_rules": {
            "max_words": max_words,
            "safe_bottom_pct": captions.get("safe_bottom_pct"),
            "outline": captions.get("outline"),
            "highlight_color": captions.get("highlight_color"),
            "note": "1–3 words at a time, thick dark outline, warm accent on the emotional/power word",
        },
        "banned_cliches": banned,
        "rules": [
            f"{hook_window[0]:.0f}–{hook_window[1]:.0f}s human hook: mid-emotion/mid-stakes line, an open question, and the first animated beat on screen",
            f"Main animated scene holds {min_hold}–{target_hold}s per beat; smooth gentle Ken Burns; zero frantic sub-second flashes",
            f"Strictly {speed:.1f}x playback: no setpts<1.0, no atempo>1.0, no aggressive frame dropping",
            f"Breathing pauses {normal_ms[0]}–{normal_ms[1]}ms between sentences; {dramatic_ms[0]}–{dramatic_ms[1]}ms before the key reveal/closing line",
            f"Clean captions max {max_words} words at a time, thick dark outline, warm accent power word, safely above bottom UI",
            "Tasteful soft SFX (gentle whoosh, subtle pop, soft riser) + warm BGM sidechain-ducked under voice",
            f"Master audio to {lufs} LUFS; voice stays natural and never rushed",
            "Ban robotic clichés (Imagine…, In a world…, Did you know…, Let's dive in, Game changer, Shocking truth, Unbelievable); no forced Like & Subscribe spam",
            f"Honest conversational story with open loops every {log_window[0]}–{log_window[1]}s and a heartwarming/thought-provoking payoff",
            "Cut 30–60s vertical 9:16 720x1280 H.264/yuv420p TV-range bt709 CRF24 30fps; single copy under output/packages",
        ],
        "observed_title_patterns": patterns,
        "adaptive_notes": [
            "Use real human stakes and specific details; never chase trends with robotic clichés or clickbait.",
            "Keep the same emotional story arc across YouTube/Instagram/Facebook with platform-native wording.",
            "If retention dips, tighten the intro line and open loop earlier; never speed up playback or add sub-second flashes.",
            "Pay off the emotional twist in the last beat; avoid forced engagement spam.",
        ],
    }


def load_episode_context() -> tuple[dict, dict]:
    episode = load_json(EPISODE_PATH, {}) or {}
    strategy = load_json(STRATEGY_PATH, {}) or {}
    if not isinstance(episode, dict):
        episode = {}
    if not isinstance(strategy, dict):
        strategy = {}
    return episode, strategy


def main() -> int:
    ap = argparse.ArgumentParser(description="48h Trend Brain -> output/strategy.json")
    ap.add_argument("--geo", default=TREND_GEO, help="Google Trends region (pinned US)")
    ap.add_argument("--offline", action="store_true", help="skip network, use offline vault/episode")
    ap.add_argument("--dry-run", action="store_true", help="print strategy summary, do not overwrite strategy.json")
    ap.add_argument("--no-studio", action="store_true", help="skip YouTube Studio Playwright scrape")
    ap.add_argument("--studio", action="store_true", help="force YouTube Studio Playwright scrape when session exists")
    ap.add_argument("--timeout", type=float, default=12.0, help="network timeout seconds")
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    episode, prev_strategy = load_episode_context()
    started = time.time()

    if args.offline:
        sig = offline_signals()
        trends_res = sig["trends"]
        yt_res = sig["youtube"]
        studio_res = {"available": False, "logged_in": False, "metrics": {}, "top_titles": [],
                      "note": "offline mode", "checked_at": now_iso()}
    else:
        trends_res = fetch_trends(geo=TREND_GEO, hl=TREND_HL, gl=TREND_GL, timeout=args.timeout)
        yt_res = fetch_youtube_videos(DEFAULT_QUERIES, per_query=8, timeout=45.0)
        studio_res = fetch_studio_metrics() if (not args.no_studio) else {
            "available": False, "logged_in": False, "metrics": {}, "top_titles": [],
            "note": "skipped via --no-studio", "checked_at": now_iso(),
        }
        if not trends_res.get("ok") and not yt_res.get("ok"):
            log("network signals failed — merging offline vault fallback")
            fb = offline_signals()
            if not trends_res.get("ok"):
                trends_res.update({k: v for k, v in fb["trends"].items() if k in ("topics", "ok")})
            if not yt_res.get("ok"):
                yt_res.update({k: v for k, v in fb["youtube"].items() if k in ("videos", "ok")})

    trends = trends_res.get("topics") or []
    videos = yt_res.get("videos") or []
    all_titles = [v["title"] for v in videos if v.get("title")]
    if studio_res.get("top_titles"):
        all_titles += studio_res["top_titles"]
    # Add top trending topic strings into pattern analysis too
    all_titles += [t["topic"] for t in trends[:8]]

    patterns = extract_title_patterns(all_titles)
    active_day = int(episode.get("day") or prev_strategy.get("mission_day") or 1)
    active_title = str(episode.get("title") or prev_strategy.get("next_topic") or "MrBeast Challenge")
    active_clean = re.sub(r"^Day\s+\d+:\s*", "", active_title, flags=re.I).strip()
    active_topic = active_clean.rstrip("!") if active_clean else str(prev_strategy.get("next_topic") or "MrBeast Challenge")
    active_episode = {
        "day": active_day,
        "title": active_title,
        "topic": active_topic,
        "final_prize": str(episode.get("final_prize") or ""),
        "chapters": len(episode.get("chapters") or []),
        "duration_label": str(episode.get("duration_label") or ""),
        "twists": [c.get("twist") for c in (episode.get("chapters") or []) if c.get("twist")][:7],
    }

    next_topic, next_title, idea_scores = build_next_topic(episode, trends, videos, prev_strategy)
    style_cfg = shorts_style.load_style_config()
    hooks = derive_hooks(episode, videos, all_titles, prev_strategy)
    retention = build_retention_rules(episode, patterns, hooks, style_cfg)
    studio_metrics = studio_res.get("metrics") or {}

    prev_rules = prev_strategy.get("self_correction_rules") or []
    cta_rule = next((r for r in prev_rules if "CTA" in str(r) or "cta" in str(r)),
                    "CTA: 'My boss was busy — DM us or email for collabs! Tag @mrbeast'")
    a_cfg = style_cfg.get("audio") or {}
    p_cfg = style_cfg.get("pauses") or {}
    normal_ms = p_cfg.get("normal_range_ms") or [250, 400]
    dramatic_ms = p_cfg.get("dramatic_range_ms") or [500, 800]
    self_correction = [
        retention["hook_3s"],
        f"Main animated scene holds {retention['scene_hold_sec'][0]}–{retention['scene_hold_sec'][1]}s per beat; smooth gentle Ken Burns, zero sub-second flashes",
        f"Strictly {retention['pacing_speed']:.1f}x playback; breathing pauses {normal_ms[0]}–{normal_ms[1]}ms normal, {dramatic_ms[0]}–{dramatic_ms[1]}ms before key reveal/closing",
        "Clean 1–3 word captions, thick dark outline, warm accent power word, safely above bottom UI",
        f"Audio: tasteful soft SFX + warm sidechain-ducked BGM -> {a_cfg.get('target_lufs', -14.0)} LUFS; no rushed TTS",
        "Ban robotic clichés + forced Like/Subscribe spam; tell an honest emotional story with a heartwarming/thought-provoking payoff",
        "Curiosity title <60 chars with #Shorts for YouTube; 5–8 niche hashtags + save/share CTA for Instagram",
        str(cta_rule),
    ]

    signals_ok = bool(trends_res.get("ok") or yt_res.get("ok"))
    mode = "ONLINE" if (signals_ok and not args.offline) else ("OFFLINE" if not signals_ok else "OFFLINE")
    if signals_ok and not args.offline and not (trends_res.get("ok") and yt_res.get("ok")):
        mode = "HYBRID"
    if args.offline:
        mode = "OFFLINE"

    next_cycle = int(prev_strategy.get("cycle") or 0) + 1
    history_rec = {
        "timestamp": now_iso(),
        "cycle": next_cycle,
        "mode": mode,
        "active_day": active_day,
        "next_topic": next_topic,
        "signals_ok": {"trends": bool(trends_res.get("ok")), "youtube": bool(yt_res.get("ok")),
                       "studio": bool(studio_res.get("available"))},
        "top_trends": [t["topic"] for t in trends[:5]],
        "top_videos": [{"title": v["title"], "views": v.get("views")} for v in videos[:5]],
        "elapsed_s": round(time.time() - started, 1),
    }

    strategy = {
        "updated_at": now_iso(),
        "mode": mode,
        "cycle": next_cycle,
        "next_run_hours": 48,
        "cron": "0 4 */2 * *",
        "mission_day": active_day,
        "active_episode": active_episode,
        "next_topic": next_topic,
        "next_title": next_title,
        "next_topic_ideas": idea_scores,
        "hooks": hooks,
        "shorts_hooks": hooks[:3],
        "retention_rules": retention,
        "self_correction_rules": self_correction,
        "style_config": "config/shorts_style.json",
        "shorts_style": {
            "config": "config/shorts_style.json",
            "version": style_cfg.get("version"),
            "renderer": "scripts/shorts_render.py",
            "story_generator": "scripts/shorts_story.py",
            "pacing_speed": (style_cfg.get("pacing") or {}).get("speed", 1.0),
            "target_lufs": a_cfg.get("target_lufs", -14.0),
            "banned_cliches_checked": True,
        },
        "platform_playbook": {
            "youtube_shorts": {
                "clip_seconds": "30-60",
                "format": "720x1280 9:16 h264/yuv420p TV-range bt709 CRF24 30fps, 1-3 word burned captions",
                "title_rule": "honest curiosity/stake <60 chars, includes #Shorts, no banned clichés",
                "description_rule": "emotional SEO keywords in first 2 lines + open loop + soft follow CTA + tags",
                "tags_rule": "12–15 long-tail tags including mrbeast challenge + animation + kai",
            },
            "instagram": {
                "clip_seconds": "30-60",
                "format": "720x1280 Reel CRF24 + 1080x1350 clean carousel PNGs",
                "caption_rule": "human hook in first line, 5–8 niche hashtags, soft save + share CTA",
            },
            "facebook": {
                "clip_seconds": "30-60",
                "format": "720x1280 Reel CRF24 + shareable text post",
                "post_rule": "story-style text post ending in a comment-driving question",
            },
        },
        "signals": {
            "youtube_studio": {
                "available": studio_res.get("available", False),
                "logged_in": studio_res.get("logged_in", False),
                "metrics": studio_metrics,
                "top_titles": (studio_res.get("top_titles") or [])[:6],
                "note": studio_res.get("note", ""),
            },
            "trending_topics": trends[:10],
            "trends_error": trends_res.get("error"),
            "viral_videos": [
                {"title": v["title"], "views": v.get("views"), "channel": v.get("channel"),
                 "duration": v.get("duration"), "url": v.get("url")}
                for v in videos[:10]
            ],
            "viral_shorts": [
                {"title": v["title"], "views": v.get("views"), "duration": v.get("duration")}
                for v in videos if v.get("duration") is not None and v["duration"] <= 90
            ][:6],
            "title_patterns": patterns,
            "youtube_error": "; ".join((yt_res.get("errors") or [])[:3]) or None,
        },
        "source_refs": [
            TRENDS_RSS.format(geo=TREND_GEO, hl=TREND_HL, gl=TREND_GL),
            "yt-dlp ytsearch: " + ", ".join(DEFAULT_QUERIES),
            "YouTube Studio analytics via auth/browser_profile" if studio_res.get("available") else "YouTube Studio: not connected",
        ],
        "generated_by": "scripts/trend_brain.py",
    }

    log(f"active Day {active_day}: {active_title}")
    log(f"next_topic: {next_topic} | mode={mode} | cycle={next_cycle}")
    log(f"hooks: {hooks[:3]}")
    log(f"signals: trends={len(trends)} videos={len(videos)} studio={'yes' if studio_res.get('available') else 'no'}")

    if args.dry_run:
        log("dry_run: strategy.json NOT overwritten")
        print(json.dumps({"active_episode": active_episode, "next_topic": next_topic,
                          "next_title": next_title, "mode": mode, "hooks": hooks,
                          "signals": {"trends": len(trends), "videos": len(videos)}}, indent=2))
        return 0

    save_json_atomic(STRATEGY_PATH, strategy)
    try:
        with HISTORY_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(history_rec, ensure_ascii=False) + "\n")
    except Exception:
        pass
    log(f"strategy.json overwritten -> {STRATEGY_PATH} ({STRATEGY_PATH.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
