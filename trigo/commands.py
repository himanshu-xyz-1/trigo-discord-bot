"""Utility and publishing slash commands (/nextbump, /upload, /status, /help)."""

import time
import discord
from discord import app_commands
from discord.ext import commands

from .automation import _load_json
from .bump import load_bump_state
from .config import BOT_CMDS_CH_ID, GROQ_API_KEY, GROQ_MODELS, YT_CHANNEL_ID, YT_STATE_PATH, is_staff_member
from .security import is_raid_mode_active
from .views import UploadEmbedModal, send_upload_post

BOT_START_TIME = time.time()


def register_utility_commands(bot: commands.Bot) -> None:
    @bot.tree.command(name="nextbump", description="Check when the server can be bumped on Disboard")
    async def slash_nextbump(interaction: discord.Interaction):
        state = load_bump_state()
        next_ts = int(state.get("next_bump_time", 0))
        now = int(time.time())

        if next_ts == 0 or now >= next_ts:
            embed = discord.Embed(
                title="✅ Disboard Bump is Ready Now!",
                description="The 2-hour cooldown has expired! Type **`/bump`** right now to boost **Archons~**!",
                color=discord.Color.green(),
            )
        else:
            diff_mins = max(1, (next_ts - now) // 60)
            embed = discord.Embed(
                title="⏳ Disboard Bump on Cooldown",
                description=(
                    "The server is currently on bump cooldown.\n\n"
                    f"• **Next bump ready:** <t:{next_ts}:R> (in ~{diff_mins} minutes)\n"
                    f"• **Exact Time:** <t:{next_ts}:t>\n\n"
                    f"I will automatically ping when it's ready in <#{state.get('channel_id', BOT_CMDS_CH_ID)}>!"
                ),
                color=discord.Color.gold(),
            )
        embed.set_footer(text="Archons~ • Auto Bump System")
        await interaction.response.send_message(embed=embed)

    @bot.tree.command(name="upload", description="Post a custom embed with pasted text, a file, and/or a link button")
    @app_commands.describe(
        channel="Target channel (defaults to current channel)",
        title="Embed title",
        text="Paste text directly (or leave empty to open multi-line paste box)",
        file="Optional file to upload",
        link="Optional URL to turn into a download/link button",
        button_text="Custom text for the link button",
    )
    @app_commands.default_permissions(manage_messages=True)
    async def slash_upload(
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        title: str | None = None,
        text: str | None = None,
        file: discord.Attachment | None = None,
        link: str | None = None,
        button_text: str | None = None,
    ):
        if not is_staff_member(interaction.user):
            await interaction.response.send_message("❌ Only staff can use `/upload`.", ephemeral=True)
            return

        target_ch = channel or interaction.channel
        if text is None:
            modal = UploadEmbedModal(
                target_channel=target_ch,
                attachment=file,
                pre_title=title,
                pre_link=link,
                pre_button_text=button_text,
            )
            await interaction.response.send_modal(modal)
            return

        await interaction.response.defer(ephemeral=True)
        await send_upload_post(
            interaction=interaction,
            target_channel=target_ch,
            title=title,
            description=text,
            attachment=file,
            link=link,
            button_text=button_text,
        )

    @bot.tree.command(name="status", description="Check Trigo bot health, latency, uptime, and active modules")
    async def slash_status(interaction: discord.Interaction):
        uptime_secs = int(time.time() - BOT_START_TIME)
        hrs, rem = divmod(uptime_secs, 3600)
        mins, secs = divmod(rem, 60)
        latency_ms = round(bot.latency * 1000)

        yt_state = _load_json(YT_STATE_PATH, {"channel_id": YT_CHANNEL_ID})
        yt_ok = bool((yt_state.get("channel_id") or "").strip())
        raid_active = is_raid_mode_active(interaction.guild.id) if interaction.guild else False

        embed = discord.Embed(
            title="🟢 Trigo Core — System Status",
            description=(
                f"• **Gateway Ping:** `{latency_ms} ms`\n"
                f"• **Uptime:** `{hrs}h {mins}m {secs}s`\n"
                f"• **Groq AI Chat:** `{'Online (' + str(len(GROQ_MODELS)) + ' models)' if GROQ_API_KEY else 'Disabled'}`\n"
                f"• **Anti-Nuke & Owner Shield:** `Active`\n"
                f"• **Anti-Raid Mode:** `{'🚨 ACTIVE' if raid_active else 'Standby (Auto)'}`\n"
                f"• **YouTube Alerts:** `{'Active' if yt_ok else 'Not Set (/setyoutube)'}`"
            ),
            color=discord.Color.from_rgb(180, 20, 30),
        )
        embed.set_footer(text="Archons~ • Trigo Core Diagnostics")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @bot.tree.command(name="help", description="Show all Trigo bot features and commands")
    async def slash_help(interaction: discord.Interaction):
        embed = discord.Embed(
            title="Trigo Core Features & Commands",
            description=(
                "Trigo is the all-in-one security, automation, AI, and management suite for **Archons~**.\n\n"
                "**Security & Moderation (Staff):**\n"
                "• `/lock`, `/unlock`, `/slowmode`, `/raidmode` — Channel lockdown & raid controls\n"
                "• `/clear`, `/kick`, `/ban`, `/timeout`, `/warn` — Moderation + `#logs` audit\n"
                "• `/whitelist setup|add|remove|list` — Exempt roles from cross-channel spam timeouts\n"
                "• **Anti-Nuke & Owner Shield:** Auto-strips rogue staff & filters owner-targeted abuse\n\n"
                "**Publishing, Tickets & Automation (Staff):**\n"
                "• `/upload` — Post embed + file + custom link button\n"
                "• `/setyoutube` — Auto `#yt-uploads` alerts with `@YT-Ping`\n"
                "• `/sticky set|off|list` — Auto-moving bottom sticky messages\n"
                "• `/setup-tempvc` — Join-to-Create Temp VC hub in `/06-voice`\n"
                "• **Tickets:** `Claim Ticket` + automatic `.html` transcript saved on close\n\n"
                "**Community & AI:**\n"
                "• `/status`, `/nextbump` — Live diagnostics & Disboard bump timer\n"
                "• **AI Chat:** Tag `@Trigo` or reply in `#general` / `#archons-chat`"
            ),
            color=discord.Color.from_rgb(180, 20, 30),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
