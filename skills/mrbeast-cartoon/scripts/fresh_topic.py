#!/usr/bin/env python3
"""Fresh topic research + strict duplicate guard for every Neokaiclassy run.

Flow
----
1. Collect real trend signals (Google Trends RSS + yt-dlp YouTube search) as
   *inspiration only*. If yt-dlp returns 0 signals, log a warning and continue;
   Gemini + Google Trends stay healthy.
2. Ask Gemini (dynamically discovered text model via scripts/gemini_client.py)
   to invent a genuinely NEW concept: natural title, 3 fresh hooks, prize,
   twist, unique story spine (12 beats), SEO description and tags. Raw trend
   headlines are NEVER stitched into title templates.
3. STRICTLY reject duplicates against the separate persisted histories
   output/shorts_story_history.json + output/longform_story_history.json
   (exact, substring, token similarity, used hooks/spines), with up to 3
   Gemini regeneration attempts.
4. Write output/fresh_topic.json, strategy.json, episode.json and append to
   the persisted histories unless --no-history / DRY_RUN=true (dry runs must
   not mutate history).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import socket
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPTS = BASE / "scripts"
OUT = BASE / "output"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import gemini_client as gc  # noqa: E402
import shorts_story as ss  # noqa: E402
import us_style  # noqa: E402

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
CLOUD_LONGFORM_MINUTES = 8.5
MAX_GEMINI_ATTEMPTS = 3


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
                    for h in rec.get("hooks") or []:
                        add(h)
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


# ─────────────────────────────────────────────────────────────────────────────
# 1. Trend signals (inspiration only, never stitched verbatim)
def collect_trend_signals() -> dict:
    socket.setdefaulttimeout(35)
    signals = {
        "collected_at": dt.datetime.now().isoformat(timespec="seconds"),
        "google_trends": [],
        "youtube_titles": [],
        "warnings": [],
    }
    try:
        import trend_brain as tb
    except Exception as e:
        msg = f"trend_brain import failed ({type(e).__name__}: {e})"
        signals["warnings"].append(msg)
        log(f"WARN {msg}")
        return signals

    try:
        tr = tb.fetch_trends(geo=os.environ.get("TREND_GEO", "US"), timeout=12.0)
        topics = tr.get("topics") or []
        for row in topics[:12]:
            txt = str(row.get("topic") or "").strip()
            if txt:
                signals["google_trends"].append({
                    "topic": txt[:120],
                    "traffic": str(row.get("traffic") or "")[:30],
                })
        if not topics:
            msg = f"Google Trends returned 0 topics ({tr.get('error') or 'empty'})"
            signals["warnings"].append(msg)
            log(f"WARN {msg}")
        else:
            log(f"Google Trends signals: {len(topics)} topics")
    except Exception as e:
        msg = f"Google Trends failed ({type(e).__name__}: {e})"
        signals["warnings"].append(msg)
        log(f"WARN {msg}")

    try:
        queries = list(getattr(tb, "DEFAULT_QUERIES", []))[:3]
        yr = tb.fetch_youtube_videos(queries, per_query=6, timeout=25.0)
        vids = yr.get("videos") or []
        for v in vids[:12]:
            title = str(v.get("title") or "").strip()
            if title:
                signals["youtube_titles"].append({
                    "title": title[:140],
                    "views": v.get("views"),
                })
        if not vids:
            msg = f"yt-dlp returned 0 signals ({'; '.join((yr.get('errors') or [])[:2]) or 'empty'}) — continuing with Gemini + Google Trends"
            signals["warnings"].append(msg)
            log(f"WARN {msg}")
        else:
            log(f"YouTube/yt-dlp signals: {len(vids)} videos")
    except Exception as e:
        msg = f"yt-dlp signals failed ({type(e).__name__}: {e}) — continuing with Gemini + Google Trends"
        signals["warnings"].append(msg)
        log(f"WARN {msg}")
    return signals


def _signals_prompt_block(signals: dict) -> str:
    lines = []
    tr = signals.get("google_trends") or []
    if tr:
        lines.append("Google Trends right now (inspiration only — do NOT copy headlines or stitch them into templates):")
        for row in tr[:10]:
            lines.append(f"- {row.get('topic', '')} ({row.get('traffic', '')})")
    else:
        lines.append("Google Trends: no topics returned.")
    yt = signals.get("youtube_titles") or []
    if yt:
        lines.append("Viral YouTube titles (inspiration only — never copy verbatim):")
        for row in yt[:10]:
            lines.append(f"- {row.get('title', '')}")
    else:
        lines.append("YouTube viral signals: none returned (yt-dlp returned 0 signals; continue normally).")
    return "\n".join(lines) or "(no trend signals available; invent from scratch)"


# ─────────────────────────────────────────────────────────────────────────────
# 2. Gemini fresh concept generation
def _clean_lines(raw_lines, kind: str = "shorts") -> list[dict]:
    out: list[dict] = []
    for item in raw_lines or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        raw_text = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
        if not raw_text:
            continue
        text = us_style.assert_us_copy(raw_text, where=f"generated {role} line")
        if role in ALLOWED_ROLES and text:
            out.append({"role": role, "text": text})
    if not out or out[0]["role"] != "hook":
        raise ValueError("generated story must start with a 'hook' line")
    cfg = ss.load_style_config()
    words = ss._split_text_words(out[0]["text"])
    if len(words) > 14:
        raise ValueError(f"generated hook too long ({len(words)} words, max 14)")
    if (cfg.get("story") or {}).get("hook_requires_number", True) and not re.search(r"\d", out[0]["text"]):
        raise ValueError("generated hook must include a concrete number")
    if kind == "longform" and "?" not in out[0]["text"]:
        raise ValueError("long-form hook must be an immediate high-stakes HOOK QUESTION ending with '?'")
    for line in out:
        ss.assert_text_policy(line["text"], cfg, where=f"generated {line['role']} line")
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


def _build_prompt(used: list[str], kind: str, attempt: int, signals: dict,
                  rejections: list[str]) -> str:
    avoid_list = "\n".join(f"- {s}" for s in used[-80:]) or "- (none yet)"
    rejects = "\n".join(f"- {r}" for r in rejections[-4:]) or "- (none)"
    signals_block = _signals_prompt_block(signals)
    if kind == "longform":
        duration = "8.5-minute US long-form chaptered cartoon (4-5 chapters, ~1.5-2 minutes each)"
        pacing_rules = """LONG-FORM RETENTION RULES (ZERO FLUFF):
