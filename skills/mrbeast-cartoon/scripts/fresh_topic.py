#!/usr/bin/env python3
"""Fresh topic research + strict duplicate guard for every Neokaiclassy run.

Why this exists
---------------
On a fresh cloud runner `output/` is gitignored, so `strategy.json` and
`episode.json` do not exist. Bootstrapping with `trend_brain.py --offline`
recomputed the SAME Day-1 default topic on every scheduled run, and
`shorts_story.py` rotated through only 4 hardcoded spines (silently falling
back to spine 0 once all 4 were used). Result: duplicate videos.

This script:
  1. Reads EVERY committed `*history*.json` / `*.jsonl` file in output/ so the
     runner knows all topics/titles/hooks/spines already published.
  2. Researches a genuinely NEW challenge concept with the Gemini API
     (`GEMINI_API_KEY`, google-genai SDK), including a unique 12-beat story
     spine. If Gemini is unavailable, runs real ONLINE `trend_brain.py`
     (Google Trends + viral YouTube) and merges with an unused spine.
  3. STRICTLY rejects duplicates (exact normalized match OR high token
     similarity) against all used topics/titles/hooks. Never silently falls
     back to a hardcoded default: on failure it logs a clear error and exits 1.
  4. Writes `output/fresh_topic.json`, updates `output/strategy.json` and
     `output/episode.json`, and appends the chosen topic/spine to
     `output/shorts_story_history.json` (and `output/longform_story_history.json`
     for long-form) so the workflow commits it back after a successful upload.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPTS = BASE / "scripts"
OUT = BASE / "output"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import gemini_models as gm  # noqa: E402
import shorts_story as ss  # noqa: E402

SHORTS_HISTORY = OUT / "shorts_story_history.json"
LONGFORM_HISTORY = OUT / "longform_story_history.json"
FRESH_TOPIC_PATH = OUT / "fresh_topic.json"
STRATEGY_PATH = OUT / "strategy.json"
EPISODE_PATH = OUT / "episode.json"
TREND_HISTORY_JSONL = OUT / "trend_brain_history.jsonl"
ALLOWED_ROLES = [
    "hook", "stake", "rule", "turn", "pressure", "resolve",
    "twist", "action", "nearmiss", "reveal", "payoff", "closing",
]


def log(msg: str) -> None:
    print(f"[fresh_topic] {time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def fail(msg: str) -> None:
    print(f"::error::[fresh_topic] {msg}", flush=True)
    log(f"ERROR: {msg}")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _tokens(text: str) -> set[str]:
    toks = set(_norm(text).split())
    return {t for t in toks if len(t) > 2 and t not in ss.STOPWORDS}


def _similarity(a: str, b: str) -> float:
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def load_used_signatures() -> list[str]:
    """Union of all previously used topics/titles/hooks across history files."""
    sigs: list[str] = []

    def add(value) -> None:
        s = _norm(value)
        if s and s not in sigs:
            sigs.append(s)

    for path in sorted(OUT.glob("*history*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict):
            for key in ("used_topics", "used_titles", "used_hooks"):
                for v in data.get(key) or []:
                    add(v)
            for rec in data.get("history") or []:
                if isinstance(rec, dict):
                    for key in ("topic", "title", "hook", "spine"):
                        add(rec.get(key))
            for info in (data.get("platforms") or {}).values():
                if isinstance(info, dict):
                    for key in ("last_topic", "last_title", "last_spine", "last_hook"):
                        add(info.get(key))
    if TREND_HISTORY_JSONL.exists():
        for line in TREND_HISTORY_JSONL.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
                add(rec.get("next_topic") or rec.get("topic"))
            except Exception:
                continue
    for path in (STRATEGY_PATH, EPISODE_PATH):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                add(d.get("next_topic") or d.get("topic"))
                add(d.get("next_title") or d.get("title"))
        except Exception:
            continue
    return sigs


def is_duplicate(topic: str, title: str, hook: str, used: list[str]) -> str | None:
    for candidate in (topic, title, hook):
        cn = _norm(candidate)
        if not cn:
            continue
        for sig in used:
            if cn == sig or cn in sig or sig in cn:
                return f"exact/substring duplicate of {sig[:90]!r}"
            if _similarity(candidate, sig) >= 0.62:
                return f"too similar (>=0.62) to {sig[:90]!r}"
    return None


def load_used_spine_ids() -> set[str]:
    used: set[str] = set()
    for path in sorted(OUT.glob("*history*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict):
            for rec in data.get("history") or []:
                if isinstance(rec, dict) and rec.get("spine"):
                    used.add(str(rec["spine"]))
            for spec in data.get("fresh_spines") or []:
                if isinstance(spec, dict) and spec.get("id"):
                    used.add(str(spec["id"]))
            for info in (data.get("platforms") or {}).values():
                if isinstance(info, dict):
                    for s in info.get("recent_spines") or []:
                        used.add(str(s))
                    if info.get("last_spine"):
                        used.add(str(info["last_spine"]))
    return used


def _clean_lines(raw_lines) -> list[dict]:
    out: list[dict] = []
    for item in raw_lines or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        text = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
        if role in ALLOWED_ROLES and text:
            out.append({"role": role, "text": text})
    # Validate with configured story policy (number in hook, <=14 words, no clichés).
    if not out or out[0]["role"] != "hook":
        raise ValueError("generated story must start with a 'hook' line")
    cfg = ss.load_style_config()
    words = ss._split_text_words(out[0]["text"])
    if len(words) > 14:
        raise ValueError(f"generated hook too long ({len(words)} words, max 14)")
    if (cfg.get("story") or {}).get("hook_requires_number", True) and not re.search(r"\d", out[0]["text"]):
        raise ValueError("generated hook must include a concrete number")
    for line in out:
        ss.assert_text_policy(line["text"], cfg, where=f"generated {line['role']} line")
    # Ensure every required dramatic beat exists.
    roles = {l["role"] for l in out}
    for req in ("hook", "stake", "rule", "twist", "payoff"):
        if req not in roles:
            raise ValueError(f"generated story missing required beat: {req}")
    return out[:16]


def _extract_json(text: str) -> dict:
    t = str(text or "").strip()
    t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.I)
    t = re.sub(r"\s*```$", "", t)
    start = t.find("{")
    end = t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Gemini did not return a JSON object")
    return json.loads(t[start : end + 1])


def gemini_research(used: list[str], used_spines: set[str], kind: str, attempt: int) -> dict | None:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        log("GEMINI_API_KEY missing — will try real online trend research")
        return None
    try:
        from google import genai  # type: ignore
    except Exception as e:
        fail(f"google-genai SDK unavailable ({e}); trying online trend research instead")
        return None

    avoid_list = "\n".join(f"- {s}" for s in used[-60:]) or "- (none yet)"
    prompt = f"""You are the creative strategist for a viral YouTube cartoon challenge channel (Neokaiclassy).
