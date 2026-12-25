#!/usr/bin/env python3
"""MrBeast-style full-episode cartoon pipeline — NATIVE 1280x720@30fps HD FFmpeg motion.

Cloud 8.5-minute episodes are split into 4-5 chapters (~1.5-2 min each). Every
beat is drawn as a crisp native 1280x720 cartoon keyframe with Pillow (no
headless Chromium / video.mjs), then animated with native FFmpeg motion-comic
effects: smooth zoompan, impact shake on intense beats, quick flash/whip cuts,
bold burned-in ASS captions, SFX and sidechain auto-ducked music. Each chapter
is encoded at native 1280x720 @ 30fps with H.264 -preset veryfast + AAC (-14
LUFS), validated with ffprobe, cleaned up, and finally stitched losslessly
with FFmpeg concat (-c copy) into output/final_episode.mp4.

Per chunk:
  1. edge-tts narration (en-US voice, cached globally, tempo-fit to each slot)
  2. Music Brain BGM bed (mood acts, 1.5s acrossfade, per-mood LUFS) + voice +
     SFX with FFmpeg sidechain ducking -> mix.wav
  3. Native 1280x720 Pillow keyframe stills per beat (cards + comic panels),
     generated with bounded cloud workers (max 2 for RAM safety)
  4. FFmpeg zoompan/impact-shake/flash motion + ASS captions + mix -> chunk mp4
     at native 1280x720 @ 30fps (-preset veryfast)
  5. delete chunk intermediates, keyframe JPGs and temp WAVs
After all chunks: lossless concat -> output/final_episode.mp4.

Usage:
  python3 scripts/generate_mrbeast_mission.py --minutes 8.5 # build script + thumbnail + metadata
  python3 scripts/render_cartoon.py                           # full chunked render + resume
  python3 scripts/render_cartoon.py --force                   # re-render every chunk
  python3 scripts/render_cartoon.py --assemble-only           # just stitch existing chunks
  python3 scripts/render_cartoon.py --limit 6 --max-chunk-beats 3   # non-destructive smoke test
  python3 scripts/render_cartoon.py --quality-test             # 20s calm quality preview + Music Brain BGM
  python3 scripts/music_brain.py --analyze                     # chapter/act mood report
  python3 scripts/music_brain.py --prepare-all                 # cache all 5 mood tracks (yt-dlp, <=80MB)
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import uniform_filter1d

import edge_tts

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE.parents[1]
if str(BASE / "scripts") not in sys.path:
    sys.path.insert(0, str(BASE / "scripts"))
import music_brain as mb
SHOTCRAFT = BASE.parent / "video-shotcraft"
OUT = BASE / "output"
FONT_DIR = BASE / "assets" / "fonts"
SFX_DIR = SHOTCRAFT / "template" / "public" / "audio"
def pick_bgm() -> Path:
    """Prefer a clean royalty-free bed from assets/bgm/, then shotcraft's library."""
    local = sorted((BASE / "assets" / "bgm").glob("*.mp3")) if (BASE / "assets" / "bgm").exists() else []
    if local:
        return local[0]
    for name in ("bgm-tech-house.mp3", "house-vibez.mp3"):
        p = SHOTCRAFT / "assets" / "audio" / "bgm" / name
        if p.exists():
            return p
    return SHOTCRAFT / "assets" / "audio" / "bgm" / "bgm-tech-house.mp3"


BGM_FILE = pick_bgm()

SR = 48000
FPS = 30
W, H = 1280, 720          # native HD output / keyframe size (no upscaling)
WORKER_CAP = 2            # safe parallel worker cap in cloud runners
FONT_PATH = FONT_DIR / "LilitaOne-Regular.ttf"
VOICE = "en-US-GuyNeural"  # locked high-energy American English TTS
BASE_RATE = "+2%"          # calm natural storytelling pace (was +26%)
HIGH_RATE = "+2%"          # no rushed fallback voice
PAUSE_BETWEEN = 0.30       # breathing room after every beat/sentence
LEAD_CANVAS = 0.08
LEAD_CARD = 0.06
BGM_BED_GAIN = 0.085       # clean BGM sits well under the voice; sidechain ducks it further
QUALITY_TEST_BEATS = (6, 19, 54, 25)

CARD_FRAMES = 60       # 2.0s
CANVAS_FRAMES = 90     # 3.0s
CARD_DUR = 2.0
CANVAS_DUR = 3.0
FONT_ASS = "Lilita One"

CHUNK_CRF = "18"
CHUNK_PRESET = "veryfast"
AUDIO_BITRATE = "192k"

# Explicit hard timeouts (seconds) so no FFmpeg/TTS/yt-dlp call can hang forever.
FFPROBE_TIMEOUT = 90
AUDIO_TIMEOUT = 180
MIX_TIMEOUT = 420
MOTION_TIMEOUT = int(os.environ.get("RENDER_CANVAS_TIMEOUT_SEC", "900"))
ENCODE_TIMEOUT = 900
CONCAT_TIMEOUT = 300
TTS_TIMEOUT = 45
RENDER_START = time.time()


def stage_log(name: str, msg: str = "") -> None:
    el = (time.time() - RENDER_START) / 60.0
    log(f"[STAGE {name} +{el:.1f}m] {msg}".rstrip())


def run_checked(cmd, label: str, timeout: float, cwd=None, env=None, stdout=None, stderr=None):
    """Run subprocess in its own process group with a hard wall-clock timeout."""
    t0 = time.time()
    cmd_preview = " ".join(str(c) for c in cmd)
    if len(cmd_preview) > 420:
        cmd_preview = cmd_preview[:417] + "..."
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=env, stdout=stdout, stderr=stderr, start_new_session=True,
    )
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            proc.wait(timeout=15)
        except Exception:
            pass
        raise RuntimeError(
            f"{label} TIMED OUT after {timeout}s (killed process group; cmd={cmd_preview})"
        )
    if rc != 0:
        raise RuntimeError(f"{label} failed with code {rc} (cmd={cmd_preview})")
    log(f"{label} finished in {time.time() - t0:.1f}s")
    return rc


# ─────────────────────────────────────────────────────────────────────────────
# small shell helpers
def log(msg: str) -> None:
    print(f"[mrbeast] {msg}", flush=True)


def probe_duration(path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=True, timeout=FFPROBE_TIMEOUT,
    )
    return float(r.stdout.strip())


def probe_frames(path) -> int:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
         "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=True, timeout=FFPROBE_TIMEOUT,
    )
    return int(r.stdout.strip().split(",")[0])


def human_mb(path: Path) -> float:
    try:
        return path.stat().st_size / 1e6
    except Exception:
        return 0.0


# ─────────────────────────────────────────────────────────────────────────────
# 1. narration
def clean_tts_text(text: str) -> str:
    """Keep natural sentence punctuation so the calm narration breathes properly."""
    t = text.replace("—", ", ").replace("–", ", ")
    t = re.sub(r"\.{2,}", ", ", t)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r",\s*,+", ", ", t)
    t = re.sub(r",\s*([.!?])", r"\1", t)
    t = re.sub(r",\s*$", "", t)
    return t.strip()


def beat_lead(b) -> float:
    return LEAD_CARD if b.get("kind") == "card" else LEAD_CANVAS


def make_tts_path(tts_cache: Path, text: str, rate: str) -> Path:
    key = hashlib.sha1(f"{VOICE}|{rate}|{text}".encode("utf-8")).hexdigest()[:16]
    return tts_cache / f"tts_{key}.mp3"


async def synth_jobs(jobs, tts_cache: Path, concurrency=4):
    sem = asyncio.Semaphore(concurrency)
    tts_cache.mkdir(parents=True, exist_ok=True)

    async def one(job):
        text, rate, path = job[0], job[1], job[2]
        label = job[3] if len(job) > 3 else f"text={text[:36]!r}"
        if path.exists() and path.stat().st_size > 2500:
            return
        async with sem:
            if path.exists() and path.stat().st_size > 2500:
                return
            last = None
            for attempt in range(4):
                try:
                    tmp = path.with_suffix(f".part{attempt}.mp3")
                    await asyncio.wait_for(
                        edge_tts.Communicate(text, VOICE, rate=rate, pitch="+0Hz").save(str(tmp)),
                        timeout=TTS_TIMEOUT,
                    )
                    if tmp.stat().st_size < 1200:
                        raise RuntimeError("edge-tts returned an empty clip")
                    os.replace(tmp, path)
                    return
                except Exception as e:  # network hiccup -> retry
                    last = e
                    if attempt < 3:
                        await asyncio.sleep(1.2 * (attempt + 1))
            raise RuntimeError(f"edge-tts failed for {label}: {type(last).__name__}: {last}")

    await asyncio.gather(*(one(j) for j in jobs))


def decode_audio(path: Path, sr=SR, ac=2) -> np.ndarray:
    try:
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", str(ac), "-ar", str(sr), "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=AUDIO_TIMEOUT,
        )
    except subprocess.CalledProcessError as e:
        tail = (e.stderr or b"").decode("utf-8", errors="replace").strip()[-300:]
        raise RuntimeError(f"ffmpeg audio decode failed for {path}: {tail}") from e
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"ffmpeg audio decode timed out after {AUDIO_TIMEOUT}s for {path}") from e
    return np.frombuffer(r.stdout, dtype=np.float32).reshape(-1, ac).copy()


def trim_silence(x: np.ndarray, threshold=0.006, pad_head=0.035, pad_tail=0.065) -> np.ndarray:
    if len(x) == 0:
        return x
    env = np.max(np.abs(x), axis=1)
    idx = np.where(env > threshold)[0]
    if len(idx) == 0:
        return x
    a = max(0, int(idx[0] - pad_head * SR))
    b = min(len(x), int(idx[-1] + pad_tail * SR))
    return x[a:b].copy()


def atempo(x: np.ndarray, factor: float) -> np.ndarray:
    factor = float(max(0.5, min(3.0, factor)))
    if abs(factor - 1.0) < 0.004:
        return x
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", str(x.shape[1]), "-i", "pipe:0",
         "-filter:a", f"atempo={factor:.5f}", "-f", "f32le", "-ar", str(SR), "-ac", str(x.shape[1]), "pipe:1"],
        input=x.astype(np.float32).tobytes(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
        timeout=AUDIO_TIMEOUT,
    )
    return np.frombuffer(r.stdout, dtype=np.float32).reshape(-1, x.shape[1]).copy()


