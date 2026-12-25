#!/usr/bin/env python3
"""Shorts audio layer — 1.0x human TTS, breathing pauses, gentle SFX, ducked BGM (-14 LUFS).

Reads config/shorts_style.json for all timing / loudness / SFX / BGM style settings.
No paid APIs, no paid music: uses edge-tts, tiny synthesized SFX WAVs and either
(a) Music Brain high-energy challenge synth beat (audio.bgm.style =
"high_energy_challenge") or (b) cached Music Brain mood tracks under
assets/bgm/<mood>/ for the legacy warm-mood path.
All temporary audio lives inside the caller's work dir (cleaned by shorts_render).
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import subprocess
import time
import wave
from pathlib import Path

import numpy as np

import music_brain as mb

BASE = Path(__file__).resolve().parents[1]
ASSETS = BASE / "assets"
BGM_DIR = ASSETS / "bgm"
SR = 48000
# Locked high-energy American English voice for US audience TTS.
VOICE = "en-US-ChristopherNeural"


class ShortsAudioError(RuntimeError):
    pass


def log(msg: str) -> None:
    print(f"[shorts_audio] {msg}", flush=True)


def _run(cmd: list[str], timeout: int = 300, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=timeout)


def write_wav(path: Path, arr: np.ndarray, sr: int = SR) -> None:
    """Write float32 [-1, 1] array (mono or stereo) as PCM16 WAV using stdlib."""
    x = np.asarray(arr, dtype=np.float32)
    if x.ndim == 1:
        x = x[:, None]
    pcm = np.clip(x, -1.0, 1.0)
    pcm = np.round(pcm * 32767.0).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(pcm.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def decode_audio(path: Path, sr: int = SR, ac: int = 1) -> np.ndarray:
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", str(ac), "-ar", str(sr), "pipe:1"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
    )
    if r.returncode != 0:
        raise ShortsAudioError(f"decode failed for {path.name}: {(r.stderr or b'').decode(errors='ignore')[-300:]}")
    x = np.frombuffer(r.stdout, dtype=np.float32)
    if ac > 1:
        x = x.reshape(-1, ac)
    return x.copy()


def trim_silence(x: np.ndarray, sr: int = SR, threshold: float = 0.0045,
                 pad_head: float = 0.015, pad_tail: float = 0.045) -> tuple[np.ndarray, float, float]:
    """Trim leading/trailing quiet audio; returns (trimmed, start_sec, end_sec)."""
    if len(x) == 0:
        return x, 0.0, 0.0
    env = np.abs(x if x.ndim == 1 else x.mean(axis=1))
    idx = np.where(env > threshold)[0]
    if len(idx) == 0:
        return x[:0], 0.0, 0.0
    start = max(0, int(idx[0] - pad_head * sr))
    end = min(len(x), int(idx[-1] + 1 + pad_tail * sr))
    return x[start:end].copy(), start / sr, end / sr


def measure_loudness(path: Path) -> dict:
    """Measure integrated LUFS + true peak via FFmpeg ebur128."""
    out = {"lufs": None, "peak_db": None, "lra": None}
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
             "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=180,
        )
        txt = r.stderr or ""
        lufs = re.findall(r"I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", txt)
        peaks = re.findall(r"Peak:\s+(-?\d+(?:\.\d+)?)\s+dBFS", txt)
        lras = re.findall(r"LRA:\s+(-?\d+(?:\.\d+)?)\s+LU", txt)
        if lufs:
            out["lufs"] = round(float(lufs[-1]), 2)
        if peaks:
            out["peak_db"] = round(float(peaks[-1]), 2)
        if lras:
            out["lra"] = round(float(lras[-1]), 2)
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
    return out


def _clean_tts_text(text: str) -> str:
    t = str(text or "").replace("—", ", ").replace("–", ", ")
    t = re.sub(r"\s+", " ", t).strip()
    return t


async def _tts_line(text: str, out_mp3: Path, voice: str, rate: str, pitch: str,
                    volume: str, sem: asyncio.Semaphore) -> list[dict]:
    import edge_tts
    last = None
    async with sem:
        for attempt in range(4):
            try:
                comm = edge_tts.Communicate(
                    text, voice, rate=rate, pitch=pitch, volume=volume, boundary="WordBoundary",
                )
                audio = bytearray()
                words: list[dict] = []
                async for ch in comm.stream():
                    ctype = ch.get("type")
                    if ctype == "audio":
                        audio.extend(ch.get("data") or b"")
                    elif ctype == "WordBoundary":
                        off = float(ch.get("offset") or 0) / 1e7
                        dur = float(ch.get("duration") or 0) / 1e7
                        words.append({"text": str(ch.get("text") or "").strip(),
                                      "start": off, "end": off + dur})
                if len(audio) < 1200:
                    raise RuntimeError("edge-tts returned empty audio")
                out_mp3.write_bytes(bytes(audio))
                return words
            except Exception as e:  # network hiccup -> retry
                last = e
                await asyncio.sleep(1.0 * (attempt + 1))
        raise ShortsAudioError(f"edge-tts failed for {text[:60]!r}: {last}")


def synthesize_story_tts(story: dict, work_dir: Path, cfg: dict) -> list[dict]:
    """Synthesize each story line at strict 1.0x speed (rate +0%) with word timings."""
    work_dir.mkdir(parents=True, exist_ok=True)
    story_cfg = cfg["story"]
    voice = story.get("voice") or story_cfg.get("voice") or VOICE
    if not str(voice).startswith("en-US-"):
        voice = VOICE
    rate = story.get("rate") or story_cfg.get("rate") or "+0%"
    pitch = story_cfg.get("pitch") or "+0Hz"
    volume = story_cfg.get("volume") or "+0%"
    if rate not in ("+0%", "-0%", "0%"):
        # Pacing contract: strictly 1.0x speed.
        rate = "+0%"
    lines = story["lines"]
    sem = asyncio.Semaphore(3)

    async def run():
        tasks = []
        for i, line in enumerate(lines):
            mp3 = work_dir / f"tts_line_{i:02d}.mp3"
            tasks.append(_tts_line(_clean_tts_text(line["text"]), mp3, voice, rate, pitch, volume, sem))
        return await asyncio.gather(*tasks)

    t0 = time.time()
    raw_words_list = asyncio.run(run())
    results = []
    for i, (line, raw_words) in enumerate(zip(lines, raw_words_list)):
        mp3 = work_dir / f"tts_line_{i:02d}.mp3"
        raw = decode_audio(mp3, ac=1)
        trimmed, trim_start, trim_end = trim_silence(raw)
        if len(trimmed) < 800:
            raise ShortsAudioError(f"empty TTS audio for line {i}: {line['text'][:60]!r}")
        trim_dur = len(trimmed) / SR
        # tiny fades to prevent clicks
        f = min(int(0.006 * SR), len(trimmed) // 4)
        if f > 0:
            trimmed[:f] *= np.linspace(0.0, 1.0, f, dtype=np.float32)
            trimmed[-f:] *= np.linspace(1.0, 0.0, f, dtype=np.float32)
        words = []
        for rw in raw_words:
            st = max(0.0, float(rw["start"]) - trim_start)
            en = max(st, float(rw["end"]) - trim_start)
            if st >= trim_dur + 0.05:
                continue
            words.append({"text": rw["text"], "start": round(min(st, trim_dur), 4),
                          "end": round(min(en, trim_dur), 4)})
        if not words:
            toks = re.findall(r"\S+", line["text"])
            wsum = sum(len(t) + 1.5 for t in toks) or 1.0
            cur = 0.0
            for tok in toks:
                dur = trim_dur * (len(tok) + 1.5) / wsum
                words.append({"text": re.sub(r"[^\w'$]", "", tok) or tok,
                              "start": round(cur, 4), "end": round(cur + dur, 4)})
                cur += dur
        results.append({
            "index": i,
            "role": line["role"],
            "text": line["text"],
            "audio": trimmed,
            "duration": round(trim_dur, 4),
            "words": words,
            "raw_duration": round(len(raw) / SR, 3),
            "trim_start": round(trim_start, 3),
        })
    log(f"TTS: {len(lines)} lines via {voice} rate {rate} (1.0x) in {time.time() - t0:.1f}s, "
        f"speech total {sum(r['duration'] for r in results):.2f}s")
    return results


def plan_timeline(story: dict, tts_results: list[dict], cfg: dict,
                  target_duration: float | None = None) -> dict:
    """Place lines with config-bound breathing pauses and exact target duration."""
    pauses = cfg["pauses"]
    story_cfg = cfg["story"]
    n = len(tts_results)
    if n == 0:
        raise ShortsAudioError("no TTS lines to plan")
    norm_lo, norm_hi = [x / 1000.0 for x in pauses["normal_range_ms"]]
    dram_lo, dram_hi = [x / 1000.0 for x in pauses["dramatic_range_ms"]]
    lead_lo, lead_hi = [x / 1000.0 for x in pauses["lead_in_range_ms"]]
    tail_lo, tail_hi = [x / 1000.0 for x in pauses["tail_range_ms"]]
    dramatic_roles = set(story_cfg.get("dramatic_before_roles") or ["reveal", "closing"])

    gaps: list[dict] = []
    for i in range(n - 1):
        nxt = story["lines"][i + 1]
        kind = "dramatic" if (nxt.get("role") in dramatic_roles or nxt.get("pause_before") == "dramatic") else "normal"
        gaps.append({"after_line": i, "kind": kind,
                     "min": dram_lo if kind == "dramatic" else norm_lo,
                     "max": dram_hi if kind == "dramatic" else norm_hi})
    speech_total = sum(float(r["duration"]) for r in tts_results)
    gap_min_total = sum(g["min"] for g in gaps)
    gap_max_total = sum(g["max"] for g in gaps)
    total_min = speech_total + gap_min_total + lead_lo + tail_lo
    total_max = speech_total + gap_max_total + lead_hi + tail_hi
    req = float(target_duration or story.get("target_duration_sec") or story_cfg.get("target_duration_sec") or 35.0)
    max_dur = float(story_cfg.get("max_duration_sec") or 58.0)

    if req <= total_min:
        total = total_min + 0.04
        alpha = 0.0
        tail = tail_lo
    elif req <= total_max:
        total = req
        alpha = (req - total_min) / max(1e-9, total_max - total_min)
        tail = tail_lo + alpha * (tail_hi - tail_lo)
    else:
        alpha = 1.0
        total = min(max_dur, req)
        tail = tail_lo + alpha * (tail_hi - tail_lo)
        if total > total_max:
            tail += total - total_max  # extra quiet tail/visual linger (no extra mid-sentence pauses)
    lead = lead_lo + alpha * (lead_hi - lead_lo)
    # gentle deterministic variation inside the configured ranges (still strictly bounded)
    for i, g in enumerate(gaps):
        base = g["min"] + alpha * (g["max"] - g["min"])
        wiggle = (0.03 if i % 2 == 0 else -0.03) * (g["max"] - g["min"])
        g["sec"] = float(min(g["max"], max(g["min"], base + wiggle)))

    # enforce exact total by adjusting the unconstrained tail hold only
    used = lead + speech_total + sum(g["sec"] for g in gaps)
    tail = max(tail_lo, total - used)
    actual_total = used + tail
    if target_duration and req > total_max and actual_total < req:
        actual_total = req
        tail = req - used

    timeline_lines = []
    t = lead
    for i, (line, res, g) in enumerate(zip(story["lines"], tts_results, gaps + [None])):
        sp_dur = float(res["duration"])
        start = t
        end = start + sp_dur
        words_abs = []
        for w in res["words"]:
            words_abs.append({
                "text": w["text"],
                "start": round(start + min(float(w["start"]), sp_dur), 4),
                "end": round(start + min(max(float(w["end"]), float(w["start"])), sp_dur), 4),
            })
        timeline_lines.append({
            "index": i,
            "role": line["role"],
            "text": line["text"],
            "start": round(start, 4),
            "end": round(end, 4),
            "speech_dur": round(sp_dur, 4),
            "words": words_abs,
            "gap_after_sec": round(g["sec"], 4) if g else round(tail, 4),
            "gap_after_kind": g["kind"] if g else "tail",
        })
        t = end + (g["sec"] if g else tail)
    total = round(actual_total if actual_total > 0 else t, 4)
    timeline = {
        "duration": round(float(total), 4),
        "lead_in_sec": round(lead, 4),
        "tail_sec": round(float(total - (timeline_lines[-1]["end"] if timeline_lines else 0)), 4),
        "speech_total_sec": round(speech_total, 4),
        "normal_pause_ms": round(float(np.mean([g["sec"] for g in gaps if g["kind"] == "normal"] or [norm_lo])) * 1000, 1),
        "dramatic_pause_ms": round(float(np.mean([g["sec"] for g in gaps if g["kind"] == "dramatic"] or [dram_lo])) * 1000, 1),
        "lines": timeline_lines,
        "gaps": [{"after_line": g["after_line"], "kind": g["kind"], "sec": round(g["sec"], 4)} for g in gaps],
        "speed": 1.0,
    }
    if timeline["duration"] > max_dur + 0.2:
        raise ShortsAudioError(f"story TTS+pauses too long: {timeline['duration']:.2f}s > {max_dur}s")
    return timeline


def compute_scene_times(total_duration: float, cfg: dict) -> list[float]:
    """Return scene boundary times (n+1 floats), each main hold >= min_scene_hold_sec."""
    pacing = cfg["pacing"]
    min_hold = float(pacing.get("min_scene_hold_sec") or 3.5)
    target_hold = float(pacing.get("target_scene_hold_sec") or 3.9)
    if total_duration <= 0:
        return [0.0]
    n = max(1, int(round(total_duration / target_hold)))
    max_n = max(1, int(math.floor(total_duration / min_hold + 1e-6)))
    n = max(1, min(n, max_n))
    hold = total_duration / n
    while n > 1 and hold < min_hold - 1e-6:
        n -= 1
        hold = total_duration / n
    return [round(i * hold, 4) for i in range(n + 1)]


# ─────────────────────────────────────────────────────────────────────────────
# Soft synthetic SFX (tiny cached WAVs, zero paid libraries)
def ensure_sfx_assets(cfg: dict) -> dict[str, Path]:
    sfx_cfg = (cfg.get("audio") or {}).get("sfx") or {}
    cache_dir = BASE / str(sfx_cfg.get("cache_dir") or "assets/sfx")
    cache_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "whoosh": cache_dir / str((sfx_cfg.get("whoosh") or {}).get("file") or "shorts_gentle_whoosh.wav"),
        "pop": cache_dir / str((sfx_cfg.get("pop") or {}).get("file") or "shorts_soft_pop.wav"),
        "riser": cache_dir / str((sfx_cfg.get("riser") or {}).get("file") or "shorts_soft_riser.wav"),
    }
    if all(p.exists() and p.stat().st_size > 4000 for p in paths.values()):
        return paths

    rng = np.random.default_rng(20261218)
    # 1) gentle whoosh (0.55s): soft filtered noise with smooth swell + subtle stereo pan
    dur = 0.55
    n = int(dur * SR)
    t = np.linspace(0.0, 1.0, n, dtype=np.float32)
    noise = rng.standard_normal(n).astype(np.float32)
    # simple moving-average lowpass twice for airy smoothness
    k = 48
    kernel = np.ones(k, dtype=np.float32) / k
    smooth = np.convolve(noise, kernel, mode="same").astype(np.float32)
    smooth = np.convolve(smooth, kernel, mode="same").astype(np.float32)
    env = np.sin(np.pi * t) ** 2 * (1.0 - 0.15 * t)
    whoosh_mono = smooth * env
    pan = np.linspace(0.72, 1.0, n, dtype=np.float32) * (1.0 - 0.28 * t)
    l = whoosh_mono * pan
    r = whoosh_mono * (1.62 - pan)
    whoosh = np.stack([l, r], axis=1).astype(np.float32)
    whoosh *= 0.55 / (np.max(np.abs(whoosh)) + 1e-6)
    write_wav(paths["whoosh"], whoosh)

    # 2) subtle soft pop (0.16s): pitch-dropping sine tap
    dur = 0.16
    n = int(dur * SR)
    tt = np.arange(n, dtype=np.float32) / SR
    f = 620.0 * np.exp(-tt * 11.0) + 240.0
    phase = 2.0 * np.pi * np.cumsum(f) / SR
    env = np.exp(-tt * 26.0) * (1.0 - np.exp(-tt * 900.0))
    pop = np.sin(phase) * env
    pop += 0.25 * np.sin(phase * 2.0) * np.exp(-tt * 40.0) * (1.0 - np.exp(-tt * 500.0))
    pop[-int(0.008 * SR):] *= np.linspace(1.0, 0.0, int(0.008 * SR), dtype=np.float32)
    pop_st = np.stack([pop, pop], axis=1).astype(np.float32)
    pop_st *= 0.50 / (np.max(np.abs(pop_st)) + 1e-6)
    write_wav(paths["pop"], pop_st)

    # 3) soft riser (1.7s): airy rising tone + shimmer, fades cleanly into reveal
    dur = 1.7
    n = int(dur * SR)
    t = np.linspace(0.0, 1.0, n, dtype=np.float32)
    f = 170.0 + 260.0 * (t ** 1.6)
    phase = 2.0 * np.pi * np.cumsum(f) / SR
    tone = 0.6 * np.sin(phase) + 0.25 * np.sin(phase * 1.5)
    air = rng.standard_normal(n).astype(np.float32)
    air = np.convolve(air, np.ones(64, dtype=np.float32) / 64, mode="same").astype(np.float32)
    env = (t ** 2.1) * (1.0 - np.exp(-t * 30.0))
    out_f = min(int(0.10 * SR), n // 4)
    riser_mono = (tone + 0.5 * air * (0.5 + 0.5 * t)) * env
    riser_mono[-out_f:] *= np.linspace(1.0, 0.0, out_f, dtype=np.float32)
    riser_st = np.stack([riser_mono, riser_mono], axis=1).astype(np.float32)
    riser_st *= 0.52 / (np.max(np.abs(riser_st)) + 1e-6)
    write_wav(paths["riser"], riser_st)
    log(f"SFX cache generated: {', '.join(p.name for p in paths.values())}")
    return paths


def _load_sfx(path: Path, cfg: dict) -> np.ndarray:
    x = decode_audio(path, sr=SR, ac=2)
    if len(x) and np.max(np.abs(x)) > 1e-6:
        x = x / np.float32(np.max(np.abs(x)))
    return x.astype(np.float32)


def build_voice_track(timeline: dict, tts_results: list[dict], work_dir: Path, cfg: dict) -> Path:
    sr = int((cfg.get("audio") or {}).get("sample_rate") or SR)
    n = int(round(float(timeline["duration"]) * sr))
    voice = np.zeros((n, 2), dtype=np.float32)
    for tl, res in zip(timeline["lines"], tts_results):
        x = np.asarray(res["audio"], dtype=np.float32).reshape(-1)
        if len(x) == 0:
            continue
        f = min(int(0.006 * sr), len(x) // 4)
        if f > 0:
            x = x.copy()
            x[:f] *= np.linspace(0.0, 1.0, f, dtype=np.float32)
            x[-f:] *= np.linspace(1.0, 0.0, f, dtype=np.float32)
        st = int(round(float(tl["start"]) * sr))
        en = min(n, st + len(x))
        if en > st:
            seg = x[: en - st]
            voice[st:en, 0] += seg
            voice[st:en, 1] += seg
    peak = float(np.max(np.abs(voice))) if n else 0.0
    target_peak = float((cfg.get("audio") or {}).get("voice_peak") or 0.9)
    if peak > 1e-6:
        voice *= np.float32(target_peak / peak)
    voice_path = work_dir / "voice.wav"
    write_wav(voice_path, voice, sr)
    return voice_path


def build_sfx_track(timeline: dict, scene_times: list[float], work_dir: Path, cfg: dict) -> Path | None:
    sfx_cfg = (cfg.get("audio") or {}).get("sfx") or {}
    if not sfx_cfg.get("enabled", True):
        return None
    paths = ensure_sfx_assets(cfg)
    sr = int((cfg.get("audio") or {}).get("sample_rate") or SR)
    n = int(round(float(timeline["duration"]) * sr))
    buf = np.zeros((n, 2), dtype=np.float32)
    cache: dict[str, np.ndarray] = {}

    def get(kind: str) -> np.ndarray:
        if kind not in cache:
            cache[kind] = _load_sfx(paths[kind], cfg)
        return cache[kind]

    def add(kind: str, at: float, gain: float) -> None:
        x = get(kind)
        i0 = max(0, int(round(at * sr)))
        if i0 >= n or len(x) == 0:
            return
        i1 = min(n, i0 + len(x))
        buf[i0:i1] += x[: i1 - i0] * np.float32(max(0.0, gain))

    whoosh_cfg = sfx_cfg.get("whoosh") or {}
    if whoosh_cfg.get("at_scene_changes", True):
        for st in scene_times[1:]:
            add("whoosh", st - 0.06, float(whoosh_cfg.get("gain") or 0.16))
    pop_cfg = sfx_cfg.get("pop") or {}
    pop_roles = set(pop_cfg.get("roles") or ["hook", "reveal", "closing"])
    for ln in timeline["lines"]:
        if ln["role"] in pop_roles:
            add("pop", float(ln["start"]) + 0.015, float(pop_cfg.get("gain") or 0.15))
    riser_cfg = sfx_cfg.get("riser") or {}
    riser_roles = set(riser_cfg.get("before_roles") or ["reveal"])
    for ln in timeline["lines"]:
        if ln["role"] in riser_roles:
            lead = float(riser_cfg.get("lead_sec") or 1.7)
            add("riser", max(0.0, float(ln["start"]) - lead), float(riser_cfg.get("gain") or 0.13))
    sfx_path = work_dir / "sfx.wav"
    write_wav(sfx_path, buf, sr)
    return sfx_path


def _resolve_mood_track(mood: str) -> Path | None:
    p = BGM_DIR / mood / f"{mood}.mp3"
    if p.exists() and p.stat().st_size > 10000:
        return p
    legacy = BGM_DIR / f"{mood}.mp3"
    if legacy.exists() and legacy.stat().st_size > 10000:
        return legacy
    return None


def _normalize_segment(raw: Path, out: Path, target_lufs: float, fade_in: float,
                       fade_out: float, dur: float, cfg: dict) -> Path:
    info = measure_loudness(raw)
    lufs = info.get("lufs")
    peak = info.get("peak_db")
    if lufs is None:
        gain_db = -12.0
    else:
        gain_db = target_lufs - lufs
    if peak is not None:
        gain_db = min(gain_db, -2.0 - peak)
    gain_db = max(-24.0, min(12.0, gain_db))
    filters = [f"volume={gain_db:.2f}dB"]
    if fade_in > 0:
        filters.append(f"afade=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0:
        filters.append(f"afade=t=out:st={max(0.0, dur - fade_out):.3f}:d={fade_out:.3f}")
    r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw),
              "-af", ",".join(filters), "-ar", str(SR), "-ac", "2",
              "-c:a", "pcm_s16le", str(out)], timeout=180)
    if r.returncode != 0 or not out.exists():
        raise ShortsAudioError(f"BGM normalize failed: {(r.stderr or '')[-400:]}")
    return out


def _challenge_twist_times(timeline: dict | None, bgm_cfg: dict) -> list[float]:
    roles = {str(r).lower() for r in (bgm_cfg.get("twist_roles") or ["turn", "twist", "reveal"])}
    times = []
    for ln in (timeline or {}).get("lines") or []:
        if str(ln.get("role") or "").lower() in roles:
            try:
                times.append(round(float(ln.get("start") or 0.0), 3))
            except Exception:
                pass
    return sorted(set(times))


def _build_challenge_bgm_bed(total_dur: float, work_dir: Path, cfg: dict,
                             timeline: dict | None, bgm_cfg: dict) -> Path:
    """High-energy Music Brain challenge beat -> normalized stereo BGM bed."""
    style = str(bgm_cfg.get("style") or "high_energy_challenge").strip().lower()
    params = {
        "bpm": bgm_cfg.get("bpm", 134.0),
        "root_midi": bgm_cfg.get("root_midi", 41),
        "energy": bgm_cfg.get("energy", 1.0),
        "switch_at_pct": bgm_cfg.get("switch_at_pct", 0.62),
        "tension_build_sec": bgm_cfg.get("tension_build_sec", 1.5),
        "tension_gain": bgm_cfg.get("tension_gain", 0.62),
    }
    twist_times = _challenge_twist_times(timeline, bgm_cfg)
    raw_arr = mb.synthesize_challenge_bgm(total_dur, params=params,
                                          twist_times=twist_times, sr=SR)
    raw_path = work_dir / "bgm_challenge_raw.wav"
    write_wav(raw_path, raw_arr, SR)
    target_lufs = float(bgm_cfg.get("bed_target_lufs") or -23.0)
    fade_in = float(bgm_cfg.get("fade_in_sec") or 0.45)
    fade_out = float(bgm_cfg.get("fade_out_sec") or 1.1)
    bed = _normalize_segment(raw_path, work_dir / "bgm_bed.wav", target_lufs,
                             fade_in, fade_out, total_dur, cfg)
    info = measure_loudness(bed)
    twist_desc = ", ".join(f"{t:.2f}s" for t in twist_times) or "none"
    log(f"BGM bed: {style} synth @ {float(params['bpm']):.0f} BPM, payoff drop @ "
        f"{float(total_dur) * float(params['switch_at_pct']):.1f}s, twist builds @ {twist_desc}, "
        f"bed {info.get('lufs')} LUFS target {target_lufs}")
    return bed


def build_bgm_bed(total_dur: float, work_dir: Path, cfg: dict,
                  timeline: dict | None = None) -> Path | None:
    bgm_cfg = (cfg.get("audio") or {}).get("bgm") or {}
    if not bgm_cfg.get("enabled", True):
        return None
    style = str(bgm_cfg.get("style") or "").strip().lower()
    if style in mb.CHALLENGE_STYLE_PRESETS:
        return _build_challenge_bgm_bed(total_dur, work_dir, cfg, timeline, bgm_cfg)
    moods = [m for m in (bgm_cfg.get("moods") or []) if _resolve_mood_track(str(m))]
    if not moods:
        log("BGM: no cached mood tracks in assets/bgm — continuing without BGM")
        return None
    track1 = _resolve_mood_track(str(moods[0]))
    track2 = _resolve_mood_track(str(moods[1])) if len(moods) > 1 else None
    target_lufs = float(bgm_cfg.get("bed_target_lufs") or -23.0)
    fade_in = float(bgm_cfg.get("fade_in_sec") or 0.45)
    fade_out = float(bgm_cfg.get("fade_out_sec") or 1.1)
    fade = float(bgm_cfg.get("crossfade_sec") or 1.8)
    switch = float(total_dur) * float(bgm_cfg.get("switch_at_pct") or 0.62)
    if track2 is None or switch <= 0.6 or switch >= total_dur - 0.6:
        raw = work_dir / "bgm_single_raw.wav"
        r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                  "-stream_loop", "-1", "-i", str(track1),
                  "-t", f"{total_dur:.4f}", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", str(raw)])
        if r.returncode != 0:
            raise ShortsAudioError(f"BGM trim failed: {(r.stderr or '')[-300:]}")
        return _normalize_segment(raw, work_dir / "bgm_bed.wav", target_lufs, fade_in, fade_out,
                                  total_dur, cfg)
    d1 = switch + fade / 2.0
    d2 = total_dur - switch + fade / 2.0
    seg1_raw = work_dir / "bgm_seg1_raw.wav"
    seg2_raw = work_dir / "bgm_seg2_raw.wav"
    for src, raw, dur in ((track1, seg1_raw, d1), (track2, seg2_raw, d2)):
        r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                  "-stream_loop", "-1", "-i", str(src),
                  "-t", f"{dur:.4f}", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", str(raw)])
        if r.returncode != 0:
            raise ShortsAudioError(f"BGM segment failed: {(r.stderr or '')[-300:]}")
    seg1 = _normalize_segment(seg1_raw, work_dir / "bgm_seg1.wav", target_lufs,
                              fade_in, 0.0, d1, cfg)
    seg2 = _normalize_segment(seg2_raw, work_dir / "bgm_seg2.wav", target_lufs,
                              0.0, fade_out, d2, cfg)
    bed = work_dir / "bgm_bed.wav"
    r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
              "-i", str(seg1), "-i", str(seg2),
              "-filter_complex",
              f"[0:a][1:a]acrossfade=d={fade:.3f}:c1=tri:c2=tri[bed]",
              "-map", "[bed]", "-t", f"{total_dur:.4f}", "-ar", str(SR), "-ac", "2",
              "-c:a", "pcm_s16le", str(bed)], timeout=180)
    if r.returncode != 0 or not bed.exists():
        raise ShortsAudioError(f"BGM acrossfade failed: {(r.stderr or '')[-300:]}")
    info = measure_loudness(bed)
    log(f"BGM bed: {track1.parent.name} -> {track2.parent.name} @ {switch:.1f}s "
        f"(crossfade {fade:.1f}s), bed {info.get('lufs')} LUFS target {target_lufs}")
    return bed


def _measure_loudnorm_json(path: Path, target_i: float, target_tp: float, target_lra: float) -> dict | None:
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
         "-af", f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json",
         "-f", "null", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=180,
    )
    txt = r.stderr or ""
    starts = [m.start() for m in re.finditer(r"\{", txt)]
    for st in reversed(starts):
        try:
            obj, _ = json.JSONDecoder().raw_decode(txt[st:])
            if isinstance(obj, dict) and "input_i" in obj:
                return obj
        except Exception:
            continue
    return None


def build_audio_mix(story: dict, tts_results: list[dict], timeline: dict,
                    scene_times: list[float], work_dir: Path, cfg: dict) -> dict:
    """Voice + gentle SFX + ducked BGM (challenge or legacy mood) -> loudnorm target LUFS."""
    work_dir.mkdir(parents=True, exist_ok=True)
    audio_cfg = cfg["audio"]
    target_i = float(audio_cfg.get("target_lufs") or -14.0)
    target_tp = float(audio_cfg.get("true_peak_db") or -1.5)
    target_lra = float(audio_cfg.get("lra") or 7.0)
    total = float(timeline["duration"])
    voice_path = build_voice_track(timeline, tts_results, work_dir, cfg)
    sfx_path = build_sfx_track(timeline, scene_times, work_dir, cfg)
    bgm_path = build_bgm_bed(total, work_dir, cfg, timeline=timeline)
    premix = work_dir / "premix.wav"
    dur = f"{total:.6f}"
    sc = audio_cfg.get("sidechain") or {}
    th = float(sc.get("threshold") or 0.03)
    ratio = float(sc.get("ratio") or 8)
    attack = int(sc.get("attack_ms") or 20)
    release = int(sc.get("release_ms") or 500)
    inputs = ["-i", str(voice_path)]
    if sfx_path is not None:
        inputs += ["-i", str(sfx_path)]
    if bgm_path is not None:
        inputs += ["-i", str(bgm_path)]
    # Build filter graph: voice + sfx premixed; BGM ducked by voice; then mix.
    v_sfx_lines = [
        "[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,asplit=2[sc][vraw]"
    ]
    if sfx_path is not None and bgm_path is not None:
        v_sfx_lines += [
            "[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[sfx]",
            "[2:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"atrim=0:{dur},asetpts=N/SR/TB[bgmpre]",
            "[vraw][sfx]amix=inputs=2:duration=first:normalize=0[vox]",
            f"[bgmpre][sc]sidechaincompress=threshold={th}:ratio={ratio}:attack={attack}:release={release}[duckbgm]",
            "[vox][duckbgm]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.97[mix]",
        ]
    elif bgm_path is not None:
        v_sfx_lines += [
            "[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"atrim=0:{dur},asetpts=N/SR/TB[bgmpre]",
            "[vraw]anull[vox]",
            f"[bgmpre][sc]sidechaincompress=threshold={th}:ratio={ratio}:attack={attack}:release={release}[duckbgm]",
            "[vox][duckbgm]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.97[mix]",
        ]
    elif sfx_path is not None:
        v_sfx_lines += [
            "[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[sfx]",
            "[vraw][sfx]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.97[mix]",
        ]
    else:
        v_sfx_lines += ["[vraw]alimiter=limit=0.97[mix]"]
    filt = ";\n".join(v_sfx_lines)
    r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *inputs,
              "-filter_complex", filt, "-map", "[mix]", "-t", dur,
              "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(premix)], timeout=240)
    if r.returncode != 0 or not premix.exists():
        raise ShortsAudioError(f"premix failed: {(r.stderr or '')[-800:]}")

    # Two-pass EBU R128 loudnorm to target (-14 LUFS etc.)
    measured = _measure_loudnorm_json(premix, target_i, target_tp, target_lra)
    final_mix = work_dir / "final_mix.wav"
    if measured and measured.get("input_i") not in (None, "-inf", "inf"):
        af = (
            f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:"
            f"measured_I={measured.get('input_i')}:measured_TP={measured.get('input_tp')}:"
            f"measured_LRA={measured.get('input_lra')}:measured_thresh={measured.get('input_thresh')}:"
            f"offset={measured.get('target_offset')}:linear=true:print_format=summary"
        )
    else:
        af = f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=summary"
    r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(premix),
              "-af", af, "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(final_mix)], timeout=240)
    if r.returncode != 0 or not final_mix.exists():
        raise ShortsAudioError(f"loudnorm pass failed: {(r.stderr or '')[-800:]}")
    measured_out = measure_loudness(final_mix)
    # tiny safety correction if linear loudnorm missed target due to short clip
    lufs = measured_out.get("lufs")
    if lufs is not None and abs(float(lufs) - target_i) > 0.45:
        delta = target_i - float(lufs)
        corrected = work_dir / "final_mix_corrected.wav"
        r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(final_mix),
                  "-af", f"volume={delta:.2f}dB,alimiter=limit=0.95", "-ar", "48000", "-ac", "2",
                  "-c:a", "pcm_s16le", str(corrected)], timeout=180)
        if r.returncode == 0 and corrected.exists():
            final_mix = corrected
            measured_out = measure_loudness(final_mix)
    bgm_cfg = audio_cfg.get("bgm") or {}
    out_info = {"path": str(final_mix), "lufs": measured_out.get("lufs"),
                "true_peak_db": measured_out.get("peak_db"),
                "lra": measured_out.get("lra"), "target_lufs": target_i,
                "bgm": str(bgm_path) if bgm_path else None,
                "bgm_style": str(bgm_cfg.get("style") or "mood_tracks"),
                "bgm_moods": bgm_cfg.get("moods") or [],
                "bgm_bpm": bgm_cfg.get("bpm") if bgm_cfg.get("style") else None,
                "sidechain": {"threshold": th, "ratio": ratio, "attack_ms": attack, "release_ms": release}}
    log(f"mix ready: {final_mix.name} | target {target_i} LUFS | measured {out_info['lufs']} LUFS "
        f"| true peak {out_info['true_peak_db']} dBFS")
    return out_info