- 0-10s: Immediate high-stakes HOOK QUESTION (must end with "?") plus a visual curiosity gap. The first line must open the story. STRICTLY BANNED openers: "Hey guys", "Welcome back", "Welcome back to...", "In today's video", "Hello everyone", or any generic greeting/intro.
- Every 30-45s: Escalating twist, countdown/stakes jump, or re-hook. Tight punchy sentences, zero filler, zero repetition.
- Strong final 60s climax and a clear payoff that resolves the opening question.
- The 12 story lines map onto escalating chapters: hook -> immediate question, stake -> curiosity gap/stakes, rule -> first trap, turn -> twist #1, pressure -> countdown/stakes jump (re-hook), resolve -> escalation, twist -> major plot twist, action -> final 60s climax, nearmiss -> climax obstacle, reveal -> payoff reveal, payoff -> clear payoff, closing -> final payoff beat."""
    else:
        duration = "35-55 second vertical US Shorts story"
        pacing_rules = """SHORTS RETENTION RULES (ZERO DEAD AIR):
- 0-2s: Instant chaos / shocking visual hook on frame 1 — the very first word and first line must slap immediately with a concrete number and chaos. No soft backstory, no greetings.
- Rapid escalation every 5-8s: rule change, twist, countdown pressure, or stakes jump. Zero dead air, zero filler.
- Punchy final payoff or seamless loop in the last two lines."""
    return f"""You are the head creative strategist for Neokaiclassy, a viral animated challenge channel for a US YouTube audience.
Invent ONE genuinely NEW, high-stakes, visually spectacular MrBeast-style challenge concept for a
{duration} episode. Use the trend signals ONLY as loose cultural inspiration. NEVER copy a trend
headline and NEVER stitch a raw trend phrase into a template like "Survive 24 Hours In The <headline>".
Write an original, natural, human challenge concept with a concrete stake.

{pacing_rules}

US STYLE RULES (APPLY TO EVERY FIELD — title, hooks, script lines, description, tags):
- American English spelling (color, favorite, center — never colour/favourite/centre).
- USD only: always write money as "$" (e.g. "$50,000"), never other currencies.
- US imperial units only: feet, miles, pounds, °F — never meters, kilometers, kilograms or Celsius.
- Natural, fast, conversational US YouTube pacing.

TREND SIGNALS (inspiration only):
{signals_block}

Previously used topics/titles/hooks you MUST NOT repeat, resemble or overlap with:
{avoid_list}

Previous rejected attempts (fix these problems):
{rejects}

Return ONLY a JSON object with this exact schema:
{{
  "topic": "short novel setting/mechanic (3-6 words, e.g. 'Glass Bridge Vault')",
  "title": "natural punchy concrete challenge title, no 'Day N:' prefix, <=65 chars, must NOT be a stitched trend headline",
  "hooks": [
    "hook 1: the opening spoken line with a concrete number, <=14 words (long-form: a high-stakes HOOK QUESTION ending in '?')",
    "hook 2: a different fresh hook angle, <=14 words",
    "hook 3: a third fresh hook angle, <=14 words"
  ],
  "hook": "same text as hooks[0]",
  "prize": "$50,000",
  "twist": "one shocking rule change or physical twist",
  "spine_id": "unique_snake_case_id_for_this_story",
  "description": "2-4 sentence SEO description in natural US English with the challenge, stakes, twist and soft call to action (no banned clichés)",
  "tags": ["12-15 relevant long-tail US search tags", "mrbeast challenge", "animated cartoon", "..."],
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
The first story line must match hook 1 (with a number, <=14 words, and for long-form a question ending in "?")
and start with role "hook".
Attempt #{attempt}: be boldly different from every item in the avoid list and fix all prior rejections."""


