---
name: mrbeast-cartoon
description: Full-length MrBeast-style animated cartoon pipeline plus a lean, low-storage A-to-Z multi-platform creator system. Builds dynamic 20-40+ min scripts (scenes.json + episode.json), renders lemo-opuscar canvas scenes with a persistent host, Remotion motion cards, edge-tts + Music Brain (5 moods, per-act yt-dlp-sourced instrumentals, 1.5s acrossfade, sidechain ducking), burns captions, chunks/cleans per chapter, and stitches output/final_episode.mp4 at -14 LUFS. A2Z system: Storage Guard (no mirror copies, delete rendered media right after upload confirmation), 48h Trend Brain (Studio metrics + Google Trends + yt-dlp YouTube signals + human-psychology retention rules -> output/strategy.json), platform_creator.py (native YouTube Shorts, Instagram Reels + carousel PNGs, Facebook Reels + text post packages, 720x1280 CRF24 30-60s clips), and auto_publish_cleanup.py (Playwright session or YouTube Data API, immediate media cleanup + a2z_pipeline.log).
---

# MrBeast-Style Full-Episode Cartoon Pipeline + A2Z Creator System

Zero-cost, local-first pipeline: `python3`, `ffmpeg`, `node`, `edge-tts`, `yt-dlp`, Playwright Chromium. No paid APIs.
Storage Guard is active: single canonical copy only (no `outputs/` + `/sdcard` mirroring), lightweight 9:16 clips, media deleted after confirmed upload.

## Pipeline at a glance

| Stage | Engine | Files |
|---|---|---|
| Script + plan | `generate_mrbeast_mission.py` + `episode_script.py`: dynamic 20-40+ min, 4-5 min chapters, escalating rounds, scoreboard/cash-counter cards, plot twist per chapter, YouTube timestamps | `output/scenes.json`, `output/episode.json` |
| Canvas film | `film/index.html` + `film.js` + `core.js`, `miniature.js`, `neon.js`, `comic.js`, **`host.js`**; chunk offsets via `?start=&dur=` | rendered per chunk via `core/render/video.mjs` at 1280x720, 30fps, `--workers 1` |
| Motion cards | Remotion 4 `MrBeastCards` (`remotion/src/MrBeastCards.tsx`) incl. host avatar, `scoreboard`, `cash-counter` cards | rendered per chunk at 1920x1080, 60 frames per 2.0s card, `--concurrency=1` |
| Audio | `edge-tts en-US-GuyNeural` (+2%), **Music Brain** (`music_brain.py`: 5 moods `hook_hype` / `suspense_tension` / `action_chase` / `mystery_curiosity` / `payoff_triumph`, per-act tracks from `assets/bgm/<mood>/`, 1.5s `acrossfade`, per-act LUFS normalisation, sidechain ducking), `video-shotcraft` SFX (TTS cached in `output/tmp_episode/tts/`) | per-chunk `mix.wav` (48k stereo PCM16) inside chunk workdir, deleted after encode |
| Chunk encode | FFmpeg trim/concat beats, Lanczos 1080p, burned Lilita One ASS captions, `loudnorm=I=-14:TP=-1.5:LRA=7` -> H.264 veryfast CRF18 + AAC 192k | `output/tmp_episode/chunks/chunk_XX.mp4` |
| Stitch | lossless FFmpeg concat demuxer `-c copy -movflags +faststart` | `output/final_episode.mp4` (smoke: `output/smoke/smoke_final.mp4`) |
| Extras | giant animated-host thumbnail + dynamic chapters/captions; dynamic 3 vertical Shorts (legacy) | `thumbnail.jpg`, `social_captions_ready.txt`, `upload_metadata.txt`, `short_1..3.mp4` |
| **A2Z Creator** | **Storage Guard** (`storage_guard.py`) + **Trend Brain** (`trend_brain.py`, cron `0 4 */2 * *`) -> `strategy.json` -> **Platform Creator** (`platform_creator.py`) -> 3 native packages -> **Auto-Publish + Cleanup** (`auto_publish_cleanup.py`) | `output/strategy.json`, `output/packages/<run_id>/`, `output/a2z_pipeline.log` |
| **YouTube OAuth** | `youtube_auth.py` console OAuth (Termux-friendly, no GUI) reads `auth/client_secret.json` -> refreshable token `auth/youtube_token.json` (chmod 600) | `auth/youtube_token.json` |

## 1. Dynamic full-episode script (20-40+ min)

