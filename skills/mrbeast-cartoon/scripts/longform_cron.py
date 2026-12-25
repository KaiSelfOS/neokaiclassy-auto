#!/usr/bin/env python3
"""Daily 12:30 PM long-form pipeline for the Neokaiclassy YouTube channel.

Flow
  1. Ensure a fresh Gemini-written concept + script plan exist (output/fresh_topic.json,
     output/episode.json, output/scenes.json). Generates them if missing.
  2. Storage Guard preflight (free-space reserve before starting the render).
  3. Verify YouTube auth from auth/youtube_token.json (refresh + channel check).
     Invalid/missing token blocks the run before any heavy upload/deletion.
  4. Render the chunked cartoon via scripts/render_cartoon.py --workers W --minutes N
     (W = max(1, min(os.cpu_count() or 2, 2))).
  5. Validate the rendered MP4 with ffprobe (duration, video+audio streams, size).
     Invalid output exits non-zero — no upload, no fake success.
  6. Upload output/final_episode.mp4 through the free YouTube Data API v3 using
     metadata from output/upload_metadata.txt (falling back to episode.json).
  7. Verify the uploaded video via videos.list (id + snippet/status) and set the
     thumbnail via thumb_gen.py (Gemini dynamic discovery + Pillow backup), logging
     the exact thumbnails().set() status/error.
  8. ONLY after that verification, delete the rendered MP4 and long-form temp
     frames/staging dir (output/tmp_episode). JSON/TXT/logs/credentials are kept.
  9. Write a compact Markdown report to $GITHUB_STEP_SUMMARY + output/longform_summary.md.

Dry-run
  * Full fresh topic + script + real render + thumbnail generation + ffprobe
    verification, WITHOUT upload, deletion, or history mutation. Exits non-zero
    if anything fails to render or validate.

Log: output/longform_cron.log

Usage
  python3 scripts/longform_cron.py --dry-run --minutes 5
  python3 scripts/longform_cron.py --check-auth
  python3 scripts/longform_cron.py --minutes 5 --min-free-mb 1500
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPTS = BASE / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import storage_guard as sg
import youtube_auth as ya

OUT = BASE / "output"
FINAL_MP4 = OUT / "final_episode.mp4"
TMP_EPISODE_DIRS = [OUT / "tmp_episode"]
RENDER_SCRIPT = SCRIPTS / "render_cartoon.py"
FRESH_SCRIPT = SCRIPTS / "fresh_topic.py"
SCRIPT_BUILDER = SCRIPTS / "generate_mrbeast_mission.py"
THUMB_SCRIPT = SCRIPTS / "thumb_gen.py"
TOKEN_FILE = BASE / "auth" / "youtube_token.json"
CLIENT_SECRET_FILE = BASE / "auth" / "client_secret.json"
META_TXT = OUT / "upload_metadata.txt"
EPISODE_JSON = OUT / "episode.json"
SCENES_JSON = OUT / "scenes.json"
FRESH_JSON = OUT / "fresh_topic.json"
STRATEGY_JSON = OUT / "strategy.json"
LOG_FILE = OUT / "longform_cron.log"
STATUS_JSON = OUT / "longform_cron_status.json"
SUMMARY_MD = OUT / "longform_summary.md"

EXPECTED_CHANNEL_TITLE = "Neokaiclassy"
EXPECTED_CHANNEL_ID = "UCHRvPg4DcjEkXodnk2t-4eA"
DEFAULT_MIN_FREE_MB = 5500.0
DEFAULT_MINUTES = 8.5
MAX_CLOUD_MINUTES = 10.0
CLEANUP_DIR_NAMES = {"tmp_episode", "tmp_episode_smoke"}
RENDER_TIMEOUT = int(os.environ.get("LONGFORM_RENDER_TIMEOUT_SEC", "2100"))
UPLOAD_TIMEOUT = int(os.environ.get("LONGFORM_UPLOAD_TIMEOUT_SEC", "1200"))
UPLOAD_RETRIES = 3
VERIFY_RETRIES = 5
STAGE_START = time.time()


class AuthBlocked(RuntimeError):
    pass


class UploadFailed(RuntimeError):
    pass


def log(msg: str, echo: bool | None = None) -> None:
    line = f"[longform_cron {time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    if echo is None:
        echo = True
    if echo:
        print(line, flush=True)


def stage(name: str, msg: str = "") -> None:
    el = (time.time() - STAGE_START) / 60.0
    log(f"[STAGE {name} +{el:.1f}m] {msg}".rstrip())


def render_workers() -> int:
    """Bounded parallel keyframe render workers: max(1, min(cpu_count or 2, 2))."""
    override = os.environ.get("LONGFORM_RENDER_WORKERS", "").strip()
    if override.isdigit() and int(override) >= 1:
        return max(1, min(2, int(override)))
    return max(1, min(os.cpu_count() or 2, 2))


def _tail_lines(path: Path, max_lines: int = 100, max_line_chars: int = 500) -> list[str]:
    """Read the last max_lines from a text/log file without loading a huge log."""
    path = Path(path)
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            block = 65536
            pos = size
            data = b""
            while pos > 0 and data.count(b"\n") <= max_lines:
                read = min(block, pos)
                pos -= read
                fh.seek(pos)
                data = fh.read(read) + data
            lines = data.decode("utf-8", errors="replace").splitlines()
            return [line[:max_line_chars] for line in lines[-max_lines:]]
    except Exception as e:
        return [f"(could not read renderer log {path}: {type(e).__name__}: {e})"]


def dump_renderer_error_tail(reason: str, log_file: Path | None = None,
                             max_lines: int = 100) -> None:
    """Print renderer error context directly to stdout so Actions surfaces it."""
    path = Path(log_file or LOG_FILE)
    print("=== RENDERER ERROR TAIL ===", flush=True)
    if reason:
        print(f"[renderer-error] {reason}", flush=True)
    for line in _tail_lines(path, max_lines=max_lines):
        print(line, flush=True)
    print("=== END RENDERER ERROR TAIL ===", flush=True)


def _load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_summary(markdown: str) -> None:
    text = markdown.rstrip() + "\n"
    try:
        SUMMARY_MD.parent.mkdir(parents=True, exist_ok=True)
        SUMMARY_MD.write_text(text, encoding="utf-8")
    except Exception as e:
        log(f"warn: local summary write failed: {e}")
    dest = os.environ.get("GITHUB_STEP_SUMMARY")
    if dest:
        try:
            with open(dest, "a", encoding="utf-8") as f:
                f.write(text)
        except Exception as e:
            log(f"warn: GITHUB_STEP_SUMMARY append failed: {e}")


def run_checked(cmd: list[str], label: str, timeout: int, cwd: str | None = None,
                log_file: Path | None = None) -> int:
    """Run a child process group with a hard wall-clock timeout (output captured safely)."""
    t0 = time.time()
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("a", encoding="utf-8") as out_fh:
            proc = subprocess.Popen(cmd, cwd=cwd, stdout=out_fh, stderr=subprocess.STDOUT,
                                    start_new_session=True)
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill_tree(proc)
                raise RuntimeError(f"{label} TIMED OUT after {timeout}s (killed process group)")
        log(f"{label} finished rc={rc} in {time.time() - t0:.1f}s")
        if rc != 0:
            raise RuntimeError(f"{label} failed with exit code {rc}")
        return rc
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as tf:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=tf, stderr=subprocess.STDOUT,
                                start_new_session=True)
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            raise RuntimeError(f"{label} TIMED OUT after {timeout}s (killed process group)")
        tf.seek(0)
        out = tf.read()
    for line in out.strip().splitlines()[-12:]:
        log(f"{label}: {line[:400]}")
    log(f"{label} finished rc={rc} in {time.time() - t0:.1f}s")
    if rc != 0:
        raise RuntimeError(f"{label} failed with exit code {rc}")
    return rc


def _kill_tree(proc) -> None:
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

def verify_youtube_auth(log_fn=log):
    """Refresh + verify auth/youtube_token.json and confirm the Neokaiclassy channel."""
    if not TOKEN_FILE.exists():
        raise AuthBlocked(
            f"auth/youtube_token.json missing ({TOKEN_FILE}) — run: python3 scripts/youtube_auth.py"
        )
    try:
        creds = ya.ensure_credentials(
            TOKEN_FILE,
            scopes=list(ya.SCOPES),
            client_secret_file=CLIENT_SECRET_FILE,
            save=True,
            force_refresh=True,
        )
    except ya.YouTubeAuthError as e:
        raise AuthBlocked(f"YOUTUBE_TOKEN_INVALID: {e}") from e
    except Exception as e:
        raise AuthBlocked(f"token verification failed: {type(e).__name__}: {e}") from e

    try:
        chan = ya.fetch_channel_info(creds)
    except ya.YouTubeAuthError as e:
        raise AuthBlocked(f"YOUTUBE_TOKEN_INVALID: {e}") from e
    except Exception as e:
        raise AuthBlocked(f"channel verification failed: {type(e).__name__}: {e}") from e

    title = str(chan.get("channel_title") or "")
    cid = str(chan.get("channel_id") or "")
    if not cid:
        raise AuthBlocked(
            f"channel verification failed: {chan.get('warning') or 'token returned no YouTube channel'}"
        )
    title_ok = bool(EXPECTED_CHANNEL_TITLE) and title.lower() == EXPECTED_CHANNEL_TITLE.lower()
    id_ok = bool(EXPECTED_CHANNEL_ID) and cid == EXPECTED_CHANNEL_ID
    if not (title_ok or id_ok):
        raise AuthBlocked(
            f"channel mismatch: token belongs to {title!r} ({cid}); expected "
            f"{EXPECTED_CHANNEL_TITLE!r} ({EXPECTED_CHANNEL_ID}) — upload blocked, media kept"
        )
    log_fn(
        f"auth [youtube]: VERIFIED token auth/youtube_token.json channel={title!r} ({cid})"
    )
    return creds, chan


def ensure_fresh_script(minutes: float, dry_run: bool) -> dict:
    """Make sure fresh_topic.json, episode.json and scenes.json exist for this run."""
    fresh = _load_json(FRESH_JSON, {}) or {}
    need_research = not (isinstance(fresh, dict) and fresh.get("topic") and (fresh.get("title") or fresh.get("full_title")))
    if need_research:
        stage("research", "fresh_topic.json missing — running Gemini fresh topic research")
        cmd = [sys.executable, str(FRESH_SCRIPT), "--kind", "longform"]
        if dry_run:
            cmd.append("--no-history")
        run_checked(cmd, "fresh_topic.py", timeout=300, cwd=str(BASE), log_file=LOG_FILE)
        fresh = _load_json(FRESH_JSON, {}) or {}
        if not fresh.get("topic"):
            raise RuntimeError("fresh_topic.py produced no topic")
    else:
        stage("research", f"fresh concept ready: {fresh.get('title') or fresh.get('full_title')!r}")

    scenes = _load_json(SCENES_JSON, []) or []
    episode = _load_json(EPISODE_JSON, {}) or {}
    need_script = not (isinstance(scenes, list) and len(scenes) > 0 and isinstance(episode, dict)
                       and episode.get("title") and episode.get("chapters"))
    if need_script:
        stage("script", f"scenes/episode missing — building script plan for {minutes:g} min")
        cmd = [sys.executable, str(SCRIPT_BUILDER), "--script-only", "--minutes", f"{minutes:g}"]
        run_checked(cmd, "generate_mrbeast_mission.py", timeout=180, cwd=str(BASE), log_file=LOG_FILE)
        scenes = _load_json(SCENES_JSON, []) or []
        episode = _load_json(EPISODE_JSON, {}) or {}
        if not (isinstance(scenes, list) and len(scenes) > 0):
            raise RuntimeError("script builder produced no scenes.json beats")
    else:
        stage("script", f"script plan ready: {len(scenes)} beats, title={episode.get('title')!r}")

    title = str(episode.get("title") or fresh.get("full_title") or fresh.get("title") or "")
    if not title:
        raise RuntimeError("script plan has no episode title")
    log(
        f"concept: title={title!r} topic_source={episode.get('topic_source') or fresh.get('topic_source')} "
        f"gemini_model={episode.get('gemini_model') or fresh.get('gemini_model')}"
    )
    return {
        "fresh": fresh,
        "episode": episode,
        "title": title,
        "topic": str(fresh.get("topic") or episode.get("topic") or ""),
        "topic_source": str(episode.get("topic_source") or fresh.get("topic_source") or "unknown"),
        "gemini_model": str(episode.get("gemini_model") or fresh.get("gemini_model") or "unknown"),
        "hook": str(episode.get("hook") or fresh.get("hook")
                    or ((episode.get("hooks") or fresh.get("hooks") or [""])[0]) or ""),
    }


def build_longform_metadata(metadata_path: Path = META_TXT, episode_path: Path = EPISODE_JSON,
                            fresh_path: Path = FRESH_JSON, visibility: str = "public") -> dict:
    """Parse output/upload_metadata.txt; fall back to output/episode.json + fresh_topic.json."""
    ep = _load_json(episode_path, {}) or {}
    fresh = _load_json(fresh_path, {}) or {}
    if not isinstance(ep, dict):
        ep = {}
    if not isinstance(fresh, dict):
        fresh = {}
    raw = ""
    try:
        raw = Path(metadata_path).read_text(encoding="utf-8")
    except Exception:
        raw = ""

    title = ""
    desc = ""
    tags: list[str] = []
    hook = ""
    m = re.search(r"(?m)^Title:\s*(.+?)\s*$", raw)
    if m:
        title = m.group(1).strip()
    m = re.search(r"(?m)^\s*HOOK:\s*(.+?)\s*$", raw)
    if m:
        hook = m.group(1).strip()
    m = re.search(r"(?ms)^Description:\s*(.*?)\n\s*\nTags:\s*([^\n]+)", raw)
    if m:
        desc = m.group(1).strip()
        tags = [
            t.strip()
            for t in re.split(r",\s*(?![0-9]{3}(?:\D|$))", m.group(2))
            if t.strip()
        ]
    else:
        m = re.search(r"(?ms)^Description:\s*(.*)$", raw)
        if m:
            desc = re.split(r"(?m)^Tags:\s*", m.group(1), maxsplit=1)[0].strip()

    day = int(ep.get("day") or 1)
    prize = str(ep.get("final_prize") or "$1,000,000")
    dur_label = str(ep.get("duration_label") or "")
    ep_title = str(ep.get("title") or fresh.get("full_title") or fresh.get("title") or "").strip()
    base_title = re.sub(r"^Day\s+\d+:\s*", "", ep_title or "MrBeast Challenge").strip()
    if not base_title:
        base_title = "MrBeast Challenge"
    if not title:
        if ep_title:
            title = ep_title
        else:
            suffix = f" (Full {dur_label} MrBeast Challenge Cartoon)" if dur_label else " (Full MrBeast Challenge Cartoon)"
            title = f"Day {day}: {base_title}{suffix}"

    if not hook:
        hooks = ep.get("hooks") or fresh.get("hooks") or []
        hook = str(ep.get("hook") or fresh.get("hook") or (hooks[0] if hooks else "") or "").strip()

    if not desc:
        desc = str(ep.get("description") or fresh.get("description") or "").strip()
    if not desc:
        lines = [
            f"Day {day} of animating EVERY MrBeast challenge until MrBeast actually meets me! 🔥",
            "",
            f"Today's challenge: {base_title}",
            "",
        ]
        chapters = ep.get("chapters") or []
        if chapters:
            lines.append(f"Full episode length: {dur_label} ({len(chapters)} chapters).")
            lines.append("")
            lines.append("⏱️ CHAPTERS")
            for ch in chapters:
                lines.append(f"{ch.get('start_label') or ''} {ch.get('title') or ''} - {ch.get('stake') or ''}".strip())
            lines.append("")
        key_moments = ep.get("key_moments") or []
        if key_moments:
            lines.append("😱 KEY TWISTS")
            for km in key_moments:
                lines.append(f"{km.get('timestamp') or ''} {km.get('label') or ''}".strip())
            lines.append("")
        lines.append(f"🏆 Final prize: {prize}")
        desc = "\n".join(lines).strip()

    if not tags:
        tags = [str(t).strip() for t in (ep.get("tags") or fresh.get("tags") or []) if str(t).strip()]
    if len(tags) < 5:
        tags = list(dict.fromkeys(tags + [
            "mrbeast cartoon", "mrbeast challenge", "animated challenge",
            "mrbeast style animation", "full episode", "kai", "kaivorlogaming",
            "neokaiclassy", f"day {day}",
        ]))

    return {
        "title": title[:100],
        "description": desc[:5000],
        "tags": tags[:15],
        "category_id": "24",
        "made_for_kids": False,
        "language": "en-US",
        "default_audio_language": "en-US",
        "visibility": visibility,
        "hook": hook or title,
        "gemini_model": str(ep.get("gemini_model") or fresh.get("gemini_model") or "unknown"),
        "topic_source": str(ep.get("topic_source") or fresh.get("topic_source") or "unknown"),
    }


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


def probe_video(path: Path) -> dict:
    info = {"path": str(path), "bytes": 0, "duration": 0.0, "has_video": False,
            "has_audio": False, "width": None, "height": None, "fps": None, "error": None}
    try:
        if path.exists() and path.is_file():
            info["bytes"] = path.stat().st_size
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration,size:stream=codec_type,codec_name,width,height,"
             "avg_frame_rate,r_frame_rate",
             "-of", "json", str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60,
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
        info["error"] = "ffprobe timed out after 60s"
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def validate_final_video(path: Path, minutes: float) -> tuple[bool, dict, str]:
    """Strict cloud verification: native 1280x720, 30fps, video+audio, duration >= 480s."""
    info = probe_video(path)
    if info.get("error"):
        return False, info, f"ffprobe error: {info['error']}"
    if not (path.exists() and path.is_file() and not path.is_symlink()):
        return False, info, "final MP4 missing/not a regular file"
    if info["bytes"] < 1_000_000:
        return False, info, f"file too small ({info['bytes']} bytes < 1MB)"
    if not info["has_video"]:
        return False, info, "missing video stream"
    if not info["has_audio"]:
        return False, info, "missing audio stream"
    if info.get("width") != 1280 or info.get("height") != 720:
        return False, info, f"resolution must be native 1280x720 (got {info.get('width')}x{info.get('height')})"
    fps = info.get("fps")
    if fps is None or abs(float(fps) - 30.0) > 0.05:
        return False, info, f"frame rate must be 30fps (got {fps})"
    if minutes >= 8.0:
        min_dur = 480.0
        if info["duration"] < min_dur:
            return False, info, f"duration too short ({info['duration']}s < {min_dur}s)"
    else:
        min_dur = max(20.0, minutes * 60.0 * 0.5)
        if info["duration"] < min_dur:
            return False, info, f"duration too short ({info['duration']}s < {min_dur}s)"
    max_dur = minutes * 60.0 + 60.0 if minutes else 0
    if max_dur and info["duration"] > max_dur:
        return False, info, f"duration {info['duration']}s exceeds cap {minutes}m (+60s)"
    return True, info, "ok"


def _verify_uploaded_video(service, video_id: str, expected_title: str, log_fn=log) -> dict:
    last_err = ""
    for attempt in range(1, VERIFY_RETRIES + 1):
        try:
            resp = service.videos().list(part="snippet,status", id=video_id).execute(num_retries=2)
            items = resp.get("items") or []
            if items:
                item = items[0]
                got_id = item.get("id")
                snippet = item.get("snippet") or {}
                status = item.get("status") or {}
                got_title = str(snippet.get("title") or "")
                upload_status = str(status.get("uploadStatus") or "")
                privacy = str(status.get("privacyStatus") or "")
                if got_id == video_id:
                    if expected_title and got_title and got_title != expected_title[:100]:
                        log_fn(
                            f"upload verify note: title mismatch API={got_title!r} expected={expected_title[:100]!r}"
                        )
                    log_fn(
                        f"VERIFIED_UPLOAD [youtube]: video_id={video_id} title={got_title!r} "
                        f"upload_status={upload_status} privacy={privacy}"
                    )
                    return {
                        "verified": True,
                        "method": "youtube_data_api",
                        "verification_method": "videos.list(part=snippet,status)",
                        "video_id": video_id,
                        "url": f"https://www.youtube.com/watch?v={video_id}",
                        "snippet_title": got_title,
                        "upload_status": upload_status,
                        "privacy_status": privacy,
                    }
        except Exception as e:
            last_err = f"{type(e).__name__}: {str(e)[:220]}"
        if attempt < VERIFY_RETRIES:
            time.sleep(2 * attempt)
    raise UploadFailed(
        f"upload verification failed for video_id={video_id}: "
        f"{last_err or 'video not returned by videos.list'}"
    )


def _thumb_hook_from_meta(meta: dict) -> str:
    for key in ("hook", "title"):
        val = str(meta.get(key) or "").strip()
        if val and key == "hook":
            return val
    desc = str(meta.get("description") or "")
    m = re.search(r"(?im)^\s*HOOK\s*:\s*(.+?)\s*$", desc)
    if m:
        return m.group(1).strip()
    return str(meta.get("title") or "LAST TO QUIT WINS")


def _read_thumb_meta(image_path: Path) -> dict:
    try:
        return json.loads(Path(str(image_path) + ".meta.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def generate_local_thumbnail(meta: dict, work_dir: Path | None = None,
                             video_path: Path | None = None, tag: str = "thumb",
                             log_fn=log) -> dict:
    """Generate a 1280x720 thumbnail via thumb_gen.py (Gemini + Pillow backup), no upload."""
    result = {"source": "none", "model": None, "path": None, "bytes": 0, "mime": None,
              "error": None, "sidecar": {}}
    work_dir = Path(work_dir or (OUT / "tmp_thumbs"))
    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / f"{tag}.jpg"
    if out.exists():
        try:
            out.unlink()
        except Exception:
            pass
    title = str(meta.get("title") or "Neokaiclassy Challenge")
    hook = _thumb_hook_from_meta(meta)
    cmd = [sys.executable, str(THUMB_SCRIPT), "--title", title, "--hook", hook, "--out", str(out)]
    if video_path and Path(video_path).exists():
        cmd += ["--video", str(video_path)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=240, env=os.environ.copy())
        if r.stdout:
            for line in r.stdout.strip().splitlines()[-8:]:
                log_fn(f"thumbnail: {line[:400]}")
        if r.stderr:
            for line in r.stderr.strip().splitlines()[-4:]:
                log_fn(f"thumbnail stderr: {line[:400]}")
        if r.returncode != 0:
            result["error"] = f"thumb_gen.py exited {r.returncode}: {(r.stderr or '')[-400:]}"
            log_fn(f"thumbnail: generator FAILED — {result['error']}")
            return result
    except subprocess.TimeoutExpired:
        result["error"] = "thumb_gen.py timed out after 240s"
        log_fn(f"thumbnail: {result['error']}")
        return result
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"
        log_fn(f"thumbnail: generator error — {result['error']}")
        return result
    if not out.exists() or out.stat().st_size <= 0:
        alt = out.with_suffix(".png")
        if alt.exists() and alt.stat().st_size > 0:
            out = alt
        else:
            result["error"] = "no thumbnail image produced by thumb_gen.py"
            log_fn(f"thumbnail: {result['error']}")
            return result
    size = out.stat().st_size
    if size > 2 * 1024 * 1024:
        result["error"] = f"thumbnail too large ({size} bytes > 2MB)"
        log_fn(f"thumbnail: {result['error']}")
        return result
    sidecar = _read_thumb_meta(out)
    result.update({
        "source": sidecar.get("source") or "backup",
        "model": sidecar.get("model"),
        "path": str(out),
        "bytes": size,
        "mime": "image/png" if out.suffix.lower() == ".png" else "image/jpeg",
        "sidecar": sidecar,
        "gemini_error": sidecar.get("gemini_error"),
    })
    log_fn(f"thumbnail ready: source={result['source']} model={result['model']} "
           f"bytes={size} path={out} gemini_error={result.get('gemini_error')}")
    return result


def generate_and_upload_youtube_thumbnail(service, video_id: str, meta: dict,
                                          work_dir: Path | None = None,
                                          video_path: Path | None = None,
                                          log_fn=log) -> dict:
    """Generate thumbnail (Gemini + Pillow backup) and SET it. Never silently skips."""
    result = {
        "source": "none", "model": None, "path": None, "bytes": 0, "mime": None,
        "api_status": "not_attempted", "api_error": None, "custom_thumbnail_warning": False,
        "sidecar": {},
    }
    if not video_id:
        result.update({"api_status": "skipped_no_video_id", "api_error": "no video_id"})
        log_fn("thumbnail: no video_id, cannot generate/upload")
        return result
    gen = generate_local_thumbnail(meta, work_dir=work_dir, video_path=video_path,
                                   tag=f"thumb_{video_id}", log_fn=log_fn)
    result.update({k: gen.get(k) for k in ("source", "model", "path", "bytes", "mime", "sidecar")})
    result["error"] = gen.get("error")
    if gen.get("error") and gen.get("source") == "none":
        result["api_status"] = "skipped_no_image"
        result["api_error"] = gen.get("error")
        log_fn(f"thumbnail: no image generated — {result['api_error']} (video already uploaded)")
        return result
    try:
        from googleapiclient.http import MediaFileUpload
        media = MediaFileUpload(str(gen["path"]), mimetype=gen["mime"], resumable=False)
        resp = service.thumbnails().set(videoId=video_id, media_body=media).execute(num_retries=2)
        result["api_status"] = "uploaded"
        result["api_response"] = resp if isinstance(resp, dict) else {}
        log_fn(f"THUMBNAIL_SET_OK video_id={video_id} source={result['source']} "
               f"model={result['model']} bytes={result['bytes']} response={resp}")
    except Exception as e:
        msg = f"{type(e).__name__}: {str(e)}"
        result["api_status"] = "failed"
        result["api_error"] = msg[:1200]
        low = msg.lower()
        if any(x in low for x in ("403", "forbidden", "custom thumbnail", "not verified", "unverified")):
            result["custom_thumbnail_warning"] = True
            log_fn("thumbnail: WARNING channel may lack custom-thumbnail verification "
                   f"(YouTube API error: {result['api_error']})")
        else:
            log_fn(f"thumbnail: YouTube thumbnails().set() FAILED: {result['api_error']}")
    return result


def upload_longform(clip_path: Path = FINAL_MP4, meta: dict | None = None, creds=None,
                    log_fn=log) -> dict:
    """Resumable YouTube Data API upload + videos.list verification + thumbnail."""
    if creds is None:
        raise AuthBlocked("YouTube credentials unavailable")
    if meta is None:
        meta = build_longform_metadata()
    clip_path = Path(clip_path)
    if not clip_path.exists() or clip_path.is_symlink() or not clip_path.is_file():
        raise UploadFailed(f"rendered MP4 missing/invalid: {clip_path}")
    try:
        from googleapiclient.http import MediaFileUpload
        from googleapiclient.errors import HttpError
    except Exception as e:
        raise UploadFailed(f"google-api-python-client missing: {e}") from e

    socket.setdefaulttimeout(120)
    try:
        service = ya.build_youtube_service(creds)
    except Exception as e:
        raise AuthBlocked(f"YouTube service build failed: {e}") from e

    visibility = str(meta.get("visibility") or "public")
    body = {
        "snippet": {
            "title": str(meta["title"])[:100],
            "description": str(meta.get("description") or "")[:5000],
            "tags": list(meta.get("tags") or [])[:15],
            "categoryId": "24",
            "defaultLanguage": "en-US",
            "defaultAudioLanguage": "en-US",
        },
        "status": {
            "privacyStatus": visibility,
            "selfDeclaredMadeForKids": bool(meta.get("made_for_kids", False)),
        },
    }
    size_mb = clip_path.stat().st_size / 1_000_000
    log_fn(
        f"upload [youtube]: starting resumable upload {clip_path.name} ({size_mb:.1f} MB) "
        f"title={body['snippet']['title']!r} visibility={visibility}"
    )
    media = MediaFileUpload(
        str(clip_path), mimetype="video/mp4", resumable=True, chunksize=8 * 1024 * 1024
    )
    request = service.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    last_pct = -1
    transient_retries = 0
    t0 = time.monotonic()
    while response is None:
        if time.monotonic() - t0 > UPLOAD_TIMEOUT:
            raise UploadFailed(
                f"upload exceeded hard timeout ({UPLOAD_TIMEOUT}s) at {max(last_pct, 0)}% — media kept"
            )
        try:
            status, response = request.next_chunk(num_retries=2)
            transient_retries = 0
        except HttpError as e:
            code = getattr(getattr(e, "resp", None), "status", None)
            if code in (401, 403):
                raise AuthBlocked(
                    f"YOUTUBE_TOKEN_INVALID: YouTube Data API rejected upload (HTTP {code}) — "
                    "run: python3 scripts/youtube_auth.py --force"
                ) from e
            if code in (500, 502, 503, 504) and transient_retries < UPLOAD_RETRIES:
                transient_retries += 1
                log_fn(f"upload retry {transient_retries}/{UPLOAD_RETRIES} after HTTP {code} …")
                time.sleep(5 * transient_retries)
                continue
            raise UploadFailed(f"YouTube API HttpError {code}: {str(e)[:300]}") from e
        except Exception as e:
            if transient_retries < UPLOAD_RETRIES:
                transient_retries += 1
                log_fn(
                    f"upload retry {transient_retries}/{UPLOAD_RETRIES} after "
                    f"{type(e).__name__}: {str(e)[:180]}"
                )
                time.sleep(5 * transient_retries)
                continue
            raise UploadFailed(f"upload failed: {type(e).__name__}: {str(e)[:300]}") from e
        if status is not None:
            pct = int(status.progress() * 100)
            if pct == 100 or pct >= last_pct + 5:
                total_mb = getattr(status, "total_size", 0) / 1_000_000
                done_mb = getattr(status, "resumable_progress", 0) / 1_000_000
                log_fn(
                    f"upload progress: {pct}% ({done_mb:.1f}/{total_mb:.1f} MB, "
                    f"{time.monotonic() - t0:.0f}s)"
                )
                last_pct = pct

    video_id = str((response or {}).get("id") or "")
    if not video_id:
        raise UploadFailed("YouTube API returned no video id — media kept")
    url = f"https://www.youtube.com/watch?v={video_id}"
    log_fn(f"upload [youtube]: API accepted video_id={video_id} url={url} — verifying via videos.list …")
    verified = _verify_uploaded_video(service, video_id, body["snippet"]["title"], log_fn=log_fn)
    verified["bytes"] = clip_path.stat().st_size
    verified["duration"] = probe_video(clip_path).get("duration")

    # Generate + upload thumbnail; surface exact source/model/API status/errors.
    try:
        thumb = generate_and_upload_youtube_thumbnail(
            service, video_id, meta, work_dir=OUT / "tmp_thumbs",
            video_path=clip_path, log_fn=log_fn,
        )
    except Exception as e:
        thumb = {
            "source": "none", "model": None, "path": None, "bytes": 0,
            "api_status": "failed", "api_error": f"{type(e).__name__}: {e}",
        }
        log_fn(f"thumbnail: unexpected failure surfaced in report: {thumb['api_error']}")
    verified["thumbnail"] = thumb
    return verified


def _dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            try:
                total += p.stat().st_size
            except Exception:
                pass
    return total


def cleanup_after_verified_upload(verification: dict | None, final_mp4: Path | None = None,
                                  tmp_dirs: list[Path] | None = None,
                                  allowed_root: Path | None = None, log_fn=log) -> dict:
    """Delete the rendered MP4 + long-form temp frames ONLY after verified upload."""
    if not verification or not verification.get("verified") or not verification.get("video_id"):
        raise RuntimeError("cleanup blocked: upload is not verified")
    allowed_root = Path(allowed_root or OUT)
    final_mp4 = Path(final_mp4 or FINAL_MP4)
    tmp_dirs = list(TMP_EPISODE_DIRS if tmp_dirs is None else tmp_dirs)
    root = allowed_root.resolve()
    deleted: list[str] = []
    failed: list[str] = []
    freed = 0

    # 1) rendered final MP4 (exact protected name inside output/ only)
    try:
        if final_mp4.exists():
            if (
                final_mp4.name != "final_episode.mp4"
                or final_mp4.is_symlink()
                or not final_mp4.is_file()
                or not sg.is_within(final_mp4, root)
            ):
                failed.append(f"refused unsafe final path: {final_mp4}")
            else:
                size = final_mp4.stat().st_size
                final_mp4.unlink()
                freed += size
                deleted.append(str(final_mp4))
                log_fn(
                    f"storage guard: deleted rendered {final_mp4.name} "
                    f"({size / 1_000_000:.2f} MB) after verified upload"
                )
    except Exception as e:
        failed.append(f"{final_mp4}: {type(e).__name__}: {e}")

    # 2) long-form temp frames/staging dirs (only managed names under output/)
    for d in tmp_dirs:
        try:
            dp = Path(d)
            if not dp.exists():
                continue
            if (
                dp.name not in CLEANUP_DIR_NAMES
                or dp.is_symlink()
                or not dp.is_dir()
                or not sg.is_within(dp, root)
                or dp.resolve() == root
            ):
                failed.append(f"refused unsafe temp path: {dp}")
                continue
            size = _dir_size(dp)
            shutil.rmtree(dp)
            freed += size
            deleted.append(str(dp))
            log_fn(
                f"storage guard: deleted temp dir {dp.name} "
                f"({size / 1_000_000:.2f} MB) after verified upload"
            )
        except Exception as e:
            failed.append(f"{d}: {type(e).__name__}: {e}")

    result = {
        "deleted_paths": deleted,
        "deleted_count": len(deleted),
        "freed_bytes": int(freed),
        "freed_mb": round(freed / 1_000_000, 2),
        "failed": failed,
    }
    log_fn(
        f"storage guard cleanup: deleted {result['deleted_count']} path(s), "
        f"{result['freed_mb']:.2f} MB freed"
        + (f" | failures={failed}" if failed else "")
    )
    return result


def _write_status(doc: dict) -> None:
    try:
        STATUS_JSON.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATUS_JSON.with_suffix(STATUS_JSON.suffix + ".tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, STATUS_JSON)
    except Exception as e:
        log(f"warn: status json write failed: {e}")


def _render(minutes: float) -> None:
    workers = render_workers()
    cmd = [sys.executable, str(RENDER_SCRIPT), "--workers", str(workers), "--minutes", str(minutes)]
    stage("render", f"launching renderer: {' '.join(cmd)} "
                    f"(timeout={RENDER_TIMEOUT}s, workers={workers} from cpu={os.cpu_count()})")
    try:
        run_checked(cmd, "render_cartoon.py", timeout=RENDER_TIMEOUT, cwd=str(BASE), log_file=LOG_FILE)
    except Exception as e:
        msg = f"RENDER_FAILED: {e} — upload skipped, media kept"
        dump_renderer_error_tail(str(e), LOG_FILE, max_lines=100)
        log(msg)
        raise RuntimeError(msg) from e
    stage("render", "render finished")


def _compact_summary(mode: str, meta: dict, probe: dict, verification: dict | None,
                     thumb: dict, verify_status: str, history_note: str = "see workflow step below") -> str:
    v = verification or {}
    lines = [
        f"## Neokaiclassy Long-form — {mode}",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Mode | {mode} |",
        f"| Title | {v.get('snippet_title') or meta.get('title') or '(unknown)'} |",
        f"| Topic source | {meta.get('topic_source') or 'unknown'} |",
        f"| Gemini model | {meta.get('gemini_model') or 'unknown'} |",
        f"| Duration | {probe.get('duration', 0)} s ({float(probe.get('duration') or 0)/60:.1f} min) |",
        f"| File size | {round(float(probe.get('bytes') or 0)/1e6, 2)} MB |",
        f"| Video ID | {v.get('video_id') or 'n/a'} |",
        f"| Video URL | {v.get('url') or 'n/a'} |",
        f"| Thumbnail source | {thumb.get('source', 'n/a')} (model={thumb.get('model')})"
        + (f" — gemini_error: {thumb.get('gemini_error')}" if thumb.get('gemini_error') else "")
        + " |",
        f"| Thumbnail API status | {thumb.get('api_status', 'n/a')}"
        + (f" — error: {thumb.get('api_error')}" if thumb.get('api_error') else "")
        + (" — WARNING: channel may lack custom-thumbnail verification" if thumb.get('custom_thumbnail_warning') else "")
        + " |",
        f"| Verification | {verify_status} |",
        f"| History commit | {history_note} |",
    ]
    return "\n".join(lines)


def run(args) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    log("=== LONGFORM DAILY CRON START ===")
    minutes = float(args.minutes or DEFAULT_MINUTES)
    if minutes > MAX_CLOUD_MINUTES:
        log(f"note: clamping --minutes {minutes} to cloud cap {MAX_CLOUD_MINUTES} min")
        minutes = MAX_CLOUD_MINUTES
    if minutes < 1.0:
        log(f"CONFIG_ERROR: --minutes must be >= 1 (got {minutes})")
        return 1
    log(
        f"config: renderer=scripts/{RENDER_SCRIPT.name} dry_run={args.dry_run} minutes={minutes} "
        f"workers={render_workers()} timeout={RENDER_TIMEOUT}s "
        f"channel={EXPECTED_CHANNEL_TITLE!r} ({EXPECTED_CHANNEL_ID}) log={LOG_FILE}"
    )
    stage("start", f"dry_run={args.dry_run} target={minutes:g} min")

    # 1) fresh topic + script plan (never a silent no-op; generates if missing)
    try:
        concept = ensure_fresh_script(minutes, dry_run=args.dry_run)
    except Exception as e:
        log(f"SCRIPT_SETUP_FAILED: {type(e).__name__}: {e}")
        _write_summary(_compact_summary(
            "dry_run" if args.dry_run else "live",
            {"title": "", "topic_source": "failed", "gemini_model": "unknown"},
            {}, None, {}, f"FAIL — {type(e).__name__}: {e}", "not touched",
        ))
        return 4

    free_mb = sg.disk_info(OUT)["free_mb"]
    log(
        f"storage guard preflight: free={free_mb:.1f} MB | reserve={args.min_free_mb:.0f} MB | "
        f"final={FINAL_MP4} | temp_dirs={[str(p) for p in TMP_EPISODE_DIRS]}"
    )

    if args.check_auth and not args.dry_run:
        try:
            verify_youtube_auth(log)
        except AuthBlocked as e:
            log(f"YOUTUBE_AUTH_BLOCKED: {e} — render/upload skipped, media kept")
            return 2
        if free_mb < args.min_free_mb:
            log(f"note: free {free_mb:.1f} MB < reserve {args.min_free_mb:.0f} MB (real render would block)")
        log("check-auth OK — no render, no upload, no deletion")
        return 0

    if args.dry_run:
        tok = ya.token_local_status(TOKEN_FILE, CLIENT_SECRET_FILE)
        log(
            f"DRY-RUN auth local: token_file={tok.get('path')} present={tok.get('present')} "
            f"valid_structure={tok.get('valid_structure')} has_refresh_token={tok.get('has_refresh_token')} "
            f"needs_refresh={tok.get('needs_refresh')} scopes={tok.get('scopes')}"
        )
        if free_mb < args.min_free_mb:
            log(f"DRY-RUN note: free {free_mb:.1f} MB < reserve {args.min_free_mb:.0f} MB (real run would block)")
        # 2) real render with hard timeout
        try:
            _render(minutes)
        except Exception as e:
            log(f"DRY_RUN_RENDER_FAILED: {e}")
            _write_summary(_compact_summary(
                "dry_run", concept, {}, None, {}, f"FAIL — {e}", "not touched (dry_run) — see workflow step",
            ))
            return 4
        # 3) ffprobe validation
        stage("verify", "ffprobe validation of rendered MP4")
        ok, probe, reason = validate_final_video(FINAL_MP4, minutes)
        log(f"DRY-RUN ffprobe: ok={ok} reason={reason} duration={probe.get('duration')}s "
            f"bytes={probe.get('bytes')} video={probe.get('has_video')} audio={probe.get('has_audio')} "
            f"{probe.get('width')}x{probe.get('height')}@{probe.get('fps')}fps")
        if not ok:
            log(f"DRY_RUN_OUTPUT_INVALID: {reason} — no upload, no deletion")
            _write_summary(_compact_summary(
                "dry_run", concept, probe, None, {}, f"FAIL — {reason}", "not touched (dry_run) — see workflow step",
            ))
            return 4
        # 4) metadata + thumbnail generation (no API upload)
        meta = build_longform_metadata(visibility=args.visibility)
        stage("thumbnail", "generating local thumbnail (Gemini + Pillow backup)")
        thumb = generate_local_thumbnail(meta, work_dir=OUT / "tmp_thumbs", video_path=FINAL_MP4,
                                         tag="longform_dryrun", log_fn=log)
        thumb["api_status"] = "skipped_dry_run"
        if thumb.get("source") == "none":
            log(f"DRY_RUN_THUMBNAIL_FAILED: {thumb.get('error')}")
            _write_summary(_compact_summary(
                "dry_run", meta, probe, None, thumb, f"FAIL — thumbnail {thumb.get('error')}",
                "not touched (dry_run) — see workflow step",
            ))
            return 4
        status = "dry_run_verified"
        log(f"DRY-RUN result: PASS (no upload, no deletion) | title={meta['title']!r} "
            f"duration={probe.get('duration')}s size={probe.get('bytes')/1e6:.2f} MB "
            f"thumb_source={thumb.get('source')} model={thumb.get('model')}")
        _write_status({
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "status": status,
            "dry_run": True,
            "concept": concept,
            "video_probe": probe,
            "metadata": {"title": meta["title"], "visibility": meta["visibility"], "tags_count": len(meta["tags"])},
            "thumbnail": thumb,
        })
        _write_summary(_compact_summary(
            "dry_run", meta, probe, None, thumb, "PASS (ffprobe video+audio, size, duration; no upload)",
            "not mutated (dry_run) — see workflow step",
        ))
        return 0

    if free_mb < args.min_free_mb:
        log(
            f"STORAGE_GUARD_BLOCK: free {free_mb:.1f} MB < required {args.min_free_mb:.0f} MB — "
            "render/upload skipped, existing media untouched"
        )
        return 3

    try:
        creds, chan = verify_youtube_auth(log)
    except AuthBlocked as e:
        log(f"YOUTUBE_AUTH_BLOCKED: {e} — render/upload skipped, media kept")
        return 2

    # 2) render
    try:
        _render(minutes)
    except Exception as e:
        log(str(e))
        return 4

    # 3) ffprobe validation
    stage("verify", "ffprobe validation of rendered MP4")
    ok, probe, reason = validate_final_video(FINAL_MP4, minutes)
    log(f"ffprobe: ok={ok} reason={reason} duration={probe.get('duration')}s bytes={probe.get('bytes')} "
        f"video={probe.get('has_video')} audio={probe.get('has_audio')} "
        f"{probe.get('width')}x{probe.get('height')}@{probe.get('fps')}fps")
    if not ok:
        log(f"RENDER_OUTPUT_INVALID: {reason} — upload skipped, media kept")
        return 4

    try:
        meta = build_longform_metadata(visibility=args.visibility)
    except Exception as e:
        log(f"METADATA_ERROR: {type(e).__name__}: {e} — upload skipped, media kept")
        return 4
    log(
        f"metadata ready: title={meta['title']!r} ({len(meta['title'])} chars) "
        f"tags={len(meta['tags'])} visibility={meta['visibility']} "
        f"file={FINAL_MP4.stat().st_size / 1_000_000:.1f} MB"
    )

    stage("upload", "uploading rendered MP4 to YouTube")
    try:
        verification = upload_longform(FINAL_MP4, meta, creds, log_fn=log)
    except AuthBlocked as e:
        log(f"YOUTUBE_TOKEN_INVALID: {e} — media kept (not deleting any media)")
        return 2
    except UploadFailed as e:
        log(f"UPLOAD_FAILED: {e} — media kept (not deleting any media)")
        return 5
    except Exception as e:
        log(f"UPLOAD_FAILED: {type(e).__name__}: {e} — media kept (not deleting any media)")
        return 5

    thumb = verification.get("thumbnail") or {}
    stage("thumbnail", f"thumbnail source={thumb.get('source')} api_status={thumb.get('api_status')}")

    stage("cleanup", "deleting rendered media after verified upload")
    cleanup = cleanup_after_verified_upload(verification, log_fn=log)
    free_after = sg.disk_info(OUT)["free_mb"]
    status = "published_verified_and_cleaned" if not cleanup["failed"] else "published_verified_cleanup_partial"
    log(
        f"storage after cleanup: free={free_after:.1f} MB | video={verification.get('url')} | "
        f"deleted={cleanup['deleted_paths']}"
    )
    _write_status(
        {
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "status": status,
            "channel": {"title": chan.get("channel_title"), "id": chan.get("channel_id")},
            "video": verification,
            "metadata": {
                "title": meta["title"],
                "visibility": meta["visibility"],
                "tags_count": len(meta["tags"]),
                "topic_source": meta.get("topic_source"),
                "gemini_model": meta.get("gemini_model"),
            },
            "thumbnail": thumb,
            "cleanup": cleanup,
            "storage": {"free_mb_after": free_after, "min_free_mb": args.min_free_mb},
        }
    )
    _write_summary(_compact_summary(
        "live upload", meta, probe, verification, thumb,
        "PASS (YouTube videos.list verified; thumbnail status above)",
        "committed by workflow step below",
    ))
    if cleanup["failed"]:
        log("CLEANUP_PARTIAL: verified upload succeeded but some cleanup was blocked/failed — see above")
        return 6
    log(
        f"=== LONGFORM DAILY CRON END status={status} video_id={verification.get('video_id')} ==="
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Daily long-form render + verified YouTube upload + cleanup")
    ap.add_argument("--dry-run", action="store_true",
                    help="full fresh script + render + thumbnail + ffprobe verification; no upload/delete/history")
    ap.add_argument("--check-auth", action="store_true",
                    help="verify token/channel via YouTube Data API then exit; no render/upload/delete")
    ap.add_argument("--minutes", type=float, default=DEFAULT_MINUTES,
                    help=f"cloud long-form target minutes (default {DEFAULT_MINUTES:g}, capped at {MAX_CLOUD_MINUTES:g})")
    ap.add_argument("--min-free-mb", type=float, default=DEFAULT_MIN_FREE_MB,
                    help=f"Storage Guard free-space reserve before render (default {DEFAULT_MIN_FREE_MB:.0f} MB)")
    ap.add_argument("--visibility", default="public", choices=["public", "unlisted", "private"],
                    help="YouTube visibility for the long-form upload (default public)")
    args = ap.parse_args()
    try:
        return run(args)
    except Exception:
        log(f"FATAL: {traceback.format_exc()}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