def fit_clip(raw: np.ndarray, slot_dur: float, lead: float = LEAD_CANVAS):
    """Trim silence, reserve a 0.3s breathing pause, then fit the slot if needed."""
    x = trim_silence(decode_audio(raw))
    max_dur = max(0.5, slot_dur - lead - PAUSE_BETWEEN)
    factor = 1.0
    dur = len(x) / SR
    if dur > max_dur:
        factor = dur / max_dur * 1.006
        x = atempo(x, factor)
        x = trim_silence(x)
        dur = len(x) / SR
        if dur > max_dur + 0.008:
            extra = dur / max_dur * 1.004
            x = atempo(x, extra)
            x = trim_silence(x)
            factor *= extra
    rms = float(np.sqrt(np.mean(x.astype(np.float64) ** 2)) + 1e-9)
    peak = float(np.max(np.abs(x)) + 1e-9)
    gain = min(0.175 / rms, 4.5, 0.93 / peak)
    x = (x * gain).astype(np.float32)
    fn = int(0.010 * SR)
    if len(x) > fn * 2:
        x[:fn] *= np.linspace(0, 1, fn, dtype=np.float32)[:, None]
        x[-fn:] *= np.linspace(1, 0, fn, dtype=np.float32)[:, None]
    return x, factor


def prepare_narration(beats, tts_cache: Path):
    log(f"narration: {len(beats)} beats, voice {VOICE}, base rate {BASE_RATE}")
    jobs = []
    for b in beats:
        tts = clean_tts_text(b["narration"])
        b["_tts"] = tts
        jobs.append((tts, BASE_RATE, make_tts_path(tts_cache, tts, BASE_RATE), f"beat {b['id']:03d}"))
    try:
        asyncio.run(synth_jobs(jobs, tts_cache))
    except Exception as e:
        ids = ", ".join(str(b["id"]) for b in beats)
        raise RuntimeError(f"TTS synthesis failed for chunk beats [{ids}]: {type(e).__name__}: {e}") from e

    clips = {}
    overflow = []
    for b in beats:
        bid = b["id"]
        raw = make_tts_path(tts_cache, b["_tts"], BASE_RATE)
        try:
            if not raw.exists() or raw.stat().st_size <= 2500:
                raise RuntimeError(f"missing/short TTS clip {raw}")
            x, factor = fit_clip(raw, b["dur"], beat_lead(b))
        except Exception as e:
            raise RuntimeError(
                f"beat {bid:03d} ({b.get('kind', 'canvas')}) narration fit failed "
                f"clip={raw.name}: {type(e).__name__}: {e} | text={b['narration'][:90]!r}"
            ) from e
        clips[bid] = (x, factor, BASE_RATE)
        if factor > 1.40:
            overflow.append(bid)

    if overflow:
        log(f"re-synthesising {len(overflow)} fast beats at {HIGH_RATE}")
        hijobs = []
        by_id = {b["id"]: b for b in beats}
        for bid in overflow:
            b = by_id[bid]
            hijobs.append((b["_tts"], HIGH_RATE, make_tts_path(tts_cache, b["_tts"], HIGH_RATE),
                           f"beat {bid:03d} (high-rate retry)"))
        try:
            asyncio.run(synth_jobs(hijobs, tts_cache))
        except Exception as e:
            raise RuntimeError(f"high-rate TTS synthesis failed for beats {overflow}: {e}") from e
        for bid in overflow:
            b = by_id[bid]
            hi_raw = make_tts_path(tts_cache, b["_tts"], HIGH_RATE)
            try:
                xh, fh = fit_clip(hi_raw, b["dur"], beat_lead(b))
            except Exception as e:
                raise RuntimeError(
                    f"beat {bid:03d} high-rate narration fit failed clip={hi_raw.name}: "
                    f"{type(e).__name__}: {e}"
                ) from e
            if fh < clips[bid][1] - 0.05:
                clips[bid] = (xh, fh, HIGH_RATE)

    max_factor = 1.0
    for b in beats:
        x, factor, rate = clips[b["id"]]
        max_factor = max(max_factor, factor)
        b["_voice_start"] = round(b["start"] + beat_lead(b), 5)
        b["_voice_dur"] = round(len(x) / SR, 5)
        log(f"  beat {b['id']:03d} {b['kind']:6s} {b['dur']:.1f}s words={len(b['narration'].split()):2d} "
            f"voice={len(x)/SR:.2f}s atempo={factor:.2f} {rate} "
            f"pause={max(0.0, b['dur'] - beat_lead(b) - len(x)/SR):.2f}s | {b['narration'][:52]}")
    log(f"narration ready (max atempo {max_factor:.2f})")
    return clips


# ─────────────────────────────────────────────────────────────────────────────
# 2. audio mix (per chunk)
SFX_CAPS = {
    "click-camera": 0.35, "impact-cine": 1.7, "pop": 0.46, "riser-cine": 1.4,
    "sparkle": 1.8, "swoosh-quick": 0.55, "transition-snap": 0.56,
    "transition-soft": 0.85, "whoosh-big": 0.95, "whoosh-fast": 0.7,
}


def load_sfx(name: str) -> np.ndarray:
    path = SFX_DIR / f"{name}.mp3"
    try:
        x = decode_audio(path)
    except Exception as e:
        raise RuntimeError(f"SFX load failed for '{name}' at {path}: {type(e).__name__}: {e}") from e
    x = trim_silence(x, threshold=0.003, pad_head=0.004, pad_tail=0.02)
    cap = int(SFX_CAPS.get(name, 1.0) * SR)
    if len(x) > cap:
        x = x[:cap].copy()
        fn = int(0.16 * SR)
        x[-fn:] *= np.linspace(1, 0, fn, dtype=np.float32)[:, None]
    peak = float(np.max(np.abs(x)) + 1e-9)
    x = (x / peak).astype(np.float32)
    fn = int(0.004 * SR)
    if len(x) > fn * 2:
        x[:fn] *= np.linspace(0, 1, fn, dtype=np.float32)[:, None]
    return x


def build_mix(beats, clips, total_dur, work_dir: Path, calm: bool = False,
              bgm_bed: Path | None = None, bgm_gain: float = BGM_BED_GAIN):
    """Voice + Music Brain BGM bed (FFmpeg sidechain ducking) + SFX -> loudnorm -14 LUFS mix.wav.

    bgm_bed: crossfaded, mood-normalized WAV bed from music_brain.build_bgm_bed().
             When omitted, falls back to looping the legacy single BGM_FILE.
    """
    if bgm_bed is not None:
        log(f"mixing audio: Music Brain BGM bed {Path(bgm_bed).name} (gain {bgm_gain:.2f}), "
            f"FFmpeg sidechain ducking …")
        bgm_path, bgm_loop = str(bgm_bed), False
    else:
        log(f"mixing audio: clean BGM {BGM_FILE.name} (bed gain {bgm_gain}), FFmpeg sidechain ducking …")
        bgm_path, bgm_loop = str(BGM_FILE), True
    N = int(round(total_dur * SR))
    voice = np.zeros((N, 2), dtype=np.float32)
    for b in beats:
        bid = b.get("id", "?")
        try:
            x, _, _ = clips[bid]
            i0 = int(round((b["start"] + beat_lead(b)) * SR))
            i1 = min(N, i0 + len(x))
            if i1 > i0:
                voice[i0:i1] += x[: i1 - i0]
        except Exception as e:
            raise RuntimeError(f"audio mix beat {bid} ({b.get('kind', 'canvas')}) voice placement failed: "
                               f"{type(e).__name__}: {e}") from e

    # ── subtle SFX layer (written separately; mixed after sidechain ducking)
    sfx_buf = np.zeros((N, 2), dtype=np.float32)
    cache = {}

    def get(name):
        if name not in cache:
            cache[name] = load_sfx(name)
        return cache[name]

    def add(name, at, gain):
        x = get(name)
        if calm:
            gain *= 0.55 if name in ("impact-cine", "riser-cine") else 0.65
        i0 = int(round(at * SR))
        if i0 < 0:
            i0 = 0
        i1 = min(N, i0 + len(x))
        if i1 > i0:
            sfx_buf[i0:i1] += x[: i1 - i0] * np.float32(gain)

    card_map = {
        "cash-slam": [("impact-cine", 0.0, 0.58), ("sparkle", 0.03, 0.20)],
        "vs-split": [("whoosh-big", 0.0, 0.42), ("transition-snap", 0.02, 0.28)],
        "number-roll": [("transition-snap", 0.0, 0.30), ("click-camera", 0.08, 0.22)],
        "comic-burst": [("impact-cine", 0.0, 0.38), ("pop", 0.02, 0.34)],
        "warning": [("impact-cine", 0.0, 0.44), ("transition-snap", 0.05, 0.22)],
        "cta": [("whoosh-big", 0.0, 0.34), ("pop", 0.03, 0.26)],
        "scoreboard": [("impact-cine", 0.0, 0.42), ("pop", 0.04, 0.26), ("sparkle", 0.10, 0.14)],
        "cash-counter": [("transition-snap", 0.0, 0.26), ("sparkle", 0.05, 0.22), ("click-camera", 0.20, 0.14), ("impact-cine", 0.82, 0.36)],
    }
    for b in beats:
        bid = b.get("id", "?")
        try:
            s = b["start"]
            if b["kind"] == "card":
                ctype = (b.get("card") or {}).get("type", "cash-slam")
                for nm, off, g in card_map.get(ctype, card_map["cash-slam"]):
                    add(nm, s + off, g)
            else:
                vis = b.get("visual", "miniature")
                if calm:
                    # gentle, non-jarring accent only
                    add("sparkle" if re.search(r"\$|CASH|MONEY|PRIZE", f"{b.get('callout', '')} {b['narration']}".upper()) else "swoosh-quick", s + 0.02, 0.10)
                    continue
                if vis == "miniature":
                    add("swoosh-quick", s, 0.20)
                elif vis == "neon":
                    add("whoosh-fast", s, 0.16)
                else:
                    add("transition-snap", s, 0.18)
                if vis == "comic":
                    add("transition-snap", s + 1.5, 0.16)
                elif vis == "neon":
                    add("pop", s + 1.5, 0.14)
                else:
                    add("swoosh-quick", s + 1.5, 0.14)
                txt = f"{b.get('callout', '')} {b['narration']}".upper()
                if re.search(r"WARNING|FAKE|GOTCHA|PLOT TWIST|TRAP|HAYWIRE", txt):
                    add("riser-cine", s + 0.02, 0.17)
                if re.search(r"\$|CASH|MONEY|PRIZE|GOLDEN", txt):
                    add("sparkle", s + 0.04, 0.15)
                if re.search(r"ROBOT|BEEP|OVERLOAD|TIMER|BUZZER", txt):
                    add("click-camera", s + 0.06, 0.15)
            if (b.get("sfx") or "") == "sparkle":
                add("sparkle", s + 0.03 if b["kind"] == "canvas" else s + 0.2, 0.18 if b["kind"] == "card" else 0.14)
        except Exception as e:
            raise RuntimeError(f"audio mix beat {bid} ({b.get('kind', 'canvas')}) SFX failed: "
                               f"{type(e).__name__}: {e}") from e

    voice_wav = work_dir / "voice.wav"
    sfx_wav = work_dir / "sfx.wav"
    sf.write(str(voice_wav), voice, SR, subtype="FLOAT")
    sf.write(str(sfx_wav), sfx_buf, SR, subtype="FLOAT")
    del voice, sfx_buf, cache  # keep peak RAM tight

    dur = float(total_dur)
    fade_out_start = max(0.0, dur - 1.2)
    lines = [
        "[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,asplit=2[sc][vraw]",
        f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
        f"atrim=0:{dur:.6f},asetpts=N/SR/TB,volume={bgm_gain:.4f},"
        f"afade=t=in:st=0:d={0.06 if bgm_bed is not None else 0.6},afade=t=out:st={fade_out_start:.3f}:d=1.2[bgmpre]",
        "[2:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[sfx]",
        "[vraw][sfx]amix=inputs=2:duration=first:normalize=0[vox]",
        "[bgmpre][sc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=500[duckbgm]",
        "[vox][duckbgm]amix=inputs=2:duration=first:normalize=0,"
        "loudnorm=I=-14:TP=-1.5:LRA=7,aresample=48000[aout]",
    ]
    filt = ";\n".join(lines)
    (work_dir / "mix_filter.txt").write_text(filt, encoding="utf-8")
    mix_wav = work_dir / "mix.wav"
    bgm_input = ["-stream_loop", "-1"] if bgm_loop else []
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
        "-i", voice_wav.name,
        *bgm_input, "-i", bgm_path,
        "-i", sfx_wav.name,
        "-filter_complex", filt,
        "-map", "[aout]", "-t", f"{dur:.6f}",
        "-c:a", "pcm_s16le", "-ar", str(SR), "-ac", "2", mix_wav.name,
    ]
    run_checked(cmd, "ffmpeg sidechain mix", MIX_TIMEOUT, cwd=str(work_dir))
    for tmp in (voice_wav, sfx_wav):
        try:
            tmp.unlink()
        except Exception:
            pass
    log(f"mix ready: {mix_wav.name} ({human_mb(mix_wav):.1f} MB) | sidechain threshold=0.03 ratio=8 attack=20 release=500 | loudnorm -14 LUFS")
    return mix_wav


