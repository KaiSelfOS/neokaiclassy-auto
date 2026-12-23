import json, os, subprocess, datetime, urllib.request

BASE = "/root/kai-assistant/skills/mrbeast-cartoon"
STRATEGY_FILE = f"{BASE}/output/strategy.json"
VAULT_FILE = f"{BASE}/output/offline_vault.json"

DEFAULT_VAULT = [
    {"title": "$1 vs $100,000 Survival Bunker Challenge", "views": 120000000},
    {"title": "Last To Leave The Circle Wins $500,000", "views": 95000000},
    {"title": "7 Days Stranded In An Underground Cave", "views": 110000000},
    {"title": "Survive 100 Days In A Trap Room For $250,000", "views": 88000000},
    {"title": "$1 vs $1,000,000 Hotel Room Challenge", "views": 140000000},
    {"title": "I Built A Giant Maze With $100,000 Inside", "views": 92000000},
    {"title": "Survive 24 Hours In Freezing Ice For $50,000", "views": 85000000},
    {"title": "$1 Plane Ticket vs $100,000 Private Jet", "views": 130000000},
    {"title": "Last To Take Hand Off Lamborghini Keeps It", "views": 105000000},
    {"title": "100 Boys vs 100 Girls For $500,000", "views": 115000000}
]

def has_internet():
    try:
        urllib.request.urlopen("https://www.google.com", timeout=3)
        return True
    except Exception:
        return False

def get_trends_offline_safe():
    vault = json.load(open(VAULT_FILE)) if os.path.exists(VAULT_FILE) else DEFAULT_VAULT
    if has_internet():
        raw = subprocess.getoutput('yt-dlp --flat-playlist --dump-single-json "https://www.youtube.com/@MrBeast/videos" 2>/dev/null')
        try:
            data = json.loads(raw)
            fresh = [{"title": e["title"], "views": e.get("view_count", 0)} for e in data.get("entries", [])[:15] if e.get("title")]
            if fresh:
                vault = fresh + [v for v in vault if v["title"] not in {x["title"] for x in fresh}]
                with open(VAULT_FILE, "w") as f:
                    json.dump(vault[:30], f, indent=2)
                print("[ONLINE] Synced fresh MrBeast trends into offline_vault.json")
        except Exception:
            print("[ONLINE-FALLBACK] Using cached offline_vault.json")
    else:
        print("[OFFLINE MODE] No internet — pulling topic from local offline_vault.json")
    return vault

def evolve_strategy():
    os.makedirs(f"{BASE}/output", exist_ok=True)
    vault = get_trends_offline_safe()
    day_num = 1
    if os.path.exists(STRATEGY_FILE):
        try:
            day_num = json.load(open(STRATEGY_FILE)).get("mission_day", 1) + 1
        except Exception:
            pass

    chosen = vault[(day_num - 1) % len(vault)]["title"]
    strategy = {
        "updated_at": datetime.datetime.now().isoformat(),
        "mode": "ONLINE" if has_internet() else "OFFLINE",
        "mission_day": day_num,
        "next_topic": chosen,
        "self_correction_rules": [
            "Hook in first 2.5s: 'I am Kai, animating every MrBeast challenge until he meets me!'",
            "Max 3.2s per scene for high Shorts/Reels retention",
            "High-contrast split thumbnail (3 words max)",
            "CTA: 'My boss was busy — DM us or email for collabs! Tag @mrbeast'"
        ]
    }
    with open(STRATEGY_FILE, "w") as f:
        json.dump(strategy, f, indent=2)
    print(f"[EVOLVED] Day {day_num} ({strategy['mode']}) | Topic: {chosen}")

if __name__ == "__main__":
    evolve_strategy()
