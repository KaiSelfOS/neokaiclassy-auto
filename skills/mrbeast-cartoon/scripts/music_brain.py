#!/usr/bin/env python3
"""Autonomous human-psychology Music Brain for the MrBeast cartoon film.

What it does
------------
1. Mood detection: reads a film timeline (film/timeline.json schema) plus optional
   episode chapters / scene narration and classifies each act into one of 5
   retention moods: hook_hype, suspense_tension, action_chase,
   mystery_curiosity, payoff_triumph.
2. Track sourcing: uses cached real .mp3 files in assets/bgm/<mood>/; if a mood
   folder is empty it searches & downloads one clean royalty-free/no-copyright
   instrumental track with yt-dlp (SoundCloud search first, YouTube fallback),
   trims leading silence, rejects vocal/lyric metadata and suddenly loud intros,
   converts to 48kHz stereo mp3 (<= 5 minutes) and caches it.
3. Mixing plan: returns contiguous mood segments with 1.5s crossfades and
   per-mood LUFS targets; storage cache is capped around 80 MB.
4. FFmpeg helpers (used by render_cartoon.py): builds a crossfaded BGM bed using
   `acrossfade`, then mixes with narration + SFX using sidechaincompress
   (threshold=0.03:ratio=8:attack=20:release=500) and final loudnorm -14 LUFS.
5. High-energy challenge style: `synthesize_challenge_bgm()` renders an original
   royalty-free driving challenge beat (punchy kick/claps/hats, 16th-note synth
   bass, bright offbeat stabs, light twist tension builds, payoff drop). Used by
   shorts_audio.py when config audio.bgm.style = "high_energy_challenge".

CLI:
  python3 scripts/music_brain.py --analyze           # chapter/act mood report
  python3 scripts/music_brain.py --prepare-all       # source/caches all 5 moods
  python3 scripts/music_brain.py --analyze --source  # analyze + ensure tracks
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE.parents[1]
BGM_DIR = BASE / "assets" / "bgm"
MANIFEST_PATH = BGM_DIR / "music_brain_manifest.json"
SHOTCRAFT_BGM = BASE.parent / "video-shotcraft" / "assets" / "audio" / "bgm"
OUT_DIR = BASE / "output"

SR = 48000
CROSSFADE_SECONDS = 1.5
CACHE_CAP_MB = 80.0
MAX_TRACK_SECONDS = 300.0

MOODS = [
    "hook_hype",
    "suspense_tension",
    "action_chase",
    "mystery_curiosity",
    "payoff_triumph",
]

# Per-mood BGM bed targets (integrated LUFS before sidechain ducking).
# Hook/action are intentionally a little hotter than mystery/suspense.
MOOD_TARGET_LUFS = {
    "hook_hype": -24.5,
    "action_chase": -25.0,
    "payoff_triumph": -25.5,
    "suspense_tension": -26.5,
    "mystery_curiosity": -27.0,
}

# Human-psychology search intents (yt-dlp search query strings)
MOOD_QUERIES = {
    "hook_hype": [
        "royalty free energetic trap beat instrumental no copyright",
        "no copyright hype energetic background music instrumental",
    ],
    "suspense_tension": [
        "no copyright cinematic tension background music instrumental",
        "royalty free suspense dark tension instrumental no copyright",
    ],
    "action_chase": [
        "royalty free action chase epic instrumental no copyright",
        "energetic action sports background music instrumental no copyright",
    ],
    "mystery_curiosity": [
        "no copyright mysterious cinematic background music instrumental",
        "mystery reveal background music instrumental royalty free",
    ],
    "payoff_triumph": [
        "royalty free epic victory triumphant instrumental no copyright",
        "epic win celebration background music instrumental royalty free",
    ],
}

# Narrative keyword signals (weighted by occurrence, upper-case text)
# Only narration / callout / sub text is scored here. Generic visual or host
# labels (e.g. "hype", "mega stadium") are excluded so they don't flatten moods.
MOOD_SIGNAL_RE = {
    "hook_hype": re.compile(
        r"\b(WELCOME|DAY \d+|ROUND 1\b|STARTS NOW|START RIGHT NOW|LET'?S GO|LET'?S DO THIS|"
        r"HYPE|INSANE|CRAZY|EPIC|BEAT THE|FULL EPISODE|GO GO GO|CROWD GOES WILD|"
        r"WHAT A DAY|YOUTUBE|TEN MILLION|EVERYTHING|HERE WE GO)\b"
    ),
    "suspense_tension": re.compile(
        r"\b(WAIT|HOLD ON|DO NOT|DON'?T|CAN'?T|TRAP|WARNING|COUNTDOWN|TIMER|SECONDS?|"
        r"CLOCK|RISK|DANGER|SURVIVE|STUCK|GLUE|LAST CHANCE|TICK|TENSION|PRESSURE|"
        r"NERVOUS|TERRIFIED|SCARED|ONE MISTAKE|RESTART|OVERLOAD|SMOKE|SHOCK BUZZER|"
        r"BUZZER|TRAPPED|STAKES|NO WAY|UH OH|OH NO|TIME'?S ALMOST UP|IMPOSSIBLE|"
        r"SWEATING|SHAKING|HELP|PROBLEM|TOO EASY|PURE HOPE|NOT READY|WATCHING)\b"
    ),
    "action_chase": re.compile(
        r"\b(RUN|RUNNING|SPRINT|JUMP|JUMPS|JUMPING|CLIMB|CLIMBS|DODGE|DODGES|FLIP|FLIPS|"
        r"BACKFLIP|CHASE|RACE|FAST|FASTER|FLY|FLYING|DASH|SLIDE|SWING|LAUNCH|LANDING|CRASH|"
        r"SHOT|HOOP|HOOPS|LASER|LASERS|VAULT|ESCAPE|TRACK|HURDLE|ZERO-G|RELAY|SPEED|"
        r"TAKES OFF|GRABS|SPINS|CROSS|HIT|MOVES FIRST|SKATING|SWIPE|SLIP)\b"
    ),
    "mystery_curiosity": re.compile(
        r"\b(WHY|WHAT|HOW|WHO|WHERE|SECRET|HIDDEN|CLUE|MYSTERY|REVEAL|TWIST|PLOT|SUDDENLY|"
        r"FAKE|REAL|DISAPPEAR|VANISH|CHANGED|FLICKER|SOMEBODY|STRANGE|LOCKED|CODE|RIDDLE|"
        r"WAIT WHAT|ON PURPOSE|KNOWS|KNEW|DID EVERYBODY|WHAT\?)\b"
    ),
    "payoff_triumph": re.compile(
        r"\b(WIN|WINS|WINNING|WINNER|YES|BOOM|VICTORY|CHAMPION|FINALE|FINAL|MONEY|CASH|"
        r"JACKPOT|PAID|PAYOUT|PRIZE|SUCCESS|CONGRATS|CELEBRATE|CONFETTI|TROPHY|CROWN|DONE|"
        r"STEALS|STOLE|SCORE JUMPS|GETTING PAID|TAKES ROUND|CASH RAIN|GRAND|MILLION|"
        r"GOES STRAIGHT|WIN \$|CHECK|FINAL ROUND)\b"
    ),
}

# Small chapter-title bias (the title tells you the chapter's gameplay flavor).
CHAPTER_MOOD_HINTS = {
    "hook_hype": {
        r"stadium": 1.8,
        r"opening|intro|welcome": 3.0,
    },
    "suspense_tension": {
        r"trap": 2.2, r"maze": 2.2, r"balance|beam": 3.0, r"rescue": 2.5,
        r"danger": 2.5,
    },
    "action_chase": {
        r"hoop": 2.2, r"shot": 2.2, r"sprint": 3.0, r"relay": 3.0,
        r"zero-g": 3.0, r"mega": 1.8,
    },
    "mystery_curiosity": {
        r"vault": 3.0, r"heist": 3.0, r"maze": 1.5, r"secret|mystery|hidden|twist": 3.0,
    },
    "payoff_triumph": {
        r"finale": 3.5, r"cash mountain": 3.5, r"victory|final|champion": 2.5,
    },
}

# Search-result relevance terms per mood (for yt-dlp candidate ranking only)
MOOD_SEARCH_RE = {
    "hook_hype": re.compile(
        r"energetic|energy|hype|trap|upbeat|motivational|workout|sport|phonk|future bass|"
        r"driving|power|hip[- ]?hop|beat", re.I
    ),
    "suspense_tension": re.compile(
        r"tension|suspense|suspenseful|dark|thriller|horror|dramatic|ominous|eerie|"
        r"mystery|cinematic", re.I
    ),
    "action_chase": re.compile(
        r"action|chase|epic|battle|fight|sport|energetic|trailer|hero|power|intense|"
        r"racing|driving", re.I
    ),
    "mystery_curiosity": re.compile(
        r"mystery|mysterious|curious|curiosity|wonder|magical|enigma|puzzle|"
        r"investigation|suspense|detective|secret", re.I
    ),
    "payoff_triumph": re.compile(
        r"triumph|triumphant|victory|win|epic|heroic|celebration|uplifting|inspiring|"
        r"anthem|champion|glory|victorious|motivational", re.I
    ),
}

# Candidate filtering
NEGATIVE_VOCAL_RE = re.compile(
    r"\b(vocals?|lyrics?|singer|singing|sung|choir|feat\.?|ft\.?|vocaloid|karaoke|"
    r"acapella|a cappella|cover song)\b", re.I
)
NO_VOCAL_PHRASE_RE = re.compile(
    r"\b(no|without|non|zero)[ -]?(vocals?|lyrics?|singing|voices?)\b", re.I
)
POSITIVE_COPYRIGHT_RE = re.compile(
    r"instrumental|background music|\bbgm\b|no[ -]?copyright|copyright[ -]?free|"
    r"royalty[ -]?free|free music|type beat|free download",
    re.I,
)
FREE_TITLE_RE = re.compile(
    r"no[ -]?copyright|copyright[ -]?free|royalty[ -]?free|instrumental|free download|"
    r"background music|type beat",
    re.I,
)
COMPILATION_RE = re.compile(r"\b(compilation|1 hour|one hour|hour mix|mega mix|playlist)\b", re.I)
STOCK_MARKET_RE = re.compile(
    r"audiojungle|envato|epidemic sound|artlist|soundstripe|musicbed|premiumbeat", re.I
)
CC_LICENSE_RE = re.compile(r"^(cc0|cc-by|cc-by-sa|cc-by-nc|cc-by-nc-sa|publicdomain)", re.I)

# local fallback library (project-provided clean instrumental tracks) if yt-dlp is blocked
FALLBACK_MAP = {
    "hook_hype": ["bgm-tech-house.mp3", "tonight-hiphop.mp3"],
    "suspense_tension": ["house-vibez.mp3", "bgm-tech-house.mp3"],
    "action_chase": ["cat-walk.mp3", "bgm-tech-house.mp3"],
    "mystery_curiosity": ["g-eazy-nba-type.mp3", "house-vibez.mp3"],
    "payoff_triumph": ["tonight-hiphop.mp3", "house-vibez.mp3"],
}


# ─────────────────────────────────────────────────────────────────────────────
# low-level audio helpers
def _log(msg: str, log_fn=None) -> None:
    if log_fn is not None:
        log_fn(msg)
    else:
        print(f"[music_brain] {msg}", flush=True)


def _run(cmd, timeout=120, cwd=None):
    return subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        timeout=timeout, cwd=cwd,
    )


def probe_audio(path) -> dict:
    r = _run([
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=sample_rate,channels,codec_name:format=duration,size,bit_rate",
        "-of", "json", str(path),
    ], timeout=30)
    if r.returncode != 0:
        return {}
    try:
        data = json.loads(r.stdout)
    except Exception:
        return {}
    st = (data.get("streams") or [{}])[0]
    fmt = data.get("format") or {}
    return {
        "duration": float(fmt.get("duration") or 0.0),
        "size": int(float(fmt.get("size") or 0)),
        "bit_rate": int(float(fmt.get("bit_rate") or 0)),
        "sample_rate": int(st.get("sample_rate") or 0),
        "channels": int(st.get("channels") or 0),
        "codec": st.get("codec_name") or "",
    }


def measure_lufs(path) -> float | None:
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
             "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired:
        _log(f"measure_lufs timed out for {path}")
        return None
    matches = re.findall(r"I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", r.stderr)
    return float(matches[-1]) if matches else None


def measure_lufs_peak(path) -> tuple[float | None, float | None]:
    """Return (integrated LUFS, true peak dBFS) for an audio file."""
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
             "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired:
        _log(f"measure_lufs_peak timed out for {path}")
        return (None, None)
    lufs = re.findall(r"I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", r.stderr)
    peaks = re.findall(r"Peak:\s+(-?\d+(?:\.\d+)?)\s+dBFS", r.stderr)
    return (float(lufs[-1]) if lufs else None, float(peaks[-1]) if peaks else None)


def _decode_mono(path, sr=16000) -> np.ndarray:
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(sr), "pipe:1"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=180,
    )
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


def analyze_intro(path) -> dict:
    """Detect a sudden loud intro after leading silence (true = reject)."""
    try:
        x = _decode_mono(path, 16000)
    except Exception:
        return {"sudden": False, "overall_db": -99.0, "intro_db": -99.0, "intro_peak": 0.0}
    if len(x) == 0:
        return {"sudden": True, "overall_db": -99.0, "intro_db": -99.0, "intro_peak": 0.0}
    overall_rms = float(np.sqrt(np.mean(x.astype(np.float64) ** 2)) + 1e-12)
    overall_db = 20.0 * math.log10(overall_rms + 1e-12)
    # find onset after leading silence (-45 dBFS)
    idx = np.where(np.abs(x) > 0.0056)[0]
    onset = int(idx[0]) if len(idx) else 0
    intro = x[onset: onset + int(0.9 * 16000)]
    if len(intro) == 0:
        intro = x[: int(0.9 * 16000)]
    intro_rms = float(np.sqrt(np.mean(intro.astype(np.float64) ** 2)) + 1e-12)
    intro_db = 20.0 * math.log10(intro_rms + 1e-12)
    intro_peak = float(np.max(np.abs(intro))) if len(intro) else 0.0
    sudden = (intro_db > max(-14.0, overall_db + 7.0)) or intro_peak > 0.985
    return {
        "sudden": bool(sudden), "overall_db": round(overall_db, 2),
        "intro_db": round(intro_db, 2), "intro_peak": round(intro_peak, 3),
    }


# ─────────────────────────────────────────────────────────────────────────────
# manifest / cache
def load_manifest() -> dict:
    if MANIFEST_PATH.exists():
        try:
            data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("moods", {})
                return data
        except Exception:
            pass
    return {"version": 1, "cache_cap_mb": CACHE_CAP_MB, "moods": {}}


def save_manifest(manifest: dict) -> None:
    BGM_DIR.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def cache_total_mb() -> float:
    total = 0
    if BGM_DIR.exists():
        for p in BGM_DIR.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
    return total / 1e6


def enforce_cache_cap(max_mb: float = CACHE_CAP_MB, protect=None, log_fn=None) -> float:
    """Keep assets/bgm <= ~80MB. Only touches music_brain-owned files in mood dirs."""
    protect = {str(Path(p).resolve()) for p in (protect or [])}
    total_mb = cache_total_mb()
    if total_mb <= max_mb:
        _log(f"cache {total_mb:.1f} MB <= cap {max_mb:.0f} MB", log_fn)
        return total_mb
    _log(f"cache {total_mb:.1f} MB over cap {max_mb:.0f} MB -> pruning old mood tracks", log_fn)
    owned = []
    for mood in MOODS:
        d = BGM_DIR / mood
        if not d.exists():
            continue
        # keep the canonical <mood>.mp3; remove older extra generated files first
        for p in sorted(d.glob("*.mp3"), key=lambda z: z.stat().st_mtime):
            if str(p.resolve()) in protect:
                continue
            owned.append(p)
    # keep one file per mood directory (the newest), prune older extras
    by_dir = {}
    for p in owned:
        by_dir.setdefault(p.parent, []).append(p)
    extras = []
    for d, files in by_dir.items():
        canonical = d / f"{d.name}.mp3"
        files_sorted = sorted(files, key=lambda z: z.stat().st_mtime, reverse=True)
        keep = canonical if canonical in files_sorted else files_sorted[0]
        for p in files_sorted:
            if p != keep:
                extras.append(p)
    for p in sorted(extras, key=lambda z: z.stat().st_mtime):
        try:
            total_mb -= p.stat().st_size / 1e6
            p.unlink()
            _log(f"pruned extra cached track {p.relative_to(BGM_DIR)}", log_fn)
        except Exception:
            pass
    # if still over cap, re-encode largest protected/managed tracks to 96kbps
    if cache_total_mb() > max_mb:
        managed = []
        for mood in MOODS:
            p = BGM_DIR / mood / f"{mood}.mp3"
            if p.exists() and str(p.resolve()) not in protect:
                managed.append(p)
        for p in sorted(managed, key=lambda z: z.stat().st_size, reverse=True):
            if cache_total_mb() <= max_mb:
                break
            tmp = p.with_suffix(".lean.mp3")
            r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(p),
                      "-ar", "48000", "-ac", "2", "-c:a", "libmp3lame", "-b:a", "96k", str(tmp)], timeout=120)
            if r.returncode == 0 and tmp.exists() and tmp.stat().st_size < p.stat().st_size:
                os.replace(tmp, p)
                _log(f"re-encoded {p.relative_to(BGM_DIR)} at 96kbps for cache cap", log_fn)
            elif tmp.exists():
                tmp.unlink()
    total_mb = cache_total_mb()
    _log(f"cache now {total_mb:.1f} MB (cap {max_mb:.0f} MB)", log_fn)
    return total_mb


def find_local_track(mood: str) -> Path | None:
    d = BGM_DIR / mood
    if not d.exists():
        return None
    canonical = d / f"{mood}.mp3"
    candidates = []
    if canonical.exists():
        candidates.append(canonical)
    candidates += sorted(d.glob("*.mp3"))
    seen = set()
    for p in candidates:
        rp = str(p.resolve())
        if rp in seen:
            continue
        seen.add(rp)
        try:
            if p.stat().st_size < 40_000:
                continue
            info = probe_audio(p)
            if info.get("duration", 0) >= 15 and info.get("channels") == 2:
                return p
        except Exception:
            continue
    return None


def _track_info(mood: str, path: Path, manifest: dict, log_fn=None) -> dict:
    info = probe_audio(path)
    lufs = None
    entry = (manifest.get("moods") or {}).get(mood) or {}
    try:
        same = entry.get("path") and Path(entry["path"]).resolve() == path.resolve()
    except Exception:
        same = False
    if same and entry.get("lufs") is not None:
        lufs = float(entry["lufs"])
    if lufs is None:
        lufs = measure_lufs(path)
        if lufs is None:
            lufs = -16.0
    return {
        "mood": mood,
        "path": str(path),
        "title": entry.get("title") if same else path.stem,
        "uploader": entry.get("uploader", "local") if same else "local",
        "license": entry.get("license", "local") if same else "local",
        "source": entry.get("source", "local-cache") if same else "local-cache",
        "url": entry.get("url", "") if same else "",
        "duration": round(float(info.get("duration", 0.0)), 2),
        "size_mb": round(path.stat().st_size / 1e6, 2),
        "lufs": round(float(lufs), 1),
    }


# ─────────────────────────────────────────────────────────────────────────────
# yt-dlp sourcing
def _candidate_text(meta: dict) -> str:
    tags = meta.get("tags") or []
    if isinstance(tags, list):
        tags = " ".join(str(t) for t in tags)
    return f"{meta.get('title') or ''} {tags} {meta.get('description') or ''}"


def score_candidate(mood: str, meta: dict) -> tuple[float, str]:
    """Return (score, reason). Score <= -900 means rejected."""
    title = str(meta.get("title") or "")
    desc = str(meta.get("description") or "")
    tags = meta.get("tags") or []
    if isinstance(tags, list):
        tags = " ".join(str(t) for t in tags)
    title_l = title.lower()
    uploader = str(meta.get("uploader") or meta.get("channel") or "")
    license_name = str(meta.get("license") or "")
    dur = float(meta.get("duration") or 0.0)
    url = meta.get("webpage_url") or meta.get("url") or ""
    if not title or not url:
        return -999, "missing title/url"
    # 1) reject vocal / lyric tracks from title & description metadata
    title_for_neg = NO_VOCAL_PHRASE_RE.sub("", title)
    if NEGATIVE_VOCAL_RE.search(title_for_neg):
        return -950, "vocal/lyric word in title"
    desc_for_neg = NO_VOCAL_PHRASE_RE.sub("", desc[:900])
    if NEGATIVE_VOCAL_RE.search(desc_for_neg):
        return -940, "vocal/lyric mention in description"
    # 2) require copyright-safe / instrumental positive signal
    combined = _candidate_text(meta)
    if not POSITIVE_COPYRIGHT_RE.search(combined):
        return -930, "no instrumental/no-copyright signal"
    if STOCK_MARKET_RE.search(combined[:1200]):
        return -925, "paid stock marketplace mention (not clearly free)"
    # 3) duration constraint: max 4-5 min output; prefer 90-260s
    if dur < 45.0 or dur > 305.0:
        return -920, f"duration {dur:.0f}s outside 45-305s"
    # 4) mood relevance from the mood search vocabulary + shared film signals
    search_re = MOOD_SEARCH_RE[mood]
    title_hits = len(search_re.findall(title))
    meta_hits = len(search_re.findall(f"{tags} {desc[:800]}"))
    film_hits = len(MOOD_SIGNAL_RE[mood].findall(f"{title} {tags} {desc[:500]}".upper()))
    if title_hits == 0 and meta_hits == 0 and film_hits == 0:
        return -910, f"weak {mood} keyword match"
    score = 0.0
    reasons = []
    if title_hits:
        score += 3.0 * min(title_hits, 3)
        reasons.append(f"title mood x{title_hits}")
    if meta_hits:
        score += min(meta_hits, 5) * 0.7
    if film_hits:
        score += min(film_hits, 4) * 0.8
    if FREE_TITLE_RE.search(title):
        score += 2.5
        reasons.append("free/instrumental title")
    if CC_LICENSE_RE.match(license_name):
        score += 3.0
        reasons.append(f"license {license_name}")
    if re.search(r"no[ -]?copyright|royalty[ -]?free|background music|free music|cinematic", uploader, re.I):
        score += 1.5
    if 120.0 <= dur <= 240.0:
        score += 2.0
    elif 75.0 <= dur < 120.0 or 240.0 < dur <= 300.0:
        score += 1.0
    if COMPILATION_RE.search(title):
        score -= 4.0
    if title_hits == 0:
        score -= 2.0
    # avoid duplicate mood tracks already used by another mood
    try:
        manifest = load_manifest()
        used_urls = {v.get("url") for m, v in (manifest.get("moods") or {}).items() if m != mood}
        if url and url in used_urls:
            return -905, "already used by another mood"
    except Exception:
        pass
    return score, "; ".join(reasons) or "candidate"


def search_candidates(mood: str, log_fn=None) -> list[dict]:
    """yt-dlp search: SoundCloud search first (download-friendly), YouTube fallback."""
    seen = set()
    valid = []
    for engine in ("scsearch", "ytsearch"):
        for query in MOOD_QUERIES[mood]:
            target = f"{engine}10:{query}"
            try:
                r = _run(["yt-dlp", "--flat-playlist", "--dump-json", "--no-warnings", target], timeout=45)
            except Exception as e:
                _log(f"yt-dlp search failed ({engine}): {e}", log_fn)
                continue
            for line in (r.stdout or "").splitlines():
                try:
                    meta = json.loads(line)
                except Exception:
                    continue
                url = meta.get("webpage_url") or meta.get("url") or ""
                key = meta.get("id") or url
                if not key or key in seen:
                    continue
                seen.add(key)
                score, why = score_candidate(mood, meta)
                if score <= -900:
                    continue
                valid.append({
                    "score": round(score, 2), "why": why, "mood": mood,
                    "id": meta.get("id"), "title": meta.get("title") or "",
                    "uploader": meta.get("uploader") or meta.get("channel") or "",
                    "license": meta.get("license") or "unknown",
                    "duration": float(meta.get("duration") or 0.0),
                    "url": url, "description": (meta.get("description") or "")[:600],
                    "tags": meta.get("tags") or [],
                })
            if valid:
                # enough good options from the first working engine
                if len(valid) >= 3:
                    break
        if valid:
            break
    valid.sort(key=lambda c: c["score"], reverse=True)
    if valid:
        _log(f"{mood}: yt-dlp found {len(valid)} clean candidates; top: {valid[0]['title'][:70]} "
             f"({valid[0]['duration']:.0f}s, score {valid[0]['score']})", log_fn)
    else:
        _log(f"{mood}: yt-dlp found no valid candidate", log_fn)
    return valid


def _convert_candidate(mood: str, candidate: dict, tmpdir: Path, out_path: Path, log_fn=None) -> dict | None:
    url = candidate["url"]
    src_dir = tmpdir / "raw"
    src_dir.mkdir(parents=True, exist_ok=True)
    r = _run([
        "yt-dlp", "-f", "bestaudio/best", "--no-playlist", "--no-warnings", "--quiet", "--no-progress",
        "-o", str(src_dir / "src.%(ext)s"), url,
    ], timeout=120)
    files = [p for p in src_dir.iterdir() if p.is_file() and p.stat().st_size > 20_000]
    if r.returncode != 0 or not files:
        _log(f"{mood}: download failed for {candidate['title'][:50]!r}: {(r.stderr or '').strip().splitlines()[-1:] }", log_fn)
        return None
    src = max(files, key=lambda p: p.stat().st_size)
    raw_info = probe_audio(src)
    raw_dur = float(raw_info.get("duration") or 0.0)
    if raw_dur < 40.0:
        _log(f"{mood}: reject too short {raw_dur:.0f}s", log_fn)
        return None
    intro = analyze_intro(src)
    if intro["sudden"]:
        _log(f"{mood}: reject sudden loud intro intro={intro['intro_db']}dB overall={intro['overall_db']}dB "
             f"peak={intro['intro_peak']}", log_fn)
        return None
    trim_to = min(raw_dur, MAX_TRACK_SECONDS)
    # trim leading silence, gentle 0.35s fade-in, cap at 5 minutes, 48kHz stereo mp3
    af = (
        "silenceremove=start_periods=1:start_duration=0.25:start_threshold=-45dB:detection=peak,"
        "afade=t=in:st=0:d=0.35,"
        f"atrim=0:{trim_to:.3f},asetpts=N/SR/TB"
    )
    conv = tmpdir / "converted.mp3"
    r2 = _run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning", "-i", str(src),
        "-af", af, "-ar", str(SR), "-ac", "2", "-c:a", "libmp3lame", "-b:a", "160k",
        "-t", f"{MAX_TRACK_SECONDS:.3f}", str(conv),
    ], timeout=120)
    if r2.returncode != 0 or not conv.exists():
        _log(f"{mood}: ffmpeg conversion failed: {(r2.stderr or '').strip()[-200:]}", log_fn)
        return None
    info = probe_audio(conv)
    if info.get("duration", 0) < 40.0 or info.get("sample_rate") != SR or info.get("channels") != 2:
        _log(f"{mood}: converted track failed validation: {info}", log_fn)
        return None
    lufs = measure_lufs(conv)
    if lufs is None:
        lufs = -16.0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_suffix(".part.mp3")
    shutil.move(str(conv), str(tmp_out))
    os.replace(tmp_out, out_path)
    entry = {
        "mood": mood,
        "path": str(out_path),
        "file": out_path.name,
        "title": candidate["title"],
        "uploader": candidate["uploader"],
        "license": candidate["license"],
        "source": f"yt-dlp ({candidate['url']})",
        "url": candidate["url"],
        "duration": round(float(info.get("duration", 0.0)), 2),
        "sample_rate": info.get("sample_rate"),
        "channels": info.get("channels"),
        "bit_rate": info.get("bit_rate"),
        "lufs": round(float(lufs), 1),
        "size_mb": round(out_path.stat().st_size / 1e6, 2),
        "intro_db": intro["intro_db"],
        "overall_db": intro["overall_db"],
        "vocal_check": "metadata+instrumental-required",
        "downloaded_at": datetime.now().isoformat(timespec="seconds"),
    }
    _log(f"{mood}: cached {out_path.name} <- {candidate['title'][:64]!r} "
         f"({entry['duration']:.0f}s, {entry['size_mb']:.1f}MB, {entry['lufs']} LUFS, "
         f"license={entry['license']})", log_fn)
    return entry


def _fallback_local(mood: str, manifest: dict, log_fn=None) -> dict:
    """If yt-dlp/network is unavailable, convert a clean project track into the mood cache."""
    candidates = []
    for name in FALLBACK_MAP.get(mood, []):
        for base in (BGM_DIR, SHOTCRAFT_BGM):
            p = base / name
            if p.exists() and p.stat().st_size > 50_000 and p not in candidates:
                candidates.append(p)
    if not candidates:
        # also accept any root-level mp3 in assets/bgm
        candidates = [p for p in sorted(BGM_DIR.glob("*.mp3")) if p.stat().st_size > 50_000]
    if not candidates:
        raise RuntimeError(f"no local fallback track available for mood {mood}")
    src = candidates[0]
    out_path = BGM_DIR / mood / f"{mood}.mp3"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    intro = analyze_intro(src)
    trim_to = min(probe_audio(src).get("duration", 180.0), MAX_TRACK_SECONDS)
    af = (
        "silenceremove=start_periods=1:start_duration=0.25:start_threshold=-45dB:detection=peak,"
        f"afade=t=in:st=0:d=0.35,atrim=0:{trim_to:.3f},asetpts=N/SR/TB"
    )
    tmp_out = out_path.with_suffix(".part.mp3")
    r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "warning", "-i", str(src),
              "-af", af, "-ar", str(SR), "-ac", "2", "-c:a", "libmp3lame", "-b:a", "160k",
              str(tmp_out)], timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"fallback conversion failed: {r.stderr[-200:]}")
    os.replace(tmp_out, out_path)
    info = probe_audio(out_path)
    lufs = measure_lufs(out_path) or -16.0
    entry = {
        "mood": mood, "path": str(out_path), "file": out_path.name,
        "title": f"{src.stem} (local clean fallback)", "uploader": "local library",
        "license": "project-royalty-free", "source": f"local-fallback ({src.name})",
        "url": "", "duration": round(float(info.get("duration", 0.0)), 2),
        "sample_rate": info.get("sample_rate"), "channels": info.get("channels"),
        "bit_rate": info.get("bit_rate"), "lufs": round(float(lufs), 1),
        "size_mb": round(out_path.stat().st_size / 1e6, 2),
        "intro_db": intro.get("intro_db"), "overall_db": intro.get("overall_db"),
        "vocal_check": "local-library", "downloaded_at": datetime.now().isoformat(timespec="seconds"),
    }
    _log(f"{mood}: yt-dlp unavailable -> local fallback {src.name} ({entry['lufs']} LUFS)", log_fn)
    return entry


def ensure_mood_track(mood: str, auto_source: bool = True, manifest: dict | None = None,
                      refetch: bool = False, log_fn=None) -> dict | None:
    if mood not in MOODS:
        raise ValueError(f"unknown mood {mood}")
    manifest = manifest if manifest is not None else load_manifest()
    (BGM_DIR / mood).mkdir(parents=True, exist_ok=True)
    if not refetch:
        local = find_local_track(mood)
        if local is not None:
            entry = _track_info(mood, local, manifest, log_fn)
            (manifest.setdefault("moods", {}))[mood] = {
                **((manifest.get("moods") or {}).get(mood) or {}),
                **entry,
            }
            manifest["updated_at"] = datetime.now().isoformat(timespec="seconds")
            save_manifest(manifest)
            _log(f"{mood}: using cached {local.name} ({entry['duration']:.0f}s, "
                 f"{entry['size_mb']:.1f}MB, {entry['lufs']} LUFS)", log_fn)
            return entry
    if not auto_source:
        _log(f"{mood}: mood folder empty and auto_source disabled", log_fn)
        return None
    _log(f"{mood}: mood folder empty -> yt-dlp search & download", log_fn)
    candidates = search_candidates(mood, log_fn)
    tmp_root = BGM_DIR / ".tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    out_path = BGM_DIR / mood / f"{mood}.mp3"
    entry = None
    for cand in candidates[:4]:
        tmpdir = Path(tempfile.mkdtemp(prefix=f"{mood}_", dir=str(tmp_root)))
        try:
            entry = _convert_candidate(mood, cand, tmpdir, out_path, log_fn)
        except Exception as e:
            _log(f"{mood}: candidate error {e}", log_fn)
            entry = None
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        if entry:
            break
    if entry is None:
        entry = _fallback_local(mood, manifest, log_fn)
    (manifest.setdefault("moods", {}))[mood] = entry
    manifest["updated_at"] = datetime.now().isoformat(timespec="seconds")
    manifest["cache_cap_mb"] = CACHE_CAP_MB
    save_manifest(manifest)
    try:
        if (BGM_DIR / ".tmp").exists() and not any((BGM_DIR / ".tmp").iterdir()):
            (BGM_DIR / ".tmp").rmdir()
    except Exception:
        pass
    enforce_cache_cap(CACHE_CAP_MB, protect=[out_path], log_fn=log_fn)
    return _track_info(mood, out_path, manifest, log_fn)


def ensure_all_moods(auto_source: bool = True, refetch_mood: str | None = None, log_fn=None) -> dict:
    manifest = load_manifest()
    tracks = {}
    for mood in MOODS:
        tracks[mood] = ensure_mood_track(
            mood, auto_source=auto_source, manifest=manifest,
            refetch=(refetch_mood == mood), log_fn=log_fn,
        )
    enforce_cache_cap(CACHE_CAP_MB, protect=[BGM_DIR / m / f"{m}.mp3" for m in MOODS], log_fn=log_fn)
    track_names = ", ".join(
        "{}={}".format(m, Path(tracks[m]["path"]).name) for m in MOODS
    )
    _log(f"tracks ready: {track_names} | cache {cache_total_mb():.1f} MB", log_fn)
    return tracks


# ─────────────────────────────────────────────────────────────────────────────
# mood classification / playlist planning
def _beat_text(beat: dict, narration: str = "") -> str:
    """Text that actually carries narrative mood (no generic visual/host labels)."""
    parts = [
        str(beat.get("callout") or ""),
        str(beat.get("sub") or ""),
        str(beat.get("title") or ""),
        str(narration or beat.get("narration") or ""),
    ]
    card = beat.get("card")
    if isinstance(card, dict):
        parts.extend(str(card.get(k) or "") for k in ("type", "title", "sub", "kicker", "tag", "text"))
    return " ".join(parts).upper()


def score_mood_text(text: str, chapter_title: str = "", beat_count: int = 0) -> dict:
    scores = {m: 0.0 for m in MOODS}
    u = text.upper()
    for mood in MOODS:
        hits = MOOD_SIGNAL_RE[mood].findall(u)
        # saturate repetitive shout-outs so one repeated callout cannot flatten an act
        scores[mood] += min(len(hits), 8) * 1.0
    # punctuation nuance (capped, never the dominant signal)
    scores["hook_hype"] += min(u.count("!"), 8) * 0.30
    scores["mystery_curiosity"] += min(u.count("?"), 8) * 0.65
    # explicit paid-win language is a stronger payoff cue than a bare dollar sub
    if re.search(r"\b(PAID|GETTING PAID|CASH RAIN|JACKPOT|WIN \$|GOES STRAIGHT TO)\b", u):
        scores["payoff_triumph"] += 1.5
    # chapter-title bias: tells the act which gameplay flavor it belongs to
    if chapter_title:
        tl = chapter_title.lower()
        for mood in MOODS:
            for pat, w in CHAPTER_MOOD_HINTS[mood].items():
                if re.search(pat, tl):
                    scores[mood] += float(w)
    return scores


def classify_mood(text: str, chapter_title: str = "", forced: str | None = None,
                  exclude: tuple[str, ...] = ()) -> dict:
    scores = score_mood_text(text, chapter_title)
    for m in exclude:
        if forced != m and m in scores:
            scores[m] = 0.0
    if forced in MOODS:
        mood = forced
        scores[forced] += 25.0
    else:
        mood = max(MOODS, key=lambda m: (scores[m], -MOODS.index(m)))
        if max(scores.values()) <= 0.0:
            mood = "action_chase"
    total = sum(max(0.0, v) for v in scores.values()) or 1.0
    conf = max(0.0, scores[mood]) / total
    top_scores = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    reason = ", ".join(f"{k}={v:.1f}" for k, v in top_scores[:2])
    return {"mood": mood, "confidence": round(float(conf), 3), "scores": scores, "reason": reason}


def _beats_with_times(source, total_dur=None, scenes_map=None):
    """Accept a timeline dict (film/timeline.json) or a beat list; return normalized beats."""
    if isinstance(source, dict) and "beats" in source:
        timeline = source
        beats = list(timeline.get("beats") or [])
        total = float(total_dur or timeline.get("duration") or 0.0)
    elif isinstance(source, (list, tuple)):
        beats = [dict(b) for b in source]
        total = float(total_dur or 0.0)
    else:
        raise TypeError("source must be a timeline dict or beat list")
    scenes_map = scenes_map or {}
    out = []
    t = 0.0
    for i, b in enumerate(beats):
        b = dict(b)
        bid = b.get("id", i)
        dur = float(b.get("dur") or (float(b.get("end", 0)) - float(b.get("start", 0))) or 3.0)
        start = float(b.get("start", t))
        end = float(b.get("end", start + dur))
        if end <= start:
            end = start + max(0.2, dur)
        narration = b.get("narration") or ""
        if not narration and scenes_map:
            sc = scenes_map.get(bid)
            if isinstance(sc, dict):
                narration = sc.get("narration") or ""
                for k in ("visual", "scene", "palette", "callout", "sub", "host_expr", "host_prop"):
                    if not b.get(k) and sc.get(k):
                        b[k] = sc.get(k)
        b["_start"] = start
        b["_end"] = end
        b["_dur"] = end - start
        b["_text"] = _beat_text(b, narration)
        out.append(b)
        t = end
    if total <= 0:
        total = t
    if out:
        total = max(total, out[-1]["_end"])
        # scale if explicit duration differs slightly
        if abs(total - out[-1]["_end"]) > 1e-3 and total_dur is None and isinstance(source, dict):
            total = out[-1]["_end"]
    return out, float(total)


def _boundaries_from_beats(beats, start, end):
    pts = [start]
    for b in beats:
        if start < b["_end"] < end:
            pts.append(round(b["_end"], 4))
    pts.append(end)
    # dedupe/sort
    out = []
    for p in sorted(pts):
        if not out or p - out[-1] > 0.05:
            out.append(p)
    if out[-1] < end:
        out[-1] = end
    return out


def _pick_boundary(bounds, target, min_span=1.0):
    cand = [b for b in bounds if b > bounds[0] + min_span]
    if not cand:
        return bounds[-1]
    return min(cand, key=lambda b: abs(b - target))


def _act_text(beats, a, b) -> str:
    return " ".join(x["_text"] for x in beats if x["_end"] > a + 1e-3 and x["_start"] < b - 1e-3)


def _chapter_ranges(total: float, chapters) -> list[tuple[float, float, str]]:
    if not chapters:
        return [(0.0, total, "")]
    try:
        ep_end = max(float(c.get("end") or 0.0) for c in chapters)
    except Exception:
        ep_end = 0.0
    if ep_end <= 0:
        return [(0.0, total, "")]
    scale = total / ep_end if abs(ep_end - total) > 1.0 else 1.0
    ranges = []
    for c in chapters:
        cs = max(0.0, min(total, float(c.get("start") or 0.0) * scale))
        ce = max(0.0, min(total, float(c.get("end") or 0.0) * scale))
        if ce - cs >= 1.0:
            ranges.append((cs, ce, str(c.get("title") or "")))
    if not ranges:
        return [(0.0, total, "")]
    # force exact coverage without overlap
    fixed = []
    cur = 0.0
    for i, (cs, ce, title) in enumerate(ranges):
        a = cur
        b = total if i == len(ranges) - 1 else max(a + 0.1, ce)
        fixed.append((a, b, title))
        cur = b
    if cur < total - 0.05:
        a, _, title = fixed[-1]
        fixed[-1] = (a, total, title)
    return fixed


def analyze_timeline(source, total_dur=None, chapters=None, scenes_map=None):
    """Classify timeline chapters/acts into the five retention moods.

    - First act (15-30s in a long episode; first beat in a short preview) is
      forced to hook_hype: high-energy curiosity opener.
    - Last act is forced to payoff_triumph: the win / cash-offer resolution.
    - Interior acts are classified from narration/callout vocabulary plus a
      small chapter-title bias.
    - Adjacent acts with the same mood are merged so a playlist never switches
      needlessly; short previews keep at most 3-4 acts so a 1.5s acrossfade has
      room to breathe.
    Returns list of {start, end, mood, confidence, title, reason, act_index}.
    """
    beats, total = _beats_with_times(source, total_dur=total_dur, scenes_map=scenes_map)
    if not beats or total <= 0:
        return [{"start": 0.0, "end": round(max(total, 1.0), 4), "mood": "hook_hype",
                 "confidence": 1.0, "title": "opening", "reason": "forced hook", "act_index": 0}]

    short_mode = total <= 90.0
    units: list[tuple[float, float, str, str | None]] = []
    if short_mode:
        # hook opener: closest beat boundary to ~30% (capped 4.5-30s), leaving room for at least 1 beat
        bounds = _boundaries_from_beats(beats, 0.0, total)
        hook_target = min(30.0, max(4.5, total * 0.30))
        cands = [b for b in bounds if b > 0.5 and (len(beats) < 2 or b <= beats[-1]["_start"] + 1e-3)]
        hook_end = min(cands, key=lambda b: abs(b - hook_target)) if cands else beats[0]["_end"]
        hook_end = max(beats[0]["_end"], hook_end)
        used_hook = False
        for i, b in enumerate(beats):
            a, e = b["_start"], b["_end"]
            if not used_hook:
                units.append((a, min(e, max(hook_end, a + 0.2)), "", "hook_hype"))
                if e > hook_end + 0.05:
                    # split the crossing beat cleanly at hook_end
                    units.append((hook_end, e, "", None))
                used_hook = True
                continue
            forced = "payoff_triumph" if (i == len(beats) - 1 and total >= 12.0 and len(beats) >= 2) else None
            units.append((a, e, "", forced))
    else:
        ch_ranges = _chapter_ranges(total, chapters)
        last_ci = len(ch_ranges) - 1
        for ci, (cs, ce, ctitle) in enumerate(ch_ranges):
            bounds = _boundaries_from_beats(beats, cs, ce)
            cur = cs
            # opening hook: 15-30s, nearest beat boundary
            if ci == 0 and ce - cs > 12.0:
                target = min(27.0, max(15.0, ce * 0.10))
                cands = [b for b in bounds if 10.0 <= b - cs <= min(30.0, max(12.0, ce - cs - 8.0))]
                cut = min(cands, key=lambda b: abs(b - (cs + target))) if cands else bounds[min(5, len(bounds) - 1)]
                units.append((cur, cut, ctitle, "hook_hype"))
                cur = cut
            # closing payoff: last ~45-50s of final chapter
            payoff_start = None
            if ci == last_ci and ce - cur >= 20.0:
                target = max(cur + 12.0, ce - 48.0)
                cands = [b for b in bounds if b >= cur + 8.0 and b <= ce - 6.0]
                if cands:
                    payoff_start = min(cands, key=lambda b: abs(b - target))
            end_limit = payoff_start if payoff_start is not None else ce
            # interior acts of ~50s
            while cur < end_limit - 4.0:
                cands = [b for b in bounds if b > cur + 8.0 and b <= end_limit + 1e-3]
                if not cands:
                    break
                nxt = min(cands, key=lambda b: abs(b - (cur + 50.0)))
                if nxt >= end_limit - 4.0:
                    nxt = end_limit
                units.append((cur, nxt, ctitle, None))
                cur = nxt
            if cur < end_limit - 0.1:
                units.append((cur, end_limit, ctitle, None))
            if payoff_start is not None and payoff_start < ce - 0.5:
                units.append((payoff_start, ce, ctitle, "payoff_triumph"))

    # clean: contiguous, no tiny slivers
    clean: list[list] = []
    last = 0.0
    for a, e, title, forced in units:
        a = max(last, max(0.0, min(total, float(a))))
        e = max(a, min(total, float(e)))
        if e - a < 0.25:
            continue
        clean.append([a, e, title, forced])
        last = e
    if not clean:
        clean = [[0.0, total, "", "hook_hype"]]
    elif clean[-1][1] < total - 0.05:
        clean[-1][1] = total

    # classify each act (interior acts may not be hook_hype after the opener:
    # high-energy hype belongs to action/chase once the opening is done)
    classified = []
    for i, (a, e, title, forced) in enumerate(clean):
        text = _act_text(beats, a, e)
        if forced is None and i > 0:
            res = classify_mood(text, chapter_title=title, exclude=("hook_hype",))
        else:
            res = classify_mood(text, chapter_title=title, forced=forced)
        classified.append({
            "start": round(a, 4), "end": round(e, 4), "mood": res["mood"],
            "confidence": res["confidence"], "title": title,
            "reason": ("forced opening hook" if forced == "hook_hype" else
                       "forced closing payoff" if forced == "payoff_triumph" else res["reason"]),
            "act_index": i,
        })

    # short previews: cap number of acts so the acrossfade doesn't get crowded
    if short_mode:
        max_runs = 3 if total <= 25.0 else max(3, min(5, int(round(total / 12.0))))
        while len(classified) > max_runs:
            # merge the adjacent pair with the smallest combined duration
            pairs = [(classified[j]["end"] - classified[j]["start"] +
                      classified[j + 1]["end"] - classified[j + 1]["start"], j)
                     for j in range(len(classified) - 1)]
            _, j = min(pairs)
            a = classified[j]["start"]
            e = classified[j + 1]["end"]
            first, last_idx = classified[0], classified[-1]
            forced = None
            if j == 0:
                forced = "hook_hype"
            elif j + 1 == len(classified) - 1 and total >= 12.0:
                forced = "payoff_triumph"
            title = classified[j]["title"]
            res = classify_mood(_act_text(beats, a, e), chapter_title=title, forced=forced,
                                exclude=() if forced else ("hook_hype",))
            merged_seg = {
                "start": round(a, 4), "end": round(e, 4), "mood": res["mood"],
                "confidence": res["confidence"], "title": title,
                "reason": ("forced opening hook" if forced == "hook_hype" else
                           "forced closing payoff" if forced == "payoff_triumph" else res["reason"]),
                "act_index": j,
            }
            classified = classified[:j] + [merged_seg] + classified[j + 2:]

    # Short previews merge adjacent same-mood acts (fewer switches in 20-90s).
    # Long episodes keep every act as its own playlist segment so the BGM is
    # re-cued (and acrossfaded) at each act boundary, never one flat track.
    if short_mode:
        merged = []
        for seg in classified:
            if merged and merged[-1]["mood"] == seg["mood"] and abs(merged[-1]["end"] - seg["start"]) < 0.05:
                merged[-1]["end"] = seg["end"]
                merged[-1]["confidence"] = round(max(merged[-1]["confidence"], seg["confidence"]), 3)
                merged[-1]["reason"] = merged[-1]["reason"] + " + " + seg["reason"]
            else:
                merged.append(dict(seg))
    else:
        merged = [dict(seg) for seg in classified]

    # never one flat track on a timeline longer than 6 seconds
    if len(merged) == 1 and total > 6.0:
        seg = merged[0]
        mid = _pick_boundary(_boundaries_from_beats(beats, 0.0, total), total * 0.55,
                             min_span=min(1.5, total * 0.2))
        first = {"start": 0.0, "end": round(mid, 4), "mood": "hook_hype", "confidence": 1.0,
                 "title": seg["title"], "reason": "forced opening hook", "act_index": 0}
        second_mood = "payoff_triumph" if seg["mood"] == "hook_hype" else seg["mood"]
        second = {"start": round(mid, 4), "end": round(total, 4), "mood": second_mood,
                  "confidence": 1.0, "title": seg["title"], "reason": "forced closing payoff",
                  "act_index": 1}
        merged = [first, second]

    # renumber and clamp exact boundaries
    t_prev = 0.0
    for i, seg in enumerate(merged):
        seg["start"] = 0.0 if i == 0 else t_prev
        seg["end"] = round(total if i == len(merged) - 1 else seg["end"], 4)
        seg["act_index"] = i
        t_prev = seg["end"]
    return merged


def load_scenes_map(path=None) -> dict:
    p = Path(path) if path else OUT_DIR / "scenes.json"
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return {b.get("id"): b for b in data if isinstance(b, dict)}
    except Exception:
        return {}


def load_chapters(path=None):
    p = Path(path) if path else OUT_DIR / "episode.json"
    if not p.exists():
        return []
    try:
        ep = json.loads(p.read_text(encoding="utf-8"))
        return ep.get("chapters") or []
    except Exception:
        return []


def build_playlist(source, total_dur=None, auto_source: bool = True, ensure_all: bool = True,
                   refetch_mood: str | None = None, log_fn=None, chapters=None, scenes_map=None) -> list[dict]:
    """Analyze timeline + return playlist entries with selected tracks and targets."""
    if scenes_map is None:
        scenes_map = load_scenes_map()
    if chapters is None and isinstance(source, dict) and "chapters" in source:
        chapters = source.get("chapters")
    segments = analyze_timeline(source, total_dur=total_dur, chapters=chapters, scenes_map=scenes_map)
    manifest = load_manifest()
    tracks = {}
    needed = list(dict.fromkeys(s["mood"] for s in segments))
    if ensure_all:
        for m in MOODS:
            tracks[m] = ensure_mood_track(m, auto_source=auto_source, manifest=manifest,
                                          refetch=(refetch_mood == m), log_fn=log_fn)
    for m in needed:
        if m not in tracks:
            tracks[m] = ensure_mood_track(m, auto_source=auto_source, manifest=manifest,
                                          refetch=(refetch_mood == m), log_fn=log_fn)
    enforce_cache_cap(CACHE_CAP_MB, protect=[BGM_DIR / m / f"{m}.mp3" for m in MOODS], log_fn=log_fn)
    playlist = []
    for seg in segments:
        info = tracks.get(seg["mood"])
        if not info:
            raise RuntimeError(f"no track available for mood {seg['mood']}")
        entry = {
            **seg,
            "target_lufs": MOOD_TARGET_LUFS[seg["mood"]],
            "track_path": str(info["path"]),
            "track_title": info.get("title") or Path(info["path"]).stem,
            "track_uploader": info.get("uploader") or "",
            "track_license": info.get("license") or "",
            "track_source": info.get("source") or "",
            "track_lufs": float(info.get("lufs") or -16.0),
            "track_duration": float(info.get("duration") or 0.0),
            "track_size_mb": float(info.get("size_mb") or 0.0),
        }
        playlist.append(entry)
        _log(f"selected {seg['start']:7.2f}-{seg['end']:7.2f}s  mood={seg['mood']:<18s} "
             f"track={Path(info['path']).name} | {entry['track_title'][:64]} | "
             f"{entry['track_lufs']} -> bed {entry['target_lufs']} LUFS", log_fn)
    _log(f"playlist: {len(playlist)} segment(s), {len(set(p['mood'] for p in playlist))} mood(s), "
         f"{CROSSFADE_SECONDS:.1f}s acrossfade", log_fn)
    return playlist


# ─────────────────────────────────────────────────────────────────────────────
# FFmpeg BGM bed builder
def build_bgm_bed(playlist: list[dict], total_dur: float, work_dir: Path, log_fn=None) -> Path:
    """Loop each mood track to its act length and stitch with 1.5s acrossfade."""
    if not playlist:
        raise ValueError("empty playlist")
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    playlist = sorted(playlist, key=lambda p: p["start"])
    n = len(playlist)
    # clamp crossfade on extremely short timelines
    min_len = min(max(0.05, p["end"] - p["start"]) for p in playlist)
    fade = min(CROSSFADE_SECONDS, max(0.15, min_len * 0.45)) if n > 1 else 0.0
    seg_paths = []
    track_offsets = []
    seg_gains = []
    for i, seg in enumerate(playlist):
        a, b = float(seg["start"]), float(seg["end"])
        nominal = max(0.05, b - a)
        if n == 1:
            ext_start, ext_dur = 0.0, float(total_dur)
        elif i == 0:
            ext_start, ext_dur = 0.0, b + fade / 2.0
        elif i == n - 1:
            ext_start = max(0.0, a - fade / 2.0)
            ext_dur = float(total_dur) - ext_start
        else:
            ext_start = max(0.0, a - fade / 2.0)
            ext_dur = nominal + fade
        ext_dur = max(0.05, ext_dur)
        # If the same mood continues into the next act, continue the same track
        # from its current position instead of replaying the intro; a new mood
        # always starts its track from 0.
        if i > 0 and playlist[i]["mood"] == playlist[i - 1]["mood"]:
            prev_nominal = max(0.05, float(playlist[i - 1]["end"]) - float(playlist[i - 1]["start"]))
            if i == 1:
                track_offset = track_offsets[0] + prev_nominal - fade / 2.0
            else:
                track_offset = track_offsets[i - 1] + prev_nominal
            track_offset = max(0.0, track_offset)
        else:
            track_offset = 0.0
        track_offsets.append(track_offset)
        trim_end = track_offset + ext_dur
        # Pass 1: loop the mood track and trim this act's exact window.
        seg_raw = work_dir / f"bgm_seg_{i:02d}_raw.wav"
        raw_filters = [
            f"atrim=start={track_offset:.6f}:end={trim_end:.6f}",
            "asetpts=PTS-STARTPTS",
        ]
        r = _run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
            "-stream_loop", "-1", "-i", seg["track_path"],
            "-af", ",".join(raw_filters),
            "-t", f"{ext_dur:.6f}",
            "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", str(seg_raw),
        ], timeout=180)
        if r.returncode != 0 or not seg_raw.exists():
            raise RuntimeError(f"bgm segment trim failed ({seg['mood']}): {(r.stderr or '')[-300:]}")
        info_raw = probe_audio(seg_raw)
        if abs(float(info_raw.get("duration", 0.0)) - ext_dur) > 0.15:
            raise RuntimeError(f"bgm segment {i} trim duration {info_raw.get('duration')} != {ext_dur:.3f}")
        # Pass 2: normalize this exact act window to its per-mood LUFS target
        # (short acts cannot use the whole-track LUFS, intros may be much quieter).
        lufs_raw, peak_raw = measure_lufs_peak(seg_raw)
        if lufs_raw is None:
            gain_db = float(seg["target_lufs"]) - float(seg.get("track_lufs") or -16.0)
        else:
            gain_db = float(seg["target_lufs"]) - float(lufs_raw)
        if peak_raw is not None:
            gain_db = min(gain_db, -1.5 - float(peak_raw))
        gain_db = max(-36.0, min(18.0, gain_db))
        seg_gains.append(round(gain_db, 1))
        gain_lin = 10.0 ** (gain_db / 20.0)
        filters = [f"volume={gain_lin:.6f}"]
        if i == 0:
            filters.append("afade=t=in:st=0:d=0.5")
        if i == n - 1:
            fo = max(0.0, ext_dur - 1.2)
            filters.append(f"afade=t=out:st={fo:.3f}:d=1.2")
        seg_out = work_dir / f"bgm_seg_{i:02d}.wav"
        r = _run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
            "-i", str(seg_raw), "-af", ",".join(filters),
            "-t", f"{ext_dur:.6f}",
            "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", str(seg_out),
        ], timeout=180)
        try:
            seg_raw.unlink()
        except Exception:
            pass
        if r.returncode != 0 or not seg_out.exists():
            raise RuntimeError(f"bgm segment gain/fade failed ({seg['mood']}): {(r.stderr or '')[-300:]}")
        seg_paths.append(seg_out)
    bed = work_dir / "bgm_bed.wav"
    if n == 1:
        shutil.copyfile(seg_paths[0], bed)
    else:
        inputs = []
        for p in seg_paths:
            inputs += ["-i", str(p)]
        lines = []
        prev = "[0:a]"
        for i in range(1, n):
            outl = f"[cf{i}]"
            lines.append(f"{prev}[{i}:a]acrossfade=d={fade:.3f}:c1=tri:c2=tri{outl}")
            prev = outl
        filt = ";".join(lines)
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning", *inputs,
            "-filter_complex", filt, "-map", prev, "-t", f"{float(total_dur):.6f}",
            "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", str(bed),
        ]
        r = _run(cmd, timeout=120)
        if r.returncode != 0 or not bed.exists():
            raise RuntimeError(f"acrossfade bed failed: {(r.stderr or '')[-300:]}")
    info = probe_audio(bed)
    if abs(float(info.get("duration", 0.0)) - float(total_dur)) > 0.25:
        raise RuntimeError(f"BGM bed duration {info.get('duration')} != {total_dur}")
    bed_lufs = measure_lufs(bed)
    _log(f"BGM bed built: {len(playlist)} segment(s), {fade:.2f}s acrossfade, {info.get('duration', 0):.2f}s, "
         f"bed={bed_lufs} LUFS, moods={[p['mood'] for p in playlist]}", log_fn)
    _log(f"BGM per-act gains (dB): {seg_gains[:12]}{' …' if len(seg_gains) > 12 else ''}", log_fn)
    for p in seg_paths:
        try:
            p.unlink()
        except Exception:
            pass
    return bed


# ─────────────────────────────────────────────────────────────────────────────
# High-energy challenge style (synthesized, zero-cost, copyright-clean)
# A driving 134 BPM challenge pulse: four-on-floor kick, claps, tight hats,
# 16th-note synth bass, bright offbeat chord stabs, light riser/snare builds
# on twist cues and a brighter payoff drop after switch_at_pct. No ambient
# pads, no slow piano.
CHALLENGE_STYLE_PRESETS = {
    "high_energy_challenge": {
        "bpm": 134.0,
        "root_midi": 41,          # F2; i-VI-III-VII minor progression
        "energy": 1.0,
        "switch_at_pct": 0.62,    # payoff drop (same cue as the old mood switch)
        "tension_build_sec": 1.5,
        "tension_gain": 0.62,
    },
}


def _challenge_hz(midi_note) -> float:
    return 440.0 * (2.0 ** ((float(midi_note) - 69.0) / 12.0))


def _challenge_add(buf: np.ndarray, at_sec: float, sig: np.ndarray, sr: int,
                   gain: float = 1.0, pan: float = 0.0) -> None:
    if sig is None or len(sig) == 0 or gain <= 0.0:
        return
    i0 = int(round(max(0.0, float(at_sec)) * sr))
    if i0 >= len(buf):
        return
    i1 = min(len(buf), i0 + len(sig))
    n = i1 - i0
    if n <= 0:
        return
    theta = (max(-1.0, min(1.0, pan)) + 1.0) * math.pi / 4.0
    lg, rg = math.cos(theta), math.sin(theta)
    seg = sig[:n].astype(np.float32, copy=False) * np.float32(gain)
    buf[i0:i1, 0] += seg * np.float32(lg)
    buf[i0:i1, 1] += seg * np.float32(rg)


def _challenge_kick(sr: int) -> np.ndarray:
    n = int(0.30 * sr)
    t = np.arange(n, dtype=np.float64) / sr
    f = 50.0 + (160.0 - 50.0) * np.exp(-t * 40.0)
    phase = 2.0 * np.pi * np.cumsum(f) / sr
    body = np.sin(phase) * np.exp(-t / 0.095)
    knock = np.sin(2.0 * phase) * np.exp(-t / 0.030) * 0.28
    click = np.sin(2.0 * np.pi * 1500.0 * t) * np.exp(-t * 250.0) * 0.22
    sig = np.tanh((body + knock + click) * 1.55) * (1.0 - np.exp(-t * 1400.0))
    f = min(n, int(0.008 * sr))
    sig[-f:] *= np.linspace(1.0, 0.0, f)
    return sig.astype(np.float32)


def _challenge_clap(sr: int, decay: float = 0.055, seed: int = 11) -> np.ndarray:
    n = int(0.22 * sr)
    t = np.arange(n, dtype=np.float64) / sr
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(n).astype(np.float64)
    sm = np.convolve(noise, np.ones(4, dtype=np.float64) / 4.0, mode="same")
    hp = sm - np.convolve(sm, np.ones(20, dtype=np.float64) / 20.0, mode="same")
    env = np.exp(-t / decay)
    for off, d, g in ((0.006, 0.008, 0.55), (0.017, 0.009, 0.50), (0.027, 0.012, 0.40)):
        m = (t >= off)
        env = env + g * m * np.exp(-np.maximum(0.0, t - off) / d)
    tone = np.sin(2.0 * np.pi * 185.0 * t) * np.exp(-t * 46.0) * 0.28
    sig = np.tanh((hp * env * 1.55 + tone) * 1.15)
    f = min(n, int(0.006 * sr))
    sig[-f:] *= np.linspace(1.0, 0.0, f)
    pk = float(np.max(np.abs(sig))) or 1.0
    return (sig / pk).astype(np.float32)


def _challenge_hat(sr: int, decay: float = 0.018, dur: float = 0.075, seed: int = 21) -> np.ndarray:
    n = int(dur * sr)
    t = np.arange(n, dtype=np.float64) / sr
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(n)
    # Band-limit to ~2.5k-12k so hats stay crisp without harsh ultra-high hiss.
    k_hi = np.ones(5, dtype=np.float64) / 5.0
    k_lo = np.ones(20, dtype=np.float64) / 20.0
    smooth = np.convolve(noise, k_hi, mode="same")
    body = smooth - np.convolve(smooth, k_lo, mode="same")
    top = noise - smooth
    sig = (body + 0.12 * top) * np.exp(-t / decay)
    pk = float(np.max(np.abs(sig))) or 1.0
    sig = sig / pk
    f = min(n, int(0.004 * sr))
    sig[-f:] *= np.linspace(1.0, 0.0, f)
    return sig.astype(np.float32)


def _challenge_bass(freq: float, dur: float, sr: int) -> np.ndarray:
    n = max(1, int(dur * sr))
    t = np.arange(n, dtype=np.float64) / sr
    w = 2.0 * np.pi * freq * t
    # Audible phone-speaker harmonics + controlled sub (not a pure sine boom).
    sig = 0.38 * np.sin(w)
    for k in range(1, 9):
        sig += (0.48 / k) * np.sin(k * w + 0.13 * k)
    env = (1.0 - np.exp(-t * 1100.0)) * np.exp(-t * 13.0)
    out = np.tanh(sig * 1.05) * env
    f = min(n, int(0.006 * sr))
    out[-f:] *= np.linspace(1.0, 0.0, f)
    return out.astype(np.float32)


def _challenge_stab(freqs: list[float], dur: float, sr: int, bright: float = 1.0) -> np.ndarray:
    n = max(1, int(dur * sr))
    t = np.arange(n, dtype=np.float64) / sr
    sig = np.zeros(n, dtype=np.float64)
    for fi, f in enumerate(freqs):
        for k in range(1, 5):
            sig += (1.0 / (k ** (1.15 + 0.12 * max(0.0, 1.4 - bright)))) * \
                   np.sin(2.0 * np.pi * k * f * t + 0.37 * k + 0.5 * fi)
    env = (1.0 - np.exp(-t * 1300.0)) * np.exp(-t * (10.5 / max(0.5, bright)))
    sig = np.tanh(sig * 0.42) * env
    f = min(n, int(0.005 * sr))
    sig[-f:] *= np.linspace(1.0, 0.0, f)
    return sig.astype(np.float32)


def _challenge_tick(sr: int) -> np.ndarray:
    n = int(0.045 * sr)
    t = np.arange(n, dtype=np.float64) / sr
    sig = (np.sin(2.0 * np.pi * 1320.0 * t) + 0.4 * np.sin(2.0 * np.pi * 1980.0 * t)) * \
          np.exp(-t * 95.0) * (1.0 - np.exp(-t * 2500.0))
    sig[-min(n, int(0.003 * sr)):] *= np.linspace(1.0, 0.0, min(n, int(0.003 * sr)))
    return sig.astype(np.float32)


def _challenge_riser(dur: float, sr: int, seed: int = 31) -> np.ndarray:
    n = max(1, int(dur * sr))
    t = np.linspace(0.0, 1.0, n, dtype=np.float64)
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(n)
    hp = np.convolve(noise, np.ones(3, dtype=np.float64) / 3.0, mode="same")
    hp = hp - np.convolve(hp, np.ones(14, dtype=np.float64) / 14.0, mode="same")
    f = 185.0 * (2.0 ** (2.35 * t))
    phase = 2.0 * np.pi * np.cumsum(f) / sr
    tone = np.sin(phase) + 0.32 * np.sin(2.0 * phase)
    env = t ** 2.15
    sig = (0.52 * tone + 0.33 * hp) * env
    fade = min(n, int(0.008 * sr))
    sig[-fade:] *= np.linspace(1.0, 0.0, fade)
    pk = float(np.max(np.abs(sig))) or 1.0
    return (sig / pk).astype(np.float32)


def _challenge_impact(sr: int, seed: int = 41) -> np.ndarray:
    n = int(0.72 * sr)
    t = np.arange(n, dtype=np.float64) / sr
    f = 34.0 + 70.0 * np.exp(-t * 7.5)
    phase = 2.0 * np.pi * np.cumsum(f) / sr
    sub = np.sin(phase) * np.exp(-t * 5.2)
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(n)
    crash = np.diff(noise, prepend=0.0) * np.exp(-t * 10.5) * 0.3
    sig = np.tanh(sub * 1.25) + crash
    sig *= 1.0 - np.exp(-t * 900.0)
    pk = float(np.max(np.abs(sig))) or 1.0
    return (sig / pk).astype(np.float32)


def _challenge_tension_build(buf: np.ndarray, event_t: float, dur: float, gain: float,
                             sr: int, step: float, clap: np.ndarray, tick: np.ndarray,
                             seed: int = 31) -> None:
    """Light rhythmic/snare/noise riser that resolves into the twist or payoff."""
    start = max(0.0, float(event_t) - max(0.15, float(dur)))
    dur = float(event_t) - start
    if dur < 0.15:
        return
    riser = _challenge_riser(dur, sr, seed=seed)
    _challenge_add(buf, start, riser, sr, 0.50 * gain)
    rt = start
    k = 0
    while rt < event_t - 0.035:
        frac = max(0.0, min(1.0, (rt - start) / dur))
        spacing = step * (1.18 - 0.64 * frac)
        _challenge_add(buf, rt, tick, sr, (0.055 + 0.18 * frac) * gain,
                       pan=0.24 if k % 2 == 0 else -0.24)
        _challenge_add(buf, rt, clap, sr, (0.055 + 0.21 * frac) * gain, pan=0.0)
        rt += max(0.045, spacing)
        k += 1


def synthesize_challenge_bgm(total_dur: float, params: dict | None = None,
                             twist_times: list[float] | tuple[float, ...] = (),
                             sr: int = SR) -> np.ndarray:
    """Generate a royalty-free high-energy challenge BGM bed (stereo float32).

    `twist_times` receive light tension builds (riser + accelerating tick/snare
    roll) that resolve on the twist; `switch_at_pct` triggers the brighter
    payoff drop. Rhythmic drive never stops and no slow/ambient pad is used.
    """
    p = dict(CHALLENGE_STYLE_PRESETS["high_energy_challenge"])
    if params:
        p.update({k: v for k, v in params.items() if v is not None})
    total = max(0.5, float(total_dur))
    n = int(round(total * sr))
    buf = np.zeros((n, 2), dtype=np.float32)
    bpm = max(70.0, min(190.0, float(p.get("bpm") or 134.0)))
    root = int(p.get("root_midi") or 41)
    energy = max(0.4, min(1.6, float(p.get("energy") or 1.0)))
    tension_gain = max(0.0, min(1.5, float(p.get("tension_gain") or 0.62)))
    build_sec = max(0.4, min(3.0, float(p.get("tension_build_sec") or 1.5)))
    switch_pct = float(p.get("switch_at_pct") if p.get("switch_at_pct") is not None else 0.62)

    beat = 60.0 / bpm
    step = beat / 4.0
    # i - VI - III - VII (minor key); triads stay mid-register, bass roots low.
    progression = [
        ([root + 12, root + 15, root + 19], root),
        ([root + 8, root + 12, root + 15], root - 4),
        ([root + 15, root + 19, root + 22], root + 3),
        ([root + 10, root + 14, root + 17], root - 2),
    ]
    bass_pattern = {
        0: (0, 1.55), 2: (12, 1.0), 3: (0, 1.0), 4: (0, 1.45),
        6: (12, 1.0), 7: (0, 1.0), 8: (0, 1.55), 10: (12, 1.0),
        11: (0, 1.0), 12: (7, 1.3), 13: (0, 0.9), 14: (12, 1.0), 15: (7, 1.0),
    }
    lead_pattern = {0: 0, 3: 2, 6: 1, 8: 2, 10: 0, 12: 1, 14: 2}

    drop_at = total * switch_pct if 0.15 < switch_pct < 0.95 else None
    kick = _challenge_kick(sr)
    clap = _challenge_clap(sr)
    clap_roll = _challenge_clap(sr, decay=0.032, seed=17)
    hat_a = _challenge_hat(sr, decay=0.016, dur=0.06, seed=21)
    hat_b = _challenge_hat(sr, decay=0.020, dur=0.07, seed=23)
    open_hat = _challenge_hat(sr, decay=0.075, dur=0.20, seed=27)
    tick = _challenge_tick(sr)
    impact = _challenge_impact(sr)

    n_steps = int(math.ceil(total / step))
    for si in range(n_steps):
        t0 = si * step
        if t0 >= total:
            break
        bar_i = si // 16
        s = si % 16
        tones, bass_root = progression[bar_i % len(progression)]
        in_payoff = drop_at is not None and t0 >= drop_at - 1e-6

        if s in (0, 4, 8, 12):
            _challenge_add(buf, t0, kick, sr, 0.58 * energy)
        elif s == 14 and (in_payoff or bar_i % 2 == 1):
            _challenge_add(buf, t0, kick, sr, 0.26 * energy)

        if s in (4, 12):
            _challenge_add(buf, t0, clap, sr, 0.80 * energy, pan=0.06 if s == 4 else -0.06)
        if bar_i % 4 == 3 and s in (14, 15):
            _challenge_add(buf, t0, clap, sr, (0.28 if s == 14 else 0.42) * energy,
                           pan=-0.16 + 0.32 * (s - 14))

        if s % 2 == 0:
            _challenge_add(buf, t0, hat_a if (si // 2) % 2 == 0 else hat_b, sr,
                           (0.17 if s % 4 == 0 else 0.125) * energy,
                           pan=0.18 if s % 4 == 0 else -0.18)
        if in_payoff:
            _challenge_add(buf, t0, hat_a if si % 2 == 0 else hat_b, sr,
                           0.075 * energy, pan=0.23 if s % 2 == 0 else -0.23)
            if s in (2, 6, 10, 14):
                _challenge_add(buf, t0, open_hat, sr, 0.14 * energy, pan=0.12)
        elif s in (2, 6, 10, 14):
            _challenge_add(buf, t0, open_hat, sr, 0.10 * energy, pan=-0.12)

        if s in bass_pattern:
            off, dur_steps = bass_pattern[s]
            note = _challenge_bass(_challenge_hz(bass_root + off),
                                   dur_steps * step * 0.97, sr)
            _challenge_add(buf, t0, note, sr, 0.36 * energy)

        stab_steps = (1, 2, 5, 6, 9, 10, 13, 14) if in_payoff else (2, 6, 10, 14)
        if s in stab_steps:
            bright = 1.28 if in_payoff else 1.0
            stab = _challenge_stab([_challenge_hz(m + 12) for m in tones],
                                   0.22, sr, bright=bright)
            g = (0.78 if in_payoff else 0.68) * energy
            pan = 0.25 if s % 4 == 2 else -0.25
            _challenge_add(buf, t0, stab, sr, g, pan=pan)
            _challenge_add(buf, t0 + 2.0 * step, stab, sr, g * 0.26, pan=-pan)
        if in_payoff and s in lead_pattern:
            m = tones[lead_pattern[s] % len(tones)] + 24
            lead = _challenge_stab([_challenge_hz(m)], 0.24, sr, bright=1.38)
            _challenge_add(buf, t0, lead, sr, 0.42 * energy, pan=0.10)
            _challenge_add(buf, t0 + 3.0 * step, lead, sr, 0.16 * energy, pan=-0.30)

    # light tension/suspense builds into twists (never stops the rhythm)
    twists = sorted({round(float(x), 3) for x in (twist_times or [])
                     if 0.75 <= float(x) <= total - 0.25})
    for ti, ev_t in enumerate(twists):
        _challenge_tension_build(buf, ev_t, build_sec, tension_gain, sr, step,
                                 clap_roll, tick, seed=31 + 7 * ti)
        _challenge_add(buf, ev_t, impact, sr, 0.30 * tension_gain * energy)
    # payoff drop build + impact (skip duplicate if a twist lands on it)
    if drop_at is not None and 0.8 <= drop_at <= total - 0.3:
        if not any(abs(drop_at - x) < 0.6 for x in twists):
            d_dur = min(1.05, max(0.5, 2.2 * beat))
            _challenge_tension_build(buf, drop_at, d_dur, tension_gain * 0.9, sr, step,
                                     clap_roll, tick, seed=71)
        _challenge_add(buf, drop_at, impact, sr, 0.36 * energy)

    pk = float(np.max(np.abs(buf))) if len(buf) else 0.0
    if pk > 1e-6:
        buf *= np.float32(0.90 / pk)
    return buf


# ─────────────────────────────────────────────────────────────────────────────
# CLI
def _print_analysis(source_path: Path, episode_path: Path | None, scenes_path: Path | None,
                    with_source: bool, refetch_mood: str | None):
    timeline = json.loads(Path(source_path).read_text(encoding="utf-8"))
    scenes_map = load_scenes_map(scenes_path)
    chapters = load_chapters(episode_path) if episode_path else []
    episodes = {}
    if episode_path and Path(episode_path).exists():
        episodes = json.loads(Path(episode_path).read_text(encoding="utf-8"))
    segments = analyze_timeline(timeline, chapters=chapters, scenes_map=scenes_map)
    print(f"MUSIC BRAIN ANALYSIS: {len(timeline.get('beats', []))} timeline beats, "
          f"{timeline.get('duration')}s, {len(segments)} mood segment(s)")
    for seg in segments:
        print(f"  {seg['start']:7.1f}-{seg['end']:7.1f}s  {seg['mood']:<18s} conf={seg['confidence']:.2f}  "
              f"| {seg['title'] or '-'} | {seg['reason']}")
    if chapters:
        print("CHAPTER SUMMARY:")
        for c in chapters:
            cs, ce = float(c.get("start") or 0), float(c.get("end") or 0)
            # overlap moods by fraction of chapter time on timeline scale
            ep_dur = max(float(ch.get("end") or 0) for ch in chapters)
            scale = float(timeline.get("duration") or 0) / ep_dur if ep_dur else 1.0
            cs2, ce2 = cs * scale, ce * scale
            votes = {}
            for seg in segments:
                ov = max(0.0, min(seg["end"], ce2) - max(seg["start"], cs2))
                if ov > 0:
                    votes[seg["mood"]] = votes.get(seg["mood"], 0) + ov
            dom = max(votes, key=votes.get) if votes else "action_chase"
            print(f"  {c.get('title', '-'):<28s} {cs:6.1f}-{ce:6.1f}s  dominant={dom}  mix={votes}")
    if with_source:
        print("SOURCING TRACKS + PLAYLIST:")
        playlist = build_playlist(timeline, auto_source=True, ensure_all=True,
                                  refetch_mood=refetch_mood, chapters=chapters, scenes_map=scenes_map,
                                  log_fn=lambda m: print(f"[music_brain] {m}", flush=True))
        print(f"PLAN_JSON={json.dumps([{k: p[k] for k in ('start','end','mood','track_path','track_title','track_lufs','target_lufs')} for p in playlist], ensure_ascii=False)}")


def main():
    ap = argparse.ArgumentParser(description="Human-psychology Music Brain (mood timeline + yt-dlp sourcing + crossfade plan)")
    ap.add_argument("--analyze", action="store_true", help="analyze film/timeline.json and print mood acts")
    ap.add_argument("--timeline", default=str(BASE / "film" / "timeline.json"), help="timeline json path")
    ap.add_argument("--episode", default=str(OUT_DIR / "episode.json"), help="episode json path (chapters)")
    ap.add_argument("--scenes", default=str(OUT_DIR / "scenes.json"), help="scenes json path (narration)")
    ap.add_argument("--source", action="store_true", help="with --analyze, also source missing tracks and print playlist")
    ap.add_argument("--prepare-all", action="store_true", help="ensure cached yt-dlp tracks for all 5 moods")
    ap.add_argument("--refetch", choices=MOODS, default=None, help="force re-source one mood folder")
    ap.add_argument("--json", action="store_true", help="print manifest/cache summary as JSON")
    args = ap.parse_args()
    if args.prepare_all:
        tracks = ensure_all_moods(auto_source=True, refetch_mood=args.refetch)
        print(f"CACHE_MB={cache_total_mb():.2f}")
        for m in MOODS:
            t = tracks[m]
            print(f"  {m:<18s} {Path(t['path']).name:<20s} {t['duration']:6.1f}s {t['size_mb']:5.1f}MB "
                  f"{t['lufs']:6.1f} LUFS | {t['title'][:70]} | license={t['license']}")
        if args.json:
            print(json.dumps(load_manifest(), ensure_ascii=False, indent=2))
        return
    # default / --analyze
    _print_analysis(Path(args.timeline), Path(args.episode), Path(args.scenes), args.source, args.refetch)
    if args.json:
        print(json.dumps(load_manifest(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