# ─────────────────────────────────────────────────────────────────────────────
# 3. NATIVE 1280x720 cartoon keyframe artwork (fast Pillow, no Chromium)
INK = (8, 9, 13)
WHITE = (255, 255, 255)
SKIN = (242, 178, 127)
SKIN_D = (212, 138, 91)
HAIR = (74, 44, 26)
BEARD = (52, 32, 19)
BLUE = (28, 125, 255)
BLUE_D = (11, 67, 201)
PALETTE_ORDER = ["gold", "green", "neon", "red", "cyan", "blue", "yellow"]
PALETTES = {
    "gold": {"top": (20, 13, 3), "bottom": (118, 68, 0), "accent": (255, 214, 0), "accent2": (255, 120, 24)},
    "green": {"top": (3, 24, 15), "bottom": (0, 98, 55), "accent": (0, 240, 140), "accent2": (185, 255, 0)},
    "neon": {"top": (18, 4, 42), "bottom": (78, 0, 128), "accent": (0, 240, 255), "accent2": (255, 60, 220)},
    "red": {"top": (34, 4, 4), "bottom": (132, 12, 12), "accent": (255, 86, 62), "accent2": (255, 224, 0)},
    "cyan": {"top": (3, 26, 38), "bottom": (0, 102, 138), "accent": (88, 242, 255), "accent2": (255, 240, 0)},
    "blue": {"top": (4, 12, 44), "bottom": (20, 70, 172), "accent": (96, 172, 255), "accent2": (255, 232, 0)},
    "yellow": {"top": (36, 26, 0), "bottom": (148, 108, 0), "accent": (255, 236, 0), "accent2": (255, 255, 255)},
}
CARD_PALETTES = {
    "cash-counter": "green", "scoreboard": "blue", "warning": "red",
    "comic-burst": "red", "cash-slam": "gold", "number-roll": "neon",
    "vs-split": "blue", "cta": "cyan",
}


def _font(size: int):
    return ImageFont.truetype(str(FONT_PATH), max(8, int(size)))


def _mix(a, b, t: float):
    t = max(0.0, min(1.0, float(t)))
    return tuple(int(round(a[i] * (1.0 - t) + b[i] * t)) for i in range(3))


def _vgrad(w: int, h: int, top, bottom):
    grad = Image.new("RGB", (1, h))
    px = grad.load()
    for y in range(h):
        k = y / max(1, h - 1)
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * k) for i in range(3))
    return grad.resize((w, h))


def _fit_lines(draw, text, max_w, max_size, min_size=22, max_lines=2):
    words = str(text or "").upper().split()
    if not words:
        return [], _font(min_size)
    size = int(max_size)
    while size >= min_size:
        fnt = _font(size)
        lines, cur = [], ""
        for word in words:
            trial = (cur + " " + word).strip()
            if draw.textlength(trial, font=fnt) <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
        if len(lines) <= max_lines and all(draw.textlength(l, font=fnt) <= max_w for l in lines):
            return lines, fnt
        size -= 2
    fnt = _font(min_size)
    return [" ".join(words)[:44]], fnt


def _draw_lines(draw, lines, fnt, cx, cy, fill=WHITE, stroke_w=6):
    lh = fnt.size * 1.02
    y = cy - lh * len(lines) / 2.0
    for line in lines:
        draw.text((cx, y + lh / 2.0), line, font=fnt, fill=fill,
                  stroke_width=max(1, int(stroke_w)), stroke_fill=INK, anchor="mm")
        y += lh


def _starburst(draw, cx, cy, r_out, r_in, points, fill, outline=INK, width=8, rot=0.0, squash=0.74):
    pts = []
    for i in range(points * 2):
        ang = rot + i * math.pi / points
        r = r_out if i % 2 == 0 else r_in
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r * squash))
    draw.polygon(pts, fill=fill, outline=outline, width=width)


