"""Live self-diagnostic health check command (/health check) for any Discord server."""

import math
import os
import tempfile
import aiohttp
import discord

from .automation import fetch_latest_youtube_video, get_guild_yt_state
from .config import (
    DATA_DIR,
    DEFAULT_CHAT_LOG_CHANNEL_NAMES,
    DEFAULT_LOG_CHANNEL_NAMES,
    GROQ_API_KEY,
    get_guild_config,
    get_whitelist_role_ids,
    resolve_text_channel,
)


async def _probe_groq_api() -> tuple[str, str]:
    if not GROQ_API_KEY:
        return "WARN", "GROQ_API_KEY missing (AI Chat off; Owner Shield uses regex fallback)"

    timeout = aiohttp.ClientTimeout(total=6)
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "User-Agent": "TrigoHealthCheck/1.0"}
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get("https://api.groq.com/openai/v1/models", headers=headers) as resp:
                if resp.status == 200:
                    return "PASS", "Groq API reachable & key valid"
                if resp.status in (401, 403):
                    return "FAIL", f"Groq API rejected key (HTTP {resp.status})"
                return "WARN", f"Groq API returned HTTP {resp.status}"
    except Exception as e:
        return "WARN", f"Groq API unreachable ({type(e).__name__})"


def _probe_data_dir() -> tuple[str, str]:
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=DATA_DIR, prefix=".hc_", delete=True) as tmp:
            tmp.write(b"ok")
            tmp.flush()
        return "PASS", "Storage directory writable"
    except Exception as e:
        return "FAIL", f"Storage directory not writable: {e}"


def _format_list(items: list[str], empty_text: str) -> str:
    if not items:
        return empty_text
    text = "\n".join(items)
    if len(text) <= 1000:
        return text
    trimmed = []
    total = 0
    for line in items:
        if total + len(line) + 30 > 1000:
            trimmed.append(f"...and {len(items) - len(trimmed)} more")
            break
        trimmed.append(line)
        total += len(line) + 1
    return "\n".join(trimmed)