```bash
cd ~/kai-assistant/skills/mrbeast-cartoon

# default target from strategy `episode_minutes` (or 30): writes scenes.json, episode.json, thumbnail, copy
python3 scripts/generate_mrbeast_mission.py
python3 scripts/generate_mrbeast_mission.py --minutes 20     # 20:00 -> 5 chapters x 4.0 min
python3 scripts/generate_mrbeast_mission.py --minutes 40     # 40:00 -> 10 chapters x 4.0 min
python3 scripts/generate_mrbeast_mission.py --minutes 45     # 45:06 -> 11 chapters (4.1 min)
python3 scripts/generate_mrbeast_mission.py --minutes 30 --script-only   # only scenes.json + episode.json
```

- `scripts/episode_script.py` builds the episode procedurally from 10 chapter archetypes (Stadium Trap, Cash Maze, Laser Vault Heist, Balance Beam Rescue, Mega Hoop Laser Shot, Zero-G Sprint Relay, Fake Bell Ring, Briefcase Timer Bomb, Glass Dome Escape, **Cash Mountain Finale** always last).
- Chapter count = `round(target_minutes / 4.2)`; each chapter is sized to **4-5 minutes** (`N` canvas beats × 3.0s + 3 cards × 2.0s; default 30 min = 7 chapters × 258s = 609 beats = 30:06; 40 min = 810 beats = 40:00).
- Every chapter has: `cash-counter` opening card (chapter stake from `$100,000` up to `$10,000,000`) -> intro -> 14 escalating rounds (setup / action / contestant reaction / host reaction / result point) -> mid-chapter `scoreboard` card -> a **plot twist** (`PLOT TWIST!` beat + `warning` card cliffhanger) -> next-chapter tease. The final chapter ends on a `cta` card.
- `output/episode.json` records `day`, `title`, `duration`, `duration_label`, `minutes`, `final_prize`, `chapters[]` (`index, title, stake, start, end, duration, start_beat, end_beat, twist_beat, rounds, score_h, score_p, twist`), `youtube_chapters[]` (`0:00 ...` chapter timestamps), `key_moments[]` (twist timestamps), `short_windows` and `short_hooks`.
- Renderer never reads `dur` from scenes: beat durations are fixed by kind (`canvas`=3.0s/90f, `card`=2.0s/60f) and `start`/`end` are recomputed per chunk.

### Beat schema (`output/scenes.json`)

- **Canvas beat** (3.0s)
  ```json
  {"kind":"canvas","id":7,"narration":"Round 1! The Rookie has ten seconds ...",
   "visual":"miniature","scene":"stadium","palette":"gold",
   "callout":"ROUND 1","sub":"THE ROOKIE VS THE PRO ATHLETE",
   "host_expr":"serious","host_prop":"timer","sfx":null}
  ```
  - `visual`: `miniature` (isometric tilt-shift), `neon` (synthwave tubes), `comic` (pop-art halftone).
  - scenes: `stadium, arena, vault, maze, hoops, balance, lasers, timer, dome, track, ring, mountain`.
  - palettes: `gold, cyan, blue, green, red, yellow, neon`.
  - `host_expr`: `hype | shock | grin | serious | smirk`; `host_prop`: `briefcase | timer | cash | mic | none` (`host.js` infers fallback from narration/callout if omitted).
  - Each canvas beat gets a 1.5s shot-2 pattern interrupt + dramatic zoom punch; `drawCutFX`/`drawCallout` add flash/cut/badge chrome.
- **Card beat** (2.0s)
  ```json
  {"kind":"card","id":0,"narration":"$100,000 on the line!",
   "card":{"type":"cash-counter","title":"$100,000","sub":"BEAT THE PRO TO WIN IT",
           "kicker":"CHAPTER 1","tag":"DAY 3"}}
  ```
  - `type`: `cash-counter` (animated count-up + progress bar + host avatar), `scoreboard` (`title` `"H|P"`, `sub` `"LEFT|RIGHT"` + host avatar + confetti), `cash-slam`, `vs-split` (`title` `"A vs B"`, `sub` `"LEFT|RIGHT"`), `number-roll`, `comic-burst`, `warning`, `cta`.
- **Host overlay (`film/host.js`)**: persistent central animated MrBeast-style host on every canvas beat — blue hoodie with `$` chest badge, brown hair + full beard, huge shocked eyes / hype grin / shock mouth with teeth + tongue, sweat drops, cyan/yellow rim lighting, `HOST CAM` spotlight, raised props (cash briefcase, countdown stopwatch, cash fan, mic, thumbs-up), bounces/zooms on every cut, shock burst lines.

## 2. Low-RAM chapter-chunk render (`scripts/render_cartoon.py`)

