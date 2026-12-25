#!/usr/bin/env python3
"""Shorts story / hook generator — high-stakes challenge storytelling (config-driven).

Loads config/shorts_style.json and builds a fast, human, cliché-free mini-story
for a 30-58s Short/Reel: a big-stakes challenge hook with concrete numbers,
escalating twists / rule changes / countdowns / tough trade-offs every 8-10s,
and a decisive, surprising or satisfying challenge payoff. trend_brain.py and
platform_creator.py both call this module so the same tone and policy rules
apply automatically on every cron run.

No paid APIs, no stock footage, no long-form pipeline changes.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE / "scripts") not in sys.path:
    sys.path.insert(0, str(BASE / "scripts"))
import us_style  # noqa: E402
CONFIG_PATH = BASE / "config" / "shorts_style.json"
STORY_HISTORY_PATH = BASE / "output" / "shorts_story_history.json"

STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "if", "so", "to", "of", "in", "on",
    "at", "for", "with", "from", "by", "is", "was", "were", "are", "be", "been",
    "it", "its", "this", "that", "these", "those", "i", "me", "my", "we", "us",
    "our", "you", "your", "he", "him", "his", "she", "her", "they", "them",
    "their", "as", "had", "has", "have", "would", "could", "did", "do", "not",
    "no", "just", "then", "than", "when", "before", "after", "about", "into",
    "up", "down", "out", "all", "still", "one", "everyone", "nobody",
}


class StoryPolicyError(ValueError):
    """Raised when generated copy violates shorts_style.json policy."""


def load_style_config(path: str | Path | None = None) -> dict:
    p = Path(path) if path else CONFIG_PATH
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        raise StoryPolicyError(f"shorts_style config unreadable ({p}): {e}") from e
    for key in ("story", "pauses", "pacing", "captions", "audio", "video", "storage_guard"):
        if key not in cfg:
            raise StoryPolicyError(f"shorts_style config missing section: {key}")
    return cfg


def _norm(text: str) -> str:
    t = str(text or "").lower()
    t = t.replace("’", "'").replace("‘", "'")
    t = re.sub(r"[\u2014\u2013\-_/]+", " ", t)
    t = re.sub(r"[^a-z0-9'\s]+", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def find_banned_cliches(text: str, config: dict | None = None) -> list[str]:
    """Return banned cliché phrases found in text (word-boundary normalized)."""
    cfg = config or load_style_config()
    story_cfg = cfg.get("story") or {}
    normalized = " " + _norm(text) + " "
    hits: list[str] = []
    for phrase in story_cfg.get("banned_cliches") or []:
        p = _norm(phrase)
        if p and re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", normalized):
            hits.append(phrase)
    for pat in story_cfg.get("forced_cta_patterns") or []:
        p = _norm(pat)
        if p and re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", normalized):
            hits.append(pat)
    return list(dict.fromkeys(hits))


def assert_text_policy(text: str, config: dict | None = None, where: str = "text") -> None:
    hits = find_banned_cliches(text, config)
    if hits:
        raise StoryPolicyError(f"banned cliché/CTA in {where}: {', '.join(hits)}")


def filter_policy_texts(items: list[str], config: dict | None = None) -> list[str]:
    cfg = config or load_style_config()
    out = []
    for item in items:
        s = re.sub(r"\s+", " ", str(item or "")).strip()
        if not s:
            continue
        if find_banned_cliches(s, cfg):
            continue
        if s not in out:
            out.append(s)
    return out


def _clean_title(episode: dict, strategy: dict) -> tuple[str, int, str, str]:
    active = (strategy or {}).get("active_episode") or {}
    day = int(episode.get("day") or active.get("day") or (strategy or {}).get("mission_day") or 1)
    raw = str(episode.get("title") or active.get("title") or (strategy or {}).get("next_title")
              or f"Day {day}: Challenge")
    clean = re.sub(r"^Day\s+\d+:\s*", "", raw, flags=re.I).strip() or raw
    prize = str(episode.get("final_prize") or active.get("final_prize") or "$1,000,000")
    twist_list = [str(c.get("twist")) for c in (episode.get("chapters") or []) if c.get("twist")]
    twist_list += [str(x) for x in (active.get("twists") or []) if x]
    twist0 = twist_list[0] if twist_list else ""
    return clean, day, prize, twist0


def _adapt_turn_line(twist: str) -> str:
    t = _norm(twist)
    if "glue" in t:
        return "Then the floor turned to glue."
    if "moving" in t or "wall" in t:
        return "Then the walls started closing in."
    if "fake" in t:
        return "Then the whole room turned out fake."
    if "trap" in t:
        return "Then the prize turned into a trap."
    if "drops" in t or "beam" in t:
        return "Then the floor dropped away."
    if "shrinks" in t or "shrink" in t:
        return "Then the only way out started shrinking."
    if "tilting" in t or "tilts" in t:
        return "Then the ground tilted sideways."
    if "volcano" in t:
        return "Then the mountain started to shake."
    return "Then everything went sideways."


# Each spine is a complete, host-voiced high-stakes challenge story
# (~85-95 words): 0-2s number + premise hook -> instant stake -> rule ->
# twist/trade-off/countdown -> decisive twist winner ending.
STORY_SPINES: list[dict] = [
    {
        "id": "locked_room_last_out",
        "lines": [
            ("hook", "I locked 3 people in a room."),
            ("stake", "Last one out keeps {prize}."),
            ("rule", "24 hours. Touch a red door and you're out."),
            ("turn", "{turn}"),
            ("pressure", "The pro offered the rookie half to quit."),
            ("resolve", "The rookie shook his head and kept moving."),
            ("twist", "Then the lights cut out."),
            ("action", "One exit opened. 40 seconds left."),
            ("nearmiss", "The pro panicked and kicked the red door open."),
            ("reveal", "That broke the rule. He was out."),
            ("payoff", "The rookie waited, then walked through the last exit."),
            ("closing", "He kept {prize}. The pro watched from the room."),
        ],
    },
    {
        "id": "maze_fake_exit",
        "lines": [
            ("hook", "I locked 3 people in a maze."),
            ("stake", "Last one standing keeps {prize}."),
            ("rule", "24 hours. One key each."),
            ("turn", "{turn}"),
            ("pressure", "The pro offered the rookie half to quit."),
            ("resolve", "The rookie said no and kept his key."),
            ("twist", "10 minutes left. The walls started moving."),
            ("action", "The pro found an exit and ran through."),
            ("nearmiss", "It was a fake room. The door vanished."),
            ("reveal", "7 seconds left. One door remained."),
            ("payoff", "His key fit. He kept {prize}."),
            ("closing", "The pro was still yelling behind the wall."),
        ],
    },
    {
        "id": "vault_button_split",
        "lines": [
            ("hook", "I gave 3 people one rule."),
            ("stake", "Take {prize}, or leave with nothing."),
            ("rule", "I locked them in a vault for 24 hours."),
            ("turn", "{turn}"),
            ("pressure", "A button offered the first person half the prize to leave."),
            ("twist", "The pro pressed it at hour 20 and ran."),
            ("resolve", "The rookie stayed with the last player."),
            ("nearmiss", "3 minutes left. The vault started filling with sand."),
            ("action", "The rookie found a second button under the cash case."),
            ("reveal", "It opened every door at once."),
            ("payoff", "All 3 walked out and split {prize}."),
            ("closing", "The pro got half. The rookie shared the rest."),
        ],
    },
    {
        "id": "vault_key_switch",
        "lines": [
            ("hook", "I locked 3 people in a vault."),
            ("stake", "One key. Last out keeps {prize}."),
            ("rule", "Every hour, the key changes hands."),
            ("turn", "{turn}"),
            ("pressure", "The pro offered the rookie half for the key."),
            ("resolve", "The rookie passed it to the quiet player instead."),
            ("twist", "Then the timer started: 60 seconds left."),
            ("action", "The pro snatched the key and ran."),
            ("nearmiss", "The door opened, then shut him in a closet."),
            ("reveal", "The quiet player found another key under the lock."),
            ("payoff", "The rookie pulled him out with 2 seconds left."),
            ("closing", "They split the prize. The pro watched on camera."),
        ],
    },
]


def _fresh_spine_specs() -> list[dict]:
    """Load fresh story spines generated by fresh_topic.py (including from history)."""
    specs: list[dict] = []
    seen: set[str] = set()
    sources = [STORY_HISTORY_PATH.parent / "fresh_topic.json"]
    sources += sorted(STORY_HISTORY_PATH.parent.glob("*history*.json"))
    for p in sources:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        candidates = [data] if p.name == "fresh_topic.json" and isinstance(data, dict) else []
        if isinstance(data, dict):
            candidates += list(data.get("fresh_spines") or [])
        for item in candidates:
            if not isinstance(item, dict):
                continue
            sp = item.get("spine") if isinstance(item.get("spine"), dict) else item
            sid = str(sp.get("id") or "")
            lines = sp.get("lines") or item.get("lines")
            if not sid or sid in seen or not lines:
                continue
            norm_lines = []
            for ln in lines:
                if isinstance(ln, dict):
                    role, text = str(ln.get("role") or ""), str(ln.get("text") or "").strip()
                elif isinstance(ln, (list, tuple)) and len(ln) >= 2:
                    role, text = str(ln[0]), str(ln[1]).strip()
                else:
                    continue
                if role and text:
                    norm_lines.append((role, text))
            if norm_lines:
                seen.add(sid)
                specs.append({"id": sid, "lines": norm_lines})
    return specs


def all_spines() -> list[dict]:
    """Static spines + fresh Gemini/research spines, deduped by id."""
    out = list(STORY_SPINES)
    have = {s["id"] for s in out}
    for sp in _fresh_spine_specs():
        if sp["id"] not in have:
            out.append(sp)
            have.add(sp["id"])
    return out


def spawn_lines(spine: dict, episode: dict, strategy: dict) -> list[dict]:
    _clean, _day, prize, twist0 = _clean_title(episode, strategy)
    ctx = {
        "turn": _adapt_turn_line(twist0),
        "prize": prize,
        "rounds": len(episode.get("chapters") or []) or 7,
    }
    out = []
    for role, template in spine["lines"]:
        try:
            text = str(template).format(**ctx).strip()
        except (KeyError, ValueError, IndexError):
            text = str(template).strip()
        text = us_style.normalize_us_text(text)
        out.append({"role": role, "text": text})
    return out


def _split_text_words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9$][A-Za-z0-9$'’\-]*[.,!?;:]*", str(text))


def _spine_ids() -> list[str]:
    return [str(s.get("id")) for s in all_spines()]


def _bootstrap_history_from_latest_package() -> dict:
    """Seed history from the latest package so the next run does not repeat it."""
    hist = {"version": 1, "updated_at": None, "platforms": {}, "history": []}
    try:
        out = BASE / "output"
        manifest_path = None
        ptr = out / "packages" / "latest_run.json"
        if ptr.exists():
            data = json.loads(ptr.read_text(encoding="utf-8"))
            cand = Path(str(data.get("manifest") or ""))
            if cand.exists():
                manifest_path = cand
        if manifest_path is None:
            cands = sorted(
                (out / "packages").glob("*/manifest.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            manifest_path = cands[0] if cands else None
        if manifest_path is None:
            return hist
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        name_map = {"youtube_shorts": "youtube", "instagram": "instagram", "facebook": "facebook"}
        for pf, pkg in (manifest.get("platforms") or {}).items():
            plat = name_map.get(pf)
            if not plat:
                continue
            seen = []
            for asset in (pkg.get("assets") or []):
                sp = str(asset.get("story_spine") or "")
                if sp and sp in _spine_ids() and sp not in seen:
                    seen.append(sp)
            if seen:
                hist["platforms"][plat] = {
                    "recent_spines": seen[-max(1, len(STORY_SPINES) - 1):],
                    "last_spine": seen[-1],
                    "last_run_id": manifest.get("run_id"),
                    "updated_at": manifest.get("created_at"),
                    "seeded_from_package": str(manifest_path),
                }
    except Exception:
        pass
    return hist


def load_story_history(path: str | Path | None = None) -> dict:
    explicit = path is not None
    p = Path(path) if explicit else STORY_HISTORY_PATH
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        if not explicit:
            return _bootstrap_history_from_latest_package()
        return {"version": 1, "updated_at": None, "platforms": {}, "history": []}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("version", 1)
    if not isinstance(data.get("platforms"), dict):
        data["platforms"] = {}
    if not isinstance(data.get("history"), list):
        data["history"] = []
    return data


def save_story_history(history: dict, path: str | Path | None = None) -> None:
    p = Path(path) if path else STORY_HISTORY_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(history, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def select_fresh_story_spine(
    strategy: dict | None,
    episode: dict | None,
    platform: str = "youtube",
    history_path: str | Path | None = None,
    record_history: bool = True,
    run_id: str | None = None,
) -> tuple[dict, dict]:
    """Pick the next fresh challenge spine and optionally record it.

    Rotation starts at the deterministic day/cycle/platform anchor, then skips
    the last len(STORY_SPINES)-1 stories used for that platform. With 4 spines
    every run advances to a different story and the full set cycles in order.
    """
    strategy = strategy or {}
    episode = episode or {}
    active = strategy.get("active_episode") or {}
    day = int(episode.get("day") or active.get("day") or strategy.get("mission_day") or 1)
    cycle = int(strategy.get("cycle") or 0)
    pidx = {"youtube": 0, "instagram": 1, "facebook": 2, "test": 0, "review": 0}.get(platform, 0)
    n = len(STORY_SPINES)
    base_idx = (day + cycle + pidx) % n
    p = Path(history_path) if history_path else STORY_HISTORY_PATH
    fresh_path = STORY_HISTORY_PATH.parent / "fresh_topic.json"

    def _refresh_pool() -> tuple[list[dict], list[str], dict, set[str], str]:
        hist = load_story_history(history_path)
        spines = all_spines()
        ids = [str(s.get("id")) for s in spines]
        info = (hist.get("platforms") or {}).get(platform) or {}
        recent = [str(s) for s in (info.get("recent_spines") or []) if str(s) in ids]
        keep_recent = max(1, len(ids) - 1)
        recent = recent[-keep_recent:]
        # Strictly exclude EVERY spine ever used in this history (not just the last n-1)
        # across all platforms, so a repeat can never be selected silently.
        used_spines = set(recent)
        for s in (info.get("recent_spines") or []):
            used_spines.add(str(s))
        if info.get("last_spine"):
            used_spines.add(str(info["last_spine"]))
        for rec in (hist.get("history") or []):
            if isinstance(rec, dict) and rec.get("spine"):
                used_spines.add(str(rec["spine"]))
        # Prefer the freshly researched topic spine for this run when present.
        prefer_id = ""
        try:
            prefer_id = str(json.loads(fresh_path.read_text(encoding="utf-8")).get("spine", {}).get("id") or "")
        except Exception:
            pass
        return spines, ids, hist, used_spines, prefer_id

    spines, ids, hist, used_spines, prefer_id = _refresh_pool()
    n = len(ids)
    base_idx = base_idx % n
    recent = [str(s) for s in ((hist.get("platforms") or {}).get(platform) or {}).get("recent_spines") or [] if str(s) in ids]
    keep_recent = max(1, n - 1)
    recent = recent[-keep_recent:]
    order = [(base_idx + i) % n for i in range(n)]
    chosen_idx = ids.index(prefer_id) if prefer_id in ids and prefer_id not in used_spines else next(
        (i for i in order if ids[i] not in used_spines), None)

    # Out of unused spines while Gemini is configured? Research a brand-new
    # unique topic/spine right now instead of failing the current package run.
    if chosen_idx is None and (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        print(f"[shorts_story] no unused spine left; auto-researching via scripts/fresh_topic.py", flush=True)
        try:
            cmd = [
                sys.executable, str(Path(__file__).with_name("fresh_topic.py")),
                "--kind", "shorts",
                "--run-id", run_id or f"auto_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}",
            ]
            if os.environ.get("DRY_RUN", "").strip().lower() == "true":
                cmd.append("--no-history")
            proc = subprocess.run(
                cmd, cwd=str(STORY_HISTORY_PATH.parent), check=False,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180,
            )
            if proc.stdout:
                for line in proc.stdout.strip().splitlines()[-8:]:
                    print(f"[shorts_story] {line[:300]}", flush=True)
            ok = proc.returncode == 0
        except subprocess.TimeoutExpired:
            print("[shorts_story] auto fresh_topic.py timed out after 180s", flush=True)
            ok = False
        except Exception as exc:
            print(f"[shorts_story] auto fresh_topic.py error: {exc}", flush=True)
            ok = False
        if ok:
            spines, ids, hist, used_spines, prefer_id = _refresh_pool()
            n = len(ids)
            base_idx = base_idx % n
            keep_recent = max(1, n - 1)
            recent = [str(s) for s in ((hist.get("platforms") or {}).get(platform) or {}).get("recent_spines") or [] if str(s) in ids]
            recent = recent[-keep_recent:]
            order = [(base_idx + i) % n for i in range(n)]
            chosen_idx = ids.index(prefer_id) if prefer_id in ids and prefer_id not in used_spines else next(
                (i for i in order if ids[i] not in used_spines), None)

    if chosen_idx is None:
        raise StoryPolicyError(
            "NO UNUSED STORY SPINE AVAILABLE — refusing to repeat a previously published story. "
            "Run scripts/fresh_topic.py with GEMINI_API_KEY to research a unique new topic."
        )
    spine = spines[chosen_idx]
    meta = {
        "platform": platform,
        "day": day,
        "cycle": cycle,
        "base_index": base_idx,
        "selected_index": chosen_idx,
        "recent_before": recent,
        "recorded": bool(record_history),
    }
    if record_history:
        stamp = dt.datetime.now().isoformat(timespec="seconds")
        platforms = hist.setdefault("platforms", {})
        cur = platforms.setdefault(platform, {})
        updated_recent = [str(s) for s in (cur.get("recent_spines") or []) if str(s) in ids]
        if spine["id"] not in updated_recent:
            updated_recent.append(spine["id"])
        cur["recent_spines"] = updated_recent[-keep_recent:]
        cur["last_spine"] = spine["id"]
        cur["last_run_id"] = run_id
        cur["last_day"] = day
        cur["last_cycle"] = cycle
        cur["updated_at"] = stamp
        hist["updated_at"] = stamp
        runs = hist.setdefault("history", [])
        runs.append({
            "at": stamp,
            "run_id": run_id,
            "platform": platform,
            "day": day,
            "cycle": cycle,
            "spine": spine["id"],
            "base_index": base_idx,
            "selected_index": chosen_idx,
            "recent_before": recent,
        })
        hist["history"] = runs[-200:]
        try:
            save_story_history(hist, p)
        except Exception:
            pass
    return spine, meta


def generate_emotional_story(
    strategy: dict | None,
    episode: dict | None,
    platform: str = "youtube",
    config: dict | None = None,
    target_duration: float | None = None,
    history_path: str | Path | None = None,
    record_history: bool = True,
    run_id: str | None = None,
) -> dict:
    cfg = config or load_style_config()
    strategy = strategy or {}
    episode = episode or {}
    active = strategy.get("active_episode") or {}
    clean_title, day, prize, twist0 = _clean_title(episode, strategy)
    spine, selection = select_fresh_story_spine(
        strategy,
        episode,
        platform=platform,
        history_path=history_path,
        record_history=record_history,
        run_id=run_id,
    )
    lines = spawn_lines(spine, episode, strategy)
    story_cfg = cfg["story"]
    target = float(target_duration or story_cfg.get("target_duration_sec") or 35.0)

    for idx, line in enumerate(lines):
        line["text"] = us_style.assert_us_copy(line["text"], where=f"story line {idx + 1} ({line['role']})")
        line["index"] = idx
        line["pause_before"] = "dramatic" if line["role"] in (story_cfg.get("dramatic_before_roles") or []) else "normal"
        line["words"] = _split_text_words(line["text"])
        assert_text_policy(line["text"], cfg, where=f"story line {idx + 1} ({line['role']})")

    if not lines or lines[0]["role"] != "hook":
        raise StoryPolicyError("story must start with a hook line")
    if len(lines[0]["words"]) > 14:
        raise StoryPolicyError("hook is too long (must feel human and immediate, <=14 words)")

    hook = lines[0]["text"]
    ending = lines[-1]["text"]
    if story_cfg.get("hook_requires_number", True) and not re.search(r"\d", hook):
        raise StoryPolicyError(
            f"challenge hook must include a concrete number (got {hook!r})"
        )
    cadence = story_cfg.get("open_loop_every_sec") or [8.0, 10.0]
    story = {
        "version": 1,
        "generator": "scripts/shorts_story.py",
        "tone": story_cfg.get("tone") or "high_stakes_challenge",
        "style_config": str(CONFIG_PATH.relative_to(BASE)),
        "style_version": cfg.get("version"),
        "platform": platform,
        "spine": spine["id"],
        "day": day,
        "title": clean_title,
        "prize": prize,
        "twist": twist0,
        "target_duration_sec": target,
        "min_duration_sec": float(story_cfg.get("min_duration_sec") or 30.0),
        "max_duration_sec": float(story_cfg.get("max_duration_sec") or 58.0),
        "hook": hook,
        "ending": ending,
        "hook_window_sec": story_cfg.get("hook_window_sec") or [0.0, 2.0],
        "open_loop_every_sec": cadence,
        "voice": story_cfg.get("voice"),
        "rate": story_cfg.get("rate") or "+0%",
        "speed": float((cfg.get("pacing") or {}).get("speed") or 1.0),
        "lines": lines,
        "word_count": sum(len(l["words"]) for l in lines),
        "banned_cliches_checked": True,
        "banned_cliches": list(story_cfg.get("banned_cliches") or []),
        "open_loops": [
            {"at_sec": float(cadence[0]), "beat": "rule change / first twist",
             "payoff": "final challenge twist"},
            {"at_sec": float(cadence[0]) + float(cadence[1]), "beat": "countdown / tough trade-off",
             "payoff": "decisive winner"},
        ],
    }
    full_text = " ".join(l["text"] for l in lines)
    assert_text_policy(full_text, cfg, where="full story script")
    story["script_text"] = full_text
    return story


def human_hooks(
    strategy: dict | None = None,
    episode: dict | None = None,
    config: dict | None = None,
    limit: int = 6,
) -> list[str]:
    """Return fresh human hook lines from the story spines (cliché-filtered)."""
    cfg = config or load_style_config()
    strategy = strategy or {}
    episode = episode or {}
    hooks: list[str] = []
    # 0-2s challenge premise hooks first, then the instant-stake line.
    for role in ("hook", "stake"):
        for spine in all_spines():
            lines = spawn_lines(spine, episode, strategy)
            for line in lines:
                if line["role"] != role:
                    continue
                txt = line["text"]
                if not find_banned_cliches(txt, cfg) and txt not in hooks:
                    hooks.append(txt)
    return filter_policy_texts(hooks, cfg)[:limit]


def _norm_word(w: str) -> str:
    return re.sub(r"[^a-z0-9$']+", "", str(w).lower().replace("’", "'"))


def pick_highlight(words: list[str], config: dict | None = None) -> str:
    cfg = config or load_style_config()
    power = set(_norm_word(w) for w in ((cfg.get("story") or {}).get("power_words") or []))
    normed = [(_norm_word(w), w) for w in words]
    for nw, original in normed:
        if nw in power:
            return original
    candidates = [(len(nw), i, original) for i, (nw, original) in enumerate(normed)
                  if nw and nw not in STOPWORDS]
    if candidates:
        candidates.sort(reverse=True)
        return candidates[0][2]
    return words[0] if words else ""


def caption_chunks_for_line(
    boundary_words: list[dict],
    config: dict | None = None,
    chunk_gap_sec: float = 0.02,
) -> list[dict]:
    """Group edge-tts WordBoundary words into 1-3 word caption cards with highlight."""
    cfg = config or load_style_config()
    cap = cfg.get("captions") or {}
    max_words = max(1, min(3, int(cap.get("max_words") or 3)))
    max_chars = max(8, int(cap.get("max_chars") or 20))
    words = [w for w in (boundary_words or []) if str(w.get("text") or "").strip()]
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    cur_chars = 0
    for w in words:
        token = str(w["text"]).strip()
        add = len(token) + (1 if cur else 0)
        if cur and (len(cur) >= max_words or cur_chars + add > max_chars):
            chunks.append(cur)
            cur = []
            cur_chars = 0
        cur.append(w)
        cur_chars += len(token) + (1 if len(cur) > 1 else 0)
    if cur:
        chunks.append(cur)

    out = []
    for i, ch in enumerate(chunks):
        tokens = [str(w["text"]).strip() for w in ch]
        hl = pick_highlight(tokens, cfg)
        start = float(ch[0].get("start", 0.0))
        if i + 1 < len(chunks):
            end = float(chunks[i + 1][0].get("start", start + 0.4)) - chunk_gap_sec
        else:
            end = float(ch[-1].get("end", start + 0.4)) + 0.16
        if end <= start + 0.08:
            end = start + 0.16
        out.append({
            "text": " ".join(tokens),
            "words": tokens,
            "highlight": hl,
            "start": round(start, 4),
            "end": round(end, 4),
        })
    return out


def validate_story_script(story: dict, config: dict | None = None) -> dict:
    cfg = config or load_style_config()
    story_cfg = cfg.get("story") or {}
    text = " ".join(l.get("text", "") for l in (story.get("lines") or []))
    assert_text_policy(text, cfg, where="story script")
    if story_cfg.get("hook_requires_number", True) and not re.search(r"\d", str(story.get("hook") or "")):
        raise StoryPolicyError("challenge hook must include a concrete number")
    speed = float((cfg.get("pacing") or {}).get("speed") or 1.0)
    if abs(speed - 1.0) > 1e-6:
        raise StoryPolicyError(f"pacing.speed must be 1.0, got {speed}")
    return {
        "ok": True,
        "tone": story.get("tone") or story_cfg.get("tone") or "high_stakes_challenge",
        "words": len(text.split()),
        "hook_has_number": bool(re.search(r"\d", str(story.get("hook") or ""))),
        "banned_cliches_checked": True,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="High-stakes challenge Shorts story/hook generator (reads config/shorts_style.json)")
    ap.add_argument("--platform", default="youtube", choices=["youtube", "instagram", "facebook", "test", "review"])
    ap.add_argument("--strategy", default=str(BASE / "output" / "strategy.json"))
    ap.add_argument("--episode", default=str(BASE / "output" / "episode.json"))
    ap.add_argument("--json", action="store_true", help="print full JSON story")
    args = ap.parse_args()
    try:
        strategy = json.loads(Path(args.strategy).read_text(encoding="utf-8"))
    except Exception:
        strategy = {}
    try:
        episode = json.loads(Path(args.episode).read_text(encoding="utf-8"))
    except Exception:
        episode = {}
    cfg = load_style_config()
    story = generate_emotional_story(strategy, episode, platform=args.platform, config=cfg)
    validate_story_script(story, cfg)
    if args.json:
        print(json.dumps(story, indent=2, ensure_ascii=False))
    else:
        print(f"tone: {story['tone']} | spine: {story['spine']} | day {story['day']} | "
              f"{story['word_count']} words | target {story['target_duration_sec']}s")
        for l in story["lines"]:
            print(f"  {l['index']:02d} [{l['role']:8s}] {l['text']}")
        print("policy: concrete-number hook + banned clichés checked -> OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
