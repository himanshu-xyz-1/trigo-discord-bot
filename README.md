# Trigo Core — Archons~ Discord Bot

Modular Discord management, security, resource publishing, Disboard bump tracking, and Groq-powered AI chat bot built for the **Archons~** community server (`discord.py`).

---

## Features

- **AI General Chat (`trigo/ai_chat.py`):**
  - Responds naturally in `#general` and `#archons-chat` when `@Trigo` is mentioned or a user replies directly to the bot.
  - Multi-model automatic fallback on Groq (`openai/gpt-oss-120b` → `openai/gpt-oss-20b` → `qwen/qwen3.8-27b`) to maximize free-tier resilience.
  - Per-channel rolling context window (`maxlen=8`), per-user/channel cooldowns, and strict `@everyone`/`@here`/role-ping sanitization.
- **Auto-Moderation & Security (`trigo/moderation.py`):**
  - Anti-invite link deletion & logging.
  - Unicode `NFKC` normalizer + zero-width character stripping against fancy-font scam/spam bypasses.
  - Cross-channel burst / duplicate spam detection with automatic purge + timeout/ban.
  - Anti-mass mention guard (`> 4` mentions).
- **Slash Commands (`trigo/moderation.py`, `trigo/commands.py`):**
  - `/upload` — Interactive embed resource builder (multi-line modal, file attachment, and customizable link button).
  - `/clear`, `/kick`, `/ban`, `/timeout`, `/warn` — Role/permission-guarded staff moderation with `#logs` audit trail.
  - `/nextbump` — Live Disboard 2-hour cooldown status.
  - `/help` — Command & feature overview.
- **Audit Logging & Onboarding (`trigo/events.py`):**
  - Auto-assigns `Citizen` role on join, sends welcome embed in `#spawn` + casual welcome in `#general`, and logs joins/leaves in `#logs`.
  - Tracks deleted messages (with ghost-ping detection), edits (`Before`/`After`), and bulk deletes in `#chat-logs`.
- **Tickets & Persistent Views (`trigo/views.py`):**
  - One-click support ticket creation & close flow under `/07-help` (`TicketView`, `CloseTicketView`) and persistent self-role buttons (`SpawnRoleView`).
- **Disboard Bump Tracker (`trigo/bump.py`):**
  - Detects Disboard `/bump` completions, persists state to `data/bump_state.json`, and sends a 2-hour reminder ping automatically.

---

## Project Structure

```text
discord_bot/
├── main.py               # Bot factory and entrypoint
├── bot_main.py           # Backward-compatible launcher forwarding to main.py
├── requirements.txt      # Python dependencies
├── .env.example          # Environment variable template
├── .gitignore            # Excludes .env, runtime data, logs, and local archives
└── trigo/
    ├── __init__.py
    ├── config.py         # .env loader, guild/channel config, regexes, role helpers
    ├── ai_chat.py        # Groq AI chat client with model fallback & cooldowns
    ├── moderation.py     # Auto-mod shields & staff moderation slash commands
    ├── commands.py       # /upload, /nextbump, /help slash commands
    ├── views.py          # Persistent Role, Ticket & UploadEmbedModal UI views
    ├── bump.py           # Disboard bump detection & 2h reminder loop
    └── events.py         # Gateway events (#logs, #chat-logs, welcomes, on_ready)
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
   Fill in your credentials in `.env`:
   - `DISCORD_TOKEN` — Your Discord Bot token (enable **Server Members Intent** & **Message Content Intent** in the Discord Developer Portal).
   - `GROQ_API_KEY` — Free API key from [Groq Console](https://console.groq.com) for AI general chat.
   - `GUILD_ID` — Target Discord Guild/Server ID for fast slash command syncing.
   - `BOT_CMDS_CH_ID` — Channel ID for Disboard bump reminders.

4. **Start the bot**
   ```bash
   python main.py
   ```

> **Security Note:** Never commit `.env` or API keys to version control. On cloud hosting panels, set `DISCORD_TOKEN`, `GROQ_API_KEY`, `GUILD_ID`, and `BOT_CMDS_CH_ID` in your panel's Environment Variables (or upload your local `.env` securely outside Git).
