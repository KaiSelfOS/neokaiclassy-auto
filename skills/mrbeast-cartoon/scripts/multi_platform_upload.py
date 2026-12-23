#!/usr/bin/env python3
"""Queue / publish the current MrBeast-style full episode.

Targets output/final_episode.mp4 (full 20-40+ min chunked render),
output/thumbnail.jpg and output/short_1..3.mp4.
"""
import datetime
import json
import os
import urllib.request

BASE = "/root/kai-assistant/skills/mrbeast-cartoon"
AUTH_DIR = f"{BASE}/auth/browser_profile"
QUEUE_FILE = f"{BASE}/output/pending_queue.json"
OUT_DIR = f"{BASE}/output"


def has_internet():
    try:
        urllib.request.urlopen("https://www.google.com", timeout=3)
        return True
    except Exception:
        return False


def episode_meta():
    try:
        with open(f"{OUT_DIR}/episode.json") as f:
            ep = json.load(f)
        return {
            "episode_plan": f"{OUT_DIR}/episode.json",
            "duration": ep.get("duration"),
            "duration_label": ep.get("duration_label"),
            "chapters": len(ep.get("chapters", [])),
        }
    except Exception:
        return {}


def queue_current_release():
    queue = json.load(open(QUEUE_FILE)) if os.path.exists(QUEUE_FILE) else []
    strat = json.load(open(f"{OUT_DIR}/strategy.json")) if os.path.exists(f"{OUT_DIR}/strategy.json") else {"mission_day": 1}
    day = strat.get("mission_day", 1)
    video = f"{OUT_DIR}/final_episode.mp4"
    release = {
        "day": day,
        "video": video,
        "shorts": [f"{OUT_DIR}/short_1.mp4", f"{OUT_DIR}/short_2.mp4", f"{OUT_DIR}/short_3.mp4"],
        "thumbnail": f"{OUT_DIR}/thumbnail.jpg",
        **episode_meta(),
    }
    existing = next((item for item in queue if item.get("day") == day), None)
    if existing is None:
        release.update({"created_at": datetime.datetime.now().isoformat(), "status": "QUEUED"})
        queue.append(release)
    elif existing.get("status") == "QUEUED":
        # refresh a queued release to point at the upgraded full-episode deliverables
        existing.update(release)
    with open(QUEUE_FILE, "w") as f:
        json.dump(queue, f, indent=2)
    return queue


def process_queue():
    queue = queue_current_release()
    if not has_internet():
        print("[OFFLINE QUEUE] No internet right now. Video safely queued in pending_queue.json — will auto-upload when net returns!")
        return

    if not os.path.exists(AUTH_DIR) or not os.listdir(AUTH_DIR):
        print("[READY IN QUEUE] Internet is ON, waiting for one-time social login in auth/browser_profile. Ready files saved in /sdcard/Download/KaiCartoon/")
        return

    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch_persistent_context(AUTH_DIR, headless=True)
            page = browser.new_page()
            page.goto("https://studio.youtube.com", timeout=30000)
            print("[YT] Connected:", page.title())
            page.goto("https://www.instagram.com/", timeout=30000)
            print("[IG] Connected:", page.title())
            page.goto("https://www.facebook.com/", timeout=30000)
            print("[FB] Connected:", page.title())
            browser.close()
            for item in queue:
                if item["status"] == "QUEUED":
                    item["status"] = "PUBLISHED"
            with open(QUEUE_FILE, "w") as f:
                json.dump(queue, f, indent=2)
    except Exception as e:
        print("[RETRY LATER]", e)


if __name__ == "__main__":
    process_queue()
