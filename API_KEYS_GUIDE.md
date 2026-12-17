# Remaining API Keys Setup Guide

`GROQ_API_KEY` is already set in your `.env`. Here is how to get the remaining keys and credentials.

---

## 1. IGDB API (`IGDB_CLIENT_ID` & `IGDB_CLIENT_SECRET`)

IGDB is powered by Twitch, so you create a Twitch developer app:

1. Go to [dev.twitch.tv/console](https://dev.twitch.tv/console) and sign in (create a Twitch account if needed).
2. Click **Register Your Application**.
3. Fill in:
   - **Name:** `ShortsBot` (or any unique name)
   - **OAuth Redirect URLs:** `http://localhost`
   - **Category:** `Application Integration`
4. Click **Create**, then click **Manage** on your new app.
5. Copy the **Client ID**.
6. Click **New Secret**, confirm, and copy the **Client Secret** (shown only once).
7. Add both to `.env`:
   ```env
   IGDB_CLIENT_ID=your_client_id_here
   IGDB_CLIENT_SECRET=your_client_secret_here
   ```

---

## 2. Telegram Bot (`TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID`)

### Get the Bot Token
1. Open Telegram and search for **@BotFather**.
2. Send `/newbot`.
3. Choose a display name (e.g. `Shorts Bot`) and a username ending in `bot` (e.g. `peaceby_my_shorts_approval_bot`).
4. Copy the **HTTP API token** it gives you.

### Get your Chat ID
1. Search for **@userinfobot** on Telegram.
2. Send it any message (e.g. `/start`).
3. Copy your **Id** (a number).
4. Open your new bot's chat in Telegram and press **Start** so it can message you.

### Add both to `.env`
```env
TELEGRAM_BOT_TOKEN=123456789:ABCdef...
TELEGRAM_CHAT_ID=987654321
```

---

## 3. YouTube Data API v3 (`client_secret.json`)

1. Go to [console.cloud.google.com](https://console.cloud.google.com) and create a **New Project** (e.g. `ShortsBot`).
2. Go to **APIs & Services → Library**, search for **YouTube Data API v3**, and click **Enable**.
3. Go to **APIs & Services → OAuth consent screen**:
   - Choose **External**, fill in app name & your email, and add scope `https://www.googleapis.com/auth/youtube.upload`.
   - Under **Test users**, add your own Google/YouTube email.
   - *(Important)* Submit for **Verification / Compliance Audit** as early as possible — unaudited projects force all uploaded videos to stay `private`.
4. Go to **APIs & Services → Credentials → + Create Credentials → OAuth client ID**.
5. Choose **Desktop app**, name it (e.g. `ShortsBot Desktop`), and click **Create**.
6. Click **Download JSON**, rename the file to `client_secret.json`, and place it in the project root folder (`ytshortsautomation/client_secret.json`).

---

## 4. Reddit API (Optional)

Only needed if you want Reddit buzz as an extra ranking signal:

1. Go to [reddit.com/prefs/apps](https://www.reddit.com/prefs/apps).
2. Click **create another app...** → choose **script** → set redirect URI to `http://localhost:8080`.
3. Add `REDDIT_CLIENT_ID` and `REDDIT_CLIENT_SECRET` to `.env`.