```bash
cd ~/kai-assistant/skills/mrbeast-cartoon

# non-destructive multi-chunk smoke test (first 6 beats -> 2 chunks of 3 beats, ~3.3 min, 17s)
python3 scripts/render_cartoon.py --limit 6 --max-chunk-beats 3 --workers 1

# full episode render (default chapter chunks, resumable, renders missing chunks only)
python3 scripts/render_cartoon.py                         # --workers 1 default, Remotion --concurrency=1

# after interruption: just re-run the same command — valid chunks are reused by frame/duration check
python3 scripts/render_cartoon.py

# re-render everything from scratch
python3 scripts/render_cartoon.py --force

# stitch existing chunks only (same chunk args as the render)
python3 scripts/render_cartoon.py --assemble-only

# keep chunk files after successful final concat (default: they are deleted to free disk)
python3 scripts/render_cartoon.py --keep-chunks

# calm-pacing 20s quality preview + Music Brain BGM ONLY (does not touch final_episode.mp4)
python3 scripts/render_cartoon.py --quality-test --workers 1
```

Calm quality preview (`--quality-test`):
- 20s / 600 frames at 30fps, 1920x1080 `yuv420p` TV-range `bt709`, 48kHz stereo AAC; saved to `output/music_brain_test_20s.mp4` and copied to `~/kai-assistant/outputs/` + `/sdcard/Download/KaiCartoon/`. The older `output/quality_test_20s.mp4` is preserved as a legacy baseline.
- Narration uses `edge-tts` `en-US-GuyNeural` at **+2%** rate / `+0Hz` pitch with a reserved **0.30s pause** after every beat; selected beats get variable calm scene lengths (e.g. 5.1s / 5.8s / 5.3s / 3.7s) so `fit_clip` stays at `atempo=1.00` instead of rushing.
- Audio: **Music Brain** builds a mood-aware BGM bed for the 20s test: `hook_hype` (0-5.1s) -> `mystery_curiosity` (5.1-10.9s) -> `payoff_triumph` (10.9-20s) with 1.5s `acrossfade`; each act is normalized to its mood LUFS target before the mix. FFmpeg forces voice/bed to 48kHz stereo `fltp`, splits voice with `asplit=2[sc][vraw]`, ducks BGM via `sidechaincompress=threshold=0.03:ratio=8:attack=20:release=500`, mixes with `amix=inputs=2:duration=first:normalize=0` and finishes with `loudnorm=I=-14:TP=-1.5:LRA=7`.
- Selected mood/act/track details are printed to stdout and `output/music_brain_test_20s.log`; expected result: `3 segment(s), 3 mood(s), 1.5s acrossfade`, `600/600 frames`, `20.00s`, `-14.4 LUFS`, `0` swscaler warnings.
- Motion/calm timeline (`calm:true` in timeline): no 1.5s punch cuts, flashes, speed lines, host pops or shakes; visuals stretch over the beat with a subtle ease-out Ken Burns push/pan, and captions use actual synthesized voice start/duration for sync.
- FFmpeg inputs are normalized explicitly (`in_range=full:out_range=tv` for full-range sources, `in_range=tv:out_range=tv` for broadcast sources) and encoded with `format=yuv420p` + TV/bt709 tags; lemo's MJPEG->libx264 pipe also sets the explicit scale/format to avoid swscaler deprecation warnings.
- `--quality-test` uses `output/tmp_quality_test/` for temporary TTS/work files (including `bgm_brain/`), restores the previous `film/timeline.json`, and deletes the temp folder after success.

### Music Brain (`scripts/music_brain.py`)

Autonomous human-psychology BGM selector, sourcer, and FFmpeg bed builder used by both `--quality-test` and the full chunk renderer. Zero-cost tools only (`yt-dlp`, `ffmpeg`, `python3`).

```bash
cd ~/kai-assistant/skills/mrbeast-cartoon

python3 scripts/music_brain.py --analyze                     # read film/timeline.json + output/episode.json chapters; print acts + chapter mood mix
python3 scripts/music_brain.py --prepare-all                 # ensure a cached clean 48kHz stereo MP3 in assets/bgm/<mood>/ for all 5 moods
python3 scripts/music_brain.py --prepare-all --refetch suspense_tension   # force re-source one mood
```

- **5 moods & psychology:** `hook_hype` (first 15-30s high-energy/curiosity opener), `suspense_tension`, `action_chase`, `mystery_curiosity`, `payoff_triumph` (final ~45-50s win/cash resolution).
  - Long episodes: chapters from `output/episode.json` (scaled to timeline duration) are split into ~50s beat-aligned acts; first act is forced `hook_hype` at 15-30s, last act forced `payoff_triumph`; interior acts are classified from callouts + narration keywords (saturated counts so repeated shout-outs cannot flatten the mood) plus a small chapter-title bias. Every act stays its own playlist segment so the track is re-cued at each act boundary (never one flat track).
  - Short previews (<=90s): first beat/boundary is forced `hook_hype`, last beat forced `payoff_triumph`, middle beats classified, capped at 3-5 acts; adjacent same-mood acts merge. The 20s test gives `hook_hype -> mystery_curiosity -> payoff_triumph`.
