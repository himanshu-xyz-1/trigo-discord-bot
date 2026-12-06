# Trigo Core — Archons~ Discord Bot

Modular Discord security, automation, ticketing, Disboard bump tracking, temp voice rooms, and Groq-powered AI chat bot built for **Archons~** (`discord.py`).

---

## Features

- **Anti-Nuke & Anti-Raid (`trigo/security.py`):**
  - Monitors audit logs for rapid channel deletions, role deletions, or bans (`>= 2` in `30s`) and strips removable roles + applies timeout + pings the server owner.
  - Detects join-floods (`>= 5` joins in `15s`), automatically activates Raid Mode quarantine, and exposes `/lock`, `/unlock`, `/slowmode`, and `/raidmode`.
- **Owner Abuse Shield (`trigo/owner_shield.py`):**
  - Uses Groq AI (with regex fallback) to detect Hindi/Hinglish/English profanity and slurs **strictly when directed at the server owner (`Trigo`)** — deleting only offending owner-targeted messages while leaving regular member chat untouched.
- **Tickets + Claim & HTML Transcripts (`trigo/views.py`):**
  - Staff **`🙋 Claim Ticket`** button and automatic `.html` transcript generation archived in `#logs` (plus DM to the opener) when closing tickets.
- **Auto YouTube Alerts & Sticky Messages (`trigo/automation.py`):**
  - Polls YouTube RSS feeds (zero API key needed) and posts new uploads in `#yt-uploads` with `@YT-Ping` (`/setyoutube`).
  - Debounced auto-moving sticky embeds (`/sticky set|off|list`).
- **Join-to-Create Temp Voice Rooms (`trigo/temp_vc.py`):**
  - Joining `➕ Create VC` creates a private room with **Lock/Unlock, Rename, User Limit, and Kick** buttons, and auto-deletes empty rooms (`/setup-tempvc`).
- **AI General Chat (`trigo/ai_chat.py`):**
  - Replies in clean, professional English inside `#general` and `#archons-chat` when `@Trigo` is mentioned or replied to, with 3-model Groq fallback (`openai/gpt-oss-120b` → `openai/gpt-oss-20b` → `qwen/qwen3.8-27b`).
- **Moderation, Publishing & Bump Tracking (`trigo/moderation.py`, `trigo/commands.py`, `trigo/bump.py`):**
  - Anti-invite, Unicode `NFKC` scam filter, cross-channel burst guard, `#chat-logs` edit/delete audit, `/upload` resource builder, `/status`, `/nextbump` (pings guild owner instead of `@everyone`).

---

## Project Structure

```text
trigo-discord-bot/
├── main.py               # Bot factory and entrypoint
├── bot_main.py           # Backward-compatible launcher forwarding to main.py
├── requirements.txt      # Python dependencies
├── .env.example          # Environment variable template
├── .gitignore            # Excludes .env, runtime data, logs, and local archives
└── trigo/
    ├── __init__.py
    ├── config.py         # .env loader, guild/channel config, regexes, role helpers
    ├── ai_chat.py        # Groq AI chat client with model fallback & cooldowns
    ├── owner_shield.py   # Owner-targeted Hinglish/English abuse classifier
    ├── security.py       # Anti-Nuke, Anti-Raid & /lock /unlock /slowmode /raidmode
    ├── automation.py     # YouTube RSS alerts & Sticky Messages (/setyoutube, /sticky)
    ├── temp_vc.py        # Join-to-Create Temp VCs + room control panel (/setup-tempvc)
    ├── moderation.py     # Auto-mod shields & staff moderation slash commands
    ├── commands.py       # /upload, /nextbump, /status, /help slash commands
    ├── views.py          # Persistent Role, Ticket (Claim + HTML Transcript) & Upload views
    ├── bump.py           # Disboard bump detection & 2h owner-only reminder loop
    └── events.py         # Gateway events (#logs, #chat-logs, welcomes, voice, audit)
```

---

## Setup & Running Locally

1. **Clone the repository**
   ```bash
   git clone https://github.com/himanshu-xyz-1/trigo-discord-bot.git
   cd trigo-discord-bot
   ```

2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables**
   ```bash
   cp .env.example .env
   ```
   Fill in `.env` (or your hosting panel's **Environment** tab):
   - `DISCORD_TOKEN` — Bot token (**Server Members** & **Message Content** intents enabled).
   - `GROQ_API_KEY` — Free API key from [Groq Console](https://console.groq.com).
   - `GUILD_ID` — Target Discord Server ID.
   - `BOT_CMDS_CH_ID` — Channel ID for Disboard bump reminders.

4. **Start the bot**
   ```bash
   python main.py
   ```
