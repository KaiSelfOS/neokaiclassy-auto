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
import sys
import time
from pathlib import Path

import storage_guard as sg
import youtube_auth as ya

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "output"
PACKAGES = OUT / "packages"
AUTH_DIR = BASE / "auth" / "browser_profile"
YT_TOKEN_FILE = ya.DEFAULT_TOKEN
YT_CLIENT_SECRET_FILE = ya.DEFAULT_CLIENT_SECRET
LOG_FILE = OUT / "a2z_pipeline.log"
LATEST_POINTER = PACKAGES / "latest_run.json"
PLATFORM_ORDER = ["youtube_shorts", "instagram", "facebook"]
YOUTUBE_SCOPES = list(ya.SCOPES)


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
    desc = str(meta.get("description") or "")
    m = re.search(r"(?im)^\s*HOOK\s*:\s*(.+?)\s*$", desc)
    if m:
        return m.group(1).strip()
    return str(meta.get("title") or "LAST TO QUIT WINS")


def generate_and_upload_youtube_thumbnail(service, video_id: str, meta: dict,
                                          work_dir: Path | None = None) -> dict | None:
    """Generate a Gemini thumbnail and set it on YouTube. Never raises fatally."""
    if not video_id:
        plog("thumbnail: no video_id, skipping")
        return None
    try:
        import subprocess as _sp
        from googleapiclient.http import MediaFileUpload as _MFU
    except Exception as e:
        plog(f"thumbnail: missing deps ({e}) — skipping")
        return None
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
    env = os.environ.copy()
    try:
        r = _sp.run(cmd, capture_output=True, text=True, timeout=180, env=env)
        if r.stdout:
            for line in r.stdout.strip().splitlines()[-6:]:
                plog(f"thumbnail: {line[:400]}")
        if r.stderr:
            for line in r.stderr.strip().splitlines()[-3:]:
                plog(f"thumbnail stderr: {line[:400]}")
    except Exception as e:
        plog(f"thumbnail: generator failed ({type(e).__name__}: {e}) — skipping")
        return None
    if not out.exists() or out.stat().st_size <= 0:
        # thumb_gen may have chosen .png
        alt = out.with_suffix(".png")
        if alt.exists() and alt.stat().st_size > 0:
            out = alt
        else:
            plog("thumbnail: no image produced — skipping (video already uploaded)")
            return None
    size = out.stat().st_size
    if size > 2 * 1024 * 1024:
        plog(f"thumbnail: file too large ({size} bytes) — skipping")
        return None
    mime = "image/png" if out.suffix.lower() == ".png" else "image/jpeg"
    try:
        media = _MFU(str(out), mimetype=mime, resumable=False)
        service.thumbnails().set(videoId=video_id, media_body=media).execute()
        plog(f"thumbnail: uploaded for video_id={video_id} ({size/1024:.0f} KB)")
        return {"video_id": video_id, "path": str(out), "bytes": size, "mime": mime}
    except Exception as e:
        plog(f"thumbnail: YouTube thumbnail upload failed ({type(e).__name__}: {e}) — video already uploaded")
        return None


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
    try:
        while response is None:
            status, response = request.next_chunk()
            if status:
                plog(f"YouTube API upload progress: {int(status.progress() * 100)}%")
    except HttpError as e:
        code = getattr(getattr(e, "resp", None), "status", None)
        if code in (401,):
            raise ya.YouTubeAuthError(
                "token_invalid: YouTube Data API rejected the upload token (401) — "
                "run: python3 scripts/youtube_auth.py --force"
            ) from e
        raise
    vid = (response or {}).get("id")
    result = {"method": "youtube_data_api", "video_id": vid,
              "url": f"https://www.youtube.com/watch?v={vid}", "snippet_title": (response or {}).get("snippet", {}).get("title")}
    # Auto-generate + upload thumbnail (graceful; never fails the video upload).
    thumb = generate_and_upload_youtube_thumbnail(service, str(vid or ""), meta)
    if thumb:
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


def dry_run_report(manifest: dict, manifest_path: Path, run_dir: Path) -> int:
    day = manifest.get("day")
    plog(f"=== DRY-RUN publish+cleanup | run_id={manifest.get('run_id')} day={day} ===")
    plog(f"manifest: {manifest_path} (package_dry_run={manifest.get('dry_run')})")
    if manifest.get("dry_run"):
        plog("note: package was built with --dry-run; clips are planned only, carousel PNGs exist. "
             "Run platform_creator.py without --dry-run to render publishable clips.")
    media_total = 0
    planned_est = 0.0
    for platform in PLATFORM_ORDER:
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
    if not browser_ok:
        plog("DRY-RUN auth note: instagram/facebook have no saved social browser session yet — "
             "real publish will log a clear SKIP line for them and continue with YouTube")
    elif tok_status.get("present"):
        plog("DRY-RUN auth note: auth/youtube_token.json is present — YouTube will use the Data API and skip Playwright")
    plog(f"DRY-RUN result: {'OK (no upload, no deletion)' if manifest_path.exists() else 'MISSING'} | "
         f"free disk {info['free_gb']} GB ({info['free_mb']:.1f} MB)")
    return 0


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

    if args.dry_run:
        return dry_run_report(manifest, manifest_path, run_dir)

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
    print(f"PUBLISHED={published} FAILURES={failures} SKIPPED={skipped} MANIFEST={manifest_path}")
    if failures > 0:
        return 1
    if published == 0:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
