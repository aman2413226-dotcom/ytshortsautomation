# Shorts Bot: Game Shorts Automation (Version 1)

A free, self-hosted pipeline that finds trending and upcoming video games, builds a YouTube Short about them, asks for your approval on Telegram, and publishes **one Short per day** at a fixed time.

---

## 1. Goals and rules

| Rule | Value |
|---|---|
| Cost | Free. No paid APIs or services |
| Upload rate | 1 Short per day, at a fixed time |
| Queue size | Producer stops at **30** unpublished videos, resumes when the count drops |
| Approval | Every video needs your approval on Telegram before it can be published |
| Blocking | Video creation **never waits** for your approval |
| Content | Every Short has original text or voiceover added. No raw trailer re-uploads |
| First upload | Always `private` with `publishAt` set, so the copyright result can be checked |

---

## 2. How it works

Two independent loops share one SQLite database. Neither waits for the other.

```
PRODUCER (every few hours)                 PUBLISHER (once a day, fixed time)
  stock = awaiting_review + approved        take oldest 'approved' video
  if stock >= 30: do nothing                upload as private + publishAt
  else: make ONE video                      mark 'published'
        send it to Telegram                 if none approved: ping you
        (do not wait)

YOU (Telegram, any time): Approve / Reject / Edit title  ->  only changes a status in the DB
```

### Video status flow

```
discovered -> fetched -> clipped -> edited -> awaiting_review
          -> approved -> scheduled -> published
                     \-> rejected
(any step can also end in: failed, expired)
```

**Stock** = videos in `awaiting_review` + `approved`. Rejected, failed, and expired videos do not count, so they trigger a replacement automatically.

---

## 3. Tech stack by part

| Part | Tools | Why |
|---|---|---|
| Language | Python 3.11+ | Best ecosystem for all parts below |
| Database / queue | SQLite (`sqlite3` or SQLAlchemy) | Single file, no server, survives restarts |
| Scheduler | APScheduler (or cron) | Runs the two loops |
| Game data | IGDB API, Steam Store API (`requests`) | Release dates, popularity, trailers |
| Trend signal (bonus) | `pytrends`, Reddit via `praw` | Optional extra ranking signals |
| Downloading | `requests`, `yt-dlp` (only if terms allow) | Fetch trailers from approved sources |
| Clipping | FFmpeg, PySceneDetect | Cut best 5-8 seconds, crop to 9:16 |
| Editing | FFmpeg, MoviePy, Pillow | Text overlays, transitions, music, thumbnail |
| Voice | Piper (offline TTS), `edge-tts` as backup | Free voiceover |
| Captions (optional) | `faster-whisper` | Auto subtitles |
| Text generation | Ollama with Llama 3 or Qwen | Titles, hooks, descriptions, tags |
| Approval | `python-telegram-bot` | Free mobile UI with buttons |
| Upload | YouTube Data API v3 + `google-api-python-client` | Upload and schedule |
| Storage | Local folders (Google Drive optional) | Simple, no API needed |
| Dashboard (optional, last) | FastAPI + plain HTML | View queue only |
| Config | `.env` + `python-dotenv`, `config.yaml` | Keep keys out of code |

---

## 4. APIs: where to get them

| Service | What for | Where to get it | Notes |
|---|---|---|---|
| **YouTube Data API v3** | Upload and schedule | Google Cloud Console: create a project, enable "YouTube Data API v3", create an OAuth client (Desktop app) | Free. Default quota is 10,000 units/day and an upload costs about 1,600. **Unaudited projects force uploads to private**, so apply for the compliance audit in Step 0 |
| **IGDB** | Upcoming game data | Create a Twitch developer account at dev.twitch.tv, register an application, get Client ID and Secret | Free, about 4 requests/sec. Terms favor non-commercial use, so re-read them if you monetize |
| **Steam Store API** | Release info, trailers, prices | No key. Endpoints like `store.steampowered.com/api/appdetails?appids=ID` | Unofficial and rate-limited, so cache results |
| **Telegram Bot API** | Approval interface | Message `@BotFather` on Telegram, run `/newbot` | Free, no meaningful limits |
| **Reddit API** (optional) | Buzz signal | reddit.com/prefs/apps | Access may need approval. Treat as optional |
| **pytrends** (optional) | Google Trends signal | `pip install pytrends`, no key | Unofficial and can break. Bonus signal only |