- **Track cache (`assets/bgm/<mood>/<mood>.mp3` + `assets/bgm/music_brain_manifest.json`):**
  - If `assets/bgm/<mood>/*.mp3` already has a valid stereo track >=15s, it is reused (no download).
  - If empty, `yt-dlp` searches SoundCloud first (`scsearch`, download-friendly) then YouTube (`ytsearch`) with two mood-specific queries per mood (e.g. `"no copyright cinematic tension background music instrumental"`, `"royalty free action chase epic instrumental no copyright"`).
  - Candidates are rejected for: vocal/lyric/singer/karaoke metadata (negated phrases like "no vocals"/"no lyrics" are allowed), missing instrumental/no-copyright/royalty-free signal, paid stock-marketplace mentions (`audiojungle`, `envato`, `epidemic sound`, `artlist`, etc.), duration outside 45-305s, or a sudden loud/clipping intro (first 0.9s RMS check). Candidates are scored on mood vocabulary, duration 120-240s, CC license, free/instrumental title; compilations are penalized; duplicates already used by another mood are rejected.
  - Winning download is trimmed of leading silence (silenceremove -45dB), gets a 0.35s fade-in, capped at **300s**, converted to **48kHz stereo 160kbps MP3** (`libmp3lame`), and validated (`duration>=40s`, 48000Hz, 2 channels). If yt-dlp is blocked, clean project tracks from `assets/bgm/` or `../video-shotcraft/assets/audio/bgm/` are converted as a labelled fallback.
  - Total `assets/bgm/` cache is enforced around **80 MB** (`CACHE_CAP_MB=80`): extra cached mood tracks are pruned, and canonical tracks can be re-encoded at 96kbps if still over cap. Current 5-mood cache is ~27 MB (tracks 2.7-4.0 MB each, 140-199s).
- **Per-mood bed targets:** `hook_hype -24.5`, `action_chase -25.0`, `payoff_triumph -25.5`, `suspense_tension -26.5`, `mystery_curiosity -27.0` LUFS (hook/action/payoff sit slightly hotter). Each act window is trimmed from the looped track, measured with `ebur128` (integrated + true peak, capped at -1.5 dBFS), and gain-normalized to its target so short preview acts and quiet intros still land at the intended level. Same-mood consecutive acts continue the track from its current position instead of replaying the intro; a new mood starts from 0.
- **Bed assembly:** each act gets `fade/2` overlap on both edges and is joined with FFmpeg `acrossfade=d=1.5:c1=tri:c2=tri` (fade clamps down for very short timelines), with 0.5s fade-in and 1.2s fade-out; output bed duration is validated against the timeline (`bgm_bed.wav`, 48kHz stereo PCM16).
- **Mix:** `render_cartoon.build_mix(..., bgm_bed=bed, bgm_gain=1.0)` feeds the bed directly (no legacy `0.085` gain) into `[bgmpre]`, voice is split with `asplit=2[sc][vraw]`, BGM is ducked with `[bgmpre][sc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=500`, then `[vox][duckbgm]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=7`. Legacy fallback `assets/bgm/bgm-tech-house.mp3` with `BGM_BED_GAIN` still works if no bed is passed.
- Full renders run Music Brain per chunk (chunk title passed as chapter hint), keeping the BGM mood-resolved at each act within the 4-5 min chapter.