def gemini_research(used: list[str], used_spines: set[str], kind: str, attempt: int,
                    signals: dict, rejections: list[str]) -> tuple[dict | None, str | None]:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        fail("GEMINI_API_KEY missing — Gemini is required to generate a natural fresh story (no headline stitching)")
        return None, None
    prompt = _build_prompt(used, kind, attempt, signals, rejections)
    try:
        text, model = gc.generate_text(prompt, api_key=api_key, log=log, temperature=1.0, json_mode=True)
    except Exception as e:
        fail(f"Gemini text generation failed on attempt {attempt}: {type(e).__name__}: {e}")
        return None, None

    log(f"Gemini exact model used: {model}")
    try:
        obj = _extract_json(text)
        topic = us_style.assert_us_copy(str(obj.get("topic") or "").strip(), where="topic")
        title = us_style.assert_us_copy(str(obj.get("title") or "").strip(), where="title")
        raw_hooks = obj.get("hooks") or []
        if isinstance(raw_hooks, str):
            raw_hooks = [raw_hooks]
        hooks = []
        for h in raw_hooks:
            raw_h = re.sub(r"\s+", " ", str(h or "")).strip()
            if raw_h:
                hooks.append(us_style.assert_us_copy(raw_h, where="hook"))
        primary_hook = us_style.assert_us_copy(
            str(obj.get("hook") or (hooks[0] if hooks else "")).strip(), where="primary hook"
        )
        if not hooks and primary_hook:
            hooks = [primary_hook]
        if len(hooks) < 3:
            raise ValueError(f"Gemini must return 3 fresh hooks (got {len(hooks)})")
        if primary_hook and _norm(primary_hook) != _norm(hooks[0]):
            hooks.insert(0, primary_hook)
        hooks = list(dict.fromkeys(h for h in hooks if h))[:6]
        if len(hooks) < 3:
            raise ValueError("Gemini returned fewer than 3 unique hooks")
        hook = hooks[0]
        if not topic or not title or not hook:
            raise ValueError("missing topic/title/hook")
        if kind == "longform" and "?" not in hook:
            raise ValueError("long-form hook must be a high-stakes HOOK QUESTION ending with '?'")
        if not str(obj.get("prize") or "").strip().startswith("$"):
            raise ValueError("prize must be in USD with a leading '$'")

        dup = is_duplicate(topic, title, hook, used)
        if dup:
            raise ValueError(f"duplicate topic/title/hook: {dup}")
        for h in hooks:
            hdup = is_duplicate("", "", h, used)
            if hdup:
                raise ValueError(f"duplicate hook {h!r}: {hdup}")

        spine_id = re.sub(r"[^a-z0-9_]+", "_", str(obj.get("spine_id") or _norm(topic)).lower()).strip("_")
        if spine_id in used_spines:
            raise ValueError(f"spine_id already used: {spine_id}")
        lines = _clean_lines(obj.get("lines"), kind=kind)
        # Ensure the primary hook is the first story line and matches.
        if _norm(lines[0]["text"]) != _norm(hook):
            lines[0] = {"role": "hook", "text": hook}
            lines = _clean_lines(lines, kind=kind)

        prize = us_style.normalize_us_text(str(obj.get("prize") or "$50,000").strip())
        if not prize.startswith("$"):
            prize = "$" + re.sub(r"^[^0-9]+", "", prize)
        twist = us_style.normalize_us_text(str(obj.get("twist") or "").strip())
        description = us_style.normalize_us_text(
            re.sub(r"\n{3,}", "\n\n", str(obj.get("description") or "").strip())
        )
        if us_style.find_banned_openers(description):
            raise ValueError(f"banned generic intro in description: {us_style.find_banned_openers(description)[0]!r}")
        tags = obj.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        tags = us_style.normalize_us_list([str(t).strip() for t in tags if str(t).strip()])
        for t in tags:
            if us_style.find_banned_openers(t):
                raise ValueError(f"banned generic intro in tag {t!r}")
        if not description:
            description = (
                f"{hook} {title}. A high-stakes animated challenge with a shocking twist: "
                f"{twist or 'one rule change flips everything'} and a {prize} prize on the line."
            )
        if len(tags) < 5:
            base_tags = [
                "mrbeast challenge", "animated cartoon", "mrbeast style animation",
                "challenge story", "cartoon challenge", "kai animation",
                "kaivorlogaming", "neokaiclassy", prize.replace("$", "").replace(",", "") + " prize",
            ]
            tags = list(dict.fromkeys(tags + base_tags))[:15]

        # Reject if the generated title obviously stitched a raw trend phrase.
        low_title = title.lower()
        for row in (signals.get("google_trends") or [])[:12]:
            trend_txt = _norm(row.get("topic", ""))
            if len(trend_txt.split()) >= 3 and trend_txt in _norm(title):
                raise ValueError(f"title appears to stitch raw trend headline: {row.get('topic')!r}")
        if any(p in low_title for p in ("24 hours in the ", "last to leave the ")) and len(_norm(title).split()) <= 6:
            # keep natural templates allowed only when original, but guard obvious raw stitching above
            pass

        log(f"Gemini model={model} produced fresh topic: {topic!r} / {title!r} / hooks={len(hooks)}")
        return {
            "topic": topic,
            "title": title,
            "hook": hook,
            "hooks": hooks[:3],
            "prize": prize,
            "twist": twist,
            "description": description,
            "tags": tags[:15],
            "spine": {"id": spine_id, "lines": lines},
            "source": f"gemini:{model}",
            "gemini_model": model,
            "topic_source": "gemini+trend_signals",
            "trend_signals_summary": {
                "google_trends_count": len(signals.get("google_trends") or []),
                "youtube_signals_count": len(signals.get("youtube_titles") or []),
                "warnings": signals.get("warnings") or [],
            },
        }, None
    except Exception as e:
        reason = f"attempt {attempt} rejected: {type(e).__name__}: {str(e)[:240]}"
        log(reason)
        return None, reason