Research and invent ONE genuinely NEW, high-stakes, visually spectacular challenge concept for a
{'long-form 20-30 minute' if kind == 'longform' else '35-second Shorts'} episode.
It MUST NOT repeat or closely resemble any of these previously used topics/titles/hooks:
{avoid_list}

Return ONLY a JSON object with this exact schema:
{{
  "topic": "short novel setting/mechanic (3-6 words, e.g. 'Glass Bridge Vault')",
  "title": "punchy concrete challenge title (no 'Day N:' prefix, <=65 chars)",
  "hook": "first-person spoken hook with a concrete number, <=12 words",
  "prize": "$50,000",
  "twist": "one shocking rule change or physical twist",
  "spine_id": "unique_snake_case_id_for_this_story",
  "lines": [
    {{"role": "hook", "text": "..."}},
    {{"role": "stake", "text": "..."}},
    {{"role": "rule", "text": "..."}},
    {{"role": "turn", "text": "..."}},
    {{"role": "pressure", "text": "..."}},
    {{"role": "resolve", "text": "..."}},
    {{"role": "twist", "text": "..."}},
    {{"role": "action", "text": "..."}},
    {{"role": "nearmiss", "text": "..."}},
    {{"role": "reveal", "text": "..."}},
    {{"role": "payoff", "text": "..."}},
    {{"role": "closing", "text": "..."}}
  ]
}}
Rules: banned clichés ("like and subscribe", "smash that button", "wait for it", "don't blink", "hit that bell"),
no forced CTAs, human conversational tone, concrete numbers, escalating stakes, decisive surprising payoff.
Attempt #{attempt}: be boldly different from every item in the avoid list."""

    client = genai.Client(api_key=api_key)
    # Dynamically discover current Gemini Flash models supporting generateContent
    # (avoids 404 NOT_FOUND from deprecated/shut-down model IDs).
    models = gm.choose_text_flash_models(client, log=log)
    log(f"Gemini text model candidates (latest first): {models[:4]}")
    for model in models:
        try:
            log(f"calling generate_content with model={model}")
            resp = client.models.generate_content(
                model=model,
                contents=prompt,
                config={"response_mime_type": "application/json", "temperature": 1.0},
            )
            obj = _extract_json(getattr(resp, "text", ""))
            topic = str(obj.get("topic") or "").strip()
            title = str(obj.get("title") or "").strip()
            hook = str(obj.get("hook") or "").strip()
            prize = str(obj.get("prize") or "$50,000").strip()
            twist = str(obj.get("twist") or "").strip()
            spine_id = re.sub(r"[^a-z0-9_]+", "_", str(obj.get("spine_id") or _norm(topic)).lower()).strip("_")
            dup = is_duplicate(topic, title, hook, used)
            if dup:
                log(f"model={model}: REJECTED duplicate ({dup}) — retrying with different concept")
                return None
            if spine_id in used_spines:
                log(f"model={model}: REJECTED already-used spine_id={spine_id}")
                return None
            lines = _clean_lines(obj.get("lines"))
            log(f"Gemini model={model} produced fresh topic: {topic!r} / {title!r}")
            return {
                "topic": topic, "title": title, "hook": hook, "prize": prize,
                "twist": twist, "spine": {"id": spine_id, "lines": lines},
                "source": f"gemini:{model}",
            }
        except Exception as e:
            msg = str(e)[:220]
            if "404" in msg or "NOT_FOUND" in msg.upper():
                log(f"model={model} returned 404 NOT_FOUND — skipping to next available model")
            else:
                log(f"model={model} failed ({type(e).__name__}: {msg})")
            continue
    return None