**Local tools, no API:** FFmpeg (ffmpeg.org), PySceneDetect (scenedetect.com), Ollama (ollama.com), Piper, faster-whisper.

> Limits and terms change. Check each provider's current page before relying on it.

### Free asset sources (music and extra visuals)

YouTube Audio Library, Pixabay Music, Free Music Archive, Pexels, Pixabay, Mixkit, Wikimedia Commons. Store the license info with every file.

---

## 5. Folder structure

```
shorts-bot/
├─ README.md
├─ requirements.txt
├─ .env.example              # API keys template (never commit .env)
├─ config.yaml               # queue size, publish time, templates, thresholds
├─ main.py                   # starts scheduler with producer and publisher loops
│
├─ core/
│  ├─ db.py                  # SQLite connection, schema, helper queries
│  ├─ models.py              # Video, Game, Status definitions
│  ├─ queue.py               # stock count, 30-cap rule, status transitions
│  ├─ config.py              # loads .env and config.yaml
│  └─ logger.py              # file + console logging
│
├─ discover/
│  ├─ igdb.py                # upcoming and popular games
│  ├─ steam.py               # top sellers, wishlists, trailer URLs
│  ├─ reddit.py              # optional buzz signal
│  └─ ranker.py              # popularity + release proximity + novelty score
│
├─ fetch/
│  ├─ downloader.py          # approved sources only
│  └─ sources.py             # source whitelist and license/credit records
│
├─ clip/
│  ├─ scenes.py              # PySceneDetect highlight picking
│  └─ crop.py                # 9:16 reframing with FFmpeg
│
├─ script/
│  ├─ ollama_client.py       # local LLM calls
│  ├─ prompts.py             # title, hook, description, tags prompts
│  └─ metadata.py            # assembles title, description, credits, tags
│
├─ edit/
│  ├─ templates/             # one config per Short format
│  │  ├─ weekly_releases.yaml
│  │  ├─ coming_soon.yaml
│  │  └─ trending_top3.yaml
│  ├─ renderer.py            # builds the final MP4 from a template
│  ├─ voice.py               # Piper / edge-tts voiceover
│  ├─ captions.py            # optional subtitles
│  └─ thumbnail.py           # Pillow thumbnail
│
├─ review/
│  └─ telegram_bot.py        # sends previews, handles Approve/Reject/Edit
│
├─ publish/
│  ├─ youtube_auth.py        # OAuth flow, token storage
│  ├─ youtube_upload.py      # upload + publishAt scheduling
│  └─ publisher.py           # daily "pick oldest approved" job
│
├─ dashboard/                # optional, last step
│  ├─ app.py                 # FastAPI
│  └─ static/index.html
│
├─ assets/
│  ├─ music/                 # free-license tracks with license notes
│  ├─ fonts/
│  └─ overlays/
│
├─ data/
│  ├─ db.sqlite
│  ├─ raw/                   # downloads (deleted after final render)
│  ├─ clips/
│  ├─ output/                # finished MP4s and thumbnails
│  └─ logs/
│
└─ tests/
   ├─ test_queue.py          # 30-cap logic
   ├─ test_ranker.py
   └─ test_publisher.py
```

---

## 6. Database schema (starting point)