# ─────────────────────────────────────────────────────────────────────────────
# 3. Persistence
def update_history(concept: dict, used: list[str], kind: str, run_id: str,
                   no_history: bool = False) -> None:
    if no_history:
        log("history mutation skipped (--no-history / DRY_RUN=true)")
        return
    stamp = dt.datetime.now().isoformat(timespec="seconds")
    spine = concept["spine"]
    rec = {
        "at": stamp,
        "run_id": run_id,
        "kind": kind,
        "topic": concept["topic"],
        "title": concept["title"],
        "hook": concept["hook"],
        "hooks": concept.get("hooks") or [concept["hook"]],
        "prize": concept["prize"],
        "twist": concept["twist"],
        "description": concept.get("description", ""),
        "tags": concept.get("tags") or [],
        "spine": spine["id"],
        "source": concept["source"],
        "gemini_model": concept.get("gemini_model"),
        "topic_source": concept.get("topic_source"),
    }
    for path in (SHORTS_HISTORY, LONGFORM_HISTORY):
        hist = ss.load_story_history(path)
        hist["updated_at"] = stamp
        hist["used_topics"] = list(dict.fromkeys(
            [str(x) for x in (hist.get("used_topics") or [])] + used
            + [_norm(concept["topic"]), _norm(concept["title"]), _norm(concept["hook"])]
        ))[-300:]
        hist["used_titles"] = list(dict.fromkeys(
            [str(x) for x in (hist.get("used_titles") or [])] + [_norm(concept["title"])]
        ))[-300:]
        hist["used_hooks"] = list(dict.fromkeys(
            [str(x) for x in (hist.get("used_hooks") or [])] + [_norm(h) for h in rec["hooks"]]
        ))[-300:]
        fresh = hist.setdefault("fresh_spines", [])
        if not any(str(f.get("id")) == spine["id"] for f in fresh):
            fresh.append({"id": spine["id"], "lines": spine["lines"], "topic": concept["topic"],
                          "at": stamp, "kind": kind, "run_id": run_id})
        hist["fresh_spines"] = fresh[-80:]
        platforms = hist.setdefault("platforms", {})
        plat = "youtube" if kind == "shorts" else "youtube_longform"
        cur = platforms.setdefault(plat, {})
        cur["last_topic"] = concept["topic"]
        cur["last_title"] = concept["title"]
        cur["last_hook"] = concept["hook"]
        cur["last_run_id"] = run_id
        cur["updated_at"] = stamp
        cur["gemini_model"] = concept.get("gemini_model")
        cur["topic_source"] = concept.get("topic_source")
        ss.save_story_history(hist, path)
    log(f"recorded fresh topic in {SHORTS_HISTORY.name} + {LONGFORM_HISTORY.name}")


