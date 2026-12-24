#!/usr/bin/env python3
"""A2Z Auto-Publish + Immediate Cleanup (zero-cost: YouTube Data API token or saved browser session).

Reads the latest package created by scripts/platform_creator.py, uploads each
platform's tailored asset + metadata, and deletes that asset's local media the
moment its upload is confirmed. Status is appended to output/a2z_pipeline.log.

Auth
  * YouTube: auth/youtube_token.json (created by scripts/youtube_auth.py) is
    used automatically and takes precedence — YouTube uploads go through the
    free YouTube Data API v3, Playwright is skipped for YouTube. The token is
    refreshed + verified before upload; invalid/revoked tokens log a clear
    YOUTUBE_TOKEN_INVALID message and keep media untouched. Env credentials
    (YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN) remain
    supported as a fallback; without token/env, Playwright is used only if
    auth/browser_profile is ready.
  * Instagram + Facebook: until their saved browser session is configured in
    auth/browser_profile, they are skipped gracefully with a clear log line
    (status skipped_auth_not_configured, media kept) so YouTube publishing +
    cleanup runs live right away.

Storage Guard
  * --dry-run never uploads and never deletes; it validates packages, prints
    the exact upload + cleanup plan and remaining free disk space.
  * Real mode deletes each clip / carousel slide right after its upload is
    confirmed, then removes output/tmp_a2z. JSON / TXT / logs are always kept.
  * Media is only ever deleted inside output/packages/<run_id>/.

Usage:
  python3 scripts/youtube_auth.py            # one-time console OAuth -> auth/youtube_token.json
  python3 scripts/auto_publish_cleanup.py --dry-run
  python3 scripts/auto_publish_cleanup.py
  python3 scripts/auto_publish_cleanup.py --platforms youtube,instagram,facebook
  python3 scripts/auto_publish_cleanup.py --manifest output/packages/<id>/manifest.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import storage_guard as sg
import youtube_auth as ya

BASE = Path(__file__).resolve().parents[1]
SCRIPTS = BASE / "scripts"
OUT = BASE / "output"
PACKAGES = OUT / "packages"
AUTH_DIR = BASE / "auth" / "browser_profile"
YT_TOKEN_FILE = ya.DEFAULT_TOKEN
YT_CLIENT_SECRET_FILE = ya.DEFAULT_CLIENT_SECRET
LOG_FILE = OUT / "a2z_pipeline.log"
LATEST_POINTER = PACKAGES / "latest_run.json"
PLATFORM_ORDER = ["youtube_shorts", "instagram", "facebook"]
YOUTUBE_SCOPES = list(ya.SCOPES)
UPLOAD_RETRIES = 3
VERIFY_RETRIES = 5
SUMMARY_MD = OUT / "publish_summary.md"


class AuthError(RuntimeError):
    pass


def now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def plog(msg: str) -> None:
    sg.log_line(f"[A2Z] {msg}", LOG_FILE)


def load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def resolve_manifest(arg: str) -> Path | None:
    if arg:
        p = Path(arg)
        return p if p.exists() else None
    if LATEST_POINTER.exists():
        ptr = load_json(LATEST_POINTER, {}) or {}
        p = Path(ptr.get("manifest") or "")
        if p.exists():
            return p
    cands = sorted(PACKAGES.glob("*/manifest.json"), key=lambda p: p.stat().st_mtime, reverse=True) if PACKAGES.exists() else []
    return cands[0] if cands else None


def browser_session_ready() -> bool:
    return AUTH_DIR.exists() and any(AUTH_DIR.iterdir())


def youtube_env_config() -> dict | None:
    cid = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
    if cid and secret and refresh:
        return {"client_id": cid, "client_secret": secret, "refresh_token": refresh, "source": "env"}
    return None


def _credentials_from_env(cfg: dict):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    creds = Credentials(
        token=None,
        refresh_token=cfg["refresh_token"],
        token_uri=cfg.get("token_uri") or "https://oauth2.googleapis.com/token",
        client_id=cfg["client_id"],
        client_secret=cfg["client_secret"],
        scopes=YOUTUBE_SCOPES,
    )
    try:
        creds.refresh(Request())
    except Exception as e:
        raise ya.YouTubeAuthError(
            f"token_invalid: env YOUTUBE_REFRESH_TOKEN refresh failed ({type(e).__name__}: {str(e)[:180]})"
        ) from e
    if not creds.token:
        raise ya.YouTubeAuthError("token_invalid: env refresh returned no access token")
    return creds


def _thumb_hook_from_meta(meta: dict) -> str:
    for key in ("hook", "fresh_hook"):
        val = str(meta.get(key) or "").strip()
        if val:
            return val
    desc = str(meta.get("description") or "")
    m = re.search(r"(?im)^\s*HOOK\s*:\s*(.+?)\s*$", desc)
    if m:
        return m.group(1).strip()
    return str(meta.get("title") or "WATCH THIS")


def _probe_media(path: Path) -> dict:
    """Explicit-timeout ffprobe media verification."""
    info = {"path": str(path), "bytes": 0, "duration": 0.0, "has_video": False,
            "has_audio": False, "width": None, "height": None, "error": None}
    try:
        if path.exists() and path.is_file():
            info["bytes"] = path.stat().st_size
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,codec_name,width,height",
             "-of", "json", str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30,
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
            if st.get("codec_type") == "audio":
                info["has_audio"] = True
    except subprocess.TimeoutExpired:
        info["error"] = "ffprobe timed out after 30s"
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def _validate_video(path: Path, min_duration: float = 5.0, min_bytes: int = 100_000) -> tuple[bool, dict, str]:
    info = _probe_media(path)
    if info.get("error"):
        return False, info, f"ffprobe error: {info['error']}"
    if info["bytes"] < min_bytes:
        return False, info, f"file too small ({info['bytes']} bytes < {min_bytes})"
    if not info["has_video"]:
        return False, info, "missing video stream"
    if not info["has_audio"]:
        return False, info, "missing audio stream"
    if info["duration"] <= min_duration:
        return False, info, f"duration too short ({info['duration']}s <= {min_duration}s)"
    return True, info, "ok"


def _write_summary(markdown: str) -> None:
    """Write compact Markdown report to $GITHUB_STEP_SUMMARY (+ local file)."""
    text = markdown.rstrip() + "\n"
    try:
        SUMMARY_MD.parent.mkdir(parents=True, exist_ok=True)
        SUMMARY_MD.write_text(text, encoding="utf-8")
    except Exception as e:
        plog(f"warn: local summary write failed: {e}")
    dest = os.environ.get("GITHUB_STEP_SUMMARY")
    if dest:
        try:
            with open(dest, "a", encoding="utf-8") as f:
                f.write(text)
        except Exception as e:
            plog(f"warn: GITHUB_STEP_SUMMARY append failed: {e}")


def _read_thumb_meta(image_path: Path) -> dict:
    sidecar = Path(str(image_path) + ".meta.json")
    try:
        return json.loads(sidecar.read_text(encoding="utf-8"))
    except Exception:
        return {}


def generate_and_upload_youtube_thumbnail(service, video_id: str, meta: dict,
                                          work_dir: Path | None = None,
                                          video_path: Path | None = None) -> dict:
    """Generate thumbnail (Gemini dynamic discovery, Pillow backup) and SET it.

    Never hides errors: logs the exact thumbnails().set() status or full API
    error and warns clearly when the channel lacks custom-thumbnail verification.
    """
    result = {
        "source": "none", "model": None, "path": None, "bytes": 0, "mime": None,
        "api_status": "not_attempted", "api_error": None,
        "custom_thumbnail_warning": False, "sidecar": {},
    }
    if not video_id:
        result["api_status"] = "skipped_no_video_id"
        result["api_error"] = "no video_id"
        plog("thumbnail: no video_id, cannot generate/upload")
        return result
    work_dir = Path(work_dir or (OUT / "tmp_thumbs"))
    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / f"thumb_{video_id}.jpg"
    title = str(meta.get("title") or "Neokaiclassy Challenge")
    hook = _thumb_hook_from_meta(meta)
    cmd = [
        sys.executable, str(SCRIPTS / "thumb_gen.py"),
        "--title", title,
        "--hook", hook,
        "--out", str(out),
    ]
    if video_path and Path(video_path).exists():
        cmd += ["--video", str(video_path)]
    env = os.environ.copy()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180, env=env)
        if r.stdout:
            for line in r.stdout.strip().splitlines()[-8:]:
                plog(f"thumbnail: {line[:500]}")
        if r.stderr:
            for line in r.stderr.strip().splitlines()[-4:]:
                plog(f"thumbnail stderr: {line[:500]}")
        if r.returncode != 0:
            result["api_error"] = f"thumb_gen.py exited {r.returncode}: {(r.stderr or '')[-400:]}"
            plog(f"thumbnail: generator exited {r.returncode} — no silent skip; error={result['api_error']}")
    except subprocess.TimeoutExpired:
        result["api_error"] = "thumb_gen.py timed out after 180s"
        plog(f"thumbnail: {result['api_error']}")
        return result
    except Exception as e:
        result["api_error"] = f"thumb_gen.py failed: {type(e).__name__}: {e}"
        plog(f"thumbnail: {result['api_error']}")
        return result

    if not out.exists() or out.stat().st_size <= 0:
        alt = out.with_suffix(".png")
        if alt.exists() and alt.stat().st_size > 0:
            out = alt
        else:
            result["api_error"] = "no thumbnail image produced by thumb_gen.py"
            plog(f"thumbnail: {result['api_error']}")
            return result
    size = out.stat().st_size
    if size > 2 * 1024 * 1024:
        result["api_error"] = f"thumbnail too large ({size} bytes > 2MB)"
        plog(f"thumbnail: {result['api_error']}")
        return result
    sidecar = _read_thumb_meta(out)
    mime = "image/png" if out.suffix.lower() == ".png" else "image/jpeg"
    result.update({
        "source": sidecar.get("source") or "backup",
        "model": sidecar.get("model"),
        "path": str(out),
        "bytes": size,
        "mime": mime,
        "sidecar": sidecar,
        "generated_at": now_iso(),
    })
    try:
        from googleapiclient.http import MediaFileUpload
        try:
            media = MediaFileUpload(str(out), mimetype=mime, resumable=False)
            resp = service.thumbnails().set(videoId=video_id, media_body=media).execute(num_retries=2)
            result["api_status"] = "uploaded"
            result["api_response"] = resp if isinstance(resp, dict) else {}
            plog(f"THUMBNAIL_SET_OK video_id={video_id} source={result['source']} "
                 f"model={result['model']} bytes={size} mime={mime} response={resp}")
        except Exception as e:
            msg = f"{type(e).__name__}: {str(e)}"
            result["api_status"] = "failed"
            result["api_error"] = msg[:1200]
            low = msg.lower()
            if any(x in low for x in ("403", "forbidden", "custom thumbnail", "not verified", "unverified")):
                result["custom_thumbnail_warning"] = True
                plog("thumbnail: WARNING channel may lack custom-thumbnail verification "
                     f"(YouTube API error: {result['api_error']})")
            else:
                plog(f"thumbnail: YouTube thumbnails().set() FAILED: {result['api_error']}")
    except Exception as e:
        result["api_status"] = "failed"
        result["api_error"] = f"{type(e).__name__}: {str(e)}"[:1200]
        plog(f"thumbnail: dependency/import failure: {result['api_error']}")
    return result

def prepare_youtube_auth() -> dict:
    """Resolve YouTube auth mode and verify credentials.

    Priority:
      1. auth/youtube_token.json when present -> Data API, Playwright NEVER used for YouTube
         (if the token is invalid/revoked, YouTube is blocked with a clear error).
      2. env client id/secret/refresh token -> Data API.
      3. auth/browser_profile -> Playwright fallback only when no token file exists.
      4. none -> AUTH_MISSING.
    """
    result = {
        "mode": None,
        "creds": None,
        "source": None,
        "error": None,
        "token_file_present": YT_TOKEN_FILE.exists(),
        "browser_ready": browser_session_ready(),
    }
    if YT_TOKEN_FILE.exists():
        result["mode"] = "token_file"
        result["source"] = str(YT_TOKEN_FILE)
        try:
            result["creds"] = ya.ensure_credentials(
                YT_TOKEN_FILE,
                scopes=YOUTUBE_SCOPES,
                client_secret_file=YT_CLIENT_SECRET_FILE,
                save=True,
                force_refresh=True,
            )
        except ya.YouTubeAuthError as e:
            result["error"] = str(e)
        except Exception as e:
            result["error"] = f"token_verification_failed: {type(e).__name__}: {e}"
        return result
    env_cfg = youtube_env_config()
    if env_cfg:
        result["mode"] = "env"
        result["source"] = "env:YOUTUBE_REFRESH_TOKEN"
        try:
            result["creds"] = _credentials_from_env(env_cfg)
        except ya.YouTubeAuthError as e:
            result["error"] = str(e)
        except Exception as e:
            result["error"] = f"env_token_verification_failed: {type(e).__name__}: {e}"
        return result
    if result["browser_ready"]:
        result["mode"] = "browser"
        result["source"] = str(AUTH_DIR)
        return result
    result["error"] = (
        f"token_missing: {YT_TOKEN_FILE} not found and auth/browser_profile is empty — "
        "run: python3 scripts/youtube_auth.py"
    )
    return result


# ─────────────────────────────────────────────────────────────────────────────
# Uploaders
def upload_youtube_api(clip: Path, meta: dict, visibility: str, creds=None) -> dict:
    if creds is None:
        prep = prepare_youtube_auth()
        creds = prep.get("creds")
        if creds is None:
            raise ya.YouTubeAuthError(prep.get("error") or "YouTube Data API credentials unavailable")
    try:
        from googleapiclient.http import MediaFileUpload
        from googleapiclient.errors import HttpError
    except Exception as e:
        raise ya.YouTubeAuthError(f"google-api-python-client missing: {e}") from e
    socket.setdefaulttimeout(120)

    clip = Path(clip)
    ok_video, probe, reason = _validate_video(clip, min_duration=15.0, min_bytes=100_000)
    if not ok_video:
        raise RuntimeError(f"pre-upload validation failed for {clip}: {reason}")

    service = ya.build_youtube_service(creds)
    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": meta.get("description", "")[:5000],
            "tags": meta.get("tags", [])[:15],
            "categoryId": str(meta.get("category_id") or "24"),
            "defaultLanguage": meta.get("language") or "en",
        },
        "status": {
            "privacyStatus": visibility,
            "selfDeclaredMadeForKids": bool(meta.get("made_for_kids", False)),
        },
    }
    media = MediaFileUpload(str(clip), mimetype="video/mp4", resumable=True, chunksize=8 * 1024 * 1024)
    request = service.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    transient_retries = 0
    last_pct = -1
    while response is None:
        try:
            status, response = request.next_chunk(num_retries=2)
            transient_retries = 0
            if status:
                pct = int(status.progress() * 100)
                if pct == 100 or pct >= last_pct + 10:
                    plog(f"YouTube API upload progress: {pct}%")
                    last_pct = pct
        except HttpError as e:
            code = getattr(getattr(e, "resp", None), "status", None)
            if code in (401, 403):
                raise ya.YouTubeAuthError(
                    f"token_invalid: YouTube Data API rejected the upload (HTTP {code}) — "
                    "run: python3 scripts/youtube_auth.py --force"
                ) from e
            if code in (500, 502, 503, 504) and transient_retries < UPLOAD_RETRIES:
                transient_retries += 1
                plog(f"YouTube API upload retry {transient_retries}/{UPLOAD_RETRIES} after HTTP {code}")
                time.sleep(3 * transient_retries)
                continue
            raise RuntimeError(f"YouTube API HttpError {code}: {str(e)[:400]}") from e
        except Exception as e:
            if transient_retries < UPLOAD_RETRIES:
                transient_retries += 1
                plog(f"YouTube API upload retry {transient_retries}/{UPLOAD_RETRIES} after "
                     f"{type(e).__name__}: {str(e)[:200]}")
                time.sleep(3 * transient_retries)
                continue
            raise RuntimeError(f"YouTube upload failed: {type(e).__name__}: {str(e)[:400]}") from e
    vid = str((response or {}).get("id") or "")
    if not vid:
        raise RuntimeError("YouTube API returned no video id")
    url = f"https://www.youtube.com/watch?v={vid}"
    plog(f"upload [youtube]: API accepted video_id={vid} url={url} — verifying via videos.list …")

    verified_item = None
    last_err = ""
    for attempt in range(1, VERIFY_RETRIES + 1):
        try:
            check = service.videos().list(part="status,snippet", id=vid).execute(num_retries=2)
            items = check.get("items") or []
            if items and items[0].get("id") == vid:
                verified_item = items[0]
                break
            last_err = "video not returned by videos.list"
        except Exception as e:
            last_err = f"{type(e).__name__}: {str(e)[:220]}"
        if attempt < VERIFY_RETRIES:
            time.sleep(min(2 * attempt, 8))
    if verified_item is None:
        raise RuntimeError(f"upload verification failed for video_id={vid}: {last_err}")
    snippet = verified_item.get("snippet") or {}
    status_doc = verified_item.get("status") or {}
    got_title = str(snippet.get("title") or "")
    upload_status = str(status_doc.get("uploadStatus") or "")
    privacy = str(status_doc.get("privacyStatus") or "")
    plog(f"VERIFIED_UPLOAD [youtube]: video_id={vid} title={got_title!r} "
         f"upload_status={upload_status} privacy={privacy}")

    result = {
        "method": "youtube_data_api",
        "verified": True,
        "verification_method": "videos.list(part=status,snippet)",
        "video_id": vid,
        "url": url,
        "snippet_title": got_title,
        "upload_status": upload_status,
        "privacy_status": privacy,
        "bytes": probe.get("bytes"),
        "duration": probe.get("duration"),
        "width": probe.get("width"),
        "height": probe.get("height"),
        "uploaded_at": now_iso(),
    }
    thumb = generate_and_upload_youtube_thumbnail(
        service, vid, meta, work_dir=(OUT / "tmp_thumbs"), video_path=clip
    )
    result["thumbnail"] = thumb
    return result

def _launch_ctx(p, headless: bool = True):
    return p.chromium.launch_persistent_context(
        str(AUTH_DIR),
        headless=headless,
        args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        viewport={"width": 1280, "height": 900},
    )


def _wait_confirm(page, regex: str, timeout_s: int = 180) -> bool:
    deadline = time.time() + timeout_s
    pat = re.compile(regex, re.I)
    while time.time() < deadline:
        page.wait_for_timeout(2500)
        try:
            body = page.inner_text("body", timeout=8000)
        except Exception:
            body = ""
        if pat.search(body or "") or pat.search(page.url or ""):
            return True
    return False


def upload_youtube_browser(clip: Path, meta: dict, visibility: str) -> dict:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    with sync_playwright() as p:
        ctx = _launch_ctx(p)

        def _inner():
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(30000)
            page.goto("https://studio.youtube.com", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3500)
            if "accounts.google.com" in page.url or "Sign in" in page.title():
                raise AuthError("YouTube Studio saved session is not logged in")
            try:
                page.get_by_role("button", name=re.compile("Create", re.I)).first.click(timeout=15000)
            except Exception:
                page.get_by_text(re.compile("Create", re.I)).first.click(timeout=10000)
            page.wait_for_timeout(1200)
            try:
                page.get_by_role("menuitem", name=re.compile("Upload videos", re.I)).first.click(timeout=8000)
            except Exception:
                page.get_by_text(re.compile("Upload videos", re.I)).first.click(timeout=8000)
            try:
                page.locator('input[type="file"]').first.set_input_files(str(clip), timeout=45000)
            except Exception:
                with page.expect_file_chooser(timeout=30000) as fc:
                    page.get_by_role("button", name=re.compile("SELECT FILES", re.I)).first.click()
                fc.value.set_files(str(clip))
            title_box = page.get_by_role("textbox", name=re.compile("Title", re.I)).first
            title_box.wait_for(timeout=90000)
            title_box.fill(meta["title"][:100])
            try:
                page.get_by_role("textbox", name=re.compile("Description", re.I)).first.fill(meta.get("description", "")[:5000])
            except Exception:
                pass
            try:
                page.get_by_role("radio", name=re.compile("not made for kids", re.I)).first.check(timeout=4000)
            except Exception:
                pass
            for _ in range(3):
                try:
                    page.get_by_role("button", name=re.compile("^Next$", re.I)).first.click(timeout=9000)
                    page.wait_for_timeout(1500)
                except Exception:
                    break
            vis = {"public": "Public", "unlisted": "Unlisted", "private": "Private"}.get(visibility, "Public")
            try:
                page.get_by_role("radio", name=re.compile(f"^{vis}$", re.I)).first.check(timeout=6000)
            except Exception:
                pass
            try:
                page.get_by_role("button", name=re.compile("^(Publish|Save)$", re.I)).first.click(timeout=12000)
            except PWTimeout as e:
                raise RuntimeError("YouTube publish button not found") from e
            ok = _wait_confirm(page, r"Video published|Checks complete|Upload complete|Published|youtube\.com/watch", 240)
            if not ok:
                raise RuntimeError("YouTube upload confirmation not detected (media kept)")
            return {"method": "browser_session", "url": page.url, "confirmed": True}

        try:
            return _inner()
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def _ig_open_create(page) -> None:
    page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3500)
    if "/accounts/login" in page.url:
        raise AuthError("Instagram saved session is not logged in")
    selectors = [
        'svg[aria-label="New post"]',
        'svg[aria-label="Create"]',
        'a[href="/create/select/"]',
        'div[role="button"]:has(svg[aria-label="New post"])',
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.click(timeout=8000)
                page.wait_for_timeout(1800)
                return
        except Exception:
            continue
    try:
        page.get_by_text(re.compile("^Create$", re.I)).first.click(timeout=8000)
        page.wait_for_timeout(1500)
        return
    except Exception:
        pass
    raise RuntimeError("Instagram create button not found in current web UI")


def upload_instagram_browser(kind: str, media: list[Path], meta: dict) -> dict:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = _launch_ctx(p)

        def _inner():
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(30000)
            _ig_open_create(page)
            page.locator('input[type="file"]').first.set_input_files([str(x) for x in media], timeout=45000)
            page.wait_for_timeout(3500)
            # Crop / Next steps
            for _ in range(3):
                clicked = False
                for name in ("Next", "OK", "Crop"):
                    try:
                        btn = page.get_by_role("button", name=re.compile(f"^{name}$", re.I)).first
                        if btn.is_visible():
                            btn.click(timeout=8000)
                            page.wait_for_timeout(1800)
                            clicked = True
                            break
                    except Exception:
                        continue
                if not clicked:
                    break
            caption = meta.get("caption") or meta.get("text") or ""
            try:
                box = page.locator('div[contenteditable="true"], textarea').first
                box.wait_for(timeout=20000)
                box.click()
                box.fill(caption[:2200])
            except Exception as e:
                raise RuntimeError(f"Instagram caption box not found: {e}") from e
            try:
                page.get_by_role("button", name=re.compile("^Share$", re.I)).first.click(timeout=12000)
            except Exception as e:
                raise RuntimeError("Instagram Share button not found") from e
            ok = _wait_confirm(page, r"Your post has been shared|Post shared|Reel shared|/p/|/reel/", 240)
            if not ok:
                raise RuntimeError("Instagram upload confirmation not detected (media kept)")
            return {"method": "browser_session", "kind": kind, "url": page.url, "confirmed": True}

        try:
            return _inner()
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def upload_facebook_reel_browser(clip: Path, meta: dict) -> dict:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = _launch_ctx(p)

        def _inner():
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(30000)
            page.goto("https://www.facebook.com/reel/create", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4000)
            if "/login" in page.url or page.locator('input[name="email"]').count() > 0:
                raise AuthError("Facebook saved session is not logged in")
            try:
                page.locator('input[type="file"]').first.set_input_files(str(clip), timeout=45000)
            except Exception as e:
                raise RuntimeError(f"Facebook reel file input not found: {e}") from e
            page.wait_for_timeout(5000)
            try:
                page.locator('div[contenteditable="true"], textarea').first.fill(meta.get("caption", "")[:2200])
            except Exception:
                pass
            try:
                page.get_by_role("button", name=re.compile("^Publish$|^Post$|^Share$", re.I)).first.click(timeout=12000)
            except Exception as e:
                raise RuntimeError("Facebook reel publish button not found") from e
            ok = _wait_confirm(page, r"Reel published|Your reel was published|Shared|Published|/reel/", 240)
            if not ok:
                raise RuntimeError("Facebook reel upload confirmation not detected (media kept)")
            return {"method": "browser_session", "url": page.url, "confirmed": True}

        try:
            return _inner()
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def upload_facebook_post_browser(text: str) -> dict:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = _launch_ctx(p)

        def _inner():
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(30000)
            page.goto("https://www.facebook.com/", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4000)
            if "/login" in page.url or page.locator('input[name="email"]').count() > 0:
                raise AuthError("Facebook saved session is not logged in")
            opened = False
            for sel in ['div[role="button"]:has-text("What\'s on your mind")',
                        'span:has-text("What\'s on your mind")',
                        '[aria-label="Create a post"]']:
                try:
                    loc = page.locator(sel).first
                    if loc.count() > 0:
                        loc.click(timeout=8000)
                        page.wait_for_timeout(2200)
                        opened = True
                        break
                except Exception:
                    continue
            if not opened:
                raise RuntimeError("Facebook post composer not found")
            box = page.locator('div[contenteditable="true"][role="textbox"], div[contenteditable="true"]').first
            box.wait_for(timeout=15000)
            box.click()
            box.fill(text[:5000])
            page.wait_for_timeout(1000)
            try:
                page.get_by_role("button", name=re.compile("^Post$", re.I)).first.click(timeout=12000)
            except Exception as e:
                raise RuntimeError("Facebook Post button not found") from e
            page.wait_for_timeout(5000)
            return {"method": "browser_session", "url": page.url, "confirmed": True, "note": "post submit clicked"}

        try:
            return _inner()
        finally:
            try:
                ctx.close()
            except Exception:
                pass


# ─────────────────────────────────────────────────────────────────────────────
# Publish + cleanup
def cleanup_for_plan(run_dir: Path, plan: dict) -> dict:
    media = [m for m in plan.get("media") or [] if m]
    if not media:
        return {"deleted_files": [], "freed_bytes": 0, "freed_mb": 0.0}
    return sg.cleanup_package_media(run_dir, targets=media, dry_run=False, log_fn=plog)


def mark_plan_done(manifest: dict, manifest_path: Path, platform: str, plan: dict,
                   result: dict, cleanup: dict) -> None:
    plan["status"] = "published"
    plan["published_at"] = now_iso()
    plan["result"] = result
    plan["cleanup"] = cleanup
    pkg = manifest["platforms"][platform]
    media_set = {Path(m).as_posix() for m in (plan.get("media") or [])}
    for a in pkg.get("assets") or []:
        if a.get("path") in media_set:
            a["uploaded"] = True
            a["status"] = "uploaded_and_deleted"
            a["deleted"] = True
            a["deleted_at"] = now_iso()
    plans = pkg.get("upload_plan") or []
    if plans and all(p.get("status") == "published" for p in plans):
        pkg["status"] = "published"
    manifest["upload"] = manifest.get("upload") or {}
    manifest["upload"]["last_update"] = now_iso()
    save_json(manifest_path, manifest)


def _concept_info(manifest: dict, run_dir: Path) -> dict:
    """Resolve headline/topic/model metadata for reports."""
    meta: dict = {}
    yt_plan = None
    for plan in ((manifest.get("platforms") or {}).get("youtube_shorts") or {}).get("upload_plan") or []:
        if plan.get("kind") == "youtube_video":
            yt_plan = plan
            break
    if yt_plan and yt_plan.get("metadata_file"):
        meta = load_json(run_dir / yt_plan["metadata_file"], {}) or {}
    fresh = load_json(OUT / "fresh_topic.json", {}) or {}
    title = str(meta.get("title") or manifest.get("episode_title") or fresh.get("full_title") or fresh.get("title") or "").strip()
    return {
        "title": title,
        "hook": str(meta.get("hook") or manifest.get("fresh_hook") or fresh.get("hook") or "").strip(),
        "topic_source": str(meta.get("topic_source") or manifest.get("topic_source") or fresh.get("topic_source") or "unknown"),
        "gemini_model": str(meta.get("gemini_model") or manifest.get("gemini_model") or fresh.get("gemini_model") or "unknown"),
        "fresh": fresh,
    }


def _dry_run_thumbnail(meta: dict, clip: Path | None, work_dir: Path, tag: str) -> dict:
    """Generate a thumbnail locally with thumb_gen.py (Gemini + Pillow backup) — no upload."""
    info = {"source": "none", "model": None, "path": None, "bytes": 0, "error": None, "sidecar": {}}
    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / f"dryrun_{tag}_thumb.jpg"
    if out.exists():
        try:
            out.unlink()
        except Exception:
            pass
    hook = _thumb_hook_from_meta(meta)
    cmd = [
        sys.executable, str(SCRIPTS / "thumb_gen.py"),
        "--title", str(meta.get("title") or "Neokaiclassy Challenge"),
        "--hook", hook,
        "--out", str(out),
    ]
    if clip and clip.exists():
        cmd += ["--video", str(clip)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if r.stdout:
            for line in r.stdout.strip().splitlines()[-8:]:
                plog(f"DRY-RUN thumbnail: {line[:500]}")
        if r.stderr:
            for line in r.stderr.strip().splitlines()[-4:]:
                plog(f"DRY-RUN thumbnail stderr: {line[:500]}")
        if r.returncode != 0:
            info["error"] = f"thumb_gen.py exited {r.returncode}: {(r.stderr or '')[-400:]}"
            plog(f"DRY-RUN thumbnail: FAILED {info['error']}")
            return info
    except subprocess.TimeoutExpired:
        info["error"] = "thumb_gen.py timed out after 180s"
        plog(f"DRY-RUN thumbnail: {info['error']}")
        return info
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
        plog(f"DRY-RUN thumbnail: {info['error']}")
        return info
    if not out.exists() or out.stat().st_size <= 0:
        alt = out.with_suffix(".png")
        if alt.exists() and alt.stat().st_size > 0:
            out = alt
        else:
            info["error"] = "thumb_gen.py produced no output image"
            plog(f"DRY-RUN thumbnail: {info['error']}")
            return info
    sidecar = _read_thumb_meta(out)
    info.update({
        "source": sidecar.get("source") or "backup",
        "model": sidecar.get("model"),
        "path": str(out),
        "bytes": out.stat().st_size,
        "sidecar": sidecar,
        "error": sidecar.get("gemini_error"),
    })
    plog(f"DRY-RUN thumbnail OK: source={info['source']} model={info['model']} "
         f"bytes={info['bytes']} path={out} error={info['error']}")
    return info


def dry_run_report(manifest: dict, manifest_path: Path, run_dir: Path,
                   selected: list[str] | None = None) -> int:
    selected = selected or ["youtube_shorts"]
    day = manifest.get("day")
    plog(f"=== DRY-RUN publish+cleanup | run_id={manifest.get('run_id')} day={day} ===")
    plog(f"manifest: {manifest_path} (package_dry_run={manifest.get('dry_run')})")
    if manifest.get("dry_run"):
        plog("note: package was built with --dry-run; clips are planned only, carousel PNGs exist. "
             "Run platform_creator.py without --dry-run to render publishable clips.")
    media_total = 0
    planned_est = 0.0
    failures = 0
    verified: list[dict] = []
    thumb_info: dict = {"source": "none", "model": None, "error": "not generated"}
    concept = _concept_info(manifest, run_dir)
    for platform in PLATFORM_ORDER:
        if platform not in selected:
            continue
        pkg = (manifest.get("platforms") or {}).get(platform)
        if not pkg:
            continue
        for plan in pkg.get("upload_plan") or []:
            kind = plan.get("kind")
            media = plan.get("media") or []
            existing = [run_dir / m for m in media if (run_dir / m).exists()]
            size = sum(x.stat().st_size for x in existing)
            media_total += size
            est = 0.0
            for a in pkg.get("assets") or []:
                if a.get("path") in media and not a.get("exists"):
                    est += float(a.get("estimated_mb") or 0.0)
            planned_est += est
            meta = {}
            if plan.get("metadata_file"):
                meta = load_json(run_dir / plan["metadata_file"], {}) or {}
            label = meta.get("title") or (meta.get("caption") or "").splitlines()[0:1]
            if isinstance(label, list):
                label = label[0] if label else (meta.get("comment_question") or "(text post)")
            plog(f"DRY-RUN [{platform}] {kind} -> would publish: {str(label)[:110]}")
            if media:
                plog(f"          media: {', '.join(media)} (present={len(existing)}/{len(media)}, {size/1e6:.2f} MB"
                     + (f", planned clips est {est:.1f} MB" if est else "") + ")")
            else:
                plog("          media: none (text-only post; JSON/TXT kept)")
            plog(f"          on confirmed upload would delete: {', '.join(media) if media else 'no media'}")
            if platform == "youtube_shorts" and kind == "youtube_video":
                if not existing:
                    failures += 1
                    plog(f"DRY-RUN [{platform}] {plan.get('id')}: FAIL no rendered clip found "
                         f"(package_dry_run={manifest.get('dry_run')})")
                    verified.append({"platform": platform, "ok": False, "reason": "clip missing"})
                    continue
                clip = existing[0]
                ok_video, probe, reason = _validate_video(clip, min_duration=15.0, min_bytes=100_000)
                plog(f"DRY-RUN ffprobe [{platform}] {clip.name}: ok={ok_video} reason={reason} "
                     f"duration={probe.get('duration')}s vid={probe.get('width')}x{probe.get('height')} "
                     f"audio={probe.get('has_audio')} bytes={probe.get('bytes')}")
                if not ok_video:
                    failures += 1
                verified.append({"platform": platform, "ok": ok_video, "reason": reason,
                                 "probe": probe, "clip": str(clip)})
                if ok_video:
                    thumb_info = _dry_run_thumbnail(meta or concept, clip, OUT / "tmp_thumbs", "youtube")
                    if thumb_info.get("error") and thumb_info.get("source") == "none":
                        failures += 1
            elif platform == "youtube_shorts" and existing:
                clip = existing[0]
                ok_video, probe, reason = _validate_video(clip, min_duration=5.0, min_bytes=100_000)
                plog(f"DRY-RUN ffprobe [{platform}] {clip.name}: ok={ok_video} reason={reason}")
                if not ok_video:
                    failures += 1
                verified.append({"platform": platform, "ok": ok_video, "reason": reason, "probe": probe})
    cleanup_prev = sg.cleanup_package_media(run_dir, dry_run=True)
    tmp_prev = sg.cleanup_temp_dirs([sg.TMP_A2Z], dry_run=True)
    info = sg.disk_info()
    plog(f"DRY-RUN cleanup preview: {len(cleanup_prev['deleted_files'])} existing media file(s) "
         f"({cleanup_prev['freed_mb']:.2f} MB) + tmp_a2z {tmp_prev['freed_mb']:.2f} MB; "
         f"planned clips ~{planned_est:.1f} MB; media kept for now (no upload confirmation)")
    tok_status = ya.token_local_status(YT_TOKEN_FILE, YT_CLIENT_SECRET_FILE)
    env_ready = bool(youtube_env_config())
    browser_ok = browser_session_ready()
    if tok_status.get("present"):
        yt_mode = "token_file"
        tok_note = (f"structure={'ok' if tok_status.get('valid_structure') else 'INVALID'} "
                    f"refresh_token={'yes' if tok_status.get('has_refresh_token') else 'no'} "
                    f"needs_refresh={tok_status.get('needs_refresh')}")
        if not tok_status.get("valid_structure"):
            tok_note += f" ({tok_status.get('note')})"
    elif env_ready:
        yt_mode, tok_note = "env", "YOUTUBE_REFRESH_TOKEN present"
    else:
        yt_mode, tok_note = "not_configured", "run scripts/youtube_auth.py"
    plog(f"DRY-RUN auth: youtube_token_file={tok_status.get('path')} [{tok_note}] | "
         f"youtube_api_mode={yt_mode} | browser_profile={'ready' if browser_ok else 'EMPTY'}")
    line = next((v for v in verified if v.get("probe")), None)
    probe = (line or {}).get("probe") or {}
    t_ok = thumb_info.get("source") != "none" and not (thumb_info.get("error") and thumb_info.get("source") == "none")
    status_txt = "PASS" if failures == 0 else "FAIL"
    md = [
        "## Neokaiclassy Shorts — dry-run verification",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Mode | dry_run=true (no upload, no history mutation) |",
        f"| Title | {concept.get('title') or '(unknown)'} |",
        f"| Topic source | {concept.get('topic_source')} |",
        f"| Gemini model | {concept.get('gemini_model')} |",
        f"| Clip | {line.get('clip', '(none)') if line else '(none)'} |",
        f"| Duration | {probe.get('duration', 0)} s |",
        f"| File size | {round((probe.get('bytes') or 0)/1e6, 2)} MB |",
        f"| Video/Audio streams | video={probe.get('has_video')} audio={probe.get('has_audio')} |",
        f"| Thumbnail | source={thumb_info.get('source')} model={thumb_info.get('model')} "
        f"bytes={thumb_info.get('bytes', 0)} error={thumb_info.get('error')} |",
        f"| Upload | skipped (dry_run=true) |",
        f"| Verification | {status_txt} |",
    ]
    _write_summary("\n".join(md))
    plog(f"DRY-RUN result: {status_txt} (no upload, no deletion) | "
         f"free disk {info['free_gb']} GB ({info['free_mb']:.1f} MB)")
    return 0 if failures == 0 else 1

def main() -> int:
    ap = argparse.ArgumentParser(description="A2Z Auto-Publish + immediate Storage Guard cleanup")
    ap.add_argument("--manifest", default="", help="path to output/packages/<run>/manifest.json (default latest)")
    ap.add_argument("--dry-run", action="store_true", help="validate package, print upload + cleanup plan, delete nothing")
    ap.add_argument("--platforms", default="youtube,instagram,facebook",
                    help="comma list: youtube,instagram,facebook")
    ap.add_argument("--visibility", default="", choices=["", "public", "unlisted", "private"],
                    help="override YouTube visibility (default from metadata)")
    ap.add_argument("--headless", action="store_true", default=True, help="headless Playwright (default true)")
    args = ap.parse_args()

    manifest_path = resolve_manifest(args.manifest)
    if not manifest_path:
        plog("ERROR no package manifest found; run scripts/platform_creator.py first")
        return 1
    run_dir = manifest_path.parent
    manifest = load_json(manifest_path, {}) or {}
    if not manifest.get("platforms"):
        plog(f"ERROR invalid manifest (no platforms): {manifest_path}")
        return 1

    selected = []
    for x in args.platforms.split(","):
        x = x.strip().lower()
        if x in ("youtube", "youtube_shorts", "yt"):
            selected.append("youtube_shorts")
        elif x == "instagram":
            selected.append("instagram")
        elif x == "facebook":
            selected.append("facebook")
    selected = [p for p in PLATFORM_ORDER if p in selected]

    if args.dry_run:
        return dry_run_report(manifest, manifest_path, run_dir, selected)

    plog(f"=== PUBLISH START | run_id={manifest.get('run_id')} day={manifest.get('day')} platforms={selected} ===")
    browser_ok = browser_session_ready()
    yt_auth = {"mode": "not_selected", "creds": None, "source": None, "error": None}
    if "youtube_shorts" in selected:
        yt_auth = prepare_youtube_auth()
        mode = yt_auth.get("mode")
        if mode == "token_file":
            if yt_auth.get("creds") is not None:
                chan = {}
                try:
                    chan = ya.fetch_channel_info(yt_auth["creds"])
                except ya.YouTubeAuthError as e:
                    yt_auth["error"] = str(e)
                    yt_auth["creds"] = None
                if yt_auth.get("creds") is not None:
                    ch_txt = ""
                    if chan.get("channel_title"):
                        ch_txt = f" channel={chan.get('channel_title')!r} ({chan.get('channel_id')})"
                    plog(f"auth [youtube]: token valid via auth/youtube_token.json — YouTube Data API active, Playwright skipped{ch_txt}")
                    if chan.get("warning"):
                        plog(f"auth [youtube]: note: {chan['warning']}")
            if yt_auth.get("creds") is None:
                plog(f"YOUTUBE_TOKEN_INVALID: {yt_auth.get('error')} — YouTube upload blocked, media kept "
                     "(Playwright skipped because auth/youtube_token.json is present)")
        elif mode == "env":
            if yt_auth.get("creds") is not None:
                plog("auth [youtube]: token valid via env YOUTUBE_REFRESH_TOKEN — YouTube Data API active, Playwright skipped")
            else:
                plog(f"YOUTUBE_TOKEN_INVALID: {yt_auth.get('error')} — YouTube upload blocked, media kept")
        elif mode == "browser":
            plog("auth [youtube]: no auth/youtube_token.json or env token — using saved Playwright session auth/browser_profile")
        else:
            plog(f"AUTH_MISSING [youtube]: {yt_auth.get('error')} — media kept")
    for social in ("instagram", "facebook"):
        if social in selected and not browser_ok:
            plog(f"SKIP [{social}] auth not configured (auth/browser_profile empty) — skipped gracefully; "
                 "YouTube upload continues; no media deleted")

    manifest["upload"] = manifest.get("upload") or {}
    manifest["upload"]["started_at"] = now_iso()
    manifest["upload"]["youtube_auth_mode"] = str(yt_auth.get("mode"))
    save_json(manifest_path, manifest)

    failures = 0
    published = 0
    skipped = 0
    yt_auth_blocked = False
    for platform in selected:
        pkg = (manifest.get("platforms") or {}).get(platform)
        if not pkg:
            continue
        plans = pkg.get("upload_plan") or []
        if platform in ("instagram", "facebook") and not browser_ok:
            pending = [p for p in plans if p.get("status") != "published"]
            for plan in pending:
                plan["status"] = "skipped_auth_not_configured"
                plan["skip_reason"] = "auth/browser_profile empty"
                plan["skipped_at"] = now_iso()
            skipped += len(pending)
            if pending:
                pkg["status"] = "skipped_auth_not_configured"
            save_json(manifest_path, manifest)
            continue
        for plan in plans:
            if plan.get("status") == "published":
                plog(f"SKIP [{platform}] {plan.get('id')} already published")
                continue
            kind = plan.get("kind")
            media = [run_dir / m for m in (plan.get("media") or [])]
            missing = [str(m.relative_to(run_dir)) for m in media if not m.exists()]
            if missing:
                plog(f"FAILED [{platform}] {plan.get('id')}: missing media {missing} — media kept, run platform_creator without --dry-run")
                failures += 1
                plan["status"] = "failed_missing_media"
                save_json(manifest_path, manifest)
                continue
            meta = load_json(run_dir / plan["metadata_file"], {}) if plan.get("metadata_file") else {}
            try:
                vis = args.visibility or str(meta.get("visibility") or "public")
                if kind == "youtube_video":
                    if yt_auth.get("mode") == "token_file":
                        if yt_auth.get("creds") is None:
                            raise ya.YouTubeAuthError(yt_auth.get("error") or "YouTube token invalid")
                        res = upload_youtube_api(media[0], meta, vis, creds=yt_auth["creds"])
                    elif yt_auth.get("mode") == "env":
                        if yt_auth.get("creds") is None:
                            raise ya.YouTubeAuthError(yt_auth.get("error") or "YouTube env token invalid")
                        res = upload_youtube_api(media[0], meta, vis, creds=yt_auth["creds"])
                    elif yt_auth.get("mode") == "browser":
                        res = upload_youtube_browser(media[0], meta, vis)
                    else:
                        raise AuthError(yt_auth.get("error") or "YouTube auth not configured — run: python3 scripts/youtube_auth.py")
                elif kind == "instagram_reel":
                    res = upload_instagram_browser("reel", media[:1], meta)
                elif kind == "instagram_carousel":
                    res = upload_instagram_browser("carousel", media, meta)
                elif kind == "facebook_reel":
                    res = upload_facebook_reel_browser(media[0], meta)
                elif kind == "facebook_post":
                    res = upload_facebook_post_browser(meta.get("text") or (run_dir / "facebook" / "post.txt").read_text(encoding="utf-8"))
                else:
                    raise RuntimeError(f"unsupported upload kind: {kind}")
                plog(f"PUBLISHED [{platform}] {plan.get('id')} via {res.get('method')} "
                     + (f"url={res.get('url')}" if res.get("url") else ""))
                cleanup = cleanup_for_plan(run_dir, plan)
                mark_plan_done(manifest, manifest_path, platform, plan, res, cleanup)
                published += 1
                free = sg.disk_info()
                plog(f"STORAGE GUARD [{platform}] {plan.get('id')}: deleted {len(cleanup['deleted_files'])} local media file(s), "
                     f"{cleanup['freed_mb']:.2f} MB freed | free now {free['free_mb']:.1f} MB")
            except ya.YouTubeAuthError as e:
                yt_auth_blocked = True
                plan["status"] = "failed_auth"
                plan["error"] = str(e)
                plan["updated_at"] = now_iso()
                pkg["status"] = "failed_auth"
                plog(f"YOUTUBE_TOKEN_INVALID [{platform}] {plan.get('id')}: {e} — media kept")
            except AuthError as e:
                plan["error"] = str(e)
                plan["updated_at"] = now_iso()
                if platform in ("instagram", "facebook"):
                    skipped += 1
                    plan["status"] = "skipped_auth_error"
                    if pkg.get("status") != "published":
                        pkg["status"] = "skipped_auth_not_configured"
                    plog(f"SKIP [{platform}] {plan.get('id')}: auth not configured ({e}) — skipped gracefully; media kept")
                else:
                    yt_auth_blocked = True
                    plan["status"] = "failed_auth"
                    pkg["status"] = "failed_auth"
                    plog(f"AUTH_MISSING [{platform}] {plan.get('id')}: {e} — media kept")
            except Exception as e:
                failures += 1
                plan["status"] = "failed"
                plan["error"] = f"{type(e).__name__}: {e}"
                plog(f"FAILED [{platform}] {plan.get('id')}: {plan['error']} — media kept")
            finally:
                save_json(manifest_path, manifest)

    # Clean managed staging temp dirs after publishing pass (frames/chunks never kept).
    tmp_res = sg.cleanup_temp_dirs([sg.TMP_A2Z], log_fn=plog)
    manifest["upload"]["finished_at"] = now_iso()
    manifest["upload"]["published_assets"] = published
    manifest["upload"]["skipped_assets"] = skipped
    manifest["upload"]["failures"] = failures
    manifest["upload"]["youtube_auth_blocked"] = yt_auth_blocked
    manifest["upload"]["tmp_cleanup"] = tmp_res
    manifest["upload"]["free_mb_after"] = sg.disk_info()["free_mb"]
    if failures > 0:
        status = "partial" if published > 0 else "failed"
    elif published > 0:
        status = "published"
    elif skipped > 0 or yt_auth_blocked:
        status = "auth_required"
    else:
        status = "failed"
    manifest["upload"]["status"] = status
    save_json(manifest_path, manifest)
    plog(f"=== PUBLISH END | published={published} failures={failures} skipped={skipped} "
         f"youtube_auth_blocked={yt_auth_blocked} free={sg.disk_info()['free_gb']} GB ===")

    # Build the compact Markdown report (also appended to $GITHUB_STEP_SUMMARY).
    concept = _concept_info(manifest, run_dir)
    yt_result = None
    for plan in ((manifest.get("platforms") or {}).get("youtube_shorts") or {}).get("upload_plan") or []:
        if plan.get("kind") == "youtube_video" and isinstance(plan.get("result"), dict):
            yt_result = plan["result"]
            break
    yt_thumb = (yt_result or {}).get("thumbnail") or {}
    md = [
        "## Neokaiclassy Shorts — publish report",
        "",
        "| Field | Value |",
        "|---|---|",
        "| Mode | shorts / live upload |",
        f"| Title | {((yt_result or {}).get('snippet_title') or concept.get('title') or '(unknown)')} |",
        f"| Topic source | {concept.get('topic_source')} |",
        f"| Gemini model | {concept.get('gemini_model')} |",
        f"| Duration | {(yt_result or {}).get('duration', 'n/a')} s |",
        f"| File size | {round(float((yt_result or {}).get('bytes') or 0)/1e6, 2)} MB |",
        f"| Video ID | {(yt_result or {}).get('video_id', 'n/a')} |",
        f"| Video URL | {(yt_result or {}).get('url', 'n/a')} |",
        f"| Thumbnail source | {yt_thumb.get('source', 'n/a')} (model={yt_thumb.get('model')}) |",
        f"| Thumbnail API status | {yt_thumb.get('api_status', 'n/a')}"
        + (f" — error: {yt_thumb.get('api_error')}" if yt_thumb.get('api_error') else "")
        + (" — WARNING: channel may lack custom-thumbnail verification" if yt_thumb.get('custom_thumbnail_warning') else "")
        + " |",
        f"| Upload verification | {((yt_result or {}).get('verification_method') or 'n/a')} "
        f"(verified={((yt_result or {}).get('verified'))}) |",
        "| History commit | see workflow step below |",
    ]
    _write_summary("\n".join(md))
    print(f"PUBLISHED={published} FAILURES={failures} SKIPPED={skipped} MANIFEST={manifest_path}")
    if failures > 0:
        return 1
    if published == 0:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
