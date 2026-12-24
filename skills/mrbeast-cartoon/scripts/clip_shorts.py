#!/usr/bin/env python3
"""Cut 3 vertical MrBeast-style Shorts from output/final_episode.mp4.

Each Short is 1080x1920: blurred full-bleed background, centered 16:9
foreground (with the burned-in film captions), and Lilita One hook + CTA
banners rendered through ASS.

Windows are chosen from output/scenes.json + output/episode.json by beat id
(so the cuts always land on card/beat boundaries even if scene timing changes):
  short_1 : hook + opening chapter (first ~15 beats)
  short_2 : mid-episode plot-twist burst around a chapter's twist beat
  short_3 : final chapter climax + CTA (last ~16 beats)
If episode.json is absent (legacy 5-minute cut), the old fixed beat windows
0..15 / 34..49 / 73..88 are used as a fallback.

Usage:
  python3 scripts/clip_shorts.py
  python3 scripts/clip_shorts.py --input output/final_episode.mp4 --workers 1
  python3 scripts/clip_shorts.py --only short_1
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE.parents[1]
OUT = BASE / "output"
FONT_DIR = BASE / "assets" / "fonts"
FONT = "Lilita One"
FPS = 30

# Beat-id windows (inclusive) + banner copy. Lines are (text, color, size).
SHORTS = [
    {
        "name": "short_1",
        "first": 0,
        "last": 15,
        "hook": [("1 PRO VS 9!", "#FFE600", 150), ("WIN $100,000!", "#FFFFFF", 138)],
        "kicker": "MRBEAST STYLE  •  DAY 3",
        "cta": "WHO WINS?! TAG @MRBEAST",
        "cta_sub": "SUBSCRIBE FOR DAY 4  •  DM FOR COLLABS",
    },
    {
        "name": "short_2",
        "first": 34,
        "last": 49,
        "hook": [("ONE-HAND", "#FFFFFF", 150), ("SAVE!!", "#FFE600", 172), ("THEN THE BELL IS FAKE?!", "#FF3B3B", 82)],
        "kicker": "MRBEAST STYLE  •  DAY 3",
        "cta": "TAG @MRBEAST RIGHT NOW",
        "cta_sub": "LIKE + SUBSCRIBE  •  DM FOR COLLABS",
    },
    {
        "name": "short_3",
        "first": 73,
        "last": 88,
        "hook": [("ROBOT", "#FFFFFF", 160), ("OVERLOAD!", "#FF5A2B", 150), ("$100,000 CASH RAIN!", "#FFE600", 96)],
        "kicker": "MRBEAST STYLE  •  DAY 3",
        "cta": "SUBSCRIBE + TAG @MRBEAST",
        "cta_sub": "DAY 4 DROPS TOMORROW  •  DM FOR COLLABS",
    },
]


def log(msg: str) -> None:
    print(f"[shorts] {msg}", flush=True)


def plan_shorts(scenes, episode):
    """Return (shorts_cfg, day) dynamically from episode.json, or legacy fallback."""
    if not episode or not episode.get("chapters") or int(episode.get("total_beats", -1)) != len(scenes):
        return SHORTS, 3
    day = int(episode.get("day", 3))
    windows = episode.get("short_windows") or {}
    hooks = episode.get("short_hooks") or {}
    specs = [
        ("short_1", "#FFFFFF", "#FFE600", "#FF5A2B",
         [("BEAT THE PRO!", "#FFE600", 150), ("WIN THE PRIZE!", "#FFFFFF", 138)],
         "WHO WINS?! TAG @MRBEAST", f"SUBSCRIBE FOR DAY {day + 1}  •  DM FOR COLLABS"),
        ("short_2", "#FFFFFF", "#FFE600", "#FF3B3B",
         [("PLOT TWIST!", "#FF3B3B", 162), ("NO WAY!!", "#FFE600", 150), ("NEW TWIST EVERY CHAPTER", "#FFFFFF", 74)],
         "TAG @MRBEAST RIGHT NOW", "LIKE + SUBSCRIBE  •  DM FOR COLLABS"),
        ("short_3", "#FFFFFF", "#FF5A2B", "#FFE600",
         [("CASH MOUNTAIN!", "#FFE600", 150), ("FINAL CHAPTER!", "#FF5A2B", 144), ("TAG @MRBEAST!", "#FFFFFF", 96)],
         "SUBSCRIBE + TAG @MRBEAST", f"DAY {day + 1} DROPS TOMORROW  •  DM FOR COLLABS"),
    ]
    cfgs = []
    for idx, (name, c1, c2, c3, default_lines, cta, cta_sub) in enumerate(specs):
        if name not in windows:
            return SHORTS, 3
        first, last = int(windows[name][0]), int(windows[name][1])
        if first < 0 or last >= len(scenes) or last <= first:
            return SHORTS, 3
        h = [str(x).upper() for x in (hooks.get(name) or []) if str(x).strip()]
        if len(h) >= 3:
            lines = [(h[0], c1, 150), (h[1], c2, 148), (h[2], c3, 84)]
        elif len(h) == 2:
            if len(default_lines) >= 3:
                lines = [(h[0], c1, 150), (h[1], c2, 148), (default_lines[2][0], c3, 82)]
            else:
                lines = [(h[0], c1, 150), (h[1], c2, 138)]
        else:
            lines = default_lines
        # keep the third line meaningful if the generated twist label is long
        lines = [(t[:44], col, sz) for (t, col, sz) in lines]
        cfgs.append({
            "name": name,
            "first": first,
            "last": last,
            "hook": lines,
            "kicker": f"MRBEAST STYLE  •  DAY {day}",
            "cta": cta,
            "cta_sub": cta_sub,
        })
    return cfgs, day


def beat_times(scenes):
    t = 0.0
    times = {}
    for b in scenes:
        d = 2.0 if b.get("kind", "canvas") == "card" else 3.0
        times[b["id"]] = (t, t + d)
        t += d
    return times, t


def ass_time(sec: float) -> str:
    cs = max(0, int(round(sec * 100)))
    h = cs // 360000
    m = (cs // 6000) % 60
    s = (cs % 6000) / 100.0
    return f"{h}:{m:02d}:{s:05.2f}"


def hex_ass(c: str) -> str:
    h = c.lstrip("#")
    return f"&H00{h[4:6]}{h[2:4]}{h[0:2]}&"


def pop_fx(duration: float) -> str:
    """Juicy pop-in + overshoot + settle, starting at event time 0."""
    return (
        r"{\fscx55\fscy55\frz-5"
        r"\t(0,120,\fscx116\fscy116\frz3)"
        r"\t(120,210,\fscx98\fscy98\frz0)"
        r"\t(210,300,\fscx104\fscy104\frz0)"
        r"\t(300,380,\fscx100\fscy100\frz0)}"
    )


def fit_size(text: str, base: int, max_w: float) -> int:
    """Largest size <= base whose Lilita One width fits max_w (measured via PIL)."""
    try:
        from PIL import ImageFont
        f = ImageFont.truetype(str(FONT_DIR / "LilitaOne-Regular.ttf"), 100)
        w = float(f.getlength(text))
        if w > 0:
            return max(40, min(base, int(max_w * 100.0 / w)))
    except Exception:
        pass
    return max(40, min(base, int(max_w / max(1, len(text)) * 1.75)))


def build_short_ass(cfg, dur: float, out_path: Path):
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.601

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Base,{FONT},96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H7A000000,0,0,0,0,100,100,0,0,1,8,4,2,40,40,40,1
Style: Line,{FONT},130,&H00FFFFFF,&H00FFFFFF,&H00000000,&H8C000000,0,0,0,0,100,100,1,0,1,10,5,5,0,0,0,1
Style: Kicker,{FONT},52,&H0000E6FF,&H0000E6FF,&H00000000,&H96000000,0,0,0,0,100,100,3,0,1,7,3,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    end = dur - 0.02

    # top kicker with dark backing pill-ish box
    k = cfg["kicker"]
    ev.append(
        f"Dialogue: 0,{ass_time(0.02)},{ass_time(end)},Kicker,,0,0,0,,"
        r"{\an5\pos(540,92)\fscx84\fscy84\t(0,150,\fscx100\fscy100)}" + k
    )

    # big hook lines, stacked around y=250..470
    lines = [(text, col, fit_size(text, size, 900)) for text, col, size in cfg["hook"]]
    heights = [size for _, _, size in lines]
    gaps = [18] * len(lines)
    total_h = sum(heights) + sum(gaps)
    start_y = 360 - total_h / 2 + 20
    y = start_y
    for i, (text, col, size) in enumerate(lines):
        size = fit_size(text, size, 900)
        cy = y + size * 0.56
        col_ass = hex_ass(col)
        base_color = hex_ass("#FFFFFF")
        # Layer 0 keeps the full line white/static so it never disappears;
        # Layer 1 is the colored, popping hero line on top.
        ev.append(
            f"Dialogue: 0,{ass_time(0.02)},{ass_time(end)},Line,,0,0,0,,"
            r"{\an5\pos(540," + f"{cy:.0f}" + r")\fs" + str(size) + "}" + text
        )
        anim = (
            r"{\an5\pos(540," + f"{cy:.0f}" + r")\fs" + str(size)
            + r"\c" + col_ass + r"\3c&H000000&\fscx55\fscy55\frz-6"
            + r"\t(0,130,\fscx118\fscy118\frz3)\t(130,220,\fscx98\fscy98\frz-1)"
            + r"\t(220,300,\fscx104\fscy104\frz0)\t(300,380,\fscx100\fscy100\frz0)"
            + r"\t(900,1000,\fscx105\fscy105)\t(1000,1100,\fscx100\fscy100)}"
        )
        ev.append(
            f"Dialogue: 1,{ass_time(0.05 + i * 0.10)},{ass_time(end)},Line,,0,0,0,,"
            + anim + text
        )
        y += size + gaps[i]

    # bottom CTA (pulsing) with dark gradient plate behind via box border
    cta_y = 1560
    sub_y = 1692
    cta_size = fit_size(cfg["cta"], 94, 880)
    sub_size = fit_size(cfg["cta_sub"], 50, 920)
    ev.append(
        f"Dialogue: 0,{ass_time(0.0)},{ass_time(end)},Line,,0,0,0,,"
        r"{\an5\pos(540," + str(cta_y) + r")\fs" + str(cta_size) + r"\c&H00E6FFFF&\3c&H000000&\bord9\shad4"
        r"\fscx100\fscy100\t(0,300,\fscx108\fscy108)\t(300,600,\fscx98\fscy98)"
        r"\t(600,900,\fscx106\fscy106)\t(900,1200,\fscx100\fscy100)"
        r"\t(1200,1500,\fscx108\fscy108)\t(1500,1800,\fscx98\fscy98)}" + cfg["cta"]
    )
    ev.append(
        f"Dialogue: 0,{ass_time(0.0)},{ass_time(end)},Line,,0,0,0,,"
        r"{\an5\pos(540," + str(sub_y) + r")\fs" + str(sub_size) + r"\c&HFFFFFF&\3c&H000000&\bord7\shad3\fsp2}" + cfg["cta_sub"]
    )

    # subtle top/bottom dark bands are baked in ffmpeg; ASS only adds text
    out_path.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return out_path


def render_short(src: Path, start: float, dur: float, cfg, work_dir: Path, out_path: Path):
    ass = build_short_ass(cfg, dur, work_dir / f"{cfg['name']}.ass")
    # background: downscale -> blur -> upscale (fast on proot/ARM)
    vf = (
        "[0:v]trim=start=0:duration=" + f"{dur:.3f}" + ",setpts=PTS-STARTPTS,split=2[bg0][fg0];"
        "[bg0]scale=360:640:force_original_aspect_ratio=increase,crop=360:640,"
        "gblur=sigma=10,scale=1080:1920:flags=bicubic,eq=brightness=-0.15:saturation=1.45[bg];"
        "[fg0]scale=1080:608:flags=lanczos,setsar=1[fg];"
        "[bg][fg]overlay=0:656,"
        f"ass={ass.name}:fontsdir=../../assets/fonts,"
        "format=yuv420p[vout]"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(src),
        "-filter_complex", vf, "-map", "[vout]", "-map", "0:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-threads", "0", "-crf", "20", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        "-af", f"afade=t=in:st=0:d=0.06,afade=t=out:st={max(0.0, dur-0.25):.2f}:d=0.25",
        "-t", f"{dur:.3f}", "-movflags", "+faststart", str(out_path),
    ]
    log(f"{cfg['name']}: {start:.1f}s + {dur:.1f}s -> {out_path.name}")
    t0 = time.time()
    r = subprocess.run(cmd, cwd=str(work_dir), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=300)
    if r.returncode != 0:
        print(r.stdout[-3000:], file=sys.stderr)
        raise RuntimeError(f"ffmpeg failed for {cfg['name']}")
    log(f"{cfg['name']} done in {time.time()-t0:.1f}s ({out_path.stat().st_size/1e6:.1f} MB)")


def probe_duration(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=True, timeout=60,
    )
    return float(r.stdout.strip())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=str(OUT / "final_episode.mp4"))
    ap.add_argument("--only", default="", help="comma list of short names, e.g. short_1")
    ap.add_argument("--mirror", action="store_true",
                    help="legacy opt-in: mirror Shorts to outputs/ + /sdcard (disabled by Storage Guard)")
    args = ap.parse_args()

    src = Path(args.input).resolve()
    if not src.exists():
        raise SystemExit(f"missing input video: {src}")
    scenes = json.loads((OUT / "scenes.json").read_text(encoding="utf-8"))
    try:
        episode = json.loads((OUT / "episode.json").read_text(encoding="utf-8"))
    except Exception:
        episode = {}
    shorts_cfg, _day = plan_shorts(scenes, episode)
    times, total = beat_times(scenes)
    work_dir = OUT / "tmp_shorts"
    work_dir.mkdir(parents=True, exist_ok=True)

    only = {x.strip() for x in args.only.split(",") if x.strip()}
    made = []
    for cfg in shorts_cfg:
        if only and cfg["name"] not in only:
            continue
        t0 = times[cfg["first"]][0]
        t1 = times[cfg["last"]][1]
        dur = round(t1 - t0, 3)
        out = OUT / f"{cfg['name']}.mp4"
        render_short(src, t0, dur, cfg, work_dir, out)
        d = probe_duration(out)
        log(f"{out.name}: {d:.2f}s (expected {dur:.2f}s)")
        made.append(out)

    # Storage Guard: single canonical copy only. Mirroring is opt-in legacy.
    if not args.mirror:
        log("storage guard: keeping single copy in output/ (skipped outputs/ + /sdcard mirror; pass --mirror to override)")
    else:
        targets = [ROOT / "outputs", Path("/sdcard/Download/KaiCartoon")]
        for dst_dir in targets:
            try:
                if dst_dir.exists() and os.access(dst_dir, os.W_OK):
                    for p in made:
                        shutil.copy2(p, dst_dir / p.name)
                    log(f"copied shorts -> {dst_dir}")
                else:
                    log(f"skip copy (not writable): {dst_dir}")
            except Exception as e:
                log(f"warn: copy to {dst_dir} failed: {e}")
    try:
        shutil.rmtree(work_dir, ignore_errors=True)
    except Exception:
        pass
    log("DONE")
    for p in made:
        print(f"SHORT={p}")


if __name__ == "__main__":
    main()
