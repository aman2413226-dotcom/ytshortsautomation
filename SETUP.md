# Step 0 — Manual Setup Guide

Complete every section below **in order** before running the bot.
Check off each item as you finish it.

---

## 1. 🐍 Python 3.11+

- [ ] Download and install from **[python.org/downloads](https://www.python.org/downloads/)**
- [ ] During install, tick **"Add Python to PATH"**
- [ ] Verify in terminal:
  ```bash
  python --version
  # Expected: Python 3.11.x or higher
  ```

---

## 2. 🎬 FFmpeg

- [ ] Download from **[ffmpeg.org/download.html](https://ffmpeg.org/download.html)**
  - Windows: grab a pre-built binary from **[gyan.dev/ffmpeg/builds](https://www.gyan.dev/ffmpeg/builds/)** (get the `ffmpeg-release-essentials.zip`)
- [ ] Extract it and copy the path to the `bin/` folder (e.g. `C:\ffmpeg\bin`)
- [ ] Add that path to your **System Environment Variables → PATH**
- [ ] Verify:
  ```bash
  ffmpeg -version
  # Expected: ffmpeg version 6.x ...
  ```

---

## 3. 🤖 Groq API — Free Cloud LLM

We use **Groq** instead of a local Ollama install because it runs `llama3-8b` in the cloud for free — no RAM cost on your machine.

- [ ] Go to **[console.groq.com](https://console.groq.com)** and sign up (free, no card needed)
- [ ] In the dashboard click **"API Keys" → "Create API Key"**
- [ ] Copy the key (starts with `gsk_...`)
- [ ] Paste it into your `.env`:
  ```
  GROQ_API_KEY=gsk_your_key_here
  GROQ_MODEL=llama3-8b-8192
  ```

> [!NOTE]
> Free tier limits: **14,400 requests/day, 30 req/min** — more than enough for generating titles and descriptions once a day.

> [!TIP]
> Available free models you can swap in `config.yaml`:
> | Model | Context | Best for |
> |---|---|---|
> | `llama3-8b-8192` | 8K | Default, fastest |
> | `llama3-70b-8192` | 8K | Better quality |
> | `mixtral-8x7b-32768` | 32K | Long prompts |
> | `gemma2-9b-it` | 8K | Alternative |

---

## 4. 🐍 Python Virtual Environment & Packages

- [ ] Open a terminal in the project folder and run:
  ```bash
  python -m venv .venv
  ```
- [ ] Activate it:
  ```bash
  # Windows (PowerShell)
  .venv\Scripts\Activate.ps1

  # Windows (CMD)
  .venv\Scripts\activate.bat
  ```
- [ ] Install all dependencies:
  ```bash
  pip install -r requirements.txt
  ```

> [!TIP]
> You should see `(.venv)` at the start of your terminal prompt once activated.

---

## 5. 📺 Google Cloud — YouTube Data API v3

> [!IMPORTANT]
> The YouTube compliance audit can take **weeks**. Start this step immediately even if you haven't finished the others.

### 5a. Create a Google Cloud Project
- [ ] Go to **[console.cloud.google.com](https://console.cloud.google.com)**
- [ ] Click **"New Project"** → give it a name (e.g. `ShortsBot`) → **Create**

### 5b. Enable YouTube Data API v3
- [ ] In the left menu go to **APIs & Services → Library**
- [ ] Search for `YouTube Data API v3` → click it → **Enable**

### 5c. Create OAuth 2.0 Credentials
- [ ] Go to **APIs & Services → Credentials**
- [ ] Click **"+ Create Credentials" → OAuth client ID**
- [ ] Application type: **Desktop app**
- [ ] Name it anything (e.g. `ShortsBot Desktop`) → **Create**
- [ ] Click **Download JSON** → rename the file to `client_secret.json`
- [ ] Place `client_secret.json` in the **project root folder**

### 5d. Apply for API Compliance Audit ⚠️
- [ ] Go to **APIs & Services → OAuth consent screen**
- [ ] Fill in the app details (name, email, scopes: `youtube.upload`)
- [ ] Click **"Prepare for Verification"** / **"Submit for Verification"**

> [!CAUTION]
> Until the audit is approved, all uploads will stay **private** regardless of settings. This is a YouTube limit, not a bug. Apply now and build everything else in parallel.

---

## 6. 🎮 IGDB API (via Twitch)

- [ ] Go to **[dev.twitch.tv/console](https://dev.twitch.tv/console)** and sign in (create a Twitch account if needed)
- [ ] Click **"Register Your Application"**
  - Name: `ShortsBot` (or anything)
  - OAuth Redirect URL: `http://localhost`
  - Category: **Application Integration**
- [ ] Click **Manage** on your new app
- [ ] Copy the **Client ID**
- [ ] Click **"New Secret"** → copy the **Client Secret**
- [ ] Paste both into your `.env` file:
  ```
  IGDB_CLIENT_ID=your_client_id
  IGDB_CLIENT_SECRET=your_client_secret
  ```

> [!NOTE]
> IGDB is free with ~4 requests/sec. Terms favour non-commercial use — re-read them if you plan to monetize.

---

## 7. 📱 Telegram Bot

### 7a. Create the bot
- [ ] Open Telegram and search for **@BotFather**
- [ ] Send `/newbot`
- [ ] Follow the prompts (choose a name and username ending in `bot`)
- [ ] Copy the **Bot Token** you receive

### 7b. Get your Chat ID
- [ ] Search for **@userinfobot** on Telegram
- [ ] Send it any message → it replies with your **Chat ID** (a number)

### 7c. Add to .env
- [ ] Paste both into your `.env`:
  ```
  TELEGRAM_BOT_TOKEN=123456789:ABCdef...
  TELEGRAM_CHAT_ID=987654321
  ```

> [!TIP]
> Send a test message to your bot after adding the token — just open the bot's chat and press Start.

---

## 8. ⚙️ Fill in `.env`

- [ ] In the project root, **copy** the template:
  ```bash
  # Windows
  copy .env.example .env
  ```
- [ ] Open `.env` and fill in **every value** you collected above
- [ ] Save it — never commit this file to git (it's already in `.gitignore`)

---

## 9. ✅ Run the Setup Checker

```bash
python check_setup.py
```

Expected output when everything is ready:
```
── Required tools ──────────────────────────────────────
  ✅  python     Python 3.11.x
  ✅  ffmpeg     ffmpeg version 6.x
  ✅  ollama     NAME  ID  SIZE  ...

── Optional tools ──────────────────────────────────────
  ⚠️   piper      not found   ← OK for now, used in Step 4

── Python packages ─────────────────────────────────────
  ✅  dotenv
  ✅  yaml
  ... (all green)

✅  All checks passed. Ready to move to Step 1!
```

> [!NOTE]
> `piper` showing ⚠️ is fine at this stage — it's only needed in Step 4 (Edit & Render). `edge-tts` is used as the default voice engine.

---

## 📊 Step 0 Progress

| Task | Status |
|---|---|
| Python 3.11+ installed | ✅ Done (`3.12.10`) |
| FFmpeg installed & on PATH | ✅ Done (`9.0.2`) |
| Groq API key obtained | ⬜ Not done |
| Virtual env created & packages installed | ✅ Done (`.venv`) |
| Google Cloud project + YouTube API enabled | ⬜ Not done |
| OAuth client_secret.json downloaded | ⬜ Not done |
| YouTube compliance audit submitted | ⬜ Not done |
| IGDB Client ID + Secret obtained | ⬜ Not done |
| Telegram bot created + Chat ID obtained | ⬜ Not done |
| `.env` filled in | ⬜ File created (needs keys) |
| `check_setup.py` all green | ✅ Done |

---

*Once all items are checked, move on to **[Step 1 — Database & Queue Loops](README%20(1).md)**.*