```sql
CREATE TABLE videos (
  id            INTEGER PRIMARY KEY,
  game_id       TEXT,            -- IGDB or Steam id
  game_name     TEXT,
  template      TEXT,            -- weekly_releases, coming_soon, ...
  status        TEXT,            -- see status flow
  title         TEXT,
  description   TEXT,
  tags          TEXT,            -- comma separated
  file_path     TEXT,            -- final MP4
  thumb_path    TEXT,
  source_url    TEXT,
  publisher     TEXT,
  license_note  TEXT,
  created_at    TEXT,
  expires_at    TEXT,            -- NULL for evergreen content
  publish_at    TEXT,            -- scheduled slot
  youtube_id    TEXT,
  error         TEXT
);

CREATE TABLE featured_log (      -- novelty: avoid repeating a game
  game_id TEXT, featured_at TEXT
);
```

---

## 7. Build steps

Finish each step and meet its **Done when** check before starting the next one.

### Step 0: Accounts and setup (do first, some are slow)
- [ ] Install Python 3.11+, FFmpeg, Ollama (pull one model, e.g. `llama3`)
- [ ] Create the project folders and a virtual environment
- [ ] Create a Google Cloud project, enable YouTube Data API v3, create OAuth credentials
- [ ] **Apply for the YouTube API compliance audit** (can take weeks, so start now)
- [ ] Create a Twitch developer app (for IGDB)
- [ ] Create a Telegram bot with BotFather and note your chat ID
- [ ] Fill in `.env` from `.env.example`

**Done when:** every key is in `.env` and `ffmpeg -version` and `ollama list` both work.

### Step 1: Database and queue loops (no video yet)
- [ ] `core/db.py`: create the schema
- [ ] `core/queue.py`: `stock_count()`, `can_produce()`, status transitions
- [ ] `main.py`: producer loop creates **fake** videos, publisher loop "publishes" the oldest approved fake one
- [ ] Simple CLI command to approve a fake video by id (replaces Telegram for now)
- [ ] Tests for the 30-cap logic

**Done when:** the producer fills the queue to 30 and stops, the publisher takes one a day, and the producer resumes by itself when a slot opens. Restarting the program mid-run loses nothing.

### Step 2: Discovery and ranking
- [ ] `discover/igdb.py` and `discover/steam.py` return upcoming and popular games
- [ ] Cache API responses to respect rate limits
- [ ] `ranker.py`: score = popularity + release proximity + novelty (skip games featured in the last 14 days)
- [ ] Store results in the database

**Done when:** running one command prints a ranked top 10 of games, and a game featured yesterday drops down the list.

### Step 3: Fetch and clip
- [ ] `fetch/sources.py`: whitelist of allowed domains, with license and credit info saved per file
- [ ] `fetch/downloader.py`: get one trailer for a chosen game
- [ ] `clip/scenes.py`: pick the best 5-8 second segments
- [ ] `clip/crop.py`: crop to 9:16 (1080x1920)

**Done when:** for any ranked game you get a clean 9:16 clip on disk, and its source URL and publisher are saved in the database.

### Step 4: Edit and render (first template)
- [ ] `edit/templates/weekly_releases.yaml`: layout, text positions, clip count
- [ ] `edit/renderer.py`: text overlays (name, date, platform, price), transitions, music bed
- [ ] `edit/voice.py`: Piper voiceover
- [ ] Delete raw downloads after the final MP4 exists

**Done when:** one command produces a finished Short for one template that you would be happy to watch on your phone.

### Step 5: Metadata and thumbnail
- [ ] `script/ollama_client.py` and `prompts.py`: 3 title options, a hook line, a description
- [ ] `metadata.py`: title under 70 characters (game name first), description with auto credits and hashtags (`#Shorts #Gaming`), tags
- [ ] `edit/thumbnail.py`: Pillow thumbnail (lowest priority, simple is fine)

**Done when:** each rendered video has a title, description, tags, and thumbnail saved in the database, with credits filled from the stored source record.

### Step 6: Telegram review
- [ ] `review/telegram_bot.py`: send the video preview with Approve / Reject / Edit title buttons
- [ ] Buttons only update the status in the database
- [ ] Rejected videos free up a queue slot

