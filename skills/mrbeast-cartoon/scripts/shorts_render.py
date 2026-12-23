#!/usr/bin/env python3
"""Shorts soul renderer — human pacing, clean captions, soft SFX + ducked BGM, 1.0x.

Reads EVERYTHING from config/shorts_style.json (the single source of truth):
  * story/voice/banned clichés -> questions to shorts_story
  * pauses + 1.0x speed      -> shorts_audio timeline
  * caption size/safe-area   -> ASS burn-in
  * 3-4s scene holds, gentle Ken Burns -> vertical composition
  * SFX + sidechain BGM + -14 LUFS loudnorm -> shorts_audio
  * h264/yuv420p TV-range bt709 + temp cleanup + storage reserve

Usage (local test render):
  python3 scripts/shorts_render.py --platform test \
      --source /sdcard/Download/KaiCartoon/final_episode.mp4
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import shorts_audio as sa
import shorts_story as ss
import storage_guard as sg

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "output"
SCENES_PATH = OUT / "scenes.json"
STRATEGY_PATH = OUT / "strategy.json"
EPISODE_PATH = OUT / "episode.json"
FONT_DIR = BASE / "assets" / "fonts"
CONFIG_REL = "config/shorts_style.json"

# Visual role → source-beat hint phrases (callout/sub/title), most specific first.
ROLE_HINTS: dict[str, list[str]] = {
    "hook": ["the stadium trap", "welcome to day 3", "welcome"],
    "context": ["the rookie vs the pro athlete", "rookie vs legend", "vs the pro", "beat the pro"],
    "stake": ["on the line", "host reacts", "beat the pro to win it", "prize"],
    "turn": ["floor is glue", "plot twist", "it's fake", "fake", "twist"],
    "pressure": ["oh no", "shock buzzer", "haywire", "warning", "hmm"],
    "action": ["laser grid", "go go go", "cash maze", "maze", "run"],
    "nearmiss": ["the rookie vs the final boss", "final round", "cash mountain", "money volcano", "final boss"],
    "reveal": ["cash mountain finale", "everything", "finale", "plot twist", "reveal"],
    "payoff": ["score 59-35", "+1 the rookie", "win $10,000,000", "win the", "beat the pro", "finale"],
}
BEAT_ROLE_ORDER = ["hook", "context", "stake", "turn", "pressure", "action", "nearmiss", "reveal", "payoff"]


class ShortsRenderError(RuntimeError):
    pass


def log(msg: str) -> None:
    print(f"[shorts_render] {msg}", flush=True)


def _run(cmd: list[str], timeout: int = 900, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, cwd=str(cwd) if cwd else None, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, timeout=timeout,
    )


def _load_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


# ─────────────────────────────────────────────────────────────────────────────
# Source scene selection (beat-aligned, 3s cartoon animations; never sub-second flashes)
def build_source_beats(scenes: list[dict]) -> list[dict]:
    t = 0.0
    beats: list[dict] = []
    for b in scenes or []:
        kind = str(b.get("kind") or "canvas")
        d = 2.0 if kind == "card" else 3.0
        c = b.get("card") or {}
        beats.append({
            "start": round(t, 3),
            "end": round(t + d, 3),
            "dur": d,
            "kind": kind,
            "callout": str(b.get("callout") or c.get("title") or ""),
            "sub": str(b.get("sub") or c.get("sub") or ""),
            "card_type": str(c.get("type") or ""),
        })
        t += d
    return beats


def _beat_hit(beat: dict, phrase: str) -> int:
    p = phrase.lower().strip()
    if not p:
        return 0
    score = 0
    if p in beat.get("callout", "").lower():
        score += 4
    if p in beat.get("sub", "").lower():
        score += 2
    return score


def choose_scene_beats(
    scenes: list[dict],
    n_scenes: int,
    source_duration: float | None,
    cfg: dict,
) -> list[dict]:
    """Pick one animated beat per new scene (role-matched, no frantic flashes)."""
    beats = build_source_beats(scenes)
    if not beats:
        raise ShortsRenderError("scenes.json missing/empty — cannot select animated scenes")
    max_start = (float(source_duration) - 3.4) if source_duration else max(b["start"] for b in beats)
    eligible = [b for b in beats if b["start"] <= max_start]
    if not eligible:
        eligible = beats
    used_starts: set[float] = set()
    out: list[dict] = []
    # Short/fallback sources (e.g. a 20s quality-test clip) may only contain 3-4
    # animated beats. Cycle through them cleanly instead of failing when a 35s
    # Short needs ~9 comfortable 3-4s scene holds.
    cycling_pool = [b for b in eligible if b["kind"] != "card"] or list(eligible) or list(beats)

    for i in range(n_scenes):
        pos = (i + 0.5) / max(1, n_scenes)
        role_idx = min(len(BEAT_ROLE_ORDER) - 1, int(pos * len(BEAT_ROLE_ORDER)))
        role = BEAT_ROLE_ORDER[role_idx]
        chosen = None
        # Rank candidates by: animated canvas first, then hint priority, then match
        # quality (callout > sub), then earlier beat (or latest for the payoff).
        best_key = None
        for b in eligible:
            if b["start"] in used_starts:
                continue
            hit_rank = None
            hit_score = 0
            for hint_rank, phrase in enumerate(ROLE_HINTS.get(role, [])):
                sc = _beat_hit(b, phrase)
                if sc > 0:
                    hit_rank, hit_score = hint_rank, sc
                    break
            if hit_rank is None:
                continue
            is_canvas = 1 if b["kind"] != "card" else 0
            tie = b["start"] if role != "payoff" else -b["start"]
            key = (is_canvas, -hit_rank, hit_score, -tie)
            if best_key is None or key > best_key:
                best_key = key
                chosen = b
        if chosen is None:
            # Deterministic fallback: evenly spaced unused animated beat nearest target.
            target = pos * max(b["start"] for b in eligible)
            unused = [b for b in cycling_pool if b["start"] not in used_starts]
            if unused:
                chosen = min(unused, key=lambda b: abs(b["start"] - target))
            else:
                # All available beats used: cycle them, avoiding an immediate repeat
                # of the previous scene whenever the pool has >1 beat.
                ordered = sorted(cycling_pool, key=lambda b: abs(b["start"] - target))
                prev_start = out[-1]["start"] if out else None
                if len(ordered) > 1 and prev_start is not None:
                    non_adjacent = [b for b in ordered if b["start"] != prev_start]
                    if non_adjacent:
                        ordered = non_adjacent
                chosen = ordered[i % len(ordered)]
                if i == len(set(b["start"] for b in cycling_pool)):
                    log(f"short source: cycling {len(cycling_pool)} animated beats "
                        f"to cover {n_scenes} comfortable scenes")
        used_starts.add(chosen["start"])
        rec = dict(chosen)
        rec["role"] = role
        rec["scene_index"] = i
        out.append(rec)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Captions (ASS): 1–3 words, thick outline, warm accent power word, safe margin
def _hex_to_ass(hex_color: str, alpha: str = "00") -> str:
    h = str(hex_color or "#FFFFFF").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) != 6:
        h = "FFFFFF"
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha}{b}{g}{r}".upper()


def ass_time(sec: float) -> str:
    cs_total = max(0, int(round(float(sec) * 100)))
    h, rem = divmod(cs_total, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _merge_tiny_chunks(chunks: list[dict], max_words: int, max_chars: int,
                       min_sec: float = 0.26) -> list[dict]:
    """Keep 1–3 words per card and avoid ultra-brief caption flashes by merging."""
    chunks = [dict(c, words=[str(w).strip() for w in (c.get("words") or []) if str(w).strip()])
              for c in chunks if c.get("words")]
    changed = True
    while changed and len(chunks) > 1:
        changed = False
        for i, ch in enumerate(chunks):
            if (ch["end"] - ch["start"]) >= min_sec:
                continue
            for j in (i + 1, i - 1):
                if j < 0 or j >= len(chunks):
                    continue
                a, b = (i, j) if i < j else (j, i)
                wa, wb = chunks[a]["words"], chunks[b]["words"]
                merged = wa + wb
                text = " ".join(merged)
                if len(merged) <= max_words and len(text) <= max_chars:
                    chunks[a] = {
                        "words": merged,
                        "start": min(float(chunks[a]["start"]), float(chunks[b]["start"])),
                        "end": max(float(chunks[a]["end"]), float(chunks[b]["end"])),
                    }
                    chunks.pop(b)
                    changed = True
                    break
            if changed:
                break
    out = []
    for ch in chunks:
        tokens = [str(w).strip() for w in ch["words"] if str(w).strip()]
        if not tokens:
            continue
        hl = ss.pick_highlight(tokens)
        out.append({"text": " ".join(tokens), "words": tokens, "highlight": hl,
                    "start": float(ch["start"]), "end": float(ch["end"])})
    return out


def _highlight_ass_token(token: str, is_highlight: bool, base_ass: str, hl_ass: str) -> str:
    if not is_highlight:
        return token
    m = re.match(r"^(.*?)([.,!?;:]+)?$", token)
    core, punct = (m.group(1), m.group(2) or "") if m else (token, "")
    if not core:
        return token
    return f"{{\\c{hl_ass}}}{core}{{\\c{base_ass}}}{punct}"


def build_ass_captions(
    story: dict,
    timeline: dict,
    cfg: dict,
    out_path: Path,
    header_day: int | None = None,
) -> dict:
    cap = cfg.get("captions") or {}
    font_name = str(cap.get("font_name") or "Lilita One")
    font_size = int(cap.get("font_size") or 74)
    margin_v = int(cap.get("margin_v") or 286)
    margin_lr = int(cap.get("margin_lr") or 38)
    outline = int(cap.get("outline") or 10)
    shadow = int(cap.get("shadow") or 2)
    base_ass = _hex_to_ass(str(cap.get("text_color") or "#FFFDF5"))
    outline_ass = _hex_to_ass(str(cap.get("outline_color") or "#0B1020"))
    hl_ass = _hex_to_ass(str(cap.get("highlight_color") or "#FFD12A"))
    fade_ms = int(cap.get("fade_ms") or 65)
    max_words = max(1, min(3, int(cap.get("max_words") or 3)))
    max_chars = int(cap.get("max_chars") or 20)
    total = float(timeline.get("duration") or 0.0)
    day = int(header_day if header_day is not None else (story.get("day") or 1))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {int((cfg.get('video') or {}).get('width') or 720)}
PlayResY: {int((cfg.get('video') or {}).get('height') or 1280)}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font_name},{font_size},{base_ass},&H000000FF,{outline_ass},&H99000000,-1,0,0,0,100,100,0,0,1,{outline},{shadow},2,{margin_lr},{margin_lr},{margin_v},1
Style: DayTag,{font_name},26,{hl_ass},&H000000FF,{outline_ass},&H99000000,-1,0,0,0,100,100,2,0,1,3,0,8,40,40,196,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    tag_text = str(cap.get("header_template") or "DAY {day}  /  A SHORT STORY").format(day=day)
    events.append(
        f"Dialogue: 0,{ass_time(0.05)},{ass_time(max(0.2, total - 0.15))},DayTag,,0,0,0,,"
        f"{{\\fad(320,220)}}{tag_text}"
    )

    chunk_infos: list[dict] = []
    min_chunk = 999.0
    for ln in timeline.get("lines") or []:
        chunks = ss.caption_chunks_for_line(ln.get("words") or [], cfg, chunk_gap_sec=0.0)
        # Make chunk boundaries contiguous inside the line, then merge ultra-brief cards.
        for i, ch in enumerate(chunks):
            ch["start"] = float(ch.get("start", 0.0))
            ch["end"] = float(chunks[i + 1]["start"]) if i + 1 < len(chunks) else float(ch.get("end", ch["start"] + 0.2))
        chunks = _merge_tiny_chunks(chunks, max_words=max_words, max_chars=max_chars)
        # timeline line words already carry absolute times; chunks are absolute too.
        for ch in chunks:
            cs = max(0.0, float(ch["start"]))
            ce = max(cs + 0.08, float(ch["end"]))
            words = ch["words"]
            if not words or len(words) > max_words:
                raise ShortsRenderError(f"caption chunk violates max_words={max_words}: {words!r}")
            text = ch["text"]
            if len(text) > max_chars + 1:
                raise ShortsRenderError(f"caption chunk too long ({len(text)}>{max_chars}): {text!r}")
            hl = ch.get("highlight") or ss.pick_highlight(words)
            used_hl = False
            parts = []
            for w in words:
                is_hl = (not used_hl) and (w == hl)
                if is_hl:
                    used_hl = True
                parts.append(_highlight_ass_token(w, is_hl, base_ass, hl_ass))
            line = " ".join(parts)
            # Smooth 65ms fade-in only; chunks are contiguous so nothing blinks off.
            events.append(
                f"Dialogue: 0,{ass_time(cs)},{ass_time(ce)},Caption,,0,0,0,,"
                f"{{\\fad({fade_ms},0)}}{line}"
            )
            dur = ce - cs
            min_chunk = min(min_chunk, dur)
            chunk_infos.append({"text": text, "start": round(cs, 3), "end": round(ce, 3),
                                "highlight": hl, "words": len(words)})
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    log(f"captions: {len(chunk_infos)} cards / {len(events)} ASS events, max {max_words} words, "
        f"min card {min_chunk:.2f}s -> {out_path.name}")
    return {
        "ass_path": str(out_path),
        "event_count": len(events),
        "caption_cards": len(chunk_infos),
        "min_card_sec": round(min_chunk, 3) if chunk_infos else None,
        "max_words": max((c["words"] for c in chunk_infos), default=0),
        "chunks": chunk_infos,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Scene plan / vertical Ken Burns clip rendering
def plan_scene_frames(total_duration: float, cfg: dict) -> dict:
    pacing = cfg.get("pacing") or {}
    video = cfg.get("video") or {}
    fps = int(video.get("fps") or 30)
    min_hold = float(pacing.get("min_scene_hold_sec") or 3.5)
    target_hold = float(pacing.get("target_scene_hold_sec") or 3.9)
    total_frames = max(1, int(round(float(total_duration) * fps)))
    min_frames = max(1, int(round(min_hold * fps)))
    max_n = max(1, total_frames // min_frames)
    n = max(1, int(round(total_frames / max(1.0, target_hold * fps))))
    n = max(1, min(n, max_n))
    while n > 1 and (total_frames // n) < min_frames:
        n -= 1
    base, rem = divmod(total_frames, n)
    counts = [base + (1 if i < rem else 0) for i in range(n)]
    scenes = []
    cum = 0
    times = [0.0]
    for i, fr in enumerate(counts):
        start_t = cum / fps
        end_t = (cum + fr) / fps
        scenes.append({
            "index": i,
            "frames": fr,
            "start": round(start_t, 6),
            "end": round(end_t, 6),
            "hold_sec": round(fr / fps, 4),
            "start_frame": cum,
            "end_frame": cum + fr,
        })
        cum += fr
        times.append(round(end_t, 4))
    return {"fps": fps, "total_frames": total_frames, "scenes": scenes, "scene_times": times}


def render_scene_clip(
    src: Path,
    beat: dict,
    hold_dur: float,
    frames: int,
    out_path: Path,
    cfg: dict,
    work_dir: Path,
    crf: int | None = None,
) -> Path:
    # ffmpeg runs with cwd=work_dir; relative source paths (e.g.
    # "output/music_brain_test_20s.mp4") would not resolve there.
    src = Path(src).resolve()
    if not src.is_file():
        raise ShortsRenderError(f"scene source missing: {src}")
    video = cfg.get("video") or {}
    pacing = cfg.get("pacing") or {}
    kb = pacing.get("ken_burns") or {}
    fps = int(video.get("fps") or 30)
    width = int(video.get("width") or 720)
    height = int(video.get("height") or 1280)
    fg_w = int(video.get("foreground_width") or 720)
    fg_h = int(video.get("foreground_height") or 405)
    fg_y = int(video.get("foreground_y") or 388)
    bg_bright = float(video.get("bg_brightness") if video.get("bg_brightness") is not None else -0.30)
    bg_sat = float(video.get("bg_saturation") or 1.25)
    blur = float(video.get("bg_blur_sigma") or 26)
    temp_crf = int(crf if crf is not None else (video.get("temp_crf") or 18))
    preset = str(video.get("preset") or "veryfast")

    hold_dur = float(hold_dur)
    play_dur = min(float(beat.get("dur") or 3.0), hold_dur)
    play_frames = max(1, min(frames, int(round(play_dur * fps))))
    tpad_sec = max(0.0, (frames - play_frames) / fps + 0.10)
    den = max(1, frames - 1)
    z_start = float(kb.get("zoom_start") if kb.get("zoom_start") is not None else 1.0)
    z_end = float(kb.get("zoom_end") or 1.055)
    z_delta = max(0.0, z_end - z_start)
    pan_x_out = float(kb.get("pan_x_px") or 10)
    pan_y_out = float(kb.get("pan_y_px") or 6)
    pan_x_src = pan_x_out * (1920.0 / max(1.0, float(width)))
    pan_y_src = pan_y_out * (1080.0 / max(1.0, float(fg_h)))
    signs = [(1, 1), (-1, 1), (1, -1), (-1, -1)]
    sx, sy = signs[int(beat.get("scene_index") or 0) % len(signs)]
    src_start = float(beat["start"])

    # Source animated beat plays at 1.0x for its full 3s; if the new scene is longer,
    # the final frame is gently held (never sped up, never a 0.8s flash cut).
    vf = (
        f"[0:v]fps={fps},trim=end_frame={play_frames},setpts=PTS-STARTPTS,"
        "scale=1920:1080:flags=lanczos:in_range=full:out_range=tv:"
        "in_color_matrix=bt601:out_color_matrix=bt709,format=yuv420p,"
        f"tpad=stop_mode=clone:stop_duration={tpad_sec:.3f},"
        f"trim=end_frame={frames},setpts=PTS-STARTPTS,"
        f"zoompan=z='{z_start:.4f}+{z_delta:.4f}*on/{den}':"
        f"x='(iw-iw/zoom)/2+{sx * pan_x_src:.3f}*on/{den}':"
        f"y='(ih-ih/zoom)/2+{sy * pan_y_src:.3f}*on/{den}':"
        f"d=1:s=1920x1080:fps={fps},setsar=1[z];"
        "[z]split=2[zfg][zbg];"
        f"[zbg]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},gblur=sigma={blur},"
        f"eq=brightness={bg_bright}:saturation={bg_sat}[bg];"
        f"[zfg]scale={fg_w}:{fg_h}:flags=lanczos,setsar=1[fg];"
        f"[bg][fg]overlay=0:{fg_y}:shortest=1,setsar=1,format=yuv420p[v]"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{src_start:.3f}", "-t", f"{play_dur + 0.25:.3f}", "-i", str(src),
        "-filter_complex", vf, "-map", "[v]",
        "-c:v", "libx264", "-preset", preset, "-crf", str(temp_crf),
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709",
        "-color_primaries", "bt709", "-color_trc", "bt709",
        "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709",
        "-profile:v", "high", "-level", "4.0", "-r", str(fps),
        "-frames:v", str(frames), "-an", "-movflags", "+faststart", str(out_path),
    ]
    t0 = time.time()
    r = _run(cmd, timeout=600, cwd=work_dir)
    if r.returncode != 0 or not out_path.exists():
        raise ShortsRenderError(f"scene {beat.get('scene_index')} render failed: {(r.stderr or '')[-900:]}")
    log(f"scene {beat.get('scene_index') + 1} [{beat.get('role')}] src {src_start:.1f}s + {play_dur:.2f}s "
        f"(hold {hold_dur:.2f}s) -> {out_path.name} in {time.time() - t0:.1f}s")
    return out_path


# ─────────────────────────────────────────────────────────────────────────────
# Probe / validation
def probe_details(path: Path) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration,size:stream=index,codec_type,codec_name,width,height,pix_fmt,r_frame_rate,"
         "avg_frame_rate,nb_frames,color_range,color_space,color_transfer,color_primaries,"
         "sample_rate,channels,profile,level",
         "-of", "json", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60,
    )
    if r.returncode != 0:
        raise ShortsRenderError(f"ffprobe failed for {path}: {r.stderr[-400:]}")
    data = json.loads(r.stdout or "{}")
    fmt = data.get("format") or {}
    out = {"duration": round(float(fmt.get("duration") or 0.0), 3),
           "size_bytes": int(fmt.get("size") or (path.stat().st_size if path.exists() else 0)),
           "video": {}, "audio": {}}
    for st in data.get("streams") or []:
        if st.get("codec_type") == "video" and not out["video"]:
            out["video"] = {k: st.get(k) for k in (
                "codec_name", "width", "height", "pix_fmt", "r_frame_rate", "avg_frame_rate",
                "nb_frames", "color_range", "color_space", "color_transfer", "color_primaries",
                "profile", "level")}
        elif st.get("codec_type") == "audio" and not out["audio"]:
            out["audio"] = {k: st.get(k) for k in ("codec_name", "sample_rate", "channels")}
    return out


def validate_output(path: Path, cfg: dict, expected_duration: float | None = None) -> dict:
    video = cfg.get("video") or {}
    audio_cfg = cfg.get("audio") or {}
    d = probe_details(path)
    v = d["video"]
    errs: list[str] = []
    if v.get("codec_name") != "h264":
        errs.append(f"codec={v.get('codec_name')} != h264")
    if v.get("pix_fmt") != "yuv420p":
        errs.append(f"pix_fmt={v.get('pix_fmt')} != yuv420p")
    if int(v.get("width") or 0) != int(video.get("width") or 720) or int(v.get("height") or 0) != int(video.get("height") or 1280):
        errs.append(f"size={v.get('width')}x{v.get('height')}")
    if str(v.get("color_range") or "").lower() != str(video.get("color_range") or "tv"):
        errs.append(f"color_range={v.get('color_range')} != {video.get('color_range')}")
    if str(v.get("color_space") or "").lower() != str(video.get("colorspace") or "bt709"):
        errs.append(f"color_space={v.get('color_space')} != bt709")
    if str(v.get("color_transfer") or "").lower() != str(video.get("color_trc") or "bt709"):
        errs.append(f"color_transfer={v.get('color_transfer')} != bt709")
    if str(v.get("color_primaries") or "").lower() != str(video.get("color_primaries") or "bt709"):
        errs.append(f"color_primaries={v.get('color_primaries')} != bt709")
    fps_parts = str(v.get("r_frame_rate") or "0/1").split("/")
    fps = float(fps_parts[0]) / float(fps_parts[1] or 1) if len(fps_parts) == 2 else float(fps_parts[0])
    if abs(fps - float(video.get("fps") or 30)) > 0.05:
        errs.append(f"fps={fps:.2f} != {video.get('fps')}")
    exp = float(expected_duration if expected_duration is not None else (cfg.get("story") or {}).get("target_duration_sec") or 35.0)
    if abs(float(d["duration"]) - exp) > 0.30:
        errs.append(f"duration={d['duration']:.3f} vs expected {exp:.2f}")
    aud = d.get("audio") or {}
    if aud.get("codec_name") != "aac":
        errs.append(f"audio_codec={aud.get('codec_name')} != aac")
    if int(aud.get("sample_rate") or 0) != int(audio_cfg.get("sample_rate") or 48000):
        errs.append(f"audio_sr={aud.get('sample_rate')}")
    if int(aud.get("channels") or 0) != 2:
        errs.append(f"audio_channels={aud.get('channels')} != 2")
    loud = sa.measure_loudness(path)
    target = float(audio_cfg.get("target_lufs") or -14.0)
    if loud.get("lufs") is None:
        errs.append("loudness measurement failed")
    elif abs(float(loud["lufs"]) - target) > 0.65:
        errs.append(f"loudness={loud['lufs']} vs target {target}")
    if loud.get("peak_db") is not None and float(loud["peak_db"]) > -0.8:
        errs.append(f"true_peak={loud['peak_db']} too hot")
    d["loudness"] = loud
    d["errors"] = errs
    d["ok"] = not errs
    if errs:
        raise ShortsRenderError(f"final validation failed for {path.name}: {'; '.join(errs)}")
    return d


# ─────────────────────────────────────────────────────────────────────────────
# Main render pipeline
def _cleanup_work_dir(work_dir: Path) -> bool:
    """Only remove managed temp work dirs created by this renderer."""
    work_dir = Path(work_dir)
    allowed = False
    for root in (OUT, Path("/tmp/opencode")):
        try:
            rel = work_dir.resolve().relative_to(root.resolve())
            if rel.parts and str(rel.parts[0]).startswith(("tmp_", "short", "soul")):
                allowed = True
            elif root == Path("/tmp/opencode"):
                allowed = True
        except Exception:
            continue
    if not allowed or not work_dir.exists():
        return False
    # Safety: never remove a directory that contains protected project media.
    protected = {"final_episode.mp4", "quality_test_20s.mp4", "thumbnail.jpg"}
    if any(p.name in protected for p in work_dir.rglob("*")):
        log(f"cleanup skipped: work dir contains protected files ({work_dir})")
        return False
    shutil.rmtree(work_dir, ignore_errors=True)
    return True


def render_soul_short(
    source: Path,
    out_path: Path,
    work_dir: Path,
    cfg: dict | None = None,
    strategy: dict | None = None,
    episode: dict | None = None,
    scenes: list[dict] | None = None,
    platform: str = "test",
    target_duration: float | None = None,
    story: dict | None = None,
    crf: int | None = None,
    min_free_mb: float = 300.0,
    cleanup_temp: bool = True,
) -> dict:
    t_all = time.time()
    cfg = cfg or ss.load_style_config()
    strategy = strategy if strategy is not None else (_load_json(STRATEGY_PATH, {}) or {})
    episode = episode if episode is not None else (_load_json(EPISODE_PATH, {}) or {})
    scenes = scenes if scenes is not None else (_load_json(SCENES_PATH, []) or [])
    story_cfg = cfg.get("story") or {}
    video_cfg = cfg.get("video") or {}
    audio_cfg = cfg.get("audio") or {}
    pacing_cfg = cfg.get("pacing") or {}
    target = float(target_duration or story_cfg.get("target_duration_sec") or 35.0)
    source = Path(source).resolve()
    out_path = Path(out_path)
    work_dir = Path(work_dir)
    if not source.is_file():
        raise ShortsRenderError(f"source missing: {source}")
    if abs(float(pacing_cfg.get("speed") or 1.0) - 1.0) > 1e-6:
        raise ShortsRenderError(f"pacing.speed must be 1.0 (got {pacing_cfg.get('speed')})")
    work_dir.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    sg.assert_space(60.0, min_free_mb=min_free_mb, path=OUT)
    disk_before = sg.disk_info(OUT)
    log(f"style config: {CONFIG_REL} | platform={platform} | target={target:.2f}s @ 1.0x | "
        f"free={disk_before['free_mb']:.1f} MB")

    if story is None:
        story = ss.generate_emotional_story(strategy, episode, platform=platform, config=cfg,
                                            target_duration=target)
    ss.validate_story_script(story, cfg)
    log(f"story spine={story.get('spine')} | {story.get('word_count')} words | "
        f"hook=\"{story.get('hook')}\" | banned clichés checked OK")

    # 1) TTS (strict 1.0x) + timed pauses + scene frame plan
    tts_results = sa.synthesize_story_tts(story, work_dir, cfg)
    timeline = sa.plan_timeline(story, tts_results, cfg, target_duration=target)
    plan = plan_scene_frames(float(timeline["duration"]), cfg)
    scene_times = plan["scene_times"]
    log(f"timeline: {timeline['duration']:.3f}s | speech {timeline['speech_total_sec']:.2f}s | "
        f"normal pause {timeline['normal_pause_ms']:.0f}ms | dramatic pause {timeline['dramatic_pause_ms']:.0f}ms | "
        f"{len(plan['scenes'])} scenes ({min(s['hold_sec'] for s in plan['scenes']):.2f}-"
        f"{max(s['hold_sec'] for s in plan['scenes']):.2f}s holds)")

    # 2) Audio: TTS + gentle SFX + ducked warm BGM -> -14 LUFS
    audio_info = sa.build_audio_mix(story, tts_results, timeline, scene_times, work_dir, cfg)
    audio_info["sfx_enabled"] = bool((audio_cfg.get("sfx") or {}).get("enabled", True))
    audio_info["bgm_moods"] = (audio_cfg.get("bgm") or {}).get("moods") or []

    # 3) Captions (ASS) — 1-3 words, warm accent highlight, safe bottom margin
    src_details = probe_details(source)
    beats = choose_scene_beats(scenes, len(plan["scenes"]), src_details.get("duration"), cfg)
    ass_info = build_ass_captions(story, timeline, cfg, work_dir / "captions.ass",
                                  header_day=int(story.get("day") or 1))

    # 4) Per-scene vertical clips (3-4s holds, gentle Ken Burns, 1.0x animated source)
    scene_paths: list[Path] = []
    for scene, beat in zip(plan["scenes"], beats):
        p = work_dir / f"scene_{scene['index']:02d}.mp4"
        render_scene_clip(source, beat, scene["hold_sec"], scene["frames"], p, cfg, work_dir, crf=None)
        scene_paths.append(p)
        d = probe_details(p)
        if int(d["video"].get("nb_frames") or 0) != scene["frames"]:
            raise ShortsRenderError(f"{p.name} frame mismatch: {d['video'].get('nb_frames')} vs {scene['frames']}")

    # 5) Concat scene clips + burn captions + mux final audio -> H.264 TV-range bt709
    concat_list = work_dir / "scenes.txt"
    concat_list.write_text("".join(f"file '{p.name}'\n" for p in scene_paths), encoding="utf-8")
    total = float(timeline["duration"])
    final_crf = int(crf if crf is not None else (video_cfg.get("crf") or 24))
    preset = str(video_cfg.get("preset") or "veryfast")
    sr = int(audio_cfg.get("sample_rate") or 48000)
    fontsdir = str(FONT_DIR).replace("\\", "/").replace(":", "\\:")
    vf_final = f"[0:v]fps={int(video_cfg.get('fps') or 30)},ass=filename=captions.ass:fontsdir={fontsdir},format=yuv420p[v]"
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-i", str(audio_info["path"]),
        "-filter_complex", vf_final,
        "-map", "[v]", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", preset, "-crf", str(final_crf),
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709",
        "-color_primaries", "bt709", "-color_trc", "bt709",
        "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709",
        "-profile:v", "high", "-level", "4.0", "-r", str(int(video_cfg.get("fps") or 30)),
        "-g", "60", "-keyint_min", "60", "-sc_threshold", "0",
        "-c:a", "aac", "-b:a", str(video_cfg.get("audio_bitrate") or "128k"),
        "-ar", str(sr), "-ac", "2",
        "-t", f"{total:.6f}", "-movflags", "+faststart", str(out_path),
    ]
    t0 = time.time()
    r = _run(cmd, timeout=900, cwd=work_dir)
    if r.returncode != 0 or not out_path.exists():
        if cleanup_temp:
            _cleanup_work_dir(work_dir)
        raise ShortsRenderError(f"final encode failed: {(r.stderr or '')[-1200:]}")
    log(f"final mux + caption burn done in {time.time() - t0:.1f}s -> {out_path}")

    # 6) Validate output (resolution, codec, TV/bt709, duration, LUFS)
    try:
        details = validate_output(out_path, cfg, expected_duration=total)
    except Exception:
        if cleanup_temp:
            _cleanup_work_dir(work_dir)
        raise
    loud = details["loudness"]
    audio_info["lufs"] = loud.get("lufs")
    audio_info["true_peak_db"] = loud.get("peak_db")
    audio_info["lra"] = loud.get("lra")

    cleaned = False
    if cleanup_temp:
        cleaned = _cleanup_work_dir(work_dir)
        log(f"temp cleanup: {'removed ' + str(work_dir) if cleaned else 'kept ' + str(work_dir)}")

    result = {
        "out_path": str(out_path),
        "duration": details["duration"],
        "width": details["video"].get("width"),
        "height": details["video"].get("height"),
        "codec": details["video"].get("codec_name"),
        "pix_fmt": details["video"].get("pix_fmt"),
        "color_range": details["video"].get("color_range"),
        "color_space": details["video"].get("color_space"),
        "color_primaries": details["video"].get("color_primaries"),
        "color_transfer": details["video"].get("color_transfer"),
        "fps": details["video"].get("r_frame_rate"),
        "frames": int(details["video"].get("nb_frames") or 0),
        "audio_codec": details["audio"].get("codec_name"),
        "audio_sample_rate": details["audio"].get("sample_rate"),
        "loudness_lufs": loud.get("lufs"),
        "true_peak_db": loud.get("peak_db"),
        "lra": loud.get("lra"),
        "size_bytes": details["size_bytes"],
        "size_mb": round(details["size_bytes"] / 1_000_000.0, 2),
        "style_config": CONFIG_REL,
        "style_version": cfg.get("version"),
        "platform": platform,
        "story": story,
        "timeline": timeline,
        "captions": {k: v for k, v in ass_info.items() if k != "chunks"},
        "scenes": [{**s, "role": b["role"], "source_start": b["start"], "source_dur": b["dur"],
                    "source_callout": b["callout"], "source_sub": b["sub"]}
                   for s, b in zip(plan["scenes"], beats)],
        "audio": audio_info,
        "source": {"path": str(source), "duration": src_details.get("duration")},
        "free_mb_before": round(disk_before["free_mb"], 1),
        "free_mb_after": round(sg.disk_info(OUT)["free_mb"], 1),
        "temp_cleaned": cleaned,
        "speed": 1.0,
        "banned_cliches_checked": True,
        "auto_upload": False,
        "auto_publish_cleanup_triggered": False,
        "wall_sec": round(time.time() - t_all, 1),
    }
    return result


def _pick_source(explicit: str | None) -> Path:
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit).expanduser())
    else:
        cands += [
            OUT / "final_episode.mp4",
            Path("/sdcard/Download/KaiCartoon/final_episode.mp4"),
        ]
    for p in cands:
        if p.exists() and p.is_file():
            return p
    raise ShortsRenderError(f"no animated source video found ({', '.join(str(p) for p in cands)})")


def main() -> int:
    ap = argparse.ArgumentParser(description="Render a human/emotional 9:16 Short from config/shorts_style.json")
    ap.add_argument("--source", default="", help="animated source video (default auto-detect)")
    ap.add_argument("--out", default="", help="output mp4 path (default config storage_guard.test_output)")
    ap.add_argument("--platform", default="test")
    ap.add_argument("--target-duration", type=float, default=None)
    ap.add_argument("--min-free-mb", type=float, default=300.0)
    ap.add_argument("--keep-work", action="store_true", help="keep temp work dir for debugging")
    ap.add_argument("--copy-sdcard", action="store_true", help="copy final mp4 to configured sdcard test copy")
    ap.add_argument("--json", action="store_true", help="print full result JSON")
    args = ap.parse_args()

    cfg = ss.load_style_config()
    source = _pick_source(args.source or None)
    guard = cfg.get("storage_guard") or {}
    out_path = Path(args.out).expanduser() if args.out else (BASE / str(guard.get("test_output") or "output/final_soul_test_35s.mp4"))
    if not out_path.is_absolute():
        out_path = BASE / out_path
    work_dir = OUT / f"tmp_soul_{time.strftime('%Y%m%d_%H%M%S')}_{re.sub(r'[^a-z0-9]+', '', args.platform.lower()) or 'test'}"
    result = render_soul_short(
        source=source, out_path=out_path, work_dir=work_dir, cfg=cfg, platform=args.platform,
        target_duration=args.target_duration, min_free_mb=args.min_free_mb,
        cleanup_temp=not args.keep_work,
    )
    copied_to = None
    if args.copy_sdcard:
        dest = Path(str(guard.get("sdcard_test_copy") or "/sdcard/Download/KaiCartoon/final_soul_test_35s.mp4"))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out_path, dest)
        copied_to = str(dest)
        result["sdcard_copy"] = copied_to
        log(f"copied review file -> {dest}")

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("SHORTS SOUL TEST RENDER")
        print(f"file: {out_path}")
        print(f"duration: {result['duration']:.2f}s | {result['width']}x{result['height']} | "
              f"{result['codec']}/{result['pix_fmt']} | {result['color_range']}/{result['color_space']} | "
              f"{result['fps']} | {result['size_mb']} MB")
        print(f"loudness: {result['loudness_lufs']} LUFS | true peak {result['true_peak_db']} dBFS | LRA {result['lra']} LU")
        print(f"story: {result['story']['spine']} ({result['story']['word_count']} words) | hook: {result['story']['hook']}")
        print(f"pacing: speed {result['speed']}x | scenes {len(result['scenes'])} x "
              f"{min(s['hold_sec'] for s in result['scenes']):.2f}-{max(s['hold_sec'] for s in result['scenes']):.2f}s | "
              f"captions max {result['captions']['max_words']} words, min card {result['captions']['min_card_sec']}s")
        print(f"config: {CONFIG_REL}")
        print(f"free disk: {result['free_mb_after']:.1f} MB | temp cleaned: {result['temp_cleaned']}")
        if copied_to:
            print(f"sdcard review copy: {copied_to}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
