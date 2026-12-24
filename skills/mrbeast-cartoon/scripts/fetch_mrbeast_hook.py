import urllib.request
import xml.etree.ElementTree as ET
import subprocess
import json
import os
import glob

CHANNEL_ID = "UCX6OQ3DkcsbYNE6H8uQQuVA"
RSS_URL = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"

def get_latest_video():
    req = urllib.request.urlopen(RSS_URL, timeout=15)
    xml_data = req.read()
    root = ET.fromstring(xml_data)
    ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
    entry = root.find("atom:entry", ns)
    video_id = entry.find("yt:videoId", ns).text
    title = entry.find("atom:title", ns).text
    link = f"https://www.youtube.com/watch?v={video_id}"
    return video_id, title, link

def fetch_transcript(video_id, link):
    out_tmpl = f"/tmp/mb_{video_id}"
    cmd = [
        "yt-dlp", "--skip-download", "--write-auto-sub",
        "--sub-lang", "en", "--sub-format", "vtt",
        "-o", out_tmpl, link
    ]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    except Exception:
        pass
    vtt_files = glob.glob(f"{out_tmpl}*.vtt")
    if not vtt_files:
        return "High-stakes survival challenge with escalating cash prizes every 60 seconds."
    lines = []
    with open(vtt_files[0], "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith(("WEBVTT", "Kind:", "Language:")) and "-->" not in line:
                if not lines or lines[-1] != line:
                    lines.append(line)
    os.remove(vtt_files[0])
    return " ".join(lines)[:3500]

if __name__ == "__main__":
    vid, title, link = get_latest_video()
    transcript = fetch_transcript(vid, link)
    data = {
        "inspiration_video_id": vid,
        "inspiration_title": title,
        "inspiration_url": link,
        "transcript_excerpt": transcript,
        "target_duration_sec": 300,
        "target_word_count": 780
    }
    os.makedirs("output", exist_ok=True)
    with open("output/inspiration.json", "w") as f:
        json.dump(data, f, indent=2)
    print(f"[OK] Fetched: {title} ({vid})")
