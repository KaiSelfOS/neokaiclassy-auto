#!/usr/bin/env python3
"""Dynamic multi-act episode builder for the MrBeast-style cartoon series.

Builds a full 20-40+ minute episode script as a flat beat list that alternates
3.0s canvas beats (lemo-opuscar film) and 2.0s Remotion cards. The episode is
split into 4-5 minute chapters so render_cartoon.py can render, encode and
clean up one low-RAM chapter chunk at a time.

Each chapter follows the full MrBeast formula: cold open -> stakes -> multiple
escalating rounds -> scoreboard / cash counter cards -> plot twist -> cliffhanger
(and a final CTA chapter).
"""
from __future__ import annotations

import math
import random

CANVAS_DUR = 3.0
CARD_DUR = 2.0

# ── chapter archetypes ──────────────────────────────────────────────────────
TEMPLATES = [
    {
        "title": "The Stadium Trap",
        "place": "mega stadium",
        "gadget": "shock buzzer",
        "hero": "The Rookie",
        "rival": "The Pro Athlete",
        "prop_word": "shiny briefcase",
        "twist": "THE FLOOR IS GLUE!",
        "warn": "FLOOR IS GLUE!",
        "scenes": ["stadium", "arena", "track", "ring"],
        "palette": "gold",
    },
    {
        "title": "The Cash Maze",
        "place": "cash maze",
        "gadget": "wall swiper",
        "hero": "The Underdog",
        "rival": "The Maze King",
        "prop_word": "countdown timer",
        "twist": "THE MAZE WALLS ARE MOVING!",
        "warn": "WALLS ARE MOVING!",
        "scenes": ["maze", "arena", "vault", "timer"],
        "palette": "green",
    },
    {
        "title": "Laser Vault Heist",
        "place": "laser vault",
        "gadget": "laser grid",
        "hero": "The Newbie",
        "rival": "The Vault Legend",
        "prop_word": "golden key card",
        "twist": "THE LASERS ARE FAKE, THE VAULT IS A TRAP!",
        "warn": "VAULT IS A TRAP!",
        "scenes": ["vault", "lasers", "arena", "vault"],
        "palette": "neon",
    },
    {
        "title": "Balance Beam Rescue",
        "place": "sky arena",
        "gadget": "tilt beam",
        "hero": "The Rookie",
        "rival": "The Balance Master",
        "prop_word": "rescue rope",
        "twist": "THE BEAM DROPS ONE HAND AT A TIME!",
        "warn": "BEAM IS TILTING!",
        "scenes": ["balance", "arena", "ring", "dome"],
        "palette": "cyan",
    },
    {
        "title": "Mega Hoop Laser Shot",
        "place": "hoop dome",
        "gadget": "shrinking hoop",
        "hero": "The Underdog",
        "rival": "The Hoop Sniper",
        "prop_word": "glowing basketball",
        "twist": "THE HOOP SHRINKS EVERY SHOT!",
        "warn": "HOOP IS SHRINKING!",
        "scenes": ["hoops", "lasers", "stadium", "dome"],
        "palette": "gold",
    },
    {
        "title": "Zero-G Sprint Relay",
        "place": "rocket track",
        "gadget": "gravity switch",
        "hero": "The Newbie",
        "rival": "The Speed Demon",
        "prop_word": "relay baton",
        "twist": "THE TRACK IS TILTING SIDEWAYS!",
        "warn": "TRACK IS TILTING!",
        "scenes": ["track", "stadium", "arena", "neon"],
        "palette": "blue",
    },
    {
        "title": "The Fake Bell Ring",
        "place": "climbing wall",
        "gadget": "golden bell",
        "hero": "The Rookie",
        "rival": "The Bell Champion",
        "prop_word": "giant mallet",
        "twist": "THE BELL IS FAKE!",
        "warn": "BELL IS FAKE!",
        "scenes": ["ring", "balance", "dome", "stadium"],
        "palette": "red",
    },
    {
        "title": "Briefcase Timer Bomb",
        "place": "vault chamber",
        "gadget": "briefcase timer",
        "hero": "The Underdog",
        "rival": "The Timer Pro",
        "prop_word": "golden stopwatch",
        "twist": "THE BRIEFCASES SWAP PLACES!",
        "warn": "CASES ARE SWAPPING!",
        "scenes": ["timer", "vault", "lasers", "dome"],
        "palette": "yellow",
    },
    {
        "title": "Glass Dome Escape",
        "place": "glass dome",
        "gadget": "dome lock",
        "hero": "The Newbie",
        "rival": "The Escape Artist",
        "prop_word": "laser cutter",
        "twist": "THE DOME FLOODS WITH CASH!",
        "warn": "DOME IS FLOODING!",
        "scenes": ["dome", "vault", "arena", "mountain"],
        "palette": "blue",
    },
    {
        "title": "Cash Mountain Finale",
        "place": "cash mountain",
        "gadget": "money volcano",
        "hero": "The Rookie",
        "rival": "The Final Boss",
        "prop_word": "golden briefcase",
        "twist": "THE CASH MOUNTAIN IS A VOLCANO!",
        "warn": "CASH VOLCANO!",
        "scenes": ["mountain", "vault", "stadium", "maze"],
        "palette": "gold",
    },
]

