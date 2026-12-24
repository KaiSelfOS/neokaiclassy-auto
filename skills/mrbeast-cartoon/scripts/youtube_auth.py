#!/usr/bin/env python3
"""YouTube Data API v3 OAuth for Termux / console-only environments.

Reads auth/client_secret.json (Desktop "installed" client), installs missing
Google client libraries, prints a console-friendly OAuth URL (no GUI required),
accepts the pasted redirect URL or authorization code, and saves a refreshable
authorized-user token to auth/youtube_token.json (chmod 600).

Usage:
  python3 scripts/youtube_auth.py            # login (or verify existing token)
  python3 scripts/youtube_auth.py --force    # force fresh consent / new refresh token
  python3 scripts/youtube_auth.py --verify   # refresh + verify token + show channel

After login, scripts/auto_publish_cleanup.py automatically uses
auth/youtube_token.json for YouTube uploads and skips Playwright for YouTube.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import secrets
import socket
import subprocess
import sys
import urllib.parse
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
AUTH_DIR = BASE / "auth"
DEFAULT_CLIENT_SECRET = AUTH_DIR / "client_secret.json"
LEGACY_CLIENT_SECRET = AUTH_DIR / "youtube_client_secret.json"
DEFAULT_TOKEN = AUTH_DIR / "youtube_token.json"

# Minimal free scopes: upload videos + read channel info for verification.
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
PIP_PACKAGES = ["google-api-python-client", "google-auth-oauthlib", "google-auth-httplib2"]
REQUIRED_MODULES = ["googleapiclient", "google_auth_oauthlib", "google.auth", "google_auth_httplib2"]


class YouTubeAuthError(RuntimeError):
    """Readable authentication error for CLI/log output."""


def log(msg: str) -> None:
    print(f"[youtube_auth] {msg}", flush=True)


def _find_spec(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def missing_dependencies() -> list[str]:
    return [m for m in REQUIRED_MODULES if not _find_spec(m)]


def ensure_dependencies(auto_install: bool = True) -> None:
    """Install google-api-python-client / google-auth-oauthlib if missing."""
    missing = missing_dependencies()
    if not missing:
        return
    if not auto_install:
        raise YouTubeAuthError(f"missing Python packages: {', '.join(missing)} (install {', '.join(PIP_PACKAGES)})")
    log(f"missing packages detected ({', '.join(missing)}) — installing {', '.join(PIP_PACKAGES)} ...")
    base_cmd = [
        sys.executable, "-m", "pip", "install", "--upgrade",
        "--disable-pip-version-check", *PIP_PACKAGES,
    ]
    attempts = [base_cmd, base_cmd + ["--break-system-packages"]]
    last = None
    def _pip(cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        except subprocess.TimeoutExpired as e:
            raise YouTubeAuthError(f"dependency install timed out after 240s: {' '.join(cmd)}") from e

    for cmd in attempts:
        r = _pip(cmd)
        last = r
        if r.returncode == 0 and not missing_dependencies():
            log("Google API client libraries installed")
            return
        if last.returncode != 0 and last.stderr and "No module named pip" in last.stderr:
            _pip([sys.executable, "-m", "ensurepip", "--upgrade"])
    # One final attempt after ensurepip/fallback
    if missing_dependencies():
        r = _pip(base_cmd + ["--break-system-packages"])
        last = r
    if missing_dependencies():
        raise YouTubeAuthError(
            "dependency install failed — run manually: "
            f"{sys.executable} -m pip install --upgrade {' '.join(PIP_PACKAGES)}"
            + (f" (pip exit {last.returncode})" if last is not None else "")
        )


def resolve_client_secret(path: str | Path | None = None) -> Path:
    cands = []
    if path:
        cands.append(Path(path).expanduser())
    cands += [DEFAULT_CLIENT_SECRET, LEGACY_CLIENT_SECRET]
    for p in cands:
        if p.exists() and p.is_file():
            return p
    raise YouTubeAuthError(
        f"client_secret_missing: {DEFAULT_CLIENT_SECRET} not found — download the Desktop OAuth client JSON "
        "from Google Cloud Console and save it as auth/client_secret.json"
    )


def load_client_config(path: str | Path | None = None) -> dict:
    p = resolve_client_secret(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        raise YouTubeAuthError(f"client_secret_invalid: could not parse {p}: {e}") from e
    section = None
    for key in ("installed", "web", "desktop"):
        if isinstance(raw.get(key), dict):
            section = dict(raw[key])
            section["type"] = key
            break
    if not section:
        raise YouTubeAuthError(f"client_secret_invalid: no 'installed' or 'web' section in {p}")
    if not section.get("client_id") or not section.get("client_secret"):
        raise YouTubeAuthError(f"client_secret_invalid: client_id/client_secret missing in {p}")
    section.setdefault("redirect_uris", ["http://localhost"])
    section.setdefault("auth_uri", "https://accounts.google.com/o/oauth2/auth")
    section.setdefault("token_uri", "https://oauth2.googleapis.com/token")
    section["path"] = str(p)
    return section


def default_redirect_uri(client_cfg: dict) -> str:
    uris = [str(u) for u in (client_cfg.get("redirect_uris") or []) if str(u).strip()]
    for u in uris:
        if u.startswith("http://localhost") or u.startswith("http://127.0.0.1"):
            return u
    return uris[0] if uris else "http://localhost"


def load_token_info(token_file: str | Path = DEFAULT_TOKEN) -> dict:
    p = Path(token_file)
    if not p.exists():
        raise YouTubeAuthError(
            f"token_missing: {p} not found — run: python3 scripts/youtube_auth.py"
        )
    try:
        info = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        raise YouTubeAuthError(f"token_invalid: could not parse {p}: {e}; run: python3 scripts/youtube_auth.py --force") from e
    if not isinstance(info, dict):
        raise YouTubeAuthError(f"token_invalid: unexpected JSON in {p}; run: python3 scripts/youtube_auth.py --force")
    return info


def _merge_client_info(info: dict, client_secret_file: str | Path | None = None) -> dict:
    merged = dict(info or {})
    if merged.get("client_id") and merged.get("client_secret"):
        return merged
    try:
        cfg = load_client_config(client_secret_file)
    except YouTubeAuthError:
        return merged
    merged.setdefault("client_id", cfg["client_id"])
    merged.setdefault("client_secret", cfg["client_secret"])
    merged.setdefault("token_uri", cfg["token_uri"])
    return merged


def save_credentials(creds, token_file: str | Path = DEFAULT_TOKEN, base_info: dict | None = None) -> Path:
    p = Path(token_file)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = dict(base_info or {})
    try:
        fresh = json.loads(creds.to_json())
    except Exception as e:
        raise YouTubeAuthError(f"token_save_failed: {e}") from e
    data.update(fresh)
    data.setdefault("token_uri", "https://oauth2.googleapis.com/token")
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except Exception:
        pass
    return p


def ensure_credentials(
    token_file: str | Path = DEFAULT_TOKEN,
    scopes: list[str] | None = None,
    client_secret_file: str | Path | None = None,
    save: bool = True,
    force_refresh: bool = True,
):
    """Load the saved token, validate it against Google (refresh), return Credentials.

    Raises YouTubeAuthError with a human-readable reason on missing/invalid/revoked token.
    """
    scopes = list(scopes or SCOPES)
    info = load_token_info(token_file)
    info = _merge_client_info(info, client_secret_file)
    if not info.get("refresh_token"):
        raise YouTubeAuthError(
            f"token_invalid: no refresh_token in {token_file} — run: python3 scripts/youtube_auth.py --force"
        )
    if not info.get("client_id") or not info.get("client_secret"):
        raise YouTubeAuthError(
            "token_invalid: client_id/client_secret missing from token and auth/client_secret.json — "
            "run: python3 scripts/youtube_auth.py --force"
        )
    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        from google.auth.exceptions import RefreshError
    except Exception as e:
        raise YouTubeAuthError(f"google-auth missing ({e}); run: python3 scripts/youtube_auth.py") from e

    token_scopes = info.get("scopes")
    if isinstance(token_scopes, str):
        token_scopes = token_scopes.split()
    if token_scopes and UPLOAD_SCOPE not in token_scopes:
        raise YouTubeAuthError(
            "token_invalid: saved token lacks youtube.upload scope — run: python3 scripts/youtube_auth.py --force"
        )
    creds = Credentials(
        token=info.get("token"),
        refresh_token=info.get("refresh_token"),
        token_uri=info.get("token_uri") or "https://oauth2.googleapis.com/token",
        client_id=info.get("client_id"),
        client_secret=info.get("client_secret"),
        scopes=token_scopes or scopes,
    )
    if force_refresh or not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            detail = str(e)
            low = detail.lower()
            if "invalid_grant" in low or "expired or revoked" in low:
                reason = "refresh token expired, revoked, or belongs to another OAuth client"
            elif "invalid_client" in low:
                reason = "OAuth client_id/client_secret mismatch with auth/client_secret.json"
            else:
                reason = detail[:220]
            raise YouTubeAuthError(
                f"token_invalid: {reason} — re-login with: python3 scripts/youtube_auth.py --force"
            ) from e
        except Exception as e:
            raise YouTubeAuthError(f"token_refresh_failed: {type(e).__name__}: {e}") from e
    if not getattr(creds, "token", None):
        raise YouTubeAuthError(
            "token_invalid: Google returned no access token — run: python3 scripts/youtube_auth.py --force"
        )
    if save:
        try:
            save_credentials(creds, token_file, base_info=info)
        except Exception as e:
            raise YouTubeAuthError(f"token_save_failed: {e}") from e
    return creds


def build_youtube_service(creds):
    try:
        from googleapiclient.discovery import build
    except Exception as e:
        raise YouTubeAuthError(f"google-api-python-client missing: {e}") from e
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def fetch_channel_info(creds) -> dict:
    """Return channel title/id for a valid token; raises YouTubeAuthError on auth failure."""
    try:
        socket.setdefaulttimeout(90)
        service = build_youtube_service(creds)
        resp = service.channels().list(part="snippet,contentDetails", mine=True).execute(num_retries=2)
    except YouTubeAuthError:
        raise
    except Exception as e:
        status = getattr(getattr(e, "resp", None), "status", None)
        if status in (401,):
            raise YouTubeAuthError(
                "token_invalid: YouTube rejected the access token (401) — run: python3 scripts/youtube_auth.py --force"
            ) from e
        return {"warning": f"channel check skipped ({type(e).__name__}: {str(e)[:120]})"}
    items = resp.get("items") or []
    if not items:
        return {"warning": "token valid, but this Google account has no YouTube channel"}
    ch = items[0]
    return {
        "channel_id": ch.get("id"),
        "channel_title": (ch.get("snippet") or {}).get("title"),
        "uploads_playlist": ((ch.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads"),
    }


def token_local_status(token_file: str | Path = DEFAULT_TOKEN, client_secret_file: str | Path | None = None) -> dict:
    """Offline peek at token file without network/refresh (for dry-run reporting)."""
    p = Path(token_file)
    out = {"present": p.exists(), "path": str(p), "valid_structure": False, "needs_refresh": None, "note": ""}
    if not p.exists():
        out["note"] = "token file missing"
        return out
    try:
        info = _merge_client_info(json.loads(p.read_text(encoding="utf-8")), client_secret_file)
    except Exception as e:
        out["note"] = f"unreadable JSON: {e}"
        return out
    out["has_refresh_token"] = bool(info.get("refresh_token"))
    out["has_client"] = bool(info.get("client_id") and info.get("client_secret"))
    out["scopes"] = info.get("scopes")
    out["expiry"] = info.get("expiry")
    out["valid_structure"] = bool(out["has_refresh_token"] and out["has_client"])
    if not out["valid_structure"]:
        out["note"] = "missing refresh_token or OAuth client info"
    expiry = info.get("expiry")
    if expiry:
        try:
            raw = str(expiry).replace("Z", "+00:00")
            exp = dt.datetime.fromisoformat(raw)
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=dt.timezone.utc)
            out["needs_refresh"] = exp <= dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=60)
        except Exception:
            out["needs_refresh"] = None
    return out


def _parse_code_or_url(raw: str, expected_state: str | None) -> str:
    text = (raw or "").strip().strip("\"'")
    if not text:
        raise YouTubeAuthError("empty input — paste the full redirect URL or the authorization code")
    if text.startswith("http://") or text.startswith("https://") or "code=" in text:
        if text.startswith("http"):
            q = urllib.parse.urlparse(text).query
        else:
            q = urllib.parse.urlparse("?" + text.split("?", 1)[-1]).query
        qs = urllib.parse.parse_qs(q)
        if qs.get("error"):
            err = qs["error"][0]
            desc = (qs.get("error_description") or [""])[0]
            raise YouTubeAuthError(f"google_oauth_error: {err} {desc}".strip())
        code = (qs.get("code") or [""])[0]
        if not code:
            raise YouTubeAuthError("no 'code' parameter found in pasted URL — copy the FULL redirect URL from the address bar")
        state = (qs.get("state") or [""])[0]
        if expected_state and state and state != expected_state:
            raise YouTubeAuthError("OAuth state mismatch — paste the redirect URL from the fresh login URL printed above")
        return code.strip()
    return text


def run_console_oauth(
    client_secret_file: str | Path | None = None,
    token_file: str | Path = DEFAULT_TOKEN,
    force: bool = False,
    scopes: list[str] | None = None,
    redirect_uri: str | None = None,
    no_install: bool = False,
) -> int:
    scopes = list(scopes or SCOPES)
    ensure_dependencies(auto_install=not no_install)
    token_file = Path(token_file)

    if token_file.exists() and not force:
        try:
            creds = ensure_credentials(token_file, scopes=scopes, client_secret_file=client_secret_file,
                                       save=True, force_refresh=True)
            info = fetch_channel_info(creds)
            log(f"existing token is valid: {token_file}")
            if info.get("channel_title"):
                log(f"channel: {info['channel_title']} ({info.get('channel_id')})")
            if info.get("warning"):
                log(f"note: {info['warning']}")
            log("use --force to re-authorize / issue a fresh refresh token")
            return 0
        except YouTubeAuthError as e:
            log(f"existing token unusable ({e}) — starting a new login flow")

    cfg = load_client_config(client_secret_file)
    redirect = redirect_uri or default_redirect_uri(cfg)
    try:
        from google_auth_oauthlib.flow import Flow
    except Exception as e:
        raise YouTubeAuthError(f"google-auth-oauthlib missing ({e}); rerun without --no-install") from e
    client_config = {
        cfg.get("type", "installed"): {
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "auth_uri": cfg["auth_uri"],
            "token_uri": cfg["token_uri"],
            "redirect_uris": cfg.get("redirect_uris") or [redirect],
        }
    }
    if cfg.get("type") == "web":
        client_config["web"]["redirect_uris"] = cfg.get("redirect_uris") or [redirect]
    flow = Flow.from_client_config(client_config, scopes=scopes, redirect_uri=redirect)
    state = secrets.token_urlsafe(18)
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
        state=state,
    )

    print("\n" + "=" * 74, flush=True)
    print("YOUTUBE DATA API v3 — TERMUX CONSOLE OAUTH", flush=True)
    print("=" * 74, flush=True)
    print("1. Open this URL in your phone browser and sign in / tap Allow:\n", flush=True)
    print(auth_url + "\n", flush=True)
    print(f"2. Google redirects to {redirect}/?code=... (the page may show", flush=True)
    print("   'This site can't be reached' — that is EXPECTED; there is no local server).", flush=True)
    print("3. Copy the FULL redirect URL from the browser address bar and paste it below,", flush=True)
    print("   or paste just the code value.\n", flush=True)
    print("=" * 74, flush=True)
    print(f"redirect_uri: {redirect}", flush=True)
    print(f"scope: {' '.join(scopes)}", flush=True)
    print("=" * 74 + "\n", flush=True)

    try:
        raw = input("Paste redirect URL or authorization code: ").strip()
    except (EOFError, KeyboardInterrupt):
        raise YouTubeAuthError("cancelled before pasting redirect URL/code")
    code = _parse_code_or_url(raw, state)
    try:
        flow.fetch_token(code=code)
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if "invalid_grant" in low:
            msg = "invalid_grant (code expired/already used, redirect_uri mismatch, or wrong OAuth client)"
        raise YouTubeAuthError(
            f"token_exchange_failed: {msg[:260]} — rerun python3 scripts/youtube_auth.py --force"
        ) from e

    creds = flow.credentials
    if not creds or not getattr(creds, "refresh_token", None):
        raise YouTubeAuthError(
            "no refresh_token returned by Google — revoke the app at myaccount.google.com/permissions "
            "and rerun python3 scripts/youtube_auth.py --force"
        )
    base_info = {
        "client_id": cfg["client_id"],
        "client_secret": cfg["client_secret"],
        "token_uri": cfg["token_uri"],
        "scopes": scopes,
    }
    saved = save_credentials(creds, token_file, base_info=base_info)
    log(f"token saved: {saved} (chmod 600, refreshable)")

    # Verify freshly saved token against Google / channel endpoint.
    try:
        info = fetch_channel_info(creds)
        if info.get("channel_title"):
            log(f"token verified — channel: {info['channel_title']} ({info.get('channel_id')})")
        elif info.get("warning"):
            log(f"token refreshed ok — {info['warning']}")
    except YouTubeAuthError as e:
        log(f"warning: token saved but verification failed: {e}")
        return 2
    log("DONE — auto_publish_cleanup.py will now use auth/youtube_token.json for YouTube uploads")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="YouTube Data API v3 console OAuth (Termux friendly)")
    ap.add_argument("--client-secret", default=str(DEFAULT_CLIENT_SECRET),
                    help="OAuth Desktop client JSON (default auth/client_secret.json)")
    ap.add_argument("--token", default=str(DEFAULT_TOKEN), help="token output path (default auth/youtube_token.json)")
    ap.add_argument("--force", action="store_true", help="force a fresh OAuth consent / new refresh token")
    ap.add_argument("--verify", action="store_true", help="refresh + verify saved token and print channel info")
    ap.add_argument("--redirect-uri", default="",
                    help="override redirect URI (default from client_secret.json, e.g. http://localhost)")
    ap.add_argument("--no-install", action="store_true", help="do not auto-install missing pip packages")
    ap.add_argument("--scopes", default="", help="override space-separated scopes (advanced)")
    args = ap.parse_args()

    scopes = args.scopes.split() if args.scopes.strip() else SCOPES
    try:
        if args.verify:
            ensure_dependencies(auto_install=not args.no_install)
            creds = ensure_credentials(args.token, scopes=scopes, client_secret_file=args.client_secret,
                                       save=True, force_refresh=True)
            info = fetch_channel_info(creds)
            log(f"token valid: {args.token}")
            log(f"scopes: {' '.join(creds.scopes or scopes)}")
            if getattr(creds, "expiry", None):
                log(f"access token expiry: {creds.expiry} UTC (refresh_token present)")
            if info.get("channel_title"):
                log(f"channel: {info['channel_title']} ({info.get('channel_id')})")
            if info.get("warning"):
                log(f"warning: {info['warning']}")
            return 0
        return run_console_oauth(
            client_secret_file=args.client_secret or None,
            token_file=args.token,
            force=args.force,
            scopes=scopes,
            redirect_uri=args.redirect_uri or None,
            no_install=args.no_install,
        )
    except YouTubeAuthError as e:
        log(f"ERROR {e}")
        return 2
    except KeyboardInterrupt:
        log("cancelled")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