def online_trend_research(used: list[str], used_spines: set[str], kind: str) -> dict | None:
    """Real online research via existing trend_brain.py (NOT --offline)."""
    log("running real online trend_brain.py research (Google Trends + viral YouTube) ...")
    try:
        r = subprocess.run(
            [sys.executable, str(SCRIPTS / "trend_brain.py"), "--no-studio"],
            cwd=str(BASE), capture_output=True, text=True, timeout=180,
            env=os.environ.copy(),
        )
        for line in (r.stdout or "").strip().splitlines()[-8:]:
            log(f"trend_brain: {line[:220]}")
        if r.returncode != 0:
            fail(f"trend_brain.py online research failed (exit {r.returncode})")
            return None
    except Exception as e:
        fail(f"trend_brain.py online research failed ({type(e).__name__}: {e})")
        return None

    try:
        strategy = json.loads(STRATEGY_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        fail(f"could not read trend_brain strategy.json: {e}")
        return None
    topic = str(strategy.get("next_topic") or "").strip()
    title = re.sub(r"^Day\s+\d+:\s*", "", str(strategy.get("next_title") or topic), flags=re.I).strip()
    dup = is_duplicate(topic, title, "", used)
    if dup:
        fail(f"online trend research produced a duplicate ({dup}); no silent fallback allowed")
        return None

    available = [s for s in ss.all_spines() if s["id"] not in used_spines]
    if not available:
        fail("no unused story spine available for online topic; set GEMINI_API_KEY for fresh story generation")
        return None
    spine = available[0]
    twist = ""
    try:
        episode = json.loads(EPISODE_PATH.read_text(encoding="utf-8"))
        twists = [str(c.get("twist")) for c in (episode.get("chapters") or []) if c.get("twist")]
        twist = twists[0] if twists else ""
    except Exception:
        pass
    hook = f"I locked 3 people in {topic}."
    prize = "$1,000,000"
    log(f"online trend topic accepted: {topic!r} with unused spine={spine['id']}")
    return {
        "topic": topic, "title": title, "hook": hook, "prize": prize,
        "twist": twist, "spine": spine, "source": "trend_brain:online",
    }


def update_history(concept: dict, used: list[str], kind: str, run_id: str) -> None:
    stamp = dt.datetime.now().isoformat(timespec="seconds")
    spine = concept["spine"]
    rec = {
        "at": stamp,
        "run_id": run_id,
        "kind": kind,
        "topic": concept["topic"],
        "title": concept["title"],
        "hook": concept["hook"],
        "prize": concept["prize"],
        "twist": concept["twist"],
        "spine": spine["id"],
        "source": concept["source"],
    }
    # Record in BOTH histories so any shorts or long-form run sees all prior videos.
    for path in (SHORTS_HISTORY, LONGFORM_HISTORY):
        hist = ss.load_story_history(path)
        hist["updated_at"] = stamp
        hist["used_topics"] = list(dict.fromkeys(
            [str(x) for x in (hist.get("used_topics") or [])] + used
            + [_norm(concept["topic"]), _norm(concept["title"]), _norm(concept["hook"])]
        ))[-250:]
        hist["used_titles"] = list(dict.fromkeys(
            [str(x) for x in (hist.get("used_titles") or [])] + [_norm(concept["title"])]
        ))[-250:]
        hist["used_hooks"] = list(dict.fromkeys(
            [str(x) for x in (hist.get("used_hooks") or [])] + [_norm(concept["hook"])]
        ))[-250:]
        # NOTE: do NOT append to `history` or `recent_spines` here — the current
        # run's shorts_story.generate_emotional_story() still needs to select
        # this fresh spine once and records it there itself (record_history=True).
        # Storing the full spine spec lets future fresh runners reconstruct it.
        rec["pending_selection"] = True
        fresh = hist.setdefault("fresh_spines", [])
        if not any(str(f.get("id")) == spine["id"] for f in fresh):
            fresh.append({"id": spine["id"], "lines": spine["lines"], "topic": concept["topic"],
                          "at": stamp, "kind": kind, "run_id": run_id})
        hist["fresh_spines"] = fresh[-60:]
        platforms = hist.setdefault("platforms", {})
        plat = "youtube" if kind == "shorts" else "youtube_longform"
        cur = platforms.setdefault(plat, {})
        cur["last_topic"] = concept["topic"]
        cur["last_title"] = concept["title"]
        cur["last_hook"] = concept["hook"]
        cur["last_run_id"] = run_id
        cur["updated_at"] = stamp
        ss.save_story_history(hist, path)
    log(f"recorded fresh topic in {SHORTS_HISTORY.name} + {LONGFORM_HISTORY.name}")


def update_plan_files(concept: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    full_title = f"{concept['title'].rstrip('!.')}!"
    FRESH_TOPIC_PATH.write_text(json.dumps(concept, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    try:
        strategy = json.loads(STRATEGY_PATH.read_text(encoding="utf-8")) if STRATEGY_PATH.exists() else {}
    except Exception:
        strategy = {}
    if not isinstance(strategy, dict):
        strategy = {}
    strategy["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    strategy["generated_by"] = "scripts/fresh_topic.py"
    strategy["research_source"] = concept["source"]
    strategy["cycle"] = int(strategy.get("cycle") or 0) + 1
    strategy["next_topic"] = concept["topic"]
    strategy["next_title"] = full_title
    strategy["next_hook"] = concept["hook"]
    strategy["active_episode"] = {
        "day": int(dt.datetime.now().day),
        "title": full_title,
        "topic": concept["topic"],
        "final_prize": concept["prize"],
        "twists": [concept["twist"]] if concept.get("twist") else [],
    }
    (OUT / "strategy.json.tmp").write_text(json.dumps(strategy, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(OUT / "strategy.json.tmp", STRATEGY_PATH)

    try:
        episode = json.loads(EPISODE_PATH.read_text(encoding="utf-8")) if EPISODE_PATH.exists() else {}
    except Exception:
        episode = {}
    if not isinstance(episode, dict):
        episode = {}
    episode["title"] = full_title
    episode["topic"] = concept["topic"]
    episode["final_prize"] = concept["prize"]
    episode["hook"] = concept["hook"]
    if concept.get("twist") and not (episode.get("chapters") or []):
        episode["chapters"] = [{"index": 1, "twist": concept["twist"]}]
    (OUT / "episode.json.tmp").write_text(json.dumps(episode, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(OUT / "episode.json.tmp", EPISODE_PATH)
    log(f"wrote fresh_topic.json, updated strategy.json + episode.json -> {full_title!r}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Research a unique fresh topic and guard against duplicates.")
    ap.add_argument("--kind", choices=["shorts", "longform"], default="shorts")
    ap.add_argument("--run-id", default="")
    args = ap.parse_args(argv)

    OUT.mkdir(parents=True, exist_ok=True)
    used = load_used_signatures()
    used_spines = load_used_spine_ids()
    log(f"loaded {len(used)} used topic/title signatures and {len(used_spines)} used spines from history")
    run_id = args.run_id or f"{args.kind}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"

    concept = None
    # Up to 3 Gemini attempts (each strictly dedup-checked against history).
    for attempt in range(1, 4):
        if not os.environ.get("GEMINI_API_KEY"):
            break
        concept = gemini_research(used, used_spines, args.kind, attempt)
        if concept:
            break
    if concept is None:
        # Real online research fallback (never offline/hardcoded default).
        concept = online_trend_research(used, used_spines, args.kind)

    if concept is None:
        fail(
            "NO FRESH TOPIC AVAILABLE — refusing to generate a duplicate video. "
            "Set GEMINI_API_KEY (or ensure online trend research works) and check "
            "output/shorts_story_history.json; no silent hardcoded fallback."
        )
        return 1

    dup = is_duplicate(concept["topic"], concept["title"], concept["hook"], used)
    if dup:
        fail(f"FINAL duplicate guard tripped: {dup} — aborting instead of publishing a repeat")
        return 1

    update_plan_files(concept)
    update_history(concept, used, args.kind, run_id)
    log(f"FRESH TOPIC OK: {concept['topic']} | title={concept['title']} | spine={concept['spine']['id']} | source={concept['source']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