PRIZE_LADDER = [
    "$100,000", "$250,000", "$500,000", "$1,000,000", "$1,000,000",
    "$2,000,000", "$2,000,000", "$5,000,000", "$5,000,000", "$10,000,000",
]


def canvas_beat(visual, scene, palette, callout, sub, narration,
                host_expr="hype", host_prop="briefcase", sfx=None):
    b = {
        "kind": "canvas",
        "narration": narration,
        "visual": visual,
        "scene": scene,
        "palette": palette,
        "callout": callout,
        "sub": sub,
        "host_expr": host_expr,
        "host_prop": host_prop,
    }
    if sfx:
        b["sfx"] = sfx
    return b


def card_beat(ctype, title, sub, kicker, tag, narration, sfx=None):
    b = {
        "kind": "card",
        "narration": narration,
        "card": {"type": ctype, "title": title, "sub": sub, "kicker": kicker, "tag": tag},
    }
    if sfx:
        b["sfx"] = sfx
    return b


def _template_for(chapter_no: int, chapter_count: int | None = None):
    """Pick a chapter archetype. The last chapter always lands on Cash Mountain Finale."""
    last_idx = len(TEMPLATES) - 1
    if chapter_count and chapter_no == chapter_count and chapter_no > 1:
        tpl = dict(TEMPLATES[last_idx])
        if chapter_no > len(TEMPLATES):
            over = chapter_no - len(TEMPLATES)
            tpl["title"] = f"{tpl['title']} Overtime {over}"
            tpl["twist"] = f"OVERTIME RULE: {tpl['twist']}"
            tpl["warn"] = "OVERTIME TWIST!"
        return tpl
    idx = (chapter_no - 1) % last_idx
    tpl = dict(TEMPLATES[idx])
    if chapter_no > last_idx:
        cycle = (chapter_no - 1) // last_idx + 1
        tpl["title"] = f"{tpl['title']} Round {cycle}"
        tpl["twist"] = f"ROUND {cycle} RULE: {tpl['twist']}"
    return tpl


def _prize_for(chapter_no: int, chapter_count: int) -> str:
    idx = min(len(PRIZE_LADDER) - 1, max(0, round((chapter_no - 1) / max(1, chapter_count - 1) * (len(PRIZE_LADDER) - 1))))
    return PRIZE_LADDER[idx]


