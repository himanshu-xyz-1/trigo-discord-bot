# Revo Core — Multi-Server Discord Bot & Owner Dashboard

Modular Discord security, moderation, automation, ticketing, Disboard bump tracking, temp voice rooms, Groq AI chat, self-diagnostics (`/health check`), and an Owner-only Web Dashboard (`aiohttp` + `frontend/`).

---

## Features

- **Owner Web Dashboard (`trigo/dashboard.py`, `frontend/`):**
  - Red / Black / White UI (`#B4141E` / `#0A0A0C` / `#FFFFFF`) with password login (`/dashboard`) and optional Discord OAuth2 (`OWNER_ID` restricted).
  - Live controls for Bot Identity, Security toggles, Channels & Roles, Spam Whitelist, YouTube alerts, Sticky messages, Bump notifications, Temp VC hub, Support Ticket panels, AI settings, Embed publishing, Live logs, and `/health check`.
- **Multi-Server Setup & Self-Diagnostics (`/setup`, `/health check`, `/ticketpanel`):**
  - Per-server configuration persisted in `data/guild_configs.json` (zero single-server hardcodes).
  - `/health check` verifies intents, background loops, storage writability, permissions, role hierarchy, channel write access, Groq API, and YouTube RSS feeds live.
- **Security & Moderation (`trigo/moderation.py`, `trigo/security.py`, `trigo/owner_shield.py`):**
  - Anti-Invite, `NFKC` scam shield, cross-channel burst guard (scoped per `(guild_id, user_id)`), `/whitelist` exemption roles, Anti-Nuke audit guard, Anti-Raid flood quarantine, and Owner Abuse Shield.
- **Automation, Temp VC, Tickets & AI (`trigo/automation.py`, `trigo/temp_vc.py`, `trigo/views.py`, `trigo/bump.py`, `trigo/ai_chat.py`):**
  - Per-guild YouTube RSS alerts (`/setyoutube`), sticky bottom messages (`/sticky`), Join-to-Create Temp VCs (`/setup-tempvc`), Support Tickets + `.html` transcripts, Disboard bump reminders (`/nextbump`), and `@Revo` Groq AI chat.

---

## Running

```bash
pip install -r requirements.txt
cp .env.example .env
python main.py
```