async def run_guild_healthcheck(bot: discord.Client, guild: discord.Guild) -> discord.Embed:
    """Run live checks for intents, loops, permissions, channels, roles, and external APIs."""
    passed: list[str] = []
    warnings: list[str] = []
    failures: list[str] = []
    fixes: list[str] = []

    def record(status: str, msg: str, fix: str | None = None) -> None:
        if status == "PASS":
            passed.append(f"✅ {msg}")
        elif status == "WARN":
            warnings.append(f"⚠️ {msg}")
            if fix:
                fixes.append(f"• {fix}")
        else:
            failures.append(f"❌ {msg}")
            if fix:
                fixes.append(f"• {fix}")

    # 1. Gateway & Intents
    lat = bot.latency
    if math.isfinite(lat):
        ms = round(lat * 1000)
        record("WARN" if ms > 500 else "PASS", f"Gateway Latency: `{ms} ms`", "High latency (>500ms); host connection may be slow." if ms > 500 else None)
    else:
        record("WARN", "Gateway Latency: measuring...")

    record("PASS" if bot.intents.members else "FAIL", "Server Members Intent", "Enable **Server Members Intent** in Discord Developer Portal.")
    record("PASS" if bot.intents.message_content else "FAIL", "Message Content Intent", "Enable **Message Content Intent** in Discord Developer Portal.")

    # 2. Storage & Background Loops
    st_status, st_msg = _probe_data_dir()
    record(st_status, st_msg, "Check file permissions on the bot's `data/` folder." if st_status != "PASS" else None)

    bg_loops = getattr(bot, "_bg_loops", {})
    for loop_name, loop_obj in bg_loops.items():
        if loop_obj.is_running():
            record("PASS", f"Loop `{loop_name}` running")
        else:
            record("FAIL", f"Loop `{loop_name}` is stopped", "Restart the bot process to recover background tasks.")

    # 3. Bot Permissions & Hierarchy
    me = guild.me
    if me is None:
        record("FAIL", "Bot member object unavailable in guild cache")
    else:
        perms = me.guild_permissions
        critical_perms = (
            ("send_messages", "Send Messages"),
            ("embed_links", "Embed Links"),
            ("read_message_history", "Read Message History"),
            ("attach_files", "Attach Files"),
            ("manage_messages", "Manage Messages"),
        )
        recommended_perms = (
            ("moderate_members", "Timeout Members"),
            ("kick_members", "Kick Members"),
            ("ban_members", "Ban Members"),
            ("manage_channels", "Manage Channels"),
            ("manage_roles", "Manage Roles"),
            ("view_audit_log", "View Audit Log"),
            ("move_members", "Move Members"),
        )
        missing_crit = [label for attr, label in critical_perms if not getattr(perms, attr, False)]
        missing_rec = [label for attr, label in recommended_perms if not getattr(perms, attr, False)]

        if missing_crit:
            record("FAIL", f"Missing critical permissions: `{', '.join(missing_crit)}`", "Grant missing core permissions to the bot's role.")
        else:
            record("PASS", "Core messaging & auto-mod permissions granted")

        if missing_rec:
            record("WARN", f"Missing optional/security permissions: `{', '.join(missing_rec)}`", "Grant these permissions for full Anti-Nuke, Temp-VC, Ticket & Moderation support.")
        else:
            record("PASS", "All security, Temp-VC & moderation permissions granted")

        if me.top_role.position <= 1 and len(guild.roles) > 2:
            record("WARN", f"Bot top role (`{me.top_role.name}`) is near the bottom", "Move the bot's role higher in Server Settings -> Roles so it can moderate/assign roles.")

        # 4. Per-Guild Config, Roles & Channels
        cfg = get_guild_config(guild.id)

        def check_channel(key: str, fallbacks: tuple[str, ...], label: str, required_for: str | None = None, require_files: bool = False):
            ch = resolve_text_channel(guild, key, fallbacks)
            if ch is None:
                if required_for:
                    record("WARN", f"{label}: not configured", required_for)
                return None
            cperms = ch.permissions_for(me)
            missing = []
            if not cperms.view_channel:
                missing.append("View Channel")
            if not cperms.send_messages:
                missing.append("Send Messages")
            if not cperms.embed_links:
                missing.append("Embed Links")
            if require_files and not cperms.attach_files:
                missing.append("Attach Files")
            if missing:
                record("FAIL", f"{label} ({ch.mention}) missing `{', '.join(missing)}`", f"Allow bot permissions in {ch.mention}.")
            else:
                record("PASS", f"{label}: {ch.mention} writable")
            return ch

        check_channel("log_channel_id", DEFAULT_LOG_CHANNEL_NAMES, "Mod Logs", "Create `#logs` or run `/setup channels log_channel:#channel`.", require_files=True)
        check_channel("chat_log_channel_id", DEFAULT_CHAT_LOG_CHANNEL_NAMES, "Chat Logs", "Optional: set via `/setup channels chat_log_channel:#channel`.")
        if cfg.get("welcome_enabled", True):
            check_channel("welcome_channel_id", ("welcome", "general"), "Welcome Channel", "Run `/setup channels welcome_channel:#channel` or disable welcome via `/setup modules`.")

        welcome_rid = cfg.get("welcome_role_id")
        if welcome_rid:
            wrole = guild.get_role(int(welcome_rid))
            if wrole is None:
                record("FAIL", f"Join Auto-Role (`{welcome_rid}`) no longer exists", "Update or clear via `/setup roles clear_welcome_role:True`.")
            elif me.top_role <= wrole:
                record("FAIL", f"Cannot assign Join Auto-Role {wrole.mention} (above bot's role)", f"Move `{me.top_role.name}` above `{wrole.name}` in Server Settings -> Roles.")
            else:
                record("PASS", f"Join Auto-Role: {wrole.mention} assignable")

        stale_staff = [rid for rid in cfg.get("staff_role_ids", []) if guild.get_role(int(rid)) is None]
        if stale_staff:
            record("WARN", f"{len(stale_staff)} configured staff role(s) were deleted", "Clean up stale roles or run `/setup reset`.")

        stale_wl = [rid for rid in get_whitelist_role_ids(guild.id) if guild.get_role(int(rid)) is None]
        if stale_wl:
            record("WARN", f"{len(stale_wl)} saved whitelist role(s) were deleted", "Run `/whitelist remove` or `/whitelist list` to clean up.")

        # 5. Live External Checks (Groq + YouTube RSS)
        if cfg.get("ai_enabled", True) or cfg.get("owner_shield_enabled", True):
            g_status, g_msg = await _probe_groq_api()
            record(g_status, g_msg, "Set a valid `GROQ_API_KEY` in environment variables." if g_status != "PASS" else None)

        yt_state = get_guild_yt_state(guild.id)
        if yt_state and yt_state.get("yt_channel_id"):
            yt_cid = yt_state["yt_channel_id"]
            check_channel("yt_post_channel_id", ("yt-uploads", "uploads"), "YouTube Post Channel", "Run `/setyoutube` with a `post_channel`.")
            latest = await fetch_latest_youtube_video(yt_cid)
            if latest:
                record("PASS", f"YouTube RSS live (`{yt_cid}`)")
            else:
                record("WARN", f"YouTube RSS fetch returned empty for `{yt_cid}`", "Verify the configured YouTube Channel ID via `/setyoutube`.")

    if failures:
        color = discord.Color.red()
        verdict = f"🔴 ACTION REQUIRED — {len(failures)} issue(s), {len(warnings)} warning(s)"
    elif warnings:
        color = discord.Color.gold()
        verdict = f"🟡 DEGRADED — Working with {len(warnings)} warning(s)"
    else:
        color = discord.Color.green()
        verdict = f"🟢 HEALTHY — All {len(passed)} checks passed!"

    embed = discord.Embed(
        title=f"🩺 Self-Diagnostic — {guild.name}",
        description=f"**Status:** {verdict}",
        color=color,
    )
    embed.add_field(name=f"Passed ({len(passed)})", value=_format_list(passed, "None"), inline=False)
    if warnings:
        embed.add_field(name=f"Warnings ({len(warnings)})", value=_format_list(warnings, "None"), inline=False)
    if failures:
        embed.add_field(name=f"Failures ({len(failures)})", value=_format_list(failures, "None"), inline=False)
    if fixes:
        embed.add_field(name="Recommended Fixes", value=_format_list(fixes, "None"), inline=False)
    embed.set_footer(text=f"Trigo Self-Check • {len(bot.guilds)} server(s)")
    return embed