How chunking works:
- Chunks come from `episode.json` chapters (4-5 min each); `--max-chunk-beats N` overrides for smoke tests. Selected beats are processed with **local** timestamps; final frame count = sum of beat frames (`3s*30=90`, `2s*30=60`).
- Canvas chunks are rendered by `lemo-opuscar/core/render/video.mjs` with `--q 'start=<canvas_seconds>&dur=<chunk_canvas_seconds>'`; `film/film.js` reads `start`/`dur` from the query string and maps local `t` into the absolute timeline. Canvas timeline (`film/timeline.json`, all canvas beats) is written once; cards TS is written per chunk.
- Work per chunk: narration -> `mix.wav` -> `captions.ass` -> canvas chunk -> Remotion chunk (`--concurrency=1`, `--gl=angle`, Playwright Chromium, `--no-sandbox`) -> FFmpeg encode chunk (1920x1080 H.264 veryfast CRF18 + AAC 192k, `loudnorm -14 LUFS`, `-t <chunk_dur>`) -> validate frames/duration -> move chunk to `output/tmp_episode/chunks/chunk_XX.mp4` -> delete `output/tmp_episode/work/chunk_XX/` (chunk videos, wav, filter files) and any stray PNG/JPG frames. TTS mp3 cache stays in `output/tmp_episode/tts/` so resume never re-synthesises.
- After all chunks: FFmpeg concat demuxer `-f concat -safe 0 -i concat_list.txt -c copy -fflags +genpts -movflags +faststart` -> `output/final_episode.mp4` (smoke -> `output/smoke/smoke_final.mp4`). Final frame/duration is validated against expected total. **Storage Guard:** `copy_final()` / `copy_preview()` keep ONE canonical copy in `output/` and never mirror to `~/kai-assistant/outputs/` or `/sdcard/Download/KaiCartoon/`; smoke never copies. Deliver via a single `SEND_FILE` path or let `auto_publish_cleanup.py` delete media after upload confirmation.
- Chunk intermediates live in `output/tmp_episode/` (smoke in `output/tmp_episode_smoke/`). The old 5-minute `output/tmp_mrbeast/` + `output/final_5min.mp4` pipeline artifacts are kept untouched as legacy/baseline.
- Low-RAM settings: `render_cartoon.py --workers 1` (optionally 2), Remotion config + CLI `--concurrency=1` and ANGLE renderer, chunked audio mix (no full-episode numpy arrays), chunk encode and cleanup after each chapter.

## 3. Extras

```bash
python3 scripts/generate_mrbeast_mission.py   # scenes.json + episode.json + thumbnail.jpg + social_captions_ready.txt + upload_metadata.txt
python3 scripts/clip_shorts.py                # legacy short_1..3.mp4; single copy in output/ (--mirror opt-in)
python3 scripts/multi_platform_upload.py      # legacy queue; prefer A2Z scripts below
```

- **Thumbnail**: 1280x720 original-style high-CTR composition — giant expressive animated MrBeast host (blue hoodie, beard, shock eyes/open mouth, rim lighting) on the right; 3-word Lilita One hook `BEAT THE PRO!` + green cash ribbon with final prize (`$10,000,000` for 30/40/45 min) + countdown stopwatch + green cash briefcase on the left; day badge, `FULL N-MIN EPISODE` tag, `NEW EPISODE` tag, sunburst rays, speed streaks, halftone, saturated contrast + unsharp mask. 2-3 word hook and episode metadata are dynamic from `episode.json`.
- **Dynamic captions/metadata**: `social_captions_ready.txt` and `upload_metadata.txt` embed actual `episode.json` YouTube chapter timestamps, twist timestamps, final prize, duration `M:SS`, `File: final_episode.mp4`, and dynamic Shorts titles/hooks.
- **Shorts**: `clip_shorts.py` defaults to `--input output/final_episode.mp4`; `plan_shorts()` reads `episode.json` `short_windows`/`short_hooks` for 3 dynamic ~47-48s cuts (opening hook, mid-episode twist burst around a chapter twist beat, final chapter climax + CTA). Legacy fixed windows (0–15 / 34–49 / 73–88) are used only if `episode.json` is absent/mismatched.
- **Upload queue**: `multi_platform_upload.py` targets `output/final_episode.mp4`, `output/short_1..3.mp4`, `output/thumbnail.jpg`, and includes `episode_plan`/`duration`/`chapters` in `pending_queue.json`; it refreshes a QUEUED entry for the current day to the upgraded full-episode deliverables.

## 4. A2Z Multi-Platform Creator System (Storage Guard)

Low-storage, autonomous pipeline for lightweight short-form: **30-60s 9:16 720x1280 H.264 CRF24 clips + 1080x1350 carousel PNGs** instead of keeping huge 30-minute renders. Free tools only (`ffmpeg`, `yt-dlp`, `python3`, Playwright Chromium; optional YouTube Data API uses its free quota).

### Storage Guard (`scripts/storage_guard.py`)
```bash
python3 scripts/storage_guard.py --status              # disk + package media + tmp usage
python3 scripts/storage_guard.py --clean-a2z-tmp       # remove output/tmp_a2z only
python3 scripts/storage_guard.py --clean-package <run_id> --dry-run   # preview deleting package media, keep json/txt
```
- **No duplication:** `render_cartoon.py` `copy_final`/`copy_preview` and `clip_shorts.py` no longer mirror to `~/kai-assistant/outputs/` + `/sdcard/Download/KaiCartoon/` (legacy `--mirror` opt-in remains only in `clip_shorts.py`).
- **Media lifecycle:** rendered clips (`youtube/clip.mp4`, `instagram/reel.mp4`, `facebook/reel.mp4`) and carousel slides (`instagram/carousel/*.png`) are deleted immediately after their upload is confirmed. Only tiny JSON/TXT/metadata/log files stay. `output/tmp_a2z/` staging is removed after render/publish.
- **Protected/legacy files untouched:** `output/quality_test_20s.mp4`, `thumbnail.jpg`, `scenes.json`, `episode.json`, `film/*`, `~/kai-assistant/outputs/*`, `/sdcard/Download/KaiCartoon/*`.
- **Reserve:** `platform_creator.py --min-free-mb 300` aborts before rendering if free space would drop below the reserve. Default package cap warning 150 MB.
- Legacy cron entries (daily full render + sdcard mirror + 15-min queue sync) were disabled and backed up at `output/cron_backup_pre_a2z.txt`.

