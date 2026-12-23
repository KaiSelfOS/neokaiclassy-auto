#!/usr/bin/env python3
"""Daily 12:30 PM long-form pipeline for the Neokaiclassy YouTube channel.

Flow
  1. Storage Guard preflight (free-space reserve before starting a 30-min render).
  2. Verify YouTube auth from auth/youtube_token.json (refresh + channel check).
     Invalid/missing token blocks the run before any heavy render/deletion.
  3. Run the existing long-form renderer: scripts/render_cartoon.py --workers 1.
  4. Upload output/final_episode.mp4 through the free YouTube Data API v3 using
     metadata from output/upload_metadata.txt (falling back to episode.json).
  5. Verify the uploaded video via videos.list (id + snippet/status).
  6. ONLY after that verification, delete the rendered MP4 and long-form temp
     frames/staging dir (output/tmp_episode). JSON/TXT/logs/credentials are kept.

Fail-safe rules
  * Dry-run / auth-check never render, upload or delete.
  * Render/metadata/upload failures keep all media untouched.
  * No mirror copies, no /sdcard writes, no legacy media cleanup.
  * Log: output/longform_cron.log

Usage
  python3 scripts/longform_cron.py --dry-run
  python3 scripts/longform_cron.py --check-auth
  python3 scripts/longform_cron.py
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE / "scripts") not in sys.path:
    sys.path.insert(0, str(BASE / "scripts"))

import storage_guard as sg
import youtube_auth as ya

OUT = BASE / "output"
FINAL_MP4 = OUT / "final_episode.mp4"
TMP_EPISODE_DIRS = [OUT / "tmp_episode"]
RENDER_SCRIPT = BASE / "scripts" / "render_cartoon.py"
TOKEN_FILE = BASE / "auth" / "youtube_token.json"
CLIENT_SECRET_FILE = BASE / "auth" / "client_secret.json"
META_TXT = OUT / "upload_metadata.txt"
EPISODE_JSON = OUT / "episode.json"
LOG_FILE = OUT / "longform_cron.log"
STATUS_JSON = OUT / "longform_cron_status.json"

EXPECTED_CHANNEL_TITLE = "Neokaiclassy"
EXPECTED_CHANNEL_ID = "UCHRvPg4DcjEkXodnk2t-4eA"
DEFAULT_MIN_FREE_MB = 5500.0
CLEANUP_DIR_NAMES = {"tmp_episode", "tmp_episode_smoke"}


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
        echo = sys.stdout.isatty()
    if echo:
        print(line, flush=True)


def _load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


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


def build_longform_metadata(metadata_path: Path = META_TXT, episode_path: Path = EPISODE_JSON,
                            visibility: str = "public") -> dict:
    """Parse output/upload_metadata.txt; fall back to output/episode.json."""
    ep = _load_json(episode_path, {}) or {}
    if not isinstance(ep, dict):
        ep = {}
    raw = ""
    try:
        raw = Path(metadata_path).read_text(encoding="utf-8")
    except Exception:
        raw = ""

    title = ""
    desc = ""
    tags: list[str] = []
    m = re.search(r"(?m)^Title:\s*(.+?)\s*$", raw)
    if m:
        title = m.group(1).strip()
    m = re.search(r"(?ms)^Description:\s*(.*?)\n\s*\nTags:\s*([^\n]+)", raw)
    if m:
        desc = m.group(1).strip()
        # Keep money amounts like "$10,000,000 challenge" as one tag.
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
    base_title = re.sub(r"^Day\s+\d+:\s*", "", str(ep.get("title") or "MrBeast Challenge")).strip()
    if not base_title:
        base_title = "MrBeast Challenge"
    if not title:
        suffix = f" (Full {dur_label} MrBeast Challenge Cartoon)" if dur_label else " (Full MrBeast Challenge Cartoon)"
        title = f"Day {day}: {base_title}{suffix}"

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
        tags = [
            "mrbeast cartoon", "mrbeast challenge", "animated challenge",
            "mrbeast style animation", "full episode", "kai", "kaivorlogaming",
            "neokaiclassy", f"day {day}",
        ]

    return {
        "title": title[:100],
        "description": desc[:5000],
        "tags": tags[:15],
        "category_id": "24",
        "made_for_kids": False,
        "language": "en",
        "visibility": visibility,
    }


def _verify_uploaded_video(service, video_id: str, expected_title: str, log_fn=log) -> dict:
    last_err = ""
    for attempt in range(1, 6):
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
                        "video_id": video_id,
                        "url": f"https://www.youtube.com/watch?v={video_id}",
                        "snippet_title": got_title,
                        "upload_status": upload_status,
                        "privacy_status": privacy,
                    }
        except Exception as e:
            last_err = f"{type(e).__name__}: {str(e)[:220]}"
        if attempt < 5:
            time.sleep(2 * attempt)
    raise UploadFailed(
        f"upload verification failed for video_id={video_id}: "
        f"{last_err or 'video not returned by videos.list'}"
    )


def upload_longform(clip_path: Path = FINAL_MP4, meta: dict | None = None, creds=None,
                    log_fn=log) -> dict:
    """Resumable YouTube Data API upload + videos.list verification."""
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
            "categoryId": str(meta.get("category_id") or "24"),
            "defaultLanguage": str(meta.get("language") or "en"),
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
    t0 = time.time()
    while response is None:
        try:
            status, response = request.next_chunk(num_retries=3)
            transient_retries = 0
        except HttpError as e:
            code = getattr(getattr(e, "resp", None), "status", None)
            if code in (401, 403):
                raise AuthBlocked(
                    f"YOUTUBE_TOKEN_INVALID: YouTube Data API rejected upload (HTTP {code}) — "
                    "run: python3 scripts/youtube_auth.py --force"
                ) from e
            if code in (500, 502, 503, 504) and transient_retries < 4:
                transient_retries += 1
                log_fn(f"upload retry {transient_retries}/4 after HTTP {code} …")
                time.sleep(5 * transient_retries)
                continue
            raise UploadFailed(f"YouTube API HttpError {code}: {str(e)[:300]}") from e
        except Exception as e:
            if transient_retries < 4:
                transient_retries += 1
                log_fn(
                    f"upload retry {transient_retries}/4 after {type(e).__name__}: {str(e)[:180]}"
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
                    f"{time.time() - t0:.0f}s)"
                )
                last_pct = pct

    video_id = str((response or {}).get("id") or "")
    if not video_id:
        raise UploadFailed("YouTube API returned no video id — media kept")
    url = f"https://www.youtube.com/watch?v={video_id}"
    log_fn(f"upload [youtube]: API accepted video_id={video_id} url={url} — verifying via videos.list …")
    verified = _verify_uploaded_video(service, video_id, body["snippet"]["title"], log_fn=log_fn)

    # Auto-generate + upload thumbnail (graceful; never fails the verified upload).
    try:
        thumb = generate_and_upload_youtube_thumbnail(service, video_id, meta, work_dir=OUT / "tmp_thumbs",
                                                      log_fn=log_fn)
        if thumb:
            verified["thumbnail"] = thumb
    except Exception as e:
        log_fn(f"thumbnail: skipped ({type(e).__name__}: {e})")
    return verified


def _thumb_hook_from_meta(meta: dict) -> str:
    desc = str(meta.get("description") or "")
    m = re.search(r"(?im)^\s*HOOK\s*:\s*(.+?)\s*$", desc)
    if m:
        return m.group(1).strip()
    return str(meta.get("title") or "LAST TO QUIT WINS")


def generate_and_upload_youtube_thumbnail(service, video_id: str, meta: dict,
                                          work_dir: Path | None = None, log_fn=log) -> dict | None:
    """Generate a Gemini thumbnail and set it on YouTube. Never raises fatally."""
    if not video_id:
        log_fn("thumbnail: no video_id, skipping")
        return None
    try:
        import subprocess as _sp
        from googleapiclient.http import MediaFileUpload as _MFU
    except Exception as e:
        log_fn(f"thumbnail: missing deps ({e}) — skipping")
        return None
    work_dir = Path(work_dir or (OUT / "tmp_thumbs"))
    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / f"thumb_{video_id}.jpg"
    title = str(meta.get("title") or "Neokaiclassy Challenge")
    hook = _thumb_hook_from_meta(meta)
    cmd = [sys.executable, str(BASE / "scripts" / "thumb_gen.py"), "--title", title, "--hook", hook, "--out", str(out)]
    try:
        r = _sp.run(cmd, capture_output=True, text=True, timeout=180, env=os.environ.copy())
        if r.stdout:
            for line in r.stdout.strip().splitlines()[-6:]:
                log_fn(f"thumbnail: {line[:400]}")
        if r.stderr:
            for line in r.stderr.strip().splitlines()[-3:]:
                log_fn(f"thumbnail stderr: {line[:400]}")
    except Exception as e:
        log_fn(f"thumbnail: generator failed ({type(e).__name__}: {e}) — skipping")
        return None
    if not out.exists() or out.stat().st_size <= 0:
        alt = out.with_suffix(".png")
        if alt.exists() and alt.stat().st_size > 0:
            out = alt
        else:
            log_fn("thumbnail: no image produced — skipping (video already uploaded)")
            return None
    size = out.stat().st_size
    if size > 2 * 1024 * 1024:
        log_fn(f"thumbnail: file too large ({size} bytes) — skipping")
        return None
    mime = "image/png" if out.suffix.lower() == ".png" else "image/jpeg"
    try:
        media = _MFU(str(out), mimetype=mime, resumable=False)
        service.thumbnails().set(videoId=video_id, media_body=media).execute()
        log_fn(f"thumbnail: uploaded for video_id={video_id} ({size/1024:.0f} KB)")
        return {"video_id": video_id, "path": str(out), "bytes": size, "mime": mime}
    except Exception as e:
        log_fn(f"thumbnail: YouTube thumbnail upload failed ({type(e).__name__}: {e}) — video already uploaded")
        return None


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


def run(args) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    log("=== LONGFORM DAILY CRON START ===")
    log(
        f"config: renderer=scripts/{RENDER_SCRIPT.name} channel={EXPECTED_CHANNEL_TITLE!r} "
        f"({EXPECTED_CHANNEL_ID}) token={TOKEN_FILE} log={LOG_FILE}"
    )
    free_mb = sg.disk_info(OUT)["free_mb"]
    log(
        f"storage guard preflight: free={free_mb:.1f} MB | reserve={args.min_free_mb:.0f} MB | "
        f"final={FINAL_MP4} | temp_dirs={[str(p) for p in TMP_EPISODE_DIRS]}"
    )

    if args.dry_run:
        tok = ya.token_local_status(TOKEN_FILE, CLIENT_SECRET_FILE)
        log(
            f"DRY-RUN auth local: token_file={tok.get('path')} present={tok.get('present')} "
            f"valid_structure={tok.get('valid_structure')} has_refresh_token={tok.get('has_refresh_token')} "
            f"needs_refresh={tok.get('needs_refresh')} scopes={tok.get('scopes')}"
        )
        log(
            "DRY-RUN plan: 1) verify auth/youtube_token.json + Neokaiclassy channel via Data API; "
            "2) run scripts/render_cartoon.py --workers 1; 3) upload output/final_episode.mp4; "
            "4) verify video via videos.list; 5) only then delete output/final_episode.mp4 + output/tmp_episode"
        )
        log("DRY-RUN: no render, no upload, no deletion")
        if free_mb < args.min_free_mb:
            log(f"DRY-RUN note: free {free_mb:.1f} MB < reserve {args.min_free_mb:.0f} MB (real run would block)")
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

    if args.check_auth:
        log("check-auth OK — no render, no upload, no deletion")
        return 0

    cmd = [sys.executable, str(RENDER_SCRIPT), "--workers", "1"]
    log(f"render start: {' '.join(cmd)} (cwd={BASE})")
    t_render = time.time()
    try:
        with LOG_FILE.open("a", encoding="utf-8") as lf:
            proc = subprocess.run(cmd, cwd=str(BASE), stdout=lf, stderr=subprocess.STDOUT)
    except Exception as e:
        log(f"RENDER_LAUNCH_FAILED: {type(e).__name__}: {e} — media kept")
        return 4
    log(f"render finished rc={proc.returncode} elapsed={(time.time() - t_render) / 60:.1f} min")
    if proc.returncode != 0:
        log("RENDER_FAILED: non-zero exit — upload skipped, media kept")
        return 4
    if (
        not FINAL_MP4.exists()
        or FINAL_MP4.is_symlink()
        or not FINAL_MP4.is_file()
        or FINAL_MP4.stat().st_size <= 0
    ):
        log(f"RENDER_OUTPUT_INVALID: {FINAL_MP4} missing/empty — upload skipped, media kept")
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
            },
            "cleanup": cleanup,
            "storage": {"free_mb_after": free_after, "min_free_mb": args.min_free_mb},
        }
    )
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
                    help="print plan + local auth/storage status; no render/upload/delete")
    ap.add_argument("--check-auth", action="store_true",
                    help="verify token/channel via YouTube Data API then exit; no render/upload/delete")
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