def update_plan_files(concept: dict, kind: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    full_title = f"{concept['title'].rstrip('!.')}!"
    concept_out = dict(concept)
    concept_out["full_title"] = full_title
    FRESH_TOPIC_PATH.write_text(json.dumps(concept_out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    try:
        strategy = json.loads(STRATEGY_PATH.read_text(encoding="utf-8")) if STRATEGY_PATH.exists() else {}
    except Exception:
        strategy = {}
    if not isinstance(strategy, dict):
        strategy = {}
    strategy["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    strategy["generated_by"] = "scripts/fresh_topic.py"
    strategy["research_source"] = concept["source"]
    strategy["topic_source"] = concept.get("topic_source")
    strategy["gemini_model"] = concept.get("gemini_model")
    strategy["cycle"] = int(strategy.get("cycle") or 0) + 1
    strategy["next_topic"] = concept["topic"]
    strategy["next_title"] = full_title
    strategy["next_hook"] = concept["hook"]
    strategy["next_hooks"] = concept.get("hooks") or [concept["hook"]]
    strategy["hooks"] = concept.get("hooks") or [concept["hook"]]
    strategy["shorts_hooks"] = (concept.get("hooks") or [concept["hook"]])[:3]
    strategy["next_description"] = concept.get("description", "")
    strategy["next_tags"] = concept.get("tags") or []
    strategy["trend_signals_summary"] = concept.get("trend_signals_summary") or {}
    if kind == "longform":
        strategy["episode_minutes"] = CLOUD_LONGFORM_MINUTES
    else:
        strategy["episode_minutes"] = 1.0
    strategy["active_episode"] = {
        "day": int(dt.datetime.now().day),
        "title": full_title,
        "topic": concept["topic"],
        "final_prize": concept["prize"],
        "twists": [concept["twist"]] if concept.get("twist") else [],
        "hooks": concept.get("hooks") or [concept["hook"]],
        "gemini_model": concept.get("gemini_model"),
        "topic_source": concept.get("topic_source"),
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
    episode["hooks"] = concept.get("hooks") or [concept["hook"]]
    episode["description"] = concept.get("description", "")
    episode["tags"] = concept.get("tags") or []
    episode["gemini_model"] = concept.get("gemini_model")
    episode["topic_source"] = concept.get("topic_source")
    episode["fresh_source"] = concept["source"]
    if kind == "longform" and not episode.get("target_minutes"):
        episode["target_minutes"] = CLOUD_LONGFORM_MINUTES
    if concept.get("twist") and not (episode.get("chapters") or []):
        episode["chapters"] = [{"index": 1, "twist": concept["twist"]}]
    (OUT / "episode.json.tmp").write_text(json.dumps(episode, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(OUT / "episode.json.tmp", EPISODE_PATH)
    log(f"wrote fresh_topic.json, updated strategy.json + episode.json -> {full_title!r}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Research a unique fresh topic and guard against duplicates.")
    ap.add_argument("--kind", choices=["shorts", "longform"], default="shorts")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--no-history", action="store_true",
                    help="do not mutate persisted history files (used by dry_run)")
    args = ap.parse_args(argv)

    socket.setdefaulttimeout(60)
    OUT.mkdir(parents=True, exist_ok=True)
    used = load_used_signatures()
    used_spines = load_used_spine_ids()
    log(f"loaded {len(used)} used topic/title/hook signatures and {len(used_spines)} used spines from history")
    run_id = args.run_id or f"{args.kind}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"

    log("STAGE research: collecting trend signals (Google Trends RSS + yt-dlp) ...")
    signals = collect_trend_signals()
    log("STAGE script: asking Gemini for a natural fresh concept + 3 hooks + story spine + SEO metadata ...")

    concept = None
    rejections: list[str] = []
    for attempt in range(1, MAX_GEMINI_ATTEMPTS + 1):
        log(f"Gemini fresh concept attempt {attempt}/{MAX_GEMINI_ATTEMPTS}")
        concept, reason = gemini_research(used, used_spines, args.kind, attempt, signals, rejections)
        if concept:
            break
        if reason:
            rejections.append(reason)
        if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
            break

    if concept is None:
        fail(
            "NO FRESH TOPIC AVAILABLE after Gemini regeneration retries — refusing to publish a duplicate or stitch raw trends. "
            "Set GEMINI_API_KEY and check output/*_story_history.json; no silent hardcoded fallback."
        )
        return 1

    all_hooks = concept.get("hooks") or [concept["hook"]]
    dup = is_duplicate(concept["topic"], concept["title"], concept["hook"], used)
    if not dup:
        for h in all_hooks:
            dup = is_duplicate("", "", h, used)
            if dup:
                break
    if dup:
        fail(f"FINAL duplicate guard tripped: {dup} — aborting instead of publishing a repeat")
        return 1

    no_history = bool(args.no_history or os.environ.get("DRY_RUN", "").strip().lower() == "true")
    update_plan_files(concept, args.kind)
    update_history(concept, used, args.kind, run_id, no_history=no_history)
    log(f"FRESH TOPIC OK: {concept['topic']} | title={concept['title']} | hooks={all_hooks} | "
        f"spine={concept['spine']['id']} | model={concept.get('gemini_model')} | source={concept['source']} "
        f"| history={'skipped' if no_history else 'updated'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
