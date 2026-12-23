#!/usr/bin/env python3
"""Storage Guard for the Kai A2Z low-storage creator pipeline.

Rules
-----
* No mirror copies of rendered media to /root/kai-assistant/outputs or
  /sdcard/Download/KaiCartoon. One canonical copy only.
* Rendered clip / carousel media lives inside output/packages/<run_id>/ and is
  deleted immediately after its platform upload is confirmed.
* Temp frames, chunks, wavs and staging dirs live inside output/tmp_a2z and are
  removed after rendering / publishing.
* JSON, TXT and log files are tiny and always kept (strategy, manifests, logs).
* Legacy project files (quality_test_20s.mp4, thumbnail.jpg, scenes.json,
  episode.json, film/*, outputs/final_5min.mp4, sdcard archive, etc.) are never
  touched unless the operator explicitly passes --clean-legacy-tmp.

CLI:
  python3 scripts/storage_guard.py --status
  python3 scripts/storage_guard.py --clean-a2z-tmp          # only output/tmp_a2z
  python3 scripts/storage_guard.py --status --json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "output"
PACKAGES_DIR = OUT / "packages"
TMP_A2Z = OUT / "tmp_a2z"
LOG_FILE = OUT / "a2z_pipeline.log"

MEDIA_EXTS = {
    ".mp4", ".mov", ".mkv", ".webm", ".m4v",
    ".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg",
    ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".ass", ".srt", ".vtt",
}
KEEP_EXTS = {".json", ".txt", ".log", ".md", ".csv", ".jsonl"}

# Never returned by cleanup candidate scans outside managed roots.
PROTECTED_NAMES = {
    "quality_test_20s.mp4",
    "thumbnail.jpg",
    "final_episode.mp4",
}


def human_mb(num_bytes: float) -> float:
    return round(float(num_bytes) / 1_000_000.0, 2)


def _existing(path: Path) -> Path:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    return p


def disk_info(path: Path | str | None = None) -> dict:
    """Return total/free/used bytes + human MB for the filesystem holding path."""
    target = _existing(Path(path) if path else BASE)
    try:
        usage = shutil.disk_usage(str(target))
        total, used, free = usage.total, usage.used, usage.free
    except Exception:
        st = os.statvfs(str(target))
        total = st.f_frsize * st.f_blocks
        free = st.f_frsize * st.f_bavail
        used = total - free
    return {
        "path": str(target),
        "total_bytes": int(total),
        "used_bytes": int(used),
        "free_bytes": int(free),
        "free_mb": human_mb(free),
        "free_gb": round(free / 1_000_000_000.0, 2),
        "used_pct": round((used / total) * 100.0, 1) if total else 0.0,
    }


def free_mb(path: Path | str | None = None) -> float:
    return float(disk_info(path)["free_mb"])


def assert_space(need_mb: float, min_free_mb: float = 300.0, path: Path | str | None = None) -> dict:
    """Raise if writing `need_mb` would leave less than `min_free_mb` free."""
    info = disk_info(path)
    if info["free_mb"] < float(need_mb) + float(min_free_mb):
        raise RuntimeError(
            f"Storage Guard: need {need_mb:.1f} MB + {min_free_mb:.0f} MB reserve, "
            f"only {info['free_mb']:.1f} MB free on {info['path']}"
        )
    return info


def estimate_short_mb(seconds: float, height: int = 1280, crf: int = 24) -> float:
    """Conservative estimate for an animated 9:16 clip (MB).

    720p CRF24 veryfast is usually ~0.12-0.22 MB/s on flat colored animation;
    we budget 0.28 MB/s + container overhead so checks fail safe.
    """
    rate = 0.28
    if height >= 1920:
        rate *= 2.0
    if crf <= 20:
        rate *= 1.5
    return round(seconds * rate + 1.0, 1)


def is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except Exception:
        return False


def _safe_unlink(path: Path, allowed_root: Path, dry_run: bool = False) -> int:
    p = Path(path)
    if not p.exists() or p.is_symlink() or not p.is_file():
        return 0
    if not is_within(p, allowed_root):
        return 0
    size = p.stat().st_size
    if not dry_run:
        try:
            p.unlink()
        except Exception:
            return 0
    return int(size)


def _prune_empty_dirs(root: Path) -> None:
    if not root.exists():
        return
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda x: len(x.parts), reverse=True):
        try:
            d.rmdir()
        except OSError:
            pass


def media_files_in(directory: Path, include_any_suffix: bool = False) -> list[Path]:
    directory = Path(directory)
    if not directory.exists():
        return []
    files = []
    for p in directory.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        if p.name in PROTECTED_NAMES:
            continue
        if include_any_suffix or p.suffix.lower() in MEDIA_EXTS:
            files.append(p)
    return sorted(files)


def cleanup_package_media(
    run_dir: Path,
    targets: list[str] | None = None,
    dry_run: bool = False,
    log_fn=None,
) -> dict:
    """Delete media files inside a package run dir after upload confirmation.

    targets: optional list of relative paths (files or directories) inside
    run_dir. When omitted, all media inside run_dir is removed. JSON/TXT files
    are always kept. Directories outside PACKAGES_DIR are never modified.
    """
    run_dir = Path(run_dir)
    root = PACKAGES_DIR
    if not run_dir.exists() or not is_within(run_dir, root) or run_dir.resolve() == root.resolve():
        return {"deleted_files": [], "freed_bytes": 0, "freed_mb": 0.0, "kept_files": []}

    candidates: list[Path] = []
    if targets:
        for rel in targets:
            p = (run_dir / rel).resolve()
            if not is_within(p, run_dir):
                continue
            if p.is_dir():
                candidates.extend(media_files_in(p))
            elif p.is_file() and p.suffix.lower() in MEDIA_EXTS:
                candidates.append(p)
    else:
        candidates = media_files_in(run_dir)

    deleted, freed = [], 0
    for p in candidates:
        size = _safe_unlink(p, run_dir, dry_run=dry_run)
        if size or (not dry_run and not p.exists()):
            freed += size
            deleted.append(str(p.relative_to(run_dir)))

    if not dry_run:
        _prune_empty_dirs(run_dir)

    result = {
        "deleted_files": deleted,
        "freed_bytes": int(freed),
        "freed_mb": human_mb(freed),
        "kept_files": [str(p.relative_to(run_dir)) for p in media_files_in(run_dir)] if not targets else [],
        "dry_run": dry_run,
    }
    if log_fn and deleted:
        log_fn(f"cleanup {run_dir.name}: {'would delete' if dry_run else 'deleted'} "
               f"{len(deleted)} media file(s), {result['freed_mb']:.2f} MB freed")
    return result


def cleanup_temp_dirs(dirs: list[Path] | None = None, dry_run: bool = False, log_fn=None) -> dict:
    """Remove managed temporary directories (default: output/tmp_a2z only)."""
    targets = [Path(d) for d in (dirs if dirs is not None else [TMP_A2Z])]
    deleted_dirs, freed = [], 0
    for d in targets:
        if not d.exists() or not is_within(d, OUT) or d.resolve() == OUT.resolve():
            continue
        size = sum(p.stat().st_size for p in d.rglob("*") if p.is_file() and not p.is_symlink())
        if not dry_run:
            shutil.rmtree(d, ignore_errors=True)
        freed += size
        deleted_dirs.append(str(d))
    result = {"dirs": deleted_dirs, "freed_bytes": int(freed), "freed_mb": human_mb(freed), "dry_run": dry_run}
    if log_fn and deleted_dirs:
        log_fn(f"tmp cleanup: {'would remove' if dry_run else 'removed'} "
               f"{len(deleted_dirs)} dir(s), {result['freed_mb']:.2f} MB")
    return result


def packages_usage() -> dict:
    if not PACKAGES_DIR.exists():
        return {"runs": 0, "media_bytes": 0, "media_mb": 0.0, "files": 0}
    runs = [p for p in PACKAGES_DIR.iterdir() if p.is_dir()]
    media = [f for r in runs for f in media_files_in(r)]
    total = sum(f.stat().st_size for f in media)
    return {"runs": len(runs), "media_bytes": int(total), "media_mb": human_mb(total), "files": len(media)}


def tmp_usage() -> dict:
    if not TMP_A2Z.exists():
        return {"exists": False, "bytes": 0, "mb": 0.0}
    total = sum(p.stat().st_size for p in TMP_A2Z.rglob("*") if p.is_file() and not p.is_symlink())
    return {"exists": True, "bytes": int(total), "mb": human_mb(total)}


def storage_report() -> dict:
    d = disk_info()
    pkg = packages_usage()
    tmp = tmp_usage()
    return {
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "disk": d,
        "packages": pkg,
        "tmp_a2z": tmp,
        "policy": {
            "mirror_copies": False,
            "short_clip": "720x1280 9:16 h264 crf24 30-60s",
            "delete_media_after_upload": True,
            "keep": ["strategy.json", "manifests", "captions/metadata txt/json", "*.log"],
        },
    }


def log_line(msg: str, log_path: Path = LOG_FILE) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] {msg}"
    print(line, flush=True)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description="Kai Storage Guard status + managed cleanup")
    ap.add_argument("--status", action="store_true", help="print disk/package/tmp storage report")
    ap.add_argument("--json", action="store_true", help="JSON output for --status")
    ap.add_argument("--clean-a2z-tmp", action="store_true", help="delete only output/tmp_a2z staging dir")
    ap.add_argument("--clean-package", default="", help="cleanup media inside output/packages/<run_id> (keeps json/txt)")
    ap.add_argument("--dry-run", action="store_true", help="report what cleanup would delete without deleting")
    args = ap.parse_args()

    if args.clean_a2z_tmp:
        cleanup_temp_dirs(dry_run=args.dry_run, log_fn=print)
    if args.clean_package:
        run_dir = PACKAGES_DIR / args.clean_package
        cleanup_package_media(run_dir, dry_run=args.dry_run, log_fn=print)

    if args.status or (not args.clean_a2z_tmp and not args.clean_package):
        report = storage_report()
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            d = report["disk"]
            print("KAI STORAGE GUARD")
            print(f"  disk: {d['free_gb']} GB free / {d['used_pct']}% used ({d['path']})")
            print(f"  packages media: {report['packages']['media_mb']} MB across {report['packages']['files']} file(s)")
            print(f"  tmp_a2z: {report['tmp_a2z']['mb']} MB")
            print("  policy: no mirror copies; delete package media right after upload confirmation; keep json/txt/logs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
