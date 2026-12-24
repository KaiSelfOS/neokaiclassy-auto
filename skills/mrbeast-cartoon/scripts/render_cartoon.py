#!/usr/bin/env python3
"""MrBeast-style full-episode cartoon pipeline (low-RAM chunked rendering).

A 20-40+ minute episode is split into 4-5 minute chapters. Each chapter is
rendered, encoded (H.264 + AAC with burned Lilita One captions and -14 LUFS
audio) and cleaned up one chunk at a time, so the proot/Android box never has
to hold the whole film in RAM or on disk. Finished chunks are stitched
losslessly with FFmpeg concat (-c copy) into output/final_episode.mp4.

Per chunk:
  1. edge-tts narration (cached globally, tempo-fit to each beat slot)
  2. Music Brain BGM bed (mood acts, 1.5s acrossfade, per-mood LUFS) + voice +
     SFX with FFmpeg sidechain ducking -> mix.wav
  3. Remotion cards (--concurrency=1) for this chunk's 2.0s cards
  4. lemo-opuscar canvas film (--workers up to 3, ?start=&dur= query) -> 720p clip
  5. FFmpeg trim/concat beats + ASS captions + loudnorm -> encoded chunk mp4
  6. delete chunk intermediates, PNG/JPG frames and temp WAVs
After all chunks: lossless concat -> output/final_episode.mp4.

Usage:
  python3 scripts/generate_mrbeast_mission.py --minutes 30   # build script + thumbnail + metadata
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
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.ndimage import uniform_filter1d

import edge_tts

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE.parents[1]
if str(BASE / "scripts") not in sys.path:
    sys.path.insert(0, str(BASE / "scripts"))
import music_brain as mb
LEMO = BASE.parent / "lemo-opuscar"
SHOTCRAFT = BASE.parent / "video-shotcraft"
OUT = BASE / "output"
FILM = BASE / "film"
REMOTION = BASE / "remotion"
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
VOICE = "en-US-GuyNeural"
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

# Explicit hard timeouts (seconds) so no FFmpeg/Playwright/yt-dlp call can hang forever.
FFPROBE_TIMEOUT = 90
AUDIO_TIMEOUT = 180
MIX_TIMEOUT = 420
CARDS_TIMEOUT = 1200
CANVAS_TIMEOUT = int(os.environ.get("RENDER_CANVAS_TIMEOUT_SEC", "2100"))
ENCODE_TIMEOUT = 1200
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
# 3. generated inputs for the two renderers
def write_canvas_timeline(canvas_beats, total_dur, mission_day=3, calm=False):
    payload = {
        "duration": round(total_dur, 4),
        "fps": FPS,
        "calm": bool(calm),
        "beats": [
            {
                "id": b["id"],
                "dur": round(float(b.get("dur") or CANVAS_DUR), 4),
                "visual": b.get("visual", "miniature"),
                "scene": b.get("scene", "stadium"),
                "palette": b.get("palette", "gold"),
                "callout": b.get("callout", ""),
                "sub": b.get("sub", ""),
                "badge": b.get("badge") or f"DAY {mission_day}",
                "sfx": b.get("sfx"),
                "host_expr": b.get("host_expr"),
                "host_prop": b.get("host_prop"),
            }
            for b in canvas_beats
        ],
    }
    (FILM / "timeline.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"film/timeline.json: {len(canvas_beats)} canvas beats, {total_dur:.1f}s calm={bool(calm)}")


def write_cards_ts(card_beats):
    cards = []
    for b in card_beats:
        c = dict(b.get("card") or {})
        c["frames"] = CARD_FRAMES
        cards.append(c)
    ts = "// AUTO-GENERATED by scripts/render_cartoon.py — do not edit by hand\n"
    ts += f"export const FPS = {FPS};\n\n"
    ts += "export const CARDS = " + json.dumps(cards, ensure_ascii=False, indent=2) + ";\n"
    (REMOTION / "src" / "cards.generated.ts").write_text(ts, encoding="utf-8")
    log(f"remotion/src/cards.generated.ts: {len(cards)} cards")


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
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.601

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Pop,{FONT_ASS},84,&H00FFFFFF,&H00FFFFFF,&H00000000,&H99000000,0,0,0,0,100,100,1,0,1,9,2,2,80,80,64,1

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
# 5. chunked rendering
def render_cards(card_beats, work_dir, cards_out):
    if not card_beats:
        return None
    card_ids = [b.get("id") for b in card_beats]
    write_cards_ts(card_beats)
    remotion_bin = REMOTION / "node_modules" / ".bin" / "remotion"
    cmd = [str(remotion_bin), "render", "src/index.ts", "MrBeastCards", str(cards_out),
           "--codec=h264", "--crf=18", "--log=error", "--concurrency=1"]
    log(f"rendering {len(card_beats)} Remotion cards ({len(card_beats)*CARD_FRAMES} frames) "
        f"for beats {card_ids} …")
    env = dict(os.environ)
    env.setdefault("REMOTION_DISABLE_TELEMETRY", "1")
    t0 = time.time()
    try:
        run_checked(cmd, f"Remotion cards render beats={card_ids}", CARDS_TIMEOUT, cwd=str(REMOTION), env=env)
    except Exception as e:
        raise RuntimeError(f"cards render failed for beats {card_ids}: {e}") from e
    if not Path(cards_out).exists() or Path(cards_out).stat().st_size < 10_000:
        raise RuntimeError(
            f"Remotion cards render produced missing/empty output for beats {card_ids}: {cards_out}"
        )
    log(f"cards rendered in {time.time()-t0:.1f}s -> {cards_out.name}")
    return cards_out


def render_canvas(canvas_count, canvas_out, workers, canvas_start, canvas_dur):
    if canvas_count <= 0:
        return None
    # Keep memory bounded: max 3 parallel Chromium/ffmpeg workers.
    workers = max(1, min(3, int(workers)))
    q = f"start={canvas_start:.4f}&dur={canvas_dur:.4f}"
    cmd = ["node", "core/render/video.mjs", str(FILM), "--fps", str(FPS), "--workers", str(workers),
           "--size", "1280x720", "--out", str(canvas_out), "--q", q]
    log(f"rendering canvas chunk: {canvas_count} beats ({canvas_count*CANVAS_FRAMES} frames), "
        f"start={canvas_start:.2f}s dur={canvas_dur:.2f}s workers={workers}")
    t0 = time.time()
    timeout = max(300, min(CANVAS_TIMEOUT, int(120 + canvas_dur * 6)))
    try:
        run_checked(cmd, f"lemo canvas render ({canvas_dur:.0f}s, workers={workers})", timeout, cwd=str(LEMO))
    except Exception as e:
        raise RuntimeError(
            f"canvas render failed for {canvas_count} beats "
            f"({canvas_start:.2f}s..{canvas_start + canvas_dur:.2f}s, workers={workers}): {e}"
        ) from e
    if not Path(canvas_out).exists() or Path(canvas_out).stat().st_size < 10_000:
        raise RuntimeError(f"lemo canvas render produced missing/empty output: {canvas_out}")
    log(f"canvas chunk rendered in {time.time()-t0:.1f}s -> {canvas_out.name}")
    return canvas_out


# ─────────────────────────────────────────────────────────────────────────────
# 6. encode one chunk (video + captions + -14 LUFS audio) -> chunk mp4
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


def probe_streams(path) -> dict:
    """Return {'has_video','has_audio','width','height','duration','bytes'} using ffprobe."""
    info = {"has_video": False, "has_audio": False, "width": None, "height": None,
            "duration": 0.0, "bytes": 0, "error": None}
    try:
        info["bytes"] = Path(path).stat().st_size if Path(path).exists() else 0
    except Exception:
        pass
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,width,height", "-of", "json", str(path)],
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
            elif st.get("codec_type") == "audio":
                info["has_audio"] = True
    except subprocess.TimeoutExpired:
        info["error"] = f"ffprobe timed out after {FFPROBE_TIMEOUT}s"
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def encode_chunk(beats, canvas_mp4, cards_mp4, ass_path: Path, mix_wav: Path,
                 work_dir: Path, chunk_out: Path, total_dur: float, expected_frames: int):
    input_args = []
    cidx = kidx = None
    if canvas_mp4:
        cidx = len(input_args) // 2
        input_args += ["-i", str(canvas_mp4)]
    if cards_mp4:
        kidx = len(input_args) // 2
        input_args += ["-i", str(cards_mp4)]
    aidx = len(input_args) // 2
    input_args += ["-i", str(mix_wav)]

    src_ranges = {}
    if canvas_mp4:
        src_ranges["canvas"] = probe_video_info(canvas_mp4)
    if cards_mp4:
        src_ranges["card"] = probe_video_info(cards_mp4)
    log(f"encode sources: canvas={src_ranges.get('canvas')} cards={src_ranges.get('card')}")

    lines = []
    concat_labels = []
    for i, b in enumerate(beats):
        bid = b.get("id", f"idx{i}")
        try:
            if b["kind"] == "canvas":
                src, label = cidx, b["canvas_frame"]
            else:
                src, label = kidx, b["card_frame"]
            if src is None:
                raise RuntimeError(f"missing render for {b['kind']} beat {bid}")
            fe = label + b["frames"]
            pix, rng = src_ranges[b["kind"]]
            is_full = str(pix).startswith("yuvj") or str(rng).lower() in ("pc", "full", "jpeg")
            if is_full:
                norm = ("scale=1920:1080:flags=lanczos:in_range=full:out_range=tv:"
                        "in_color_matrix=bt601:out_color_matrix=bt709,format=yuv420p")
            else:
                norm = ("scale=1920:1080:flags=lanczos:in_range=tv:out_range=tv:"
                        "in_color_matrix=bt709:out_color_matrix=bt709,format=yuv420p")
            lines.append(
                f"[{src}:v]trim=start_frame={label}:end_frame={fe},setpts=PTS-STARTPTS,"
                f"{norm},setsar=1[v{i}]"
            )
        except Exception as e:
            raise RuntimeError(
                f"encode filter build failed at beat {bid} ({b.get('kind')}): {type(e).__name__}: {e}"
            ) from e
        concat_labels.append(f"[v{i}]")
    lines.append("".join(concat_labels) + f"concat=n={len(beats)}:v=1:a=0[cat]")
    fonts_rel = os.path.relpath(FONT_DIR, work_dir)
    lines.append(
        f"[cat]fps={FPS},ass={ass_path.name}:fontsdir={fonts_rel},format=yuv420p[vout]"
    )
    lines.append(
        f"[{aidx}:a]aresample={SR},aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts=stereo[aout]"
    )
    filt = ";\n".join(lines)
    (work_dir / "encode_filter.txt").write_text(filt, encoding="utf-8")

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
        *input_args, "-filter_complex", filt,
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", CHUNK_PRESET, "-threads", "0", "-crf", CHUNK_CRF,
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709",
        "-color_primaries", "bt709", "-color_trc", "bt709",
        "-r", str(FPS), "-g", str(FPS * 2), "-keyint_min", str(FPS * 2),
        "-sc_threshold", "0", "-profile:v", "high", "-level", "4.1",
        "-c:a", "aac", "-b:a", AUDIO_BITRATE, "-ar", str(SR), "-ac", "2",
        "-t", f"{total_dur:.6f}", "-movflags", "+faststart", str(chunk_out),
    ]
    log(f"encoding chunk -> {chunk_out.name} ({total_dur:.1f}s, {expected_frames} frames) …")
    t0 = time.time()
    enc_timeout = max(300, min(ENCODE_TIMEOUT, int(180 + total_dur * 5)))
    run_checked(cmd, f"ffmpeg chunk encode ({total_dur:.0f}s, preset={CHUNK_PRESET})",
                enc_timeout, cwd=str(work_dir))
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
    log(f"chunk encoded in {time.time()-t0:.1f}s -> {chunk_out.name} "
        f"({human_mb(chunk_out):.1f} MB, {frames}f, {dur:.2f}s)")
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

    timeline_path = FILM / "timeline.json"
    orig_timeline = timeline_path.read_bytes() if timeline_path.exists() else None
    canvas_out = work_dir / "canvas_quality.mp4"
    try:
        write_canvas_timeline(local_beats, seconds, mission_day=mission_day, calm=True)
        render_canvas(len(local_beats), canvas_out, max(1, min(2, workers)), 0.0, seconds)
    finally:
        if orig_timeline is not None:
            timeline_path.write_bytes(orig_timeline)
        elif timeline_path.exists():
            try:
                timeline_path.unlink()
            except Exception:
                pass

    stage_log("quality-test", f"encoding {seconds:.0f}s preview …")
    out_mp4 = OUT / f"music_brain_test_{int(round(seconds))}s.mp4"
    encode_chunk(local_beats, canvas_out, None, ass_path, mix_wav, work_dir,
                 out_mp4, seconds, total_frames)
    final_frames = probe_frames(out_mp4)
    final_dur = probe_duration(out_mp4)
    pix, rng = probe_video_info(out_mp4)
    sinfo = probe_streams(out_mp4)
    lufs = measure_loudness(out_mp4)
    log(f"QUALITY CHECK: frames={final_frames}/{total_frames} dur={final_dur:.2f}s/{seconds:.2f}s "
        f"pix_fmt={pix} range={rng} loudness={lufs} LUFS bytes={sinfo['bytes']} "
        f"video={sinfo['has_video']} audio={sinfo['has_audio']}")
    if final_frames != total_frames or abs(final_dur - seconds) > 0.2:
        raise RuntimeError("quality test duration/frame validation failed")
    if pix != "yuv420p":
        raise RuntimeError(f"quality test output pix_fmt is {pix}, expected yuv420p")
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
    ap.add_argument("--workers", type=int, default=1,
                    help="canvas render browser workers (default 1; max 3 for memory safety)")
    ap.add_argument("--remotion-concurrency", type=int, default=1, help="(reserved; Remotion always runs --concurrency=1)")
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

    # full timeline once (canvas chunks are addressed by absolute canvas start/dur via ?start=&dur=)
    all_canvas_beats = [b for b in scenes if b.get("kind", "canvas") != "card"]
    write_canvas_timeline(all_canvas_beats, len(all_canvas_beats) * CANVAS_DUR, mission_day)
    all_card_beats = [b for b in scenes if b.get("kind", "canvas") == "card"]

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
        f"workers={max(1, min(3, args.workers))}")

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
                if abs(cf - ch_frames) <= 1 and abs(cd - ch_dur) <= 0.35:
                    reusable = True
                    log(f"chunk {ci}/{len(chunks)} '{ch['title']}': REUSING valid {chunk_out.name} "
                        f"({human_mb(chunk_out):.1f} MB, {cf}f, {cd:.2f}s)")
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
            canvas_before = sum(1 for z in selected[:a] if z.get("kind") != "card")
            canvas_start = canvas_before * CANVAS_DUR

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

            # 4. render canvas + cards for this chunk
            stage_name = "visuals"
            stage_log(f"chunk{ci}/visuals", f"canvas={len(local_canvas)} cards={len(local_cards)}")
            canvas_out = chunk_dir / "canvas_chunk.mp4" if local_canvas else None
            cards_out = chunk_dir / "cards_chunk.mp4" if local_cards else None
            if canvas_out is not None:
                render_canvas(len(local_canvas), canvas_out, max(1, min(3, args.workers)),
                              canvas_start, canvas_dur)
            if cards_out is not None:
                render_cards(local_cards, chunk_dir, cards_out)
            if args.remotion_concurrency != 1:
                log("note: Remotion concurrency is fixed at 1 for low-RAM safety")

            # 5. encode chunk (captions baked + loudnorm audio)
            stage_name = "encode"
            stage_log(f"chunk{ci}/encode", f"muxing {ch_frames} frames ({ch_dur:.1f}s)")
            tmp_out = chunk_dir / "chunk_encoded.mp4"
            encode_chunk(local_beats, canvas_out, cards_out, ass_path, mix_wav,
                         chunk_dir, tmp_out, ch_dur, ch_frames)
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

    # restore full episode cards.ts for the repo after chunk renders
    write_cards_ts(all_card_beats)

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