### Trend Brain (`scripts/trend_brain.py`) — every 48h
```bash
python3 scripts/trend_brain.py               # online: Studio metrics (if logged in) + Trends RSS + yt-dlp YouTube search -> overwrites output/strategy.json
python3 scripts/trend_brain.py --offline     # local offline_vault.json + episode.json fallback
python3 scripts/trend_brain.py --dry-run     # print plan without overwriting strategy.json
```
- YouTube Studio analytics best-effort via saved Playwright session `auth/browser_profile`; no session -> skipped gracefully.
- Google Trends RSS (`https://trends.google.com/trending/rss?geo=US`) filtered for challenge/entertainment relevance (sports/news noise rejected); YouTube viral/outlier videos & Shorts hooks via `yt-dlp ytsearch` (4 queries).
- Applies human storytelling rules locked in `config/shorts_style.json`: **0–2s mid-emotion/mid-stakes hook**, open loops every 8–10s, **strict 1.0x pacing**, 3–4s animated scene holds, 1–3 word captions, gentle SFX + ducked BGM at **-14 LUFS**, and a heartwarming/thought-provoking payoff. Robotic clichés (`Imagine...`, `In a world...`, `Did you know...`, `Let's dive in`, `Game changer`, `Shocking truth`, `Unbelievable`, etc.) and forced Like & Subscribe spam are policy-filtered.
- Writes `output/strategy.json` atomically (`active_episode`, `next_topic`, `hooks`, `retention_rules`, `self_correction_rules`, `shorts_style`, `platform_playbook`, `signals`) and appends a one-line record to `output/trend_brain_history.jsonl`.
- Cron (`0 4 */2 * *`) plus a 48h render/upload chain (guarded by auth) are installed in the crontab; backup of previous crontab is `output/cron_backup_pre_a2z.txt`. (No cron daemon was running in this proot — start cron/crond for execution.)

### Long-form daily cron (`scripts/longform_cron.py`) — 12:30 PM daily
```bash
python3 scripts/longform_cron.py --dry-run     # plan + local auth/storage status; no render/upload/delete
python3 scripts/longform_cron.py --check-auth  # refresh + verify auth/youtube_token.json + Neokaiclassy channel
python3 scripts/longform_cron.py               # render -> verified upload -> strict post-upload cleanup
```
- Cron entry: `30 12 * * *` (Asia/Kolkata, daily), logging to `output/longform_cron.log`; backup: `output/cron_backup_before_longform.txt`.
- Preflight requires Storage Guard reserve (`--min-free-mb`, default 5500 MB). Verifies `auth/youtube_token.json` belongs to channel `Neokaiclassy` before rendering.
- Runs existing `scripts/render_cartoon.py --workers 1`, uploads `output/final_episode.mp4` via free YouTube Data API v3 using `output/upload_metadata.txt` / `episode.json`, verifies with `videos.list`, and **only then** deletes `output/final_episode.mp4` + `output/tmp_episode`. Any auth/render/upload/verification failure keeps all media untouched. Status JSON: `output/longform_cron_status.json`.