def _draw_scene(draw, scene: str, pal: dict, seed: int):
    a1, a2, bot = pal["accent"], pal["accent2"], pal["bottom"]
    if scene in ("stadium", "arena", "dome"):
        for x0 in (120, 420, 860, 1160):
            draw.polygon([(x0, 0), (x0 - 90, 430), (x0 + 90, 430)], fill=_mix(bot, a1, 0.16))
        for row, y in enumerate((248, 284, 320, 356)):
            for x in range(16 + (row % 2) * 34, W, 68):
                col = a1 if (x // 68 + row) % 2 else WHITE
                draw.ellipse([x - 8, y - 8, x + 8, y + 8], fill=_mix(bot, col, 0.32))
        draw.ellipse([-160, 430, W + 160, 1020], fill=_mix(bot, a1, 0.22), outline=a1, width=6)
        draw.ellipse([260, 500, 1020, 900], outline=_mix(bot, WHITE, 0.45), width=4)
        if scene == "dome":
            for r in (170, 260, 350):
                draw.arc([640 - r, 360 - r, 640 + r, 360 + r], 180, 360, fill=a2, width=5)
            for x in range(300, 1000, 100):
                draw.line([(x, 360 - max(0, 1 - abs(x - 640) / 400.0) * 200), (x, 420)], fill=a2, width=3)
    elif scene == "track":
        draw.rectangle([0, 380, W, H], fill=_mix(bot, a1, 0.16))
        for k in range(1, 7):
            y = min(H - 4, 380 + int(k * k * 8.6))
            draw.line([(0, y), (W, y)], fill=_mix(bot, WHITE, 0.3), width=4)
        for k in range(-4, 5):
            draw.line([(640 + k * 34, 380), (640 + k * 240, H)], fill=a1, width=5)
    elif scene == "ring":
        for r in (190, 235, 280):
            draw.ellipse([640 - r, 430 - r // 2, 640 + r, 430 + r // 2],
                         outline=a1 if r != 235 else a2, width=8)
        for x in (360, 920):
            draw.rectangle([x - 10, 300, x + 10, 560], fill=INK, outline=a1, width=4)
    elif scene == "maze":
        for k in range(9):
            x = 80 + (k * 137 + seed * 29) % 940
            y = 220 + (k * 83 + seed * 17) % 260
            w = 90 + (k * 47) % 180
            h = 40 + (k * 31) % 80
            draw.rectangle([x, y, x + w, y + h], fill=_mix(bot, a1, 0.32), outline=a1, width=5)
    elif scene == "vault":
        cx, cy, r = 640, 390, 230
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_mix(bot, a1, 0.28), outline=WHITE, width=10)
        draw.ellipse([cx - r + 50, cy - r + 50, cx + r - 50, cy + r - 50], outline=a2, width=8)
        for k in range(8):
            ang = k * math.tau / 8
            draw.line([(cx + math.cos(ang) * 60, cy + math.sin(ang) * 60),
                       (cx + math.cos(ang) * (r - 70), cy + math.sin(ang) * (r - 70))], fill=WHITE, width=8)
        draw.ellipse([cx - 58, cy - 58, cx + 58, cy + 58], fill=a1, outline=INK, width=8)
    elif scene == "lasers":
        for k in range(8):
            x = 60 + k * 160
            draw.line([(x, 150), (x + 260, 560)], fill=(255, 55, 55), width=9)
            draw.line([(x + 240, 150), (x - 20, 560)], fill=a1, width=5)
        for x, y in ((420, 240), (760, 380), (1040, 260)):
            draw.ellipse([x - 22, y - 22, x + 22, y + 22], fill=a2, outline=INK, width=5)
    elif scene == "balance":
        draw.line([(150, 560), (1130, 380)], fill=WHITE, width=24)
        draw.line([(150, 560), (1130, 380)], fill=a2, width=10)
        for cx in (260, 520, 880, 1050):
            draw.ellipse([cx - 70, 110, cx + 70, 190], fill=_mix(bot, WHITE, 0.55))
            draw.ellipse([cx - 40, 88, cx + 50, 168], fill=_mix(bot, WHITE, 0.65))
    elif scene == "hoops":
        draw.rounded_rectangle([520, 170, 760, 390], radius=12, fill=_mix(bot, WHITE, 0.75), outline=INK, width=8)
        draw.rectangle([600, 230, 680, 320], outline=(255, 80, 60), width=8)
        draw.ellipse([580, 375, 700, 405], outline=(255, 90, 50), width=10)
        for x in range(595, 691, 14):
            draw.line([(x, 400), (640 + (x - 640) // 3, 490)], fill=WHITE, width=4)
        draw.ellipse([900, 250, 1040, 390], fill=a2, outline=INK, width=8)
        draw.arc([900, 250, 1040, 390], 20, 160, fill=INK, width=5)
        draw.line([(900, 320), (1040, 320)], fill=INK, width=5)
    elif scene == "timer":
        cx, cy, r = 640, 370, 220
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_mix(bot, WHITE, 0.12), outline=a1, width=14)
        for k in range(12):
            ang = k * math.tau / 12
            draw.line([(cx + math.cos(ang) * (r - 42), cy + math.sin(ang) * (r - 42)),
                       (cx + math.cos(ang) * (r - 18), cy + math.sin(ang) * (r - 18))], fill=WHITE, width=6)
        draw.line([(cx, cy), (cx + 96, cy - 120)], fill=a1, width=14)
        draw.line([(cx, cy), (cx - 110, cy + 44)], fill=WHITE, width=9)
        draw.ellipse([cx - 18, cy - 18, cx + 18, cy + 18], fill=a2, outline=INK, width=5)
    elif scene == "mountain":
        for k in range(7):
            x = 200 + k * 120
            draw.polygon([(x, 560), (x + 90, 430 - (k % 3) * 30), (x + 190, 560)],
                         fill=_mix(bot, a1, 0.35), outline=a1)
        for k in range(5):
            cx = 390 + k * 125
            cy = 240 + (k % 3) * 55
            draw.ellipse([cx - 42, cy - 42, cx + 42, cy + 42], fill=a2, outline=INK, width=6)
            draw.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=_mix(a2, INK, 0.35))
    elif scene == "neon":
        for k in range(-6, 7):
            draw.line([(640 + k * 60, 200), (640 + k * 260, H)], fill=_mix(bot, a1, 0.55), width=4)
        for k in range(1, 7):
            y = 200 + int(k * k * 14)
            if y < H:
                draw.line([(0, y), (W, y)], fill=_mix(bot, a2, 0.5), width=3)
    else:
        draw.ellipse([-140, 430, W + 140, 1020], fill=_mix(bot, a1, 0.2), outline=a1, width=6)


def _draw_host(draw, cx: int, base: int, expr: str, prop: str = ""):
    expr = str(expr or "hype").lower()
    # torso / blue hoodie
    draw.rounded_rectangle([cx - 92, base - 208, cx + 92, base + 16], radius=44,
                           fill=BLUE, outline=INK, width=8)
    draw.ellipse([cx - 54, base - 224, cx + 54, base - 136], fill=BLUE_D, outline=INK, width=6)
    draw.ellipse([cx - 22, base - 176, cx + 22, base - 132], fill=(255, 220, 0), outline=INK, width=4)
    draw.text((cx, base - 154), "$", font=_font(28), fill=INK, anchor="mm")
    # head
    hy = base - 300
    draw.ellipse([cx - 80, hy - 84, cx + 80, hy + 86], fill=SKIN, outline=INK, width=8)
    draw.pieslice([cx - 82, hy - 96, cx + 82, hy + 16], 180, 360, fill=HAIR, outline=INK, width=6)
    draw.pieslice([cx - 74, hy + 8, cx + 74, hy + 116], 0, 180, fill=BEARD, outline=INK, width=5)
    draw.line([(cx - 72, hy - 22), (cx - 40, hy - 44), (cx - 8, hy - 24),
               (cx + 26, hy - 46), (cx + 68, hy - 22)], fill=HAIR, width=10, joint="curve")
    for ex in (cx - 28, cx + 28):
        draw.ellipse([ex - 21, hy - 30, ex + 21, hy + 20], fill=WHITE, outline=INK, width=4)
        draw.ellipse([ex - 8, hy - 12, ex + 8, hy + 10], fill=(24, 31, 50))
    if expr in ("shock", "hype"):
        draw.line([(cx - 54, hy - 44), (cx - 16, hy - 60), (cx + 16, hy - 60), (cx + 54, hy - 44)],
                  fill=INK, width=7, joint="curve")
    else:
        draw.line([(cx - 48, hy - 40), (cx - 14, hy - 48)], fill=INK, width=7)
        draw.line([(cx + 14, hy - 48), (cx + 48, hy - 40)], fill=INK, width=7)
    if expr == "shock":
        draw.ellipse([cx - 22, hy + 44, cx + 22, hy + 86], fill=(42, 12, 18), outline=INK, width=5)
        draw.ellipse([cx + 62, hy - 88, cx + 82, hy - 56], fill=(170, 236, 255),
                     outline=(46, 127, 181), width=3)
    elif expr in ("grin", "hype", "smirk"):
        draw.arc([cx - 32, hy + 36, cx + 32, hy + 86], 0, 180, fill=INK, width=8)
        if expr == "grin":
            draw.rounded_rectangle([cx - 24, hy + 58, cx + 24, hy + 72], radius=4,
                                   fill=WHITE, outline=INK, width=2)
    else:
        draw.line([(cx - 24, hy + 64), (cx + 24, hy + 64)], fill=INK, width=8)
    # hand prop badge
    if prop:
        px, py = cx - 138, base - 118
        low = prop.lower()
        if any(k in low for k in ("brief", "cash", "money", "case")):
            draw.rounded_rectangle([px - 42, py - 30, px + 42, py + 34], radius=10,
                                   fill=(24, 200, 110), outline=INK, width=6)
            draw.rectangle([px - 42, py - 8, px + 42, py + 8], fill=(255, 220, 0), outline=INK, width=4)
            draw.text((px, py + 2), "$", font=_font(30), fill=INK, anchor="mm")
        elif any(k in low for k in ("timer", "stopwatch", "clock")):
            draw.ellipse([px - 34, py - 34, px + 34, py + 34], fill=(255, 70, 50), outline=INK, width=6)
            draw.ellipse([px - 22, py - 22, px + 22, py + 22], fill=WHITE, outline=INK, width=4)
            draw.line([(px, py), (px + 12, py - 14)], fill=INK, width=5)
        elif any(k in low for k in ("mic", "micro")):
            draw.rounded_rectangle([px - 14, py - 44, px + 14, py + 6], radius=12, fill=INK, outline=WHITE, width=4)
            draw.line([(px, py + 6), (px, py + 34)], fill=INK, width=6)
        else:
            _starburst(draw, px, py, 42, 26, 8, (255, 220, 0), outline=INK, width=5, rot=0.2, squash=1.0)


def render_canvas_still(beat: dict, out_path: Path, mission_day: int = 3) -> Path:
    seed = int(beat.get("id") or 0)
    pal_name = str(beat.get("palette") or "gold").strip().lower()
    if pal_name not in PALETTES:
        pal_name = PALETTE_ORDER[seed % len(PALETTE_ORDER)]
    pal = PALETTES[pal_name]
    img = _vgrad(W, H, pal["top"], pal["bottom"])
    draw = ImageDraw.Draw(img)
    _draw_scene(draw, str(beat.get("scene") or "arena").strip().lower(), pal, seed)
    draw.rectangle([0, 625, W, H], fill=_mix(pal["bottom"], INK, 0.58))
    # speed lines for comic beats
    if str(beat.get("visual") or "").lower() == "comic":
        for k in range(10):
            x = 40 + (k * 137 + seed * 23) % (W - 80)
            y0 = 30 + (k * 41) % 80
            draw.line([(x, y0), (x - 70, y0 + 90)], fill=_mix(pal["accent"], WHITE, 0.35), width=5)
    _draw_host(draw, 1116, 730, str(beat.get("host_expr") or "hype"), str(beat.get("host_prop") or ""))
    # big comic callout starburst
    callout = str(beat.get("callout") or "").strip()
    if callout:
        _starburst(draw, 292, 128, 246, 154, 13, pal["accent"], outline=INK, width=8, rot=0.18)
        lines, fnt = _fit_lines(draw, callout, 370, 56, 24, 2)
        _draw_lines(draw, lines, fnt, 292, 128, WHITE, 6)
    sub = str(beat.get("sub") or "").strip()
    if sub:
        lines, fnt = _fit_lines(draw, sub, 620, 46, 22, 1)
        if lines:
            box_w = min(700, int(max(draw.textlength(l, font=fnt) for l in lines)) + 56)
            draw.rounded_rectangle([40, 260, 40 + box_w, 322], radius=16,
                                   fill=_mix(INK, pal["bottom"], 0.25), outline=pal["accent2"], width=4)
            _draw_lines(draw, lines, fnt, 40 + box_w / 2, 291, pal["accent2"], 4)
    badge = str(beat.get("badge") or f"DAY {mission_day}").strip().upper()
    bf = _font(30)
    bw = int(draw.textlength(badge, font=bf)) + 40
    draw.rounded_rectangle([W - bw - 28, 26, W - 28, 80], radius=16, fill=INK, outline=pal["accent"], width=4)
    draw.text((W - 28 - bw / 2, 52), badge, font=bf, fill=pal["accent"], anchor="mm")
    # visual frame treatment
    vis = str(beat.get("visual") or "").lower()
    if vis == "comic":
        draw.rectangle([12, 12, W - 12, H - 12], outline=WHITE, width=6)
    elif vis == "neon":
        draw.rectangle([12, 12, W - 12, H - 12], outline=pal["accent"], width=6)
    elif vis == "miniature":
        draw.rectangle([12, 12, W - 12, H - 12], outline=_mix(INK, WHITE, 0.25), width=4)
    img.save(out_path, format="JPEG", quality=90)
    return out_path


def render_card_still(beat: dict, out_path: Path, mission_day: int = 3) -> Path:
    card = beat.get("card") or {}
    ctype = str(card.get("type") or "cash-slam").strip().lower()
    pal = PALETTES[CARD_PALETTES.get(ctype, "gold")]
    seed = int(beat.get("id") or 0)
    img = _vgrad(W, H, pal["top"], pal["bottom"])
    draw = ImageDraw.Draw(img)
    # comic sunburst rays
    for k in range(16):
        ang = k * math.tau / 16 + 0.12
        ang2 = ang + math.tau / 32
        pts = [(W // 2, 330),
               (W // 2 + math.cos(ang) * 900, 330 + math.sin(ang) * 900),
               (W // 2 + math.cos(ang2) * 900, 330 + math.sin(ang2) * 900)]
        draw.polygon(pts, fill=_mix(pal["bottom"], pal["accent"], 0.16 if k % 2 else 0.06))
    _starburst(draw, W // 2, 330, 570, 390, 18, _mix(pal["bottom"], pal["accent"], 0.42),
               outline=pal["accent"], width=10, rot=0.1, squash=0.66)
    kicker = str(card.get("kicker") or "").strip().upper()
    if kicker:
        kf = _font(34)
        kw = int(draw.textlength(kicker, font=kf)) + 52
        draw.rounded_rectangle([44, 36, 44 + kw, 96], radius=18, fill=INK, outline=pal["accent"], width=4)
        draw.text((44 + kw / 2, 66), kicker, font=kf, fill=pal["accent"], anchor="mm")
    tag = str(card.get("tag") or f"DAY {mission_day}").strip().upper()
    tf = _font(32)
    tw = int(draw.textlength(tag, font=tf)) + 48
    draw.rounded_rectangle([W - tw - 44, 36, W - 44, 94], radius=18, fill=INK, outline=WHITE, width=4)
    draw.text((W - 44 - tw / 2, 65), tag, font=tf, fill=WHITE, anchor="mm")
    title = str(card.get("title") or beat.get("narration") or "").strip()
    lines, fnt = _fit_lines(draw, title, 1080, 172, 58, 2)
    _draw_lines(draw, lines, fnt, W // 2, 300, WHITE, 12)
    sub = str(card.get("sub") or "").strip()
    if sub:
        sub = sub.replace("|", "  •  ")
        slines, sfnt = _fit_lines(draw, sub, 980, 56, 24, 2)
        _draw_lines(draw, slines, sfnt, W // 2, 520, pal["accent2"], 6)
    draw.rectangle([12, 12, W - 12, H - 12], outline=pal["accent"], width=6)
    img.save(out_path, format="JPEG", quality=90)
    return out_path


def generate_beat_stills(beats, work_dir: Path, workers: int = 2, mission_day: int = 3) -> dict:
    """Render one crisp 1280x720 keyframe JPG per beat with bounded cloud workers."""
    stills_dir = work_dir / "stills"
    stills_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    workers = max(1, min(WORKER_CAP, int(workers or 1)))

    def _one(b):
        p = stills_dir / f"beat_{int(b['id']):04d}.jpg"
        if b.get("kind") == "card":
            render_card_still(b, p, mission_day)
        else:
            render_canvas_still(b, p, mission_day)
        if not p.exists() or p.stat().st_size < 8_000:
            raise RuntimeError(f"keyframe still failed/empty for beat {b.get('id')}: {p}")
        return int(b["id"]), p

    out = {}
    if workers == 1 or len(beats) <= 2:
        for b in beats:
            bid, p = _one(b)
            out[bid] = p
    else:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for bid, p in ex.map(_one, beats):
                out[bid] = p
    log(f"native keyframes: {len(out)} x {W}x{H} JPG stills in {time.time() - t0:.1f}s "
        f"(workers={workers})")
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 4. ASS captions (per chunk, local timestamps)


# ─────────────────────────────────────────────────────────────────────────────
# 4. ASS captions (per chunk, local timestamps)
def ass_time(sec: float) -> str:
    cs = max(0, int(round(sec * 100)))
    h = cs // 360000
    m = (cs // 6000) % 60
    s = (cs % 6000) / 100.0
    return f"{h}:{m:02d}:{s:05.2f}"


def ass_color(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"&H00{b:02X}{g:02X}{r:02X}&"


def caption_words(text: str):
    out = []
    for raw in text.split():
        w = re.sub(r"\.{2,}", "", raw)
        w = w.strip('.,;:—–"“”()[]')
        w = re.sub(r",+$", "", w)
        if w:
            out.append(w.upper())
    return out


def chunk_words(words, max_words=3, max_chars=22):
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) >= max_words or sum(len(x) + 1 for x in cur) + len(w) > max_chars):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def build_ass(beats, ass_path: Path):
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Pop,{FONT_ASS},56,&H00FFFFFF,&H00FFFFFF,&H00000000,&H88000000,0,0,0,0,100,100,1,0,1,6,2,2,48,48,34,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    base_yellow = "#FFE600"
    base_cyan = "#00F0FF"
    base_red = "#FF2B2B"
    for b in beats:
        bid = b.get("id", "?")
        try:
            words = caption_words(b["narration"])
        except Exception as e:
            raise RuntimeError(f"captions failed at beat {bid}: {type(e).__name__}: {e}") from e
        if not words:
            continue
        chunks = chunk_words(words)
        weights = [sum(len(w) + 1.6 for w in ch) for ch in chunks]
        wsum = sum(weights) or 1.0
        if "_voice_dur" in b:
            t0 = float(b["_voice_start"])
            span = max(0.25, min(float(b["_voice_dur"]), b["dur"] - 0.02))
        else:
            t0 = b["start"] + 0.03
            span = max(0.3, b["dur"] - 0.06)
        if b["kind"] == "card":
            ctype = (b.get("card") or {}).get("type", "")
            hi = base_red if ctype in ("comic-burst", "warning") else base_yellow
        else:
            vis = b.get("visual", "miniature")
            hi = base_cyan if vis == "neon" else base_yellow if vis == "miniature" else base_red
        hi_ass = ass_color(hi)
        white_ass = ass_color("#FFFFFF")
        cur_t = t0
        for ch, wt in zip(chunks, weights):
            ch_dur = span * (wt / wsum)
            cs, ce = cur_t, min(b["end"] - 0.01, cur_t + ch_dur)
            cur_t = ce
            if ce - cs < 0.14:
                continue
            text_plain = " ".join(ch)
            pop = r"{\fscx78\fscy78\t(0,55,\fscx107\fscy107)\t(55,105,\fscx100\fscy100)}"
            events.append(f"Dialogue: 0,{ass_time(cs)},{ass_time(ce)},Pop,,0,0,0,,{pop}{text_plain}")
            cw = [max(0.1, len(w) + 1.6) for w in ch]
            span_chunk = ce - cs
            if len(ch) == 1:
                word_durs = [span_chunk]
            else:
                first = max(min(0.18, span_chunk * 0.7), span_chunk * (cw[0] / sum(cw)))
                rest = max(0.0, span_chunk - first)
                rsum = sum(cw[1:]) or 1.0
                word_durs = [first] + [rest * (w / rsum) for w in cw[1:]]
            wt_t = cs
            for wi, word in enumerate(ch):
                ws = wt_t
                we = min(ce, ws + word_durs[wi])
                wt_t = we
                if we - ws < 0.045:
                    continue
                parts = []
                for k, w in enumerate(ch):
                    if k == wi:
                        parts.append(r"{\c" + hi_ass + "}" + w + r"{\c" + white_ass + "}")
                    else:
                        parts.append(w)
                ov_pop = pop if abs(ws - cs) < 0.012 else ""
                events.append(
                    f"Dialogue: 1,{ass_time(ws)},{ass_time(we)},Pop,,0,0,0,,{ov_pop}" + " ".join(parts)
                )
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    log(f"captions: {ass_path.name} ({len(events)} events)")
    return ass_path


# ─────────────────────────────────────────────────────────────────────────────
# 5. native FFmpeg motion-comic rendering (1280x720 @ 30fps, zoompan/shake/flash)
def probe_video_info(path) -> tuple[str, str]:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=pix_fmt,color_range", "-of", "csv=p=0", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=True, timeout=FFPROBE_TIMEOUT,
    )
    parts = [z.strip() for z in r.stdout.strip().split(",")]
    pix = parts[0] if parts else ""
    rng = parts[1] if len(parts) > 1 else ""
    return pix, rng


def measure_loudness(path) -> float | None:
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
             "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=AUDIO_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        log(f"warn: measure_loudness timed out for {path}")
        return None
    matches = re.findall(r"I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", r.stderr)
    return float(matches[-1]) if matches else None


def _parse_rate(rate) -> float | None:
    try:
        s = str(rate or "").strip()
        if not s:
            return None
        if "/" in s:
            a, b = s.split("/", 1)
            bf = float(b)
            return float(a) / bf if bf else None
        return float(s)
    except Exception:
        return None


def probe_streams(path) -> dict:
    """Return {'has_video','has_audio','width','height','fps','duration','bytes'} via ffprobe."""
    info = {"has_video": False, "has_audio": False, "width": None, "height": None,
            "fps": None, "duration": 0.0, "bytes": 0, "error": None}
    try:
        info["bytes"] = Path(path).stat().st_size if Path(path).exists() else 0
    except Exception:
        pass
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,width,height,avg_frame_rate,r_frame_rate",
             "-of", "json", str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=FFPROBE_TIMEOUT,
        )
        if r.returncode != 0:
            info["error"] = (r.stderr or "ffprobe failed")[-300:]
            return info
        data = json.loads(r.stdout or "{}")
        info["duration"] = round(float((data.get("format") or {}).get("duration") or 0.0), 3)
        for st in data.get("streams") or []:
            if st.get("codec_type") == "video" and not info["has_video"]:
                info["has_video"] = True
                info["width"] = st.get("width")
                info["height"] = st.get("height")
                info["fps"] = _parse_rate(st.get("avg_frame_rate")) or _parse_rate(st.get("r_frame_rate"))
            elif st.get("codec_type") == "audio":
                info["has_audio"] = True
    except subprocess.TimeoutExpired:
        info["error"] = f"ffprobe timed out after {FFPROBE_TIMEOUT}s"
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def _beat_motion(beat: dict, idx: int, calm: bool = False):
    """Pick dynamic motion-comic camera move + flash cut for one beat."""
    D = max(1, int(beat["frames"]))
    bid = int(beat.get("id") or idx)
    if calm:
        return f"1.0+0.045*on/{D}", "(iw-iw/zoom)/2", "(ih-ih/zoom)/2", False, False
    txt = f"{beat.get('callout', '')} {beat.get('sub', '')} {beat.get('narration', '')}".upper()
    card_type = str((beat.get("card") or {}).get("type") or "").lower()
    intense = (
        str(beat.get("visual") or "").lower() == "comic"
        or card_type in ("warning", "comic-burst", "cash-slam")
        or bool(re.search(
            r"TWIST|WARNING|TRAP|FAKE|BOOM|IMPACT|OH NO|NO WAY|WHAT|INSANE|FINAL|CLIMAX|HAYWIRE|SHOCK",
            txt,
        ))
    )
    mode = bid % 5
    if str(beat.get("kind") or "canvas") == "card":
        mode = 0 if bid % 2 == 0 else 1
    if intense and mode not in (2, 3):
        mode = 4
    if mode == 0:      # slow push in
        z = f"1.0+0.115*on/{D}"
        x = "(iw-iw/zoom)/2"
        y = "(ih-ih/zoom)/2"
    elif mode == 1:    # slow pull out
        z = f"1.13-0.115*on/{D}"
        x = "(iw-iw/zoom)/2"
        y = "(ih-ih/zoom)/2"
    elif mode == 2:    # pan left -> right
        z = f"1.10+0.035*on/{D}"
        x = f"(iw-iw/zoom)*(0.12+0.76*on/{D})"
        y = "(ih-ih/zoom)/2"
    elif mode == 3:    # pan right -> left
        z = f"1.10+0.035*on/{D}"
        x = f"(iw-iw/zoom)*(0.88-0.76*on/{D})"
        y = "(ih-ih/zoom)/2"
    else:              # impact punch + shake on intense beats
        z = f"1.11+0.05*on/{D}"
        x = f"(iw-iw/zoom)/2+11*sin(on*2.6)*(1-0.55*on/{D})"
        y = f"(ih-ih/zoom)/2+8*sin(on*3.3+0.7)*(1-0.55*on/{D})"
    flash_in = intense or card_type in ("cash-counter", "scoreboard", "comic-burst", "warning") or (bid % 7 == 3)
    flash_out = (intense and bid % 4 == 1) or card_type in ("warning", "comic-burst")
    return z, x, y, flash_in, flash_out


def _build_motion_filter(beats, ass_path: Path, work_dir: Path, calm: bool = False) -> str:
    lines, labels = [], []
    fonts_rel = os.path.relpath(FONT_DIR, work_dir)
    for i, b in enumerate(beats):
        bid = b.get("id", f"idx{i}")
        try:
            D = max(1, int(b["frames"]))
            z, x, y, flash_in, flash_out = _beat_motion(b, i, calm=calm)
            chain = (
                f"[{i}:v]setsar=1,zoompan=z='{z}':x='{x}':y='{y}':d={D}:s={W}x{H}:fps={FPS},"
                f"settb=AVTB,setpts=PTS-STARTPTS"
            )
            dur = D / float(FPS)
            if flash_in and not calm:
                chain += ",fade=t=in:st=0:d=0.06:color=white"
            if flash_out and not calm and dur > 0.4:
                chain += f",fade=t=out:st={dur - 0.07:.3f}:d=0.07:color=white"
            lines.append(chain + f"[v{i}]")
        except Exception as e:
            raise RuntimeError(
                f"motion filter build failed at beat {bid} ({b.get('kind')}): {type(e).__name__}: {e}"
            ) from e
        labels.append(f"[v{i}]")
    lines.append("".join(labels) + f"concat=n={len(beats)}:v=1:a=0[cat]")
    lines.append(f"[cat]ass={ass_path.name}:fontsdir={fonts_rel},format=yuv420p[vout]")
    aidx = len(beats)
    lines.append(
        f"[{aidx}:a]aresample={SR},aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts=stereo[aout]"
    )
    return ";\n".join(lines)


def render_motion_chunk(beats, stills: dict, ass_path: Path, mix_wav: Path,
                        work_dir: Path, chunk_out: Path, total_dur: float,
                        expected_frames: int, workers: int = WORKER_CAP,
                        calm: bool = False) -> Path:
    """Animate every 1280x720 keyframe with FFmpeg zoompan/shake/flash + captions + mixed audio."""
    if not beats:
        raise RuntimeError("render_motion_chunk: no beats")
    input_args = []
    for b in beats:
        bid = int(b["id"])
        p = stills.get(bid)
        if p is None or not Path(p).exists():
            raise RuntimeError(f"missing 1280x720 keyframe still for beat {bid}: {p}")
        input_args += ["-i", str(Path(p).resolve())]
    aidx = len(beats)
    input_args += ["-i", str(Path(mix_wav).resolve())]
    filt = _build_motion_filter(beats, ass_path, work_dir, calm=calm)
    (work_dir / "motion_filter.txt").write_text(filt, encoding="utf-8")
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
        *input_args, "-filter_complex_script", "motion_filter.txt",
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", CHUNK_PRESET, "-threads", "0", "-crf", CHUNK_CRF,
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709",
        "-color_primaries", "bt709", "-color_trc", "bt709",
        "-r", str(FPS), "-g", str(FPS * 2), "-keyint_min", str(FPS * 2),
        "-sc_threshold", "0", "-profile:v", "high", "-level", "4.0",
        "-c:a", "aac", "-b:a", AUDIO_BITRATE, "-ar", str(SR), "-ac", "2",
        "-movflags", "+faststart", str(chunk_out),
    ]
    workers = max(1, min(WORKER_CAP, int(workers or 1)))
    log(f"native motion render -> {chunk_out.name}: {len(beats)} beats, {total_dur:.1f}s, "
        f"{expected_frames} frames, {W}x{H}@{FPS}fps, preset={CHUNK_PRESET}, workers={workers}, "
        f"calm={calm}")
    t0 = time.time()
    enc_timeout = max(300, min(ENCODE_TIMEOUT, int(240 + total_dur * 8)))
    run_checked(
        cmd,
        f"ffmpeg native motion render ({total_dur:.0f}s, {len(beats)} beats, {W}x{H}@{FPS}, workers={workers})",
        enc_timeout, cwd=str(work_dir),
    )
    frames = probe_frames(chunk_out)
    dur = probe_duration(chunk_out)
    sinfo = probe_streams(chunk_out)
    if abs(frames - expected_frames) > 1 or abs(dur - total_dur) > 0.35:
        raise RuntimeError(
            f"chunk validation failed: frames={frames} expected={expected_frames}, "
            f"dur={dur:.3f}s expected={total_dur:.3f}s"
        )
    if not sinfo["has_video"] or not sinfo["has_audio"] or sinfo["bytes"] < 5_000:
        raise RuntimeError(
            f"chunk stream validation failed: video={sinfo['has_video']} audio={sinfo['has_audio']} "
            f"bytes={sinfo['bytes']} error={sinfo['error']}"
        )
    if sinfo["width"] != W or sinfo["height"] != H:
        raise RuntimeError(
            f"chunk resolution validation failed: {sinfo['width']}x{sinfo['height']} != {W}x{H}"
        )
    if sinfo["fps"] is None or abs(sinfo["fps"] - FPS) > 0.05:
        raise RuntimeError(f"chunk fps validation failed: fps={sinfo['fps']} expected={FPS}")
    log(f"chunk encoded in {time.time() - t0:.1f}s -> {chunk_out.name} "
        f"({human_mb(chunk_out):.1f} MB, {frames}f, {dur:.2f}s, {sinfo['width']}x{sinfo['height']}@{sinfo['fps']:.2f}fps)")
    return chunk_out


# ─────────────────────────────────────────────────────────────────────────────
# 7. lossless concat + cleanup
def concat_chunks(chunk_paths, final_mp4: Path, list_path: Path):
    list_path.write_text("".join(f"file '{p.name}'\n" for p in chunk_paths), encoding="utf-8")
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
        "-f", "concat", "-safe", "0", "-i", str(list_path.name),
        "-c", "copy", "-fflags", "+genpts", "-movflags", "+faststart", str(final_mp4),
    ]
    log(f"lossless concat of {len(chunk_paths)} chunks -> {final_mp4.name} …")
    t0 = time.time()
    run_checked(cmd, "ffmpeg concat", CONCAT_TIMEOUT, cwd=str(list_path.parent))
    if not final_mp4.exists() or final_mp4.stat().st_size < 10_000:
        raise RuntimeError(f"concat produced missing/empty output: {final_mp4}")
    log(f"concat done in {time.time()-t0:.1f}s -> {final_mp4} ({human_mb(final_mp4):.1f} MB)")
    return final_mp4


def cleanup_after_chunk(work_root: Path, chunk_dir: Path):
    """Delete chunk intermediates + stray PNG/JPG frames, keeping finished chunks."""
    removed_bytes = 0
    if chunk_dir.exists():
        for p in chunk_dir.rglob("*"):
            if p.is_file():
                removed_bytes += p.stat().st_size
        shutil.rmtree(chunk_dir, ignore_errors=True)
    chunks_dir = (work_root / "chunks").resolve()
    for pattern in ("*.png", "*.jpg", "*.jpeg"):
        for p in work_root.rglob(pattern):
            try:
                if chunks_dir in p.resolve().parents:
                    continue
                removed_bytes += p.stat().st_size
                p.unlink()
            except Exception:
                pass
    log(f"cleanup: removed chunk workdir + stray frames ({removed_bytes/1e6:.1f} MB freed)")


def copy_final(final_mp4: Path, smoke: bool):
    """Storage Guard: keep ONE canonical copy at `final_mp4` and never mirror.

    The old pipeline duplicated every full render to /root/kai-assistant/outputs
    and /sdcard/Download/KaiCartoon, burning 2x the disk on a nearly-full phone.
    Delivery now happens through a single path (SEND_FILE) or the A2Z publish
    pipeline, which deletes local media right after upload confirmation.
    """
    if smoke:
        log("smoke mode: skipping copies (storage guard: single copy only)")
        return
    try:
        size_mb = final_mp4.stat().st_size / 1_000_000
    except Exception:
        size_mb = 0.0
    log(f"storage guard: single copy kept at {final_mp4} ({size_mb:.1f} MB); "
        f"no mirror to /root/kai-assistant/outputs or /sdcard/Download/KaiCartoon")
    free_gb = shutil.disk_usage(final_mp4.parent).free / 1_000_000_000
    if free_gb < 1.5:
        log(f"warn: low disk after full render ({free_gb:.2f} GB free). "
            f"Publish then delete via scripts/auto_publish_cleanup.py or move off-device.")


# ─────────────────────────────────────────────────────────────────────────────
# 8. chunk planning
def plan_chunks(scenes, episode, limit: int, max_chunk_beats: int):
    """Return list of dicts {start_beat, end_beat, title, index} covering selected scenes."""
    n = limit if (0 < limit < len(scenes)) else len(scenes)
    chunks = []
    if max_chunk_beats > 0:
        for i in range(0, n, max_chunk_beats):
            chunks.append({"start_beat": i, "end_beat": min(n, i + max_chunk_beats),
                           "title": f"Part {len(chunks)+1}", "index": len(chunks) + 1})
        return chunks

    chapters = (episode or {}).get("chapters") or []
    valid = bool(chapters) and all("start_beat" in c and "end_beat" in c for c in chapters)
    if valid and chapters[-1]["end_beat"] == len(scenes):
        for ci, ch in enumerate(chapters, 1):
            a, b = ch["start_beat"], ch["end_beat"]
            if a >= n:
                break
            chunks.append({
                "start_beat": a, "end_beat": min(b, n),
                "title": ch.get("title", f"Chapter {ci}"), "index": ci,
            })
        if chunks and chunks[-1]["end_beat"] == n:
            return chunks
        chunks = []

    # fallback: ~4 minute chunks (80 beats)
    step = 80
    for i in range(0, n, step):
        chunks.append({"start_beat": i, "end_beat": min(n, i + step),
                       "title": f"Part {len(chunks)+1}", "index": len(chunks) + 1})
    return chunks


def build_local_beats(src_beats):
    local = []
    c_frame = k_frame = 0
    t = 0.0
    for src in src_beats:
        b = dict(src)
        b["kind"] = b.get("kind", "canvas")
        if b["kind"] == "card":
            b["dur"] = CARD_DUR
            b["frames"] = CARD_FRAMES
            b["card_frame"] = k_frame
            k_frame += CARD_FRAMES
        else:
            b["dur"] = CANVAS_DUR
            b["frames"] = CANVAS_FRAMES
            b["canvas_frame"] = c_frame
            c_frame += CANVAS_FRAMES
        b["start"] = round(t, 6)
        t += b["dur"]
        b["end"] = round(t, 6)
        local.append(b)
    return local, round(t, 6), c_frame // CANVAS_FRAMES * CANVAS_DUR, k_frame // CARD_FRAMES * CARD_DUR


def choose_quality_beats(scenes):
    by_id = {b["id"]: b for b in scenes}
    chosen = []
    for bid in QUALITY_TEST_BEATS:
        b = by_id.get(bid)
        if b and b.get("kind", "canvas") != "card":
            chosen.append(dict(b))
    if len(chosen) < 4:
        used = {c["id"] for c in chosen}
        for b in scenes:
            if len(chosen) >= 4:
                break
            if b.get("kind", "canvas") == "card" or b["id"] in used:
                continue
            if 8 <= len(b["narration"].split()) <= 11:
                chosen.append(dict(b))
                used.add(b["id"])
    for b in scenes:
        if len(chosen) >= 4:
            break
        if b.get("kind", "canvas") != "card" and all(c["id"] != b["id"] for c in chosen):
            chosen.append(dict(b))
    return chosen[:4]


def copy_preview(src: Path):
    """Storage Guard: previews stay in output/ only, never duplicated to phone."""
    log(f"storage guard: preview kept at {src} ({(src.stat().st_size / 1_000_000):.1f} MB); "
        f"skipping mirror copies to outputs/ and /sdcard/Download/KaiCartoon")


def run_quality_test(workers: int = 1, seconds: float = 20.0):
    """Render ONLY a calm 20s preview: +2% narration, 0.3s pauses, sidechain BGM, smooth camera."""
    OUT.mkdir(parents=True, exist_ok=True)
    work_root = OUT / "tmp_quality_test"
    if work_root.exists():
        shutil.rmtree(work_root, ignore_errors=True)
    tts_cache = work_root / "tts"
    work_dir = work_root / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    tts_cache.mkdir(parents=True, exist_ok=True)

    scenes = json.loads((OUT / "scenes.json").read_text(encoding="utf-8"))
    try:
        episode = json.loads((OUT / "episode.json").read_text(encoding="utf-8"))
        mission_day = int(episode.get("day") or 3)
    except Exception:
        mission_day = 3

    chosen = choose_quality_beats(scenes)
    log(f"QUALITY TEST: {seconds:.1f}s calm preview | TTS {VOICE} rate {BASE_RATE} | "
        f"pause {PAUSE_BETWEEN:.2f}s | beats {[b['id'] for b in chosen]}")
    log(f"BGM: Music Brain (mood acts + 1.5s acrossfade; legacy fallback {BGM_FILE.name})")

    # raw narration lengths drive calm variable scene lengths (no rushing to fit 3s slots)
    jobs = []
    for b in chosen:
        b["_tts"] = clean_tts_text(b["narration"])
        jobs.append((b["_tts"], BASE_RATE, make_tts_path(tts_cache, b["_tts"], BASE_RATE)))
    asyncio.run(synth_jobs(jobs, tts_cache))

    total_frames = int(round(seconds * FPS))
    speech_len = {}
    for b in chosen:
        raw = make_tts_path(tts_cache, b["_tts"], BASE_RATE)
        speech_len[b["id"]] = len(trim_silence(decode_audio(raw))) / SR
    needs = [speech_len[b["id"]] + 0.10 + beat_lead({"kind": "canvas"}) + PAUSE_BETWEEN for b in chosen]
    need_sum = sum(needs)
    extra = seconds - need_sum
    if extra > 0:
        raw_durs = [n + extra * (n / need_sum) for n in needs]
    else:
        raw_durs = [n * seconds / need_sum for n in needs]
    frames = [max(1, math.ceil(d * FPS - 1e-9)) for d in raw_durs]
    while sum(frames) > total_frames:
        idx = max(range(len(frames)), key=lambda i: frames[i] - raw_durs[i] * FPS)
        if frames[idx] <= 1:
            break
        frames[idx] -= 1
    while sum(frames) < total_frames:
        idx = max(range(len(frames)), key=lambda i: raw_durs[i])
        frames[idx] += 1

    local_beats = []
    t = 0.0
    cf = 0
    for src, fr in zip(chosen, frames):
        b = dict(src)
        b.pop("_tts", None)
        b["kind"] = "canvas"
        b["dur"] = round(fr / FPS, 6)
        b["frames"] = fr
        b["start"] = round(t, 6)
        b["end"] = round(t + fr / FPS, 6)
        b["canvas_frame"] = cf
        local_beats.append(b)
        t += fr / FPS
        cf += fr
    log("calm beat plan: " + " | ".join(
        f"#{b['id']} {b['dur']:.2f}s speech={speech_len[b['id']]:.2f}s" for b in local_beats))

    clips = prepare_narration(local_beats, tts_cache)
    # Music Brain: mood-aware, crossfaded BGM bed for this 20s test timeline
    brain_dir = work_dir / "bgm_brain"
    playlist = mb.build_playlist(
        local_beats, total_dur=seconds, auto_source=True, ensure_all=False,
        chapters=[{"start": 0.0, "end": seconds, "title": "quality_test"}],
        log_fn=log,
    )
    bgm_bed = mb.build_bgm_bed(playlist, seconds, brain_dir, log_fn=log)
    log("Music Brain selected: " + " | ".join(
        f"{p['start']:.2f}-{p['end']:.2f}s {p['mood']} -> {Path(p['track_path']).name} "
        f"({p['track_title'][:46]})" for p in playlist))
    mix_wav = build_mix(local_beats, clips, seconds, work_dir, calm=True,
                        bgm_bed=bgm_bed, bgm_gain=1.0)
    del clips
    ass_path = work_dir / "captions.ass"
    build_ass(local_beats, ass_path)
    workers = max(1, min(WORKER_CAP, int(workers or 1)))
    stage_log("quality-test", f"native keyframes + FFmpeg motion for {seconds:.0f}s preview …")
    stills = generate_beat_stills(local_beats, work_dir, workers=workers, mission_day=mission_day)
    out_mp4 = OUT / f"music_brain_test_{int(round(seconds))}s.mp4"
    render_motion_chunk(local_beats, stills, ass_path, mix_wav, work_dir, out_mp4,
                        seconds, total_frames, workers=workers, calm=True)
    final_frames = probe_frames(out_mp4)
    final_dur = probe_duration(out_mp4)
    pix, rng = probe_video_info(out_mp4)
    sinfo = probe_streams(out_mp4)
    lufs = measure_loudness(out_mp4)
    log(f"QUALITY CHECK: frames={final_frames}/{total_frames} dur={final_dur:.2f}s/{seconds:.2f}s "
        f"pix_fmt={pix} range={rng} size={sinfo['width']}x{sinfo['height']} fps={sinfo['fps']} "
        f"loudness={lufs} LUFS bytes={sinfo['bytes']} "
        f"video={sinfo['has_video']} audio={sinfo['has_audio']}")
    if abs(final_frames - total_frames) > 1 or abs(final_dur - seconds) > 0.2:
        raise RuntimeError("quality test duration/frame validation failed")
    if pix != "yuv420p":
        raise RuntimeError(f"quality test output pix_fmt is {pix}, expected yuv420p")
    if sinfo["width"] != W or sinfo["height"] != H or not sinfo["fps"] or abs(sinfo["fps"] - FPS) > 0.05:
        raise RuntimeError(f"quality test resolution/fps failed: {sinfo['width']}x{sinfo['height']}@{sinfo['fps']}")
    if not sinfo["has_video"] or not sinfo["has_audio"] or sinfo["bytes"] < 50_000:
        raise RuntimeError(f"quality test stream validation failed: {sinfo}")
    if lufs is not None and not (-17.0 <= lufs <= -12.0):
        log(f"warn: loudness {lufs} LUFS outside expected -14 LUFS range")

    copy_preview(out_mp4)
    shutil.rmtree(work_root, ignore_errors=True)
    log(f"QUALITY TEST DONE -> {out_mp4} ({human_mb(out_mp4):.1f} MB)")
    log("MUSIC BRAIN MOODS: " + ", ".join(f"{p['start']:.1f}-{p['end']:.1f}s {p['mood']} [{Path(p['track_path']).name}]"
                                          for p in playlist))
    return out_mp4


def main():
    ap = argparse.ArgumentParser(description="MrBeast cartoon full-episode chunked pipeline")
    ap.add_argument("--limit", type=int, default=0, help="use first N beats (smoke mode, non-destructive outputs)")
    ap.add_argument("--workers", type=int, default=WORKER_CAP,
                    help=f"parallel keyframe/TTS workers (default {WORKER_CAP}; capped at {WORKER_CAP} for cloud RAM safety)")
    ap.add_argument("--max-chunk-beats", type=int, default=0,
                    help="split chunks by beat count instead of episode chapters (use for smoke tests)")
    ap.add_argument("--force", action="store_true", help="re-render chunks even if a valid chunk file exists")
    ap.add_argument("--assemble-only", action="store_true", help="reuse existing valid chunks and only concat")
    ap.add_argument("--keep-chunks", action="store_true", help="keep finished chunk mp4 files after final concat")
    ap.add_argument("--quality-test", action="store_true",
                    help="render ONLY the 20s calm-pacing preview (output/music_brain_test_20s.mp4)")
    ap.add_argument("--minutes", type=float, default=0.0,
                    help="cloud episode cap (fail if planned duration exceeds this cap; 0 = no cap)")
    args = ap.parse_args()

    if args.quality_test:
        q_out = run_quality_test(args.workers, 20.0)
        print(f"QUALITY_TEST={q_out}")
        return

    OUT.mkdir(parents=True, exist_ok=True)
    scenes = json.loads((OUT / "scenes.json").read_text(encoding="utf-8"))
    try:
        episode = json.loads((OUT / "episode.json").read_text(encoding="utf-8"))
    except Exception:
        episode = {}
    try:
        mission_day = int(episode.get("day") or json.loads((OUT / "strategy.json").read_text(encoding="utf-8")).get("mission_day", 3))
    except Exception:
        mission_day = 3

    limit = len(scenes) if args.limit <= 0 or args.limit >= len(scenes) else args.limit
    smoke = limit < len(scenes) or args.max_chunk_beats > 0
    selected = scenes[:limit]
    if not selected:
        raise SystemExit("RENDER_FAILED: scenes.json has no beats to render")
    chunks = plan_chunks(scenes, episode, limit, args.max_chunk_beats)
    if not chunks:
        raise SystemExit("RENDER_FAILED: chunk planner produced zero chunks")

    work_root = OUT / ("tmp_episode_smoke" if smoke else "tmp_episode")
    chunks_dir = work_root / "chunks"
    work_tmp = work_root / "work"
    tts_cache = work_root / "tts"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    tts_cache.mkdir(parents=True, exist_ok=True)
    (OUT / "smoke").mkdir(parents=True, exist_ok=True)

    expected_total_frames = sum(CARD_FRAMES if b.get("kind") == "card" else CANVAS_FRAMES for b in selected)
    expected_total_dur = expected_total_frames / FPS
    if args.minutes and expected_total_dur > args.minutes * 60 + 45:
        raise SystemExit(
            f"RENDER_FAILED: planned duration {expected_total_dur/60:.1f} min exceeds --minutes cap {args.minutes:.1f}"
        )
    stage_log("start", f"planned {expected_total_dur/60:.1f} min, {len(selected)} beats, {len(chunks)} chunks")
    log(f"mode={'SMOKE-limited' if limit < len(scenes) else 'FULL'}"
        f"{' / max-chunk-beats=' + str(args.max_chunk_beats) if args.max_chunk_beats > 0 else ''} "
        f"beats={len(selected)} chunks={len(chunks)} dur={expected_total_dur:.1f}s "
        f"canvas={sum(1 for b in selected if b.get('kind') != 'card')} "
        f"cards={sum(1 for b in selected if b.get('kind') == 'card')} "
        f"native={W}x{H}@{FPS}fps workers={max(1, min(WORKER_CAP, args.workers))}")

    chunk_paths = []
    t_start = time.time()
    for ci, ch in enumerate(chunks, 1):
        a, b = ch["start_beat"], ch["end_beat"]
        src_beats = selected[a:b]
        local_beats, ch_dur, canvas_dur, cards_dur = build_local_beats(src_beats)
        ch_frames = sum(z["frames"] for z in local_beats)
        chunk_out = chunks_dir / f"chunk_{ci:02d}.mp4"
        chunk_paths.append(chunk_out)

        # resume: validate existing chunk mp4
        reusable = False
        if chunk_out.exists() and not args.force:
            try:
                cf, cd = probe_frames(chunk_out), probe_duration(chunk_out)
                ci_probe = probe_streams(chunk_out)
                ok_av = ci_probe["has_video"] and ci_probe["has_audio"]
                ok_geo = ci_probe["width"] == W and ci_probe["height"] == H
                ok_fps = ci_probe["fps"] is not None and abs(ci_probe["fps"] - FPS) <= 0.05
                if ok_av and ok_geo and ok_fps and abs(cf - ch_frames) <= 1 and abs(cd - ch_dur) <= 0.35:
                    reusable = True
                    log(f"chunk {ci}/{len(chunks)} '{ch['title']}': REUSING valid {chunk_out.name} "
                        f"({human_mb(chunk_out):.1f} MB, {cf}f, {cd:.2f}s, "
                        f"{ci_probe['width']}x{ci_probe['height']}@{ci_probe['fps']:.2f})")
            except Exception:
                reusable = False
        if reusable:
            continue
        if args.assemble_only:
            raise SystemExit(f"--assemble-only: missing/invalid chunk {chunk_out}")

        log(f"── chunk {ci}/{len(chunks)}: '{ch['title']}' beats {a}..{b-1} "
            f"({len(local_beats)} beats, {ch_dur:.1f}s, canvas={canvas_dur:.1f}s cards={cards_dur:.1f}s) ──")
        chunk_label = f"chunk {ci}/{len(chunks)} '{ch['title']}' beats {a}..{b-1}"
        stage_name = "setup"
        try:
            stage_name = "setup"
            chunk_dir = work_tmp / f"chunk_{ci:02d}"
            if chunk_dir.exists():
                shutil.rmtree(chunk_dir, ignore_errors=True)
            chunk_dir.mkdir(parents=True, exist_ok=True)

            local_canvas = [z for z in local_beats if z["kind"] == "canvas"]
            local_cards = [z for z in local_beats if z["kind"] == "card"]
            workers = max(1, min(WORKER_CAP, args.workers))

            stage_name = "tts+bgm"
            stage_log(f"chunk{ci}/tts", f"TTS narration for {len(local_beats)} beats")
            # 1+2. narration + Music Brain mood BGM + audio mix for this chunk only
            clips = prepare_narration(local_beats, tts_cache)
            brain_dir = chunk_dir / "bgm_brain"
            playlist = mb.build_playlist(
                local_beats, total_dur=ch_dur, auto_source=True, ensure_all=False,
                chapters=[{"start": 0.0, "end": ch_dur, "title": ch.get("title") or f"chunk_{ci:02d}"}],
                log_fn=log,
            )
            bgm_bed = mb.build_bgm_bed(playlist, ch_dur, brain_dir, log_fn=log)
            log("Music Brain selected: " + " | ".join(
                f"{p['start']:.1f}-{p['end']:.1f}s {p['mood']} -> {Path(p['track_path']).name}"
                for p in playlist))
            stage_name = "mix"
            stage_log(f"chunk{ci}/mix", "building sidechain audio mix")
            mix_wav = build_mix(local_beats, clips, ch_dur, chunk_dir,
                                bgm_bed=bgm_bed, bgm_gain=1.0)
            del clips

            # 3. captions (local timestamps)
            stage_name = "captions"
            ass_path = chunk_dir / "captions.ass"
            build_ass(local_beats, ass_path)

            # 4. native 1280x720 keyframes + FFmpeg motion-comic encode for this chunk
            stage_name = "visuals"
            stage_log(f"chunk{ci}/visuals",
                      f"native keyframes canvas={len(local_canvas)} cards={len(local_cards)} "
                      f"(workers={workers})")
            stills = generate_beat_stills(local_beats, chunk_dir, workers=workers,
                                          mission_day=mission_day)
            stage_name = "encode"
            stage_log(f"chunk{ci}/encode",
                      f"FFmpeg motion + captions + mix -> {ch_frames} frames ({ch_dur:.1f}s)")
            tmp_out = chunk_dir / "chunk_encoded.mp4"
            render_motion_chunk(local_beats, stills, ass_path, mix_wav,
                                chunk_dir, tmp_out, ch_dur, ch_frames, workers=workers)
            # move finished chunk into chunks dir only after validation
            if chunk_out.exists():
                chunk_out.unlink()
            shutil.move(str(tmp_out), str(chunk_out))

            # 6. cleanup intermediates + PNG/JPG frames before next chunk
            stage_name = "cleanup"
            cleanup_after_chunk(work_root, chunk_dir)
        except SystemExit:
            raise
        except Exception as e:
            log(f"[CHUNK_ERROR] {chunk_label} failed during {stage_name}: "
                f"{type(e).__name__}: {e}")
            log(traceback.format_exc())
            raise RuntimeError(
                f"[CHUNK_ERROR] {chunk_label} failed during {stage_name}: {type(e).__name__}: {e}"
            ) from e

    # ── lossless stitch ─────────────────────────────────────────────────────
    if smoke:
        final_mp4 = OUT / "smoke" / "smoke_final.mp4"
    else:
        final_mp4 = OUT / "final_episode.mp4"
    stage_log("concat", f"stitching {len(chunk_paths)} chunks -> {final_mp4.name}")
    concat_chunks(chunk_paths, final_mp4, chunks_dir / "concat_list.txt")

    final_frames = probe_frames(final_mp4)
    final_dur = probe_duration(final_mp4)
    sinfo = probe_streams(final_mp4)
    min_bytes = 50_000 if smoke else 1_000_000
    log(f"final check: frames={final_frames} (expected {expected_total_frames}), "
        f"dur={final_dur:.2f}s (expected {expected_total_dur:.2f}s), bytes={sinfo['bytes']}, "
        f"video={sinfo['has_video']} audio={sinfo['has_audio']} {sinfo['width']}x{sinfo['height']}")
    if abs(final_frames - expected_total_frames) > 1 or abs(final_dur - expected_total_dur) > 0.55:
        raise RuntimeError("final episode duration/frame validation failed")
    if not sinfo["has_video"] or not sinfo["has_audio"]:
        raise RuntimeError(f"final episode missing stream: video={sinfo['has_video']} audio={sinfo['has_audio']}")
    if sinfo["error"]:
        raise RuntimeError(f"final episode ffprobe error: {sinfo['error']}")
    if sinfo["bytes"] < min_bytes:
        raise RuntimeError(f"final episode too small: {sinfo['bytes']} bytes < {min_bytes}")
    if not smoke and final_dur <= 30:
        raise RuntimeError(f"final episode duration too short: {final_dur:.1f}s")
    if args.minutes and final_dur > args.minutes * 60 + 45:
        raise RuntimeError(f"final episode {final_dur/60:.1f} min exceeds cap {args.minutes:.1f} min")
    stage_log("verify", f"final MP4 valid: {final_dur/60:.1f} min, {sinfo['bytes']/1e6:.1f} MB, "
                        f"{sinfo['width']}x{sinfo['height']}, audio={sinfo['has_audio']}")
    copy_final(final_mp4, smoke)

    # free chunk space after a validated full episode (keep in smoke / with --keep-chunks)
    if not smoke and not args.keep_chunks:
        for p in chunk_paths:
            try:
                p.unlink()
            except Exception:
                pass
        try:
            (chunks_dir / "concat_list.txt").unlink()
        except Exception:
            pass
        log("chunks removed after successful final concat (pass --keep-chunks to keep)")

    log(f"DONE in {(time.time()-t_start)/60:.1f} min (chunk renders; resumed chunks skipped)")
    print(f"FINAL_VIDEO={final_mp4}")
    print(f"EPISODE_PLAN={OUT / 'episode.json'}")


if __name__ == "__main__":
    main()