def build_chapter_canvas(tpl, chapter_no, day, n_canvas, prize, state, next_title):
    """Return (canvas_beats, meta) with exactly n_canvas canvas beats."""
    rnd = random.Random(day * 1000 + chapter_no * 37)
    hero, rival = tpl["hero"], tpl["rival"]
    hero_u, rival_u = hero.upper(), rival.upper()
    place, gadget = tpl["place"], tpl["gadget"]
    visual_cycle = ["miniature", "neon", "comic"]
    scenes = tpl["scenes"]
    palettes = [tpl["palette"], "gold", "neon", "red", "cyan", "blue", "green", "yellow"]

    out = []
    snaps = []

    def add(vis, scene, pal, co, sub, nar, expr, prop, sfx=None):
        out.append(canvas_beat(vis, scene, pal, co, sub, nar, expr, prop, sfx))
        snaps.append((state["h"], state["p"]))

    def cycle_at(i):
        vis = visual_cycle[i % 3]
        scene = scenes[(i // 2 + chapter_no) % len(scenes)]
        pal = palettes[(i + chapter_no) % len(palettes)]
        return vis, scene, pal

    # ── intro (first 6 beats) ───────────────────────────────────────────────
    intro = [
        (f"WELCOME TO DAY {day}!", tpl["title"].upper(),
         f"Welcome back to Day {day}! Today {hero} faces {rival} for {prize}!", "hype", "mic"),
        (tpl["title"].upper(), f"{prize} ON THE LINE",
         f"This is {tpl['title']}! Every round gets faster and every trap gets meaner.", "grin", "briefcase"),
        ("BEAT THE PRO!", f"WIN {prize}",
         f"Beat {rival} in the {place}, and {prize} goes straight to {hero}!", "serious", "cash"),
        (f"{hero_u} VS {rival_u}", "ROOKIE VS LEGEND",
         f"{rival} is a legend. {hero} is an absolute rookie. That is the whole problem.", "smirk", "mic"),
        ("HOST CAM", tpl["prop_word"].upper(),
         f"I am hosting with a {tpl['prop_word']}, and yes, I am terrified.", "shock", "timer"),
        ("ROUND 1", "LET'S GO!",
         "Round one starts right now. Let's see who cracks first!", "hype", "briefcase"),
    ]
    for i, (co, sub, nar, expr, prop) in enumerate(intro[: n_canvas]):
        vis, scene, pal = cycle_at(i)
        add(vis, scene, pal, co, sub, nar, expr, prop)

    twist_idx = None
    round_no = 1
    counters = {"setup": 0, "action": 0, "react": 0, "host": 0, "fill": 0}
    rnd.shuffle(scenes)
    closing_reserve = min(6, max(2, n_canvas // 8))

    setup_lines = [
        lambda rn: f"Round {rn}! {hero} has ten seconds to cross the {place} and hit the {gadget}.",
        lambda rn: f"Here is the rule for round {rn}. One mistake and you restart from zero!",
        lambda rn: f"{rival} gets a head start in round {rn}. {hero} gets pure hope. Go!",
        lambda rn: f"Round {rn} is live! The {gadget} is buzzing and {prize} is on the line!",
        lambda rn: f"Round {rn} is simple. Do not touch the {gadget}. Wait, that's impossible!",
        lambda rn: f"{hero} is shaking before round {rn}. {rival} is smiling. That never ends well!",
        lambda rn: f"New rule for round {rn}! The floor is now officially a suggestion!",
        lambda rn: f"Everybody quiet! {hero} is about to attempt the round {rn} {place} special!",
    ]
    action_lines = [
        f"{hero} takes off across the {place}, and the crowd goes wild!",
        f"{rival} moves first and makes it look way too easy!",
        f"Wait! {rival} just triggered the {gadget} on purpose!",
        f"{hero} slips, spins, and grabs the edge of the {place} by one hand!",
        f"No way! {hero} dodges the {gadget} at the very last second!",
        f"{rival} is flying across the {place}! Somebody stop him!",
        f"{hero} climbs, jumps, and flips straight over the {gadget}!",
        f"The {gadget} is spinning out of control! Duck, {hero}, duck!",
        f"{hero} goes for the shortcut, and the whole {place} starts shaking!",
        f"{rival} just did a triple backflip off the {gadget}! What is happening?!",
    ]
    react_lines = [
        f"The crowd is chanting {hero}! The whole arena is shaking!",
        f"{rival} is not even breathing hard. This is a problem!",
        f"That was insane! Did everybody just see the {gadget} disappear?!",
        f"{hero} is screaming for help, and honestly I would be too!",
        f"The scoreboard is flickering! Somebody check the score!",
        f"Ten cameras just broke from that landing! Unbelievable!",
        f"{hero} is laughing? Why is {hero} laughing?!",
        f"{rival} just pointed at the camera! That felt personal!",
    ]
    host_lines = [
        f"I am literally holding {prize} right now, and my hands are sweating!",
        "Ten million people are watching this. Do NOT mess this up!",
        f"That is the craziest thing I have ever seen in the {place}!",
        f"If {hero} pulls this off, we are all getting paid!",
        "I cannot look. Wait, yes I can. I'm the host!",
        f"I just put my own lunch money in the {gadget}! Please work!",
        f"Chat, am I seeing this right? {hero} is actually doing it!",
        "I need a break, but we are not even halfway done!",
    ]
    twist_lines = [
        (f"WAIT A SECOND! PLOT TWIST! {tpl['twist']}", "PLOT TWIST!", "IT'S FAKE?!", "shock", "timer"),
        (f"The {gadget} just went completely haywire! Everything is flashing red!", "OH NO!", "HAYWIRE!", "shock", "cash"),
        (f"{rival} knew about this the whole time! {hero} has been played!", "NO WAY!", "IT WAS A TRAP", "shock", "briefcase"),
        ("Hold on! The scoreboard just changed! We are NOT done yet!", "WAIT WHAT?!", "SCORE CHANGED", "shock", "mic"),
    ]
    closing_lines = [
        (f"We are running out of time in the {place}!", "TIME'S ALMOST UP!", f"SCORE {state['h']}-{state['p']}", "shock", "timer"),
        (f"The score is {state['h']} to {state['p']}, and nobody knows what happens next!", f"{state['h']} TO {state['p']}", "THIS IS CLOSE", "serious", "mic"),
        (f"{tpl['twist']} changes EVERYTHING for {hero}!", "EVERYTHING!", "GAME CHANGER", "shock", "briefcase"),
        (f"Next chapter: {next_title}! Do NOT miss what happens next!", "NEXT CHAPTER", next_title.upper(), "hype", "briefcase"),
        (f"Subscribe and tag MrBeast so he sees {hero} beat {rival}!", "TAG @MRBEAST", "SUBSCRIBE", "grin", "mic"),
        ("The final round is about to start. I am not ready!", "FINAL ROUND", "HERE WE GO", "hype", "cash"),
    ]

    # ── main rounds loop ────────────────────────────────────────────────────
    def can_add(n):
        return len(out) + n <= n_canvas - closing_reserve

    twist_done = False
    while can_add(5):
        # insert the mid-chapter plot twist around the 5th round
        if round_no >= 5 and not twist_done and can_add(4):
            for j, (nar, co, sub, expr, prop) in enumerate(twist_lines):
                idx = len(out)
                vis, scene, pal = cycle_at(idx)
                add(vis, scene, pal, co, sub, nar, expr, prop, sfx="sparkle" if j == 0 else None)
                if twist_idx is None:
                    twist_idx = idx
            twist_done = True
            continue

        host_win = ((round_no + chapter_no) % 2 == 0) or round_no >= 11
        if host_win:
            state["h"] += 1
        else:
            state["p"] += 1
        h, p = state["h"], state["p"]

        # 1. setup
        idx = len(out)
        vis, scene, pal = cycle_at(idx)
        add(vis, scene, pal, f"ROUND {round_no}", f"{hero_u} VS {rival_u}",
            setup_lines[counters["setup"] % len(setup_lines)](round_no), "serious", "timer")
        counters["setup"] += 1
        # 2. action
        idx = len(out)
        vis, scene, pal = cycle_at(idx)
        add(vis, scene, pal, rnd.choice(["GO GO GO!", "HERE WE GO!", "WAIT FOR IT!", "OH NO!"]),
            gadget.upper(), action_lines[counters["action"] % len(action_lines)], "hype", "mic")
        counters["action"] += 1
        # 3. contestant reaction
        idx = len(out)
        vis, scene, pal = cycle_at(idx)
        add(vis, scene, pal, rnd.choice(["WHAT?!", "NO WAY!", "WHOA!", "INSANE!"]),
            f"{h}-{p}", react_lines[counters["react"] % len(react_lines)], "shock", "cash")
        counters["react"] += 1
        # 4. host reaction
        idx = len(out)
        vis, scene, pal = cycle_at(idx)
        add(vis, scene, pal, "HOST REACTS", f"{prize} ON THE LINE",
            host_lines[counters["host"] % len(host_lines)], "grin", "briefcase")
        counters["host"] += 1
        # 5. result / point
        idx = len(out)
        vis, scene, pal = cycle_at(idx)
        if host_win:
            add(vis, scene, pal, f"+1 {hero_u}!", f"SCORE {h}-{p}",
                f"YES! {hero} steals round {round_no}! The score jumps to {h} to {p}!", "hype", "cash",
                sfx="sparkle" if round_no % 3 == 1 else None)
        else:
            add(vis, scene, pal, f"+1 {rival_u}!", f"SCORE {h}-{p}",
                f"{rival} takes round {round_no}! That score is now {h} to {p}!", "smirk", "briefcase")
        round_no += 1

    # If the chapter was too short to reach round 5, force a twist beat now
    if twist_idx is None and len(out) + closing_reserve < n_canvas:
        nar, co, sub, expr, prop = twist_lines[0]
        idx = len(out)
        vis, scene, pal = cycle_at(idx)
        add(vis, scene, pal, co, sub, nar, expr, prop, sfx="sparkle")
        twist_idx = idx

    # fill any remaining room before the closing cliffhanger with twisty filler
    filler_lines = [
        f"Twist after twist! The {gadget} is doing things I did not know physics allowed.",
        f"{hero} is still standing, and {rival} is starting to sweat!",
        f"The crowd cannot believe it! Neither can I, and I am holding the {tpl['prop_word']}!",
        f"Wait, is the {place} getting bigger? Somebody check the walls!",
        f"{hero} just found a secret lever behind the {gadget}!",
        f"{rival} is calling for a rematch, but the rules say NO TAKEBACKS!",
        f"That landing was so loud my headphones fell off!",
        f"If you blink in the {place}, you miss a whole miracle!",
    ]
    while len(out) < n_canvas - closing_reserve:
        idx = len(out)
        vis, scene, pal = cycle_at(idx)
        add(vis, scene, pal, rnd.choice(["HOLD ON!", "WAIT WHAT?!", "OH MY!", "NO WAY!"]),
            f"SCORE {state['h']}-{state['p']}", filler_lines[counters["fill"] % len(filler_lines)],
            "shock" if counters["fill"] % 2 == 0 else "hype",
            ["briefcase", "timer", "cash", "mic", "none"][counters["fill"] % 5])
        counters["fill"] += 1

    # closing cliffhanger lines
    for k, (nar, co, sub, expr, prop) in enumerate(closing_lines[:closing_reserve]):
        idx = len(out)
        vis, scene, pal = cycle_at(idx)
        add(vis, scene, pal, co, sub, nar, expr, prop, sfx="sparkle" if k == 3 else None)
    while len(out) < n_canvas:
        idx = len(out)
        vis, scene, pal = cycle_at(idx)
        add(vis, scene, pal, "DON'T BLINK!", "NEXT UP", "Wait for it! This episode is just getting started!",
            "hype", "briefcase")

    if twist_idx is None:
        twist_idx = max(1, n_canvas // 2)
    mid_pos = max(0, min(len(snaps) - 1, len(out) // 2))
    mid_h, mid_p = snaps[mid_pos] if snaps else (0, 0)
    meta = {"twist_local": twist_idx, "score_h": state["h"], "score_p": state["p"],
            "mid_h": mid_h, "mid_p": mid_p, "rounds": round_no}
    return out[:n_canvas], meta


def build_episode(day: int, target_minutes: float = 30.0, tag: str | None = None):
    """Build full episode. Returns {'scenes': [...], 'episode': {...}}."""
    target_sec = max(30.0, float(target_minutes) * 60.0)
    n_chapters = max(1, int(round(target_sec / 252.0)))
    ch_target = target_sec / n_chapters
    n_canvas = max(20, int(round((ch_target - 6.0) / CANVAS_DUR)))
    day_tag = tag or f"DAY {day}"

    scenes = []
    chapters = []
    state = {"h": 0, "p": 0}
    t = 0.0
    next_id = 0

    for ci in range(1, n_chapters + 1):
        tpl = _template_for(ci, n_chapters)
        prize = _prize_for(ci, n_chapters)
        next_tpl = _template_for(ci + 1, n_chapters) if ci < n_chapters else None
        next_title = next_tpl["title"] if next_tpl else f"Day {day + 1} Teaser"
        canvas_list, meta = build_chapter_canvas(
            tpl, ci, day, n_canvas, prize, state, next_title
        )

        ch_scenes = []

        # 1. opening card: cash counter for the chapter stake
        ch_scenes.append(card_beat(
            "cash-counter", prize, "BEAT THE PRO TO WIN IT", f"CHAPTER {ci}", day_tag,
            f"{prize} on the line!",
        ))

        # insert scoreboard at the midpoint of the chapter
        mid_at = max(1, len(canvas_list) // 2)
        mid_h, mid_p = meta["mid_h"], meta["mid_p"]
        scoreboard_card = card_beat(
            "scoreboard", f"{mid_h} - {mid_p}",
            "HOST SQUAD|THE PRO", f"ROUND {meta['rounds']} SCORE", day_tag,
            f"Score check! {mid_h} to {mid_p}!",
        )

        for i, b in enumerate(canvas_list):
            if i == mid_at:
                ch_scenes.append(scoreboard_card)
            ch_scenes.append(b)

        # 3. chapter-ending card: twist warning, or CTA on the final chapter
        if ci < n_chapters:
            ch_scenes.append(card_beat(
                "warning", tpl["warn"], f"NEXT: {next_title.upper()}", f"END OF CHAPTER {ci}", day_tag,
                f"Warning! {tpl['warn']}",
            ))
        else:
            ch_scenes.append(card_beat(
                "cta", "TAG @MRBEAST!", f"DAY {day + 1} DROPS TOMORROW", "SUBSCRIBE FOR MORE", day_tag,
                f"Tag MrBeast! Day {day + 1} soon!",
            ))

        # assign IDs and timing
        ch_start_beat = next_id
        ch_start_t = t
        twist_id = None
        for local_i, b in enumerate(ch_scenes):
            b["id"] = next_id
            dur = CARD_DUR if b["kind"] == "card" else CANVAS_DUR
            if b["kind"] == "canvas" and local_i > 0 and twist_id is None and b.get("callout") == "PLOT TWIST!":
                twist_id = next_id
            # match twist local index (local_i includes the opening card)
            b["start"] = round(t, 6)
            b["end"] = round(t + dur, 6)
            t += dur
            scenes.append(b)
            next_id += 1
        if twist_id is None:
            # locate by local twist index from canvas meta
            twist_id = ch_scenes[min(len(ch_scenes) - 1, meta["twist_local"] + 1)]["id"]
        ch_end_t = t
        chapters.append({
            "index": ci,
            "title": tpl["title"],
            "stake": prize,
            "start": round(ch_start_t, 6),
            "end": round(ch_end_t, 6),
            "duration": round(ch_end_t - ch_start_t, 6),
            "start_beat": ch_start_beat,
            "end_beat": next_id,
            "twist_beat": twist_id,
            "rounds": meta["rounds"],
            "score_h": meta["score_h"],
            "score_p": meta["score_p"],
            "twist": tpl["twist"],
        })

    total_dur = round(t, 6)
    final_prize = _prize_for(n_chapters, n_chapters)
    # clean up beat 'start'/'end' keys from scenes? render_cartoon recomputes timing itself.
    for b in scenes:
        b.pop("start", None)
        b.pop("end", None)

    def mmss(sec: float) -> str:
        sec_i = int(round(sec))
        h, rem = divmod(sec_i, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

    youtube_chapters = [f"0:00 {chapters[0]['title']} - {chapters[0]['stake']} on the line!"]
    for ch in chapters[1:]:
        youtube_chapters.append(f"{mmss(ch['start'])} {ch['title']} - {ch['stake']} stake!")
    # add a camera-roll camera emoji style heading marker for key twist timestamps
    key_moments = []
    for ch in chapters:
        tb = next((b for b in scenes if b["id"] == ch["twist_beat"]), None)
        if tb is not None:
            # compute twist time from chapter start + local offset by re-walking ids
            tt = sum(CARD_DUR if z["kind"] == "card" else CANVAS_DUR
                     for z in scenes[: ch["twist_beat"]])
            key_moments.append({
                "time": round(tt, 3),
                "timestamp": mmss(tt),
                "label": ch["twist"],
                "chapter": ch["index"],
            })

    minutes = total_dur / 60.0
    episode = {
        "day": day,
        "title": f"Day {day}: Beat The Pro, Win {final_prize}!",
        "target_minutes": target_minutes,
        "duration": total_dur,
        "minutes": round(minutes, 2),
        "duration_label": mmss(total_dur),
        "fps": 30,
        "canvas_dur": CANVAS_DUR,
        "card_dur": CARD_DUR,
        "total_beats": len(scenes),
        "total_cards": sum(1 for b in scenes if b["kind"] == "card"),
        "total_canvas": sum(1 for b in scenes if b["kind"] == "canvas"),
        "chapter_count": len(chapters),
        "final_prize": final_prize,
        "chapters": chapters,
        "youtube_chapters": youtube_chapters,
        "key_moments": key_moments,
        "short_windows": {
            "short_1": [0, min(15, len(scenes) - 1)],
            "short_2": [
                max(0, chapters[min(1, len(chapters) - 1)]["twist_beat"] - 7),
                min(len(scenes) - 1, chapters[min(1, len(chapters) - 1)]["twist_beat"] + 8),
            ],
            "short_3": [
                max(0, len(scenes) - 16),
                len(scenes) - 1,
            ],
        },
        "short_hooks": {
            "short_1": [f"BEAT THE PRO!", f"WIN {final_prize}!"],
            "short_2": [chapters[min(1, len(chapters) - 1)]["twist"], "PLOT TWIST!"],
            "short_3": ["CASH MOUNTAIN!", f"{final_prize} FINALE!"],
        },
    }
    return {"scenes": scenes, "episode": episode}


if __name__ == "__main__":
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Preview dynamic episode plan")
    ap.add_argument("--day", type=int, default=3)
    ap.add_argument("--minutes", type=float, default=30)
    args = ap.parse_args()
    ep = build_episode(args.day, args.minutes)
    print(json.dumps({
        "duration": ep["episode"]["duration_label"],
        "minutes": ep["episode"]["minutes"],
        "beats": ep["episode"]["total_beats"],
        "chapters": [(c["title"], round(c["duration"] / 60, 2)) for c in ep["episode"]["chapters"]],
    }, indent=2))