### Platform Creator (`scripts/platform_creator.py`)
```bash
python3 scripts/platform_creator.py --dry-run                    # metadata + carousel PNGs + planned clip specs, NO video render
python3 scripts/platform_creator.py                              # renders 3 lightweight 720x1280 CRF24 soul-story clips (~27 MB est)
python3 scripts/platform_creator.py --source /path/episode.mp4 --min-free-mb 400
python3 scripts/platform_creator.py --legacy-clips               # rollback: old fixed 47s window renderer
```
- **Soul pipeline default:** every run loads `config/shorts_style.json` automatically (`render_mode=soul_story`) and generates a fresh cliché-free 35s story for all 3 platforms. Per-platform story history in `output/shorts_story_history.json` rotates all 4 spines without consecutive repeats (the two daily runs never publish the same story). Source beat selection maps 9 story role beats (hook -> context -> stake -> turn -> pressure -> action -> nearmiss -> reveal -> payoff) onto animated canvas scenes from `scenes.json` (~3.0s source at 1.0x + smooth Ken Burns + final-frame freeze-hold to 3.87–3.9s per beat). Legacy `--legacy-clips` preserves the old fixed-window path.
Outputs under `output/packages/<run_id>/` (+ `output/packages/latest_run.json` pointer, `manifest.json`, `PACKAGE_SUMMARY.txt`):
- `youtube/`: `clip.mp4` (9:16, 35s soul story, 720x1280 h264/yuv420p TV-range bt709 30fps, ~-14 LUFS), `clip.spec.json`, `title.txt` (honest <60 chars incl. `#Shorts`), `description.txt` (hook-first, open loop, soft CTA), `tags.txt` (12-15 tags), `metadata.json`.
- `instagram/`: `reel.mp4` (9:16), `reel.spec.json`, `caption.txt` (human hook first line, 5-8 niche hashtags, soft save/share CTA), `carousel_caption.txt`, `carousel/slide_01..04.png` (clean 1080x1350 cover / chapters / twists / CTA), `reel_metadata.json`, `carousel_post.json`.
- `facebook/`: `reel.mp4` (9:16), `reel.spec.json`, `reel_caption.txt`, `post.txt` (shareable text post ending with comment-driving question), `reel_metadata.json`, `post_metadata.json`.
- Windows align to `episode.json` `short_windows`: YouTube = opening hook, Instagram = twist burst, Facebook = finale for Day 3. Soul mode records the anchor `source_start` and 35s duration of the story montage.
- Source auto-detect priority: `output/final_episode.mp4` -> `/sdcard/Download/KaiCartoon/final_episode.mp4` -> `~/kai-assistant/outputs/final_episode.mp4` -> `~/kai-assistant/outputs/final_5min.mp4` -> `output/quality_test_20s.mp4`.

### Shorts Soul Pipeline (`config/shorts_style.json` + `shorts_story.py` / `shorts_audio.py` / `shorts_render.py`)
- **Single source of truth:** `config/shorts_style.json` holds story policy (banned clichés, forced-CTA patterns, hook window, open-loop cadence, power words), pacing (1.0x, 3.5–3.9s holds, Ken Burns), captions (max 3 words, 74px Lilita One, dark outline, warm accent `#FFD12A`, safe bottom margin), audio (-14 LUFS, -1.5 dBFS TP, sidechain settings, SFX/BGM moods), video (720x1280 30fps CRF24, TV/bt709), Storage Guard and `approval_gate` (`local_review_only: true`, `auto_upload: false`). `trend_brain.py`, `platform_creator.py`, `shorts_story.py` and `shorts_render.py` all reload it on every run.
- **Story:** `shorts_story.py` rotates 4 human story spines, synthesizes conversational 1.0x TTS segments with `en-US-ChristopherNeural` (+0%), inserts breathing pauses (250–400ms normal, 500–800ms before reveal/closing, 100–200ms lead-in, 550–900ms tail), strips banned clichés/forced Like-Subscribe lines, and chunks captions to 1–3 words.
- **Audio:** `shorts_audio.py` caches gentle whoosh/pop/riser SFX in `assets/sfx/`, builds a warm BGM bed from `assets/bgm/` (`mystery_curiosity` -> `payoff_triumph` crossfade), sidechain-ducks BGM under voice, and two-pass `loudnorm` masters to -14 LUFS.
- **Video:** `shorts_render.py` reuses the existing 9:16 package composition (blurred cover background + full-width 720x405 foreground at y=388) with smooth vertical Ken Burns, clean cuts + soft whoosh, burned ASS captions safely above bottom UI, final validation of codec/pix_fmt/TV bt709/30fps/duration/AAC 48k/loudness, temp cleanup and optional single sdcard copy for local review.
```bash
python3 scripts/shorts_render.py --platform test --source /sdcard/Download/KaiCartoon/final_episode.mp4 \
  --out output/final_soul_test_35s.mp4 --copy-sdcard --json
```
- **Local review render (Day 3):** `output/final_soul_test_35s.mp4` (35.00s, 720x1280, h264/yuv420p TV bt709, -14.2 LUFS, true peak -1.2 dBFS, 9.0 MB) and its byte-identical copy `/sdcard/Download/KaiCartoon/final_soul_test_35s.mp4`; rendered without invoking `auto_publish_cleanup.py` or uploading anything.