**Done when:** a new video appears on your phone, one tap approves it, and the producer keeps working while you haven't answered.

### Step 7: YouTube publisher
- [ ] `publish/youtube_auth.py`: OAuth login once, token saved
- [ ] `publish/youtube_upload.py`: upload as `private` with `publishAt`, set title, description, tags, thumbnail
- [ ] `publish/publisher.py`: daily job takes the oldest approved video, uploads it, saves the YouTube id, marks it `scheduled` then `published`
- [ ] If nothing is approved, skip and message you on Telegram

**Done when:** a real test video is uploaded privately and goes public automatically at the scheduled time. (If the audit is still pending, it will stay private. That is a YouTube limit, not a bug.)

### Step 8: Hardening
- [ ] Expiry: delete time-sensitive videos (e.g. "releasing this week") that go stale in the queue
- [ ] Retries and clear error messages for failed downloads, renders, and uploads
- [ ] Telegram alerts for failures and for an empty approved queue
- [ ] Disk cleanup and log rotation
- [ ] Run the app as a service (systemd, Task Scheduler, or a free Oracle Cloud VM) so it survives reboots

**Done when:** the system runs for 7 days unattended and every failure produced a clear Telegram message instead of a silent stop.

### Step 9: More templates and optional dashboard
- [ ] Add `coming_soon` and `trending_top3` templates
- [ ] Optional: FastAPI dashboard showing the queue (X of 30), scheduled times, and errors
- [ ] Optional: reorder queue, edit titles in the browser

**Done when:** you have at least 3 formats rotating and, if you built it, the dashboard matches the database.

---

## 8. Content and copyright rules (built into the code)

1. **Source whitelist:** only approved domains (Steam, publisher press kits, official channels) can enter the pipeline.
2. **Always add value:** every Short includes generated text or voiceover. Never post a raw trailer.
3. **Credit automatically:** description always lists the game, publisher, and source.
4. **Private first:** upload as private, check YouTube Studio's copyright result, then it goes public.
5. **No leaks or unannounced footage.**
6. **Check publisher policies:** some (e.g. Nintendo) are stricter than others.
7. **Music:** only free-license tracks, with the license noted in `assets/music/`.

Content ID claims and strikes can still happen. A human approval step is your final safeguard.

---

## 9. Known risks

| Risk | Plan |
|---|---|
| YouTube audit delay | Apply in Step 0, build everything else meanwhile |
| Unofficial APIs (Steam, pytrends) break | Cache data, keep IGDB as primary, treat pytrends as optional |
| Stale content in a 30-video queue | `expires_at` per video, prefer evergreen formats |
| Review backlog | Telegram makes review a 10-second tap, and the publisher alerts you when nothing is approved |
| Copyright claims | Whitelist, added commentary, private-first check |
| PC off at publish time | `publishAt` makes YouTube release on schedule even when your machine is off |

---

## 10. Quick start (after Step 0)

```bash
git clone <your-repo> shorts-bot && cd shorts-bot
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # fill in your keys
python main.py
```

### Suggested `requirements.txt`

```
requests
python-dotenv
pyyaml
apscheduler
python-telegram-bot
google-api-python-client
google-auth-oauthlib
scenedetect[opencv]
moviepy
pillow
faster-whisper
edge-tts
praw
pytrends
fastapi
uvicorn
```

---

## 11. Progress tracker

| Step | Name | Status |
|---|---|---|
| 0 | Accounts and setup | not started |
| 1 | Database and queue loops | not started |
| 2 | Discovery and ranking | not started |
| 3 | Fetch and clip | not started |
| 4 | Edit and render | not started |
| 5 | Metadata and thumbnail | not started |
| 6 | Telegram review | not started |
| 7 | YouTube publisher | not started |
| 8 | Hardening | not started |
| 9 | More templates and dashboard | not started |
