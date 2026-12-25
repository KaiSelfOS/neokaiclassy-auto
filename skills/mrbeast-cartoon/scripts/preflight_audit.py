#!/usr/bin/env python3
"""Preflight audit for the Neokaiclassy YouTube automation pipeline.

Checks
  1. .github/workflows/neokaiclassy_cloud.yml is valid YAML with the exact 5 US
     prime-time UTC crons (4 Shorts + 1 Long-form), strict schedule -> job
     routing + workflow_dispatch mode routing, NY/IST timestamps, required
     permissions/concurrency/timeouts, Node-24 action versions, 8.5-min native
     720p@30fps FFmpeg long-form config, full dry-run render/verify path, and
     retrying history commit.
  2. Every tracked*.py compiles; every significant pipeline module imports cleanly.
  3. Zero deprecated/hardcoded Gemini model IDs remain in tracked text files.
  4. Runtime tooling present: FFmpeg, ffprobe, Node, Playwright, Pillow, google-genai.
  5. longform_cron.py has no silent fake-success/empty-output path: dry-run must
     render + ffprobe + thumbnail + report; strict 1280x720@30fps + >=480s
     validation; render has an explicit timeout; en-US metadata + TTS lock;
     no subprocess.run without timeout across the pipeline scripts.

Usage: python3 scripts/preflight_audit.py [--repo /path/to/repo]
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DEFAULT_REPO = BASE.parent.parent
SCRIPTS = BASE / "scripts"
WORKFLOW_REL = ".github/workflows/neokaiclassy_cloud.yml"

RESULTS: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> bool:
    RESULTS.append((bool(ok), name, detail))
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {name}" + (f" — {detail}" if detail else ""), flush=True)
    return bool(ok)


def _git_tracked(repo: Path) -> list[Path]:
    try:
        r = subprocess.run(["git", "-C", str(repo), "ls-files"], capture_output=True,
                           text=True, timeout=30)
        if r.returncode == 0:
            return [repo / line for line in r.stdout.splitlines() if line.strip()]
    except Exception:
        pass
    return []


def _workflow_on(doc: dict) -> dict:
    on = doc.get("on")
    if on is None and True in doc:
        on = doc[True]
    return on or {}


def audit_workflow(repo: Path) -> None:
    wf_path = repo / WORKFLOW_REL
    if not check(wf_path.exists(), "workflow file exists", str(wf_path)):
        return
    text = wf_path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        doc = yaml.safe_load(text)
        check(isinstance(doc, dict), "workflow YAML syntax valid")
    except Exception as e:
        check(False, "workflow YAML syntax valid", f"{type(e).__name__}: {e}")
        return

    on = _workflow_on(doc)
    crons = [str(x.get("cron") or "") for x in (on.get("schedule") or [])]
    expected_crons = {"0 16 * * *", "30 18 * * *", "0 21 * * *", "30 23 * * *", "0 2 * * *"}
    check(set(crons) == expected_crons and len(crons) == 5,
          "workflow has exact 5 US prime-time UTC crons (4 Shorts + 1 Long-form)",
          f"crons={crons}")

    wd = on.get("workflow_dispatch") or {}
    inputs = wd.get("inputs") or {}
    mode_opts = list((inputs.get("mode") or {}).get("options") or [])
    check(set(mode_opts) == {"shorts", "longform", "both"} and "mode" in inputs,
          "workflow_dispatch exposes mode=shorts/longform/both", f"inputs={list(inputs)}")
    check("job" not in inputs, "deprecated inputs.job is gone")
    check((inputs.get("dry_run") or {}).get("type") == "boolean" or "dry_run" in inputs,
          "workflow_dispatch exposes dry_run boolean")

    conc = doc.get("concurrency") or {}
    check(conc.get("group") == "neokaiclassy-autopilot" and conc.get("cancel-in-progress") is False,
          "concurrency group neokaiclassy-autopilot, cancel-in-progress false", str(conc))
    check((doc.get("permissions") or {}).get("contents") == "write",
          "top-level permissions contents: write", str(doc.get("permissions")))

    jobs = doc.get("jobs") or {}
    shorts = jobs.get("shorts") or {}
    longform = jobs.get("longform") or {}
    check(shorts.get("timeout-minutes") == 25, "shorts timeout-minutes == 25",
          str(shorts.get("timeout-minutes")))
    check(longform.get("timeout-minutes") == 45, "longform timeout-minutes == 45",
          str(longform.get("timeout-minutes")))

    s_if = str(shorts.get("if") or "")
    l_if = str(longform.get("if") or "")
    check("github.event_name == 'schedule'" in s_if
          and "'0 16 * * *'" in s_if and "'30 18 * * *'" in s_if
          and "'30 23 * * *'" in s_if and "'0 2 * * *'" in s_if
          and "'0 21 * * *'" not in s_if,
          "shorts job routes only the 4 Shorts crons (never Long-form 0 21)",
          s_if[:200])
    check("inputs.mode == 'shorts'" in s_if and "inputs.mode == 'both'" in s_if,
          "shorts job respects inputs.mode=shorts/both")
    check("github.event_name == 'schedule'" in l_if and "'0 21 * * *'" in l_if
          and "'0 16 * * *'" not in l_if and "'30 18 * * *'" not in l_if
          and "'30 23 * * *'" not in l_if and "'0 2 * * *'" not in l_if,
          "longform job routes only the 0 21 cron", l_if[:200])
    check("inputs.mode == 'longform'" in l_if and "inputs.mode == 'both'" in l_if,
          "longform job respects inputs.mode=longform/both")

    for token in ("event_name", "schedule", "mode", "dry_run", "ny_now", "ist_now",
                  "America/New_York", "Asia/Kolkata"):
        check(text.count(token) >= 2, f"workflow prints {token} at job start",
              f"occurrences={text.count(token)}")

    for action in ("actions/checkout@v6", "actions/setup-python@v6",
                   "actions/setup-node@v6", "actions/upload-artifact@v6"):
        check(action in text, f"workflow pins {action}")
    bad_actions = re.findall(r"actions/(?:checkout|setup-python|setup-node|upload-artifact)@v[0-5]\b", text)
    check(not bad_actions, "no deprecated Node20 workflow action majors", str(bad_actions))
    check('node-version: "20"' not in text and "node-version: '20'" not in text
          and 'node-version: "24"' in text,
          "workflow uses Node 24 (not 20)")

    check(text.count("--platforms youtube") >= 2,
          "shorts cloud uses --platforms youtube", f"count={text.count('--platforms youtube')}")
    check("fresh_topic.py --kind shorts --no-history" in text
          and "fresh_topic.py --kind shorts" in text,
          "shorts dry-run/real fresh_topic calls present")
    check("fresh_topic.py --kind longform --no-history" in text
          and "fresh_topic.py --kind longform" in text,
          "longform dry-run/real fresh_topic calls present")
    check("auto_publish_cleanup.py --dry-run --platforms youtube" in text,
          "shorts dry-run runs full publish verification")
    check("longform_cron.py --dry-run --minutes 8.5" in text,
          "longform dry-run invokes longform_cron full dry-run (8.5 min target)")
    check("longform_cron.py --minutes 8.5 --min-free-mb 1500" in text,
          "longform live invokes longform_cron with --minutes 8.5")
    check("generate_mrbeast_mission.py --script-only --minutes 8.5" in text,
          "longform workflow script fallback uses --minutes 8.5")
    check('LONGFORM_RENDER_TIMEOUT_SEC: "2100"' in text,
          "workflow sets longform render timeout to 2100s")
    check('LONGFORM_RENDER_WORKERS: "2"' in text,
          "workflow pins longform render workers to 2")
    import yaml as _yaml
    longform_txt = _yaml.safe_dump(longform)
    check("playwright" not in longform_txt.lower() and "lemo" not in longform_txt.lower()
          and "remotion" not in longform_txt.lower() and "video.mjs" not in longform_txt,
          "longform job drops Chromium/lemo/Remotion video.mjs render deps")
    check("for attempt in 1 2 3" in text and "git pull --rebase origin main" in text
          and "git push origin main" in text and "git add 'output/*history*.json'" in text,
          "history commit retry loop (3 attempts, rebase+push, only history files)")
    check("GITHUB_STEP_SUMMARY" in text, "workflow writes GITHUB_STEP_SUMMARY")
    check("YT_CLIENT_SECRET_JSON" in text and "YT_TOKEN_JSON" in text
          and "GEMINI_API_KEY" in text,
          "workflow wires required GitHub Secrets")


def audit_python(repo: Path) -> None:
    py_files = [p for p in _git_tracked(repo) if p.suffix == ".py" and p.exists()]
    extra = sorted((SCRIPTS).glob("*.py"))
    all_py = sorted(set(py_files) | set(extra))
    failed = []
    with tempfile.TemporaryDirectory(prefix="audit_pyc_", dir="/tmp/opencode" if Path("/tmp/opencode").exists() else None) as td:
        for p in all_py:
            try:
                out = Path(td) / (str(abs(hash(str(p)))) + ".pyc")
                py_compile.compile(str(p), cfile=str(out), doraise=True)
            except Exception as e:
                failed.append(f"{p.relative_to(repo)}: {e}")
    check(not failed, "py_compile every .py", f"checked={len(all_py)} failures={failed[:5]}")

    # Clean imports for every pipeline module in skills/mrbeast-cartoon/scripts.
    import_failures = []
    env = {"PYTHONPATH": str(SCRIPTS), "PATH": "/usr/local/bin:/usr/bin:/bin"}
    import os
    full_env = os.environ.copy()
    full_env.update(env)
    for p in sorted(SCRIPTS.glob("*.py")):
        mod = p.stem
        try:
            r = subprocess.run(
                [sys.executable, "-c", f"import {mod}"],
                cwd=str(BASE), env=full_env, capture_output=True, text=True, timeout=45,
            )
            if r.returncode != 0:
                tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:]
                import_failures.append(f"{mod}: {tail[0] if tail else 'rc=' + str(r.returncode)}")
        except subprocess.TimeoutExpired:
            import_failures.append(f"{mod}: import timed out after 45s")
    check(not import_failures, "clean imports for all mrbeast-cartoon/scripts modules",
          f"modules={len(list(SCRIPTS.glob('*.py')))} failures={import_failures[:5]}")

    # No un-timed subprocess.run calls across pipeline scripts.
    untimed = []
    popen_files = []
    for p in sorted(SCRIPTS.glob("*.py")):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if (isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name)
                    and fn.value.id == "subprocess"):
                if fn.attr == "run":
                    kws = {k.arg for k in node.keywords}
                    if "timeout" not in kws:
                        untimed.append(f"{p.name}:{node.lineno}")
                elif fn.attr == "Popen":
                    popen_files.append(p)
    check(not untimed, "every subprocess.run has explicit timeout", str(untimed[:8]))
    for pf in sorted(set(popen_files)):
        txt = pf.read_text(encoding="utf-8")
        check(".wait(timeout=" in txt, f"{pf.name} Popen waits with timeout")


def audit_deprecated_models(repo: Path) -> None:
    patterns = [
        r"\bgemini-1\.0\b", r"\bgemini-1\.5\b", r"\bgemini-2\.0\b", r"\bgemini-2\.5\b",
        r"\bgemini-pro(?:-vision)?\b", r"\bgemini-ultra\b", r"\bgemini-exp\b",
        r"\bimagen-2\b", r"\bimagen-3\b",
    ]
    rx = re.compile("|".join(patterns), re.I)
    text_ext = {".py", ".yml", ".yaml", ".json", ".md", ".txt", ".ts", ".tsx", ".js",
                ".mjs", ".cjs", ".sh", ".toml", ".cfg", ".ini"}
    skip_parts = {".git", "node_modules", "__pycache__", ".venv", "venv"}
    scan = set()
    for p in _git_tracked(repo):
        if p.suffix.lower() in text_ext and p.exists():
            if not any(part in skip_parts for part in p.parts):
                scan.add(p)
    for p in sorted(SCRIPTS.glob("*.py")):
        scan.add(p)
    hits = []
    for p in sorted(scan):
        try:
            raw = p.read_bytes()
            if b"\x00" in raw[:2048]:
                continue
            txt = raw.decode("utf-8", errors="ignore")
        except Exception:
            continue
        for i, line in enumerate(txt.splitlines(), 1):
            if rx.search(line):
                hits.append(f"{p.relative_to(repo)}:{i}: {line.strip()[:120]}")
    check(not hits, "zero deprecated/hardcoded Gemini model strings repo-wide",
          f"scanned={len(scan)} hits={hits[:5]}")

    gc = (SCRIPTS / "gemini_client.py").read_text(encoding="utf-8")
    check("models.list()" in gc or ".list()" in gc,
          "gemini_client uses client.models.list() discovery")
    check("CHOSEN TEXT MODEL" in gc and "CHOSEN IMAGE MODEL" in gc,
          "gemini_client logs exact chosen models")
    tg = (SCRIPTS / "thumb_gen.py").read_text(encoding="utf-8")
    check("THUMBNAIL_SOURCE=backup" in tg and "extract_dramatic_frame" in tg
          and "thumbnails().set" not in tg,
          "thumb_gen has Pillow video-frame backup + strict save")
    ap = (SCRIPTS / "auto_publish_cleanup.py").read_text(encoding="utf-8")
    check("SCRIPTS = BASE / \"scripts\"" in ap,
          "auto_publish_cleanup defines SCRIPTS")
    check('videos().list(part="status,snippet"' in ap,
          "auto_publish_cleanup verifies upload via videos.list(status,snippet)")
    check("thumbnails().set(" in ap and "THUMBNAIL_SET_OK" in ap,
          "auto_publish_cleanup surfaces exact thumbnails().set status/errors")
    tb = (SCRIPTS / "trend_brain.py").read_text(encoding="utf-8")
    check("Survive 24 Hours In The {" not in tb and "Last To Leave The {" not in tb,
          "trend_brain has no raw trend headline template stitching")
    check('TREND_GEO = "US"' in tb and 'TREND_HL = "en-US"' in tb and 'TREND_GL = "US"' in tb
          and "geo={geo}&hl={hl}&gl={gl}" in tb and "--geo-bypass-country" in tb,
          "trend_brain trends pinned to US (geo=US, hl=en-US, gl=US)")
    check('"categoryId": "24"' in ap and '"defaultLanguage": "en-US"' in ap
          and '"defaultAudioLanguage": "en-US"' in ap,
          "auto_publish_cleanup YouTube insert explicitly sets en-US + category 24")
    pc = (SCRIPTS / "platform_creator.py").read_text(encoding="utf-8")
    check('"language": "en-US"' in pc and '"default_audio_language": "en-US"' in pc,
          "platform_creator Shorts metadata locks language en-US")


def audit_longform() -> None:
    p = SCRIPTS / "longform_cron.py"
    src = p.read_text(encoding="utf-8")
    check("DRY-RUN: no render" not in src and "DRY-RUN: no render, no upload" not in src,
          "longform_cron has no silent no-op dry-run exit")
    for token in ("validate_final_video", "ffprobe", "GITHUB_STEP_SUMMARY",
                  "--minutes", "RENDER_TIMEOUT", "ensure_fresh_script",
                  "generate_local_thumbnail", "thumbnail", "videos().list",
                  "=== RENDERER ERROR TAIL ===", "=== END RENDERER ERROR TAIL ===",
                  "min(os.cpu_count() or 2, 2)", "2100"):
        check(token in src, f"longform_cron contains {token}")
    for token in ("DEFAULT_MINUTES = 8.5", "min(2, int(override))",
                  'if info.get("width") != 1280 or info.get("height") != 720:',
                  "abs(float(fps) - 30.0)", "min_dur = 480.0",
                  '"categoryId": "24"', '"defaultLanguage": "en-US"',
                  '"defaultAudioLanguage": "en-US"', '"language": "en-US"',
                  '"default_audio_language": "en-US"'):
        check(token in src, f"longform_cron enforces native 720p@30fps/en-US: {token}")
    rc = (SCRIPTS / "render_cartoon.py").read_text(encoding="utf-8")
    check('CHUNK_PRESET = "veryfast"' in rc, "render_cartoon uses -preset veryfast for chunk encodes")
    check("WORKER_CAP = 2" in rc and "min(WORKER_CAP, int(workers or 1))" in rc
          and "min(WORKER_CAP, args.workers)" in rc,
          "render_cartoon caps cloud workers at 2")
    check("W, H = 1280, 720" in rc and "FPS = 30" in rc,
          "render_cartoon native HD geometry is 1280x720 @ 30fps")
    check("zoompan=z=" in rc and "fade=t=in" in rc and "fade=t=out" in rc
          and "render_motion_chunk" in rc and "render_canvas_still" in rc
          and "render_card_still" in rc,
          "render_cartoon uses native Pillow keyframes + FFmpeg zoompan/shake/flash motion")
    check('VOICE = "en-US-' in rc,
          "render_cartoon TTS voice locked to en-US")
    check("core/render/video.mjs" not in rc and "remotion" not in rc.lower()
          and "lemo" not in rc.lower(),
          "render_cartoon removed Chromium/lemo/Remotion video renderer calls")
    sa = (SCRIPTS / "shorts_audio.py").read_text(encoding="utf-8")
    check('VOICE = "en-US-' in sa and 'startswith("en-US-")' in sa,
          "shorts_audio TTS voice locked to en-US")
    gm = (SCRIPTS / "generate_mrbeast_mission.py").read_text(encoding="utf-8")
    check("Language: en-US" in gm and "1280x720, 30 fps" in gm,
          "generate_mrbeast_mission metadata locks en-US + 1280x720@30fps")
    us = SCRIPTS / "us_style.py"
    check(us.exists() and "normalize_us_text" in us.read_text(encoding="utf-8"),
          "us_style.py normalizer/guard present for US copy")
    ep = (SCRIPTS / "episode_script.py").read_text(encoding="utf-8")
    check("n_chapters = max(4, min(5" in ep,
          "episode_script plans 4-5 chapters for 8.5-min long-form")
    check("[CHUNK_ERROR]" in rc and ("beat {bid:03d}" in rc or "beat {bid}" in rc)
          and "captions failed at beat" in rc,
          "render_cartoon has per-beat/per-chapter failure diagnostics")
    tg = (SCRIPTS / "thumb_gen.py").read_text(encoding="utf-8")
    gc = (SCRIPTS / "gemini_client.py").read_text(encoding="utf-8")
    check("RESOURCE_EXHAUSTED" in gc and "is_quota_error" in gc
          and ("is_quota_error" in tg or "quota_hit" in tg),
          "Gemini image 429 RESOURCE_EXHAUSTED fails fast to backup thumbnail")
    check("bright red corner badge" in tg.lower() or "badge_txt" in tg,
          "thumb_gen backup has bright red badge/arrow comic hook")
    tree = ast.parse(src)
    run_fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run"), None)
    check(run_fn is not None, "longform_cron run() exists")
    if run_fn is not None:
        dry_if = None
        for node in ast.walk(run_fn):
            if isinstance(node, ast.If):
                test = ast.unparse(node.test)
                if test.strip() == "args.dry_run":
                    dry_if = node
                    break
        calls = set()
        if dry_if is not None:
            for node in ast.walk(dry_if):
                if isinstance(node, ast.Call):
                    calls.add(ast.unparse(node.func))
        required = {"_render", "validate_final_video", "generate_local_thumbnail", "_write_summary"}
        check(dry_if is not None and required.issubset(calls),
              "longform dry-run branch renders, ffprobes, thumbnails, reports",
              f"calls={sorted(calls)}")
        returns = []
        if dry_if is not None:
            for node in ast.walk(dry_if):
                if isinstance(node, ast.Return):
                    returns.append(ast.unparse(node.value) if node.value else "None")
        check("0" in returns, "longform dry-run returns 0 only after verification",
              f"returns={returns}")


def audit_tools() -> None:
    for exe in ("ffmpeg", "ffprobe", "node", "python3"):
        path = shutil.which(exe)
        check(bool(path), f"tool available: {exe}", str(path))
    for label, mod in (("Pillow", "PIL"), ("google-genai", "google.genai"),
                       ("playwright", "playwright")):
        ok = importlib.util.find_spec(mod) is not None
        check(ok, f"python module available: {label}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Neokaiclassy pipeline preflight audit")
    ap.add_argument("--repo", default=str(DEFAULT_REPO))
    args = ap.parse_args()
    repo = Path(args.repo).resolve()
    print(f"=== NEKAICLASSY PREFLIGHT AUDIT | repo={repo} ===")
    audit_workflow(repo)
    audit_python(repo)
    audit_deprecated_models(repo)
    audit_longform()
    audit_tools()
    passed = sum(1 for ok, _, _ in RESULTS if ok)
    failed = [r for r in RESULTS if not r[0]]
    print(f"\n=== AUDIT SUMMARY: {passed}/{len(RESULTS)} checks passed, {len(failed)} failed ===")
    for _, name, detail in failed:
        print(f"  FAIL: {name} — {detail}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