### YouTube OAuth (`scripts/youtube_auth.py`) — one-time setup
```bash
# 1. Save Google Cloud OAuth "Desktop app" client JSON as auth/client_secret.json
#    (enable YouTube Data API v3 in that Google Cloud project)
python3 scripts/youtube_auth.py            # prints auth URL + verifies existing token if present
python3 scripts/youtube_auth.py --force    # fresh consent / new refresh token
python3 scripts/youtube_auth.py --verify   # refresh + verify saved token, print channel name/id
```
- Free YouTube Data API v3 only; auto-installs `google-api-python-client`, `google-auth-oauthlib`, `google-auth-httplib2` if missing (uses `pip --break-system-packages` fallback when needed).
- **Termux/console friendly:** prints the Google consent URL (no local server / no GUI). Open it on the phone, tap Allow, then copy the FULL redirect URL from the browser address bar (e.g. `http://localhost/?state=...&code=...`; "site can't be reached" is expected) and paste it into the prompt — or paste just the `code`.
- Saves a refreshable token atomically to `auth/youtube_token.json` (`chmod 600`) with `client_id`/`client_secret`/`refresh_token`/`scopes` (`youtube.upload` + `youtube.readonly`). Token is refreshed + verified against `channels.list` during login.
- If the token later expires/revokes, log shows `YOUTUBE_TOKEN_INVALID` and re-run `python3 scripts/youtube_auth.py --force`.

### Auto-Publish + Cleanup (`scripts/auto_publish_cleanup.py`)
```bash
python3 scripts/auto_publish_cleanup.py --dry-run                 # validate + preview uploads/cleanup + free disk, delete nothing
python3 scripts/auto_publish_cleanup.py                           # real publish + delete each asset's media after confirmation
python3 scripts/auto_publish_cleanup.py --platforms youtube,instagram,facebook
```
- **YouTube auth priority:** `auth/youtube_token.json` (from `youtube_auth.py`) is used automatically whenever present -> free YouTube Data API v3 upload; token is refreshed + channel-verified before upload and **Playwright is skipped for YouTube** (never a silent fallback if token is invalid; media stays queued). Env `YOUTUBE_CLIENT_ID` + `YOUTUBE_CLIENT_SECRET` + `YOUTUBE_REFRESH_TOKEN` remain supported as fallback; Playwright `auth/browser_profile` is used only when no token/env exists.
- **Instagram + Facebook:** until their saved browser session is added to `auth/browser_profile`, each run logs a clear `SKIP [instagram]` / `SKIP [facebook] auth not configured ... skipped gracefully` line, marks those plans `skipped_auth_not_configured`, keeps their media untouched, and lets YouTube upload + cleanup continue. They never block YouTube.
- No token/session at all -> logs `AUTH_MISSING`, leaves package queued (`upload.status=auth_required`), **deletes nothing**, exits `2`. Invalid token -> `YOUTUBE_TOKEN_INVALID`, media kept.
- On confirmed upload: deletes only that asset's clip/slides inside `output/packages/<run_id>/` immediately, prunes empty dirs, cleans `output/tmp_a2z`, updates manifest `upload`/asset statuses, appends timestamped status to `output/a2z_pipeline.log`.
- Real YouTube upload requires a non-dry-run package: run `python3 scripts/platform_creator.py` (without `--dry-run`) first so `.mp4` clips exist; otherwise missing-media is reported and media stays untouched.
- Current dry-run packages (`--dry-run`) contain metadata + 4 carousel PNGs (~0.4 MB) and planned clip specs (~42.8 MB estimated for 3 clips) — no `.mp4` is rendered until a real run.

## 5. Outputs

In `output/` (single canonical copy; no automatic mirroring to `~/kai-assistant/outputs/` or `/sdcard/Download/KaiCartoon/`):
- `final_episode.mp4` (30:06, 1920x1080 30fps H.264+AAC 48k stereo, -14 LUFS, chunk-stitched) — full 20-40+ min release
- `scenes.json`, `episode.json`, `thumbnail.jpg`, `social_captions_ready.txt`, `upload_metadata.txt`
- `strategy.json`, `trend_brain_history.jsonl`, `a2z_pipeline.log` (A2Z brain + publish log)
- `packages/<run_id>/` — `youtube/`, `instagram/`, `facebook/`, `manifest.json`, `PACKAGE_SUMMARY.txt`; media auto-deleted after upload confirmation
- `music_brain_test_20s.mp4` + `music_brain_test_20s.log` (20s Music Brain mood test preview; `quality_test_20s.mp4` kept as legacy)
- `assets/bgm/<mood>/<mood>.mp3` + `assets/bgm/music_brain_manifest.json` (5-mood Music Brain cache, ~27 MB; `assets/bgm/bgm-tech-house.mp3` legacy fallback)
- `short_1.mp4`, `short_2.mp4`, `short_3.mp4` (1080x1920 legacy shorts if present)
- `pending_queue.json` (legacy), `cron_backup_pre_a2z.txt`
- preserved baseline/backup files: `final_5min.mp4`, `backups_pre_full_episode/` (old scenes/scripts/thumbnail/strategy), `backups_pre_mrbeast_rebuild/` (legacy stickman/ink-explainer artifacts).
