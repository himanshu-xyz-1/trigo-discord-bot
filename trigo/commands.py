"""Utility and publishing slash commands (/nextbump, /upload, /help)."""

import time
import discord
from discord import app_commands
from discord.ext import commands

from .bump import load_bump_state
from .config import BOT_CMDS_CH_ID, is_staff_member
from .views import UploadEmbedModal, send_upload_post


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
                    f"I will automatically ping in <#{state.get('channel_id', BOT_CMDS_CH_ID)}> when it's ready!"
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

    @bot.tree.command(name="help", description="Show all Trigo bot features and commands")
    async def slash_help(interaction: discord.Interaction):
        embed = discord.Embed(
            title="Trigo Core Features & Commands",
            description=(
                "Trigo is the dedicated server management, tickets, AI chat, and security system for **Archons~**.\n\n"
                "**Staff Moderation & Publishing:**\n"
                "• `/upload` — Post custom embed with pasted text, file, and/or link button\n"
                "• `/clear [amount]` — Bulk delete messages\n"
                "• `/kick @user [reason]` — Kick a member\n"
                "• `/ban @user [reason]` — Ban a member\n"
                "• `/timeout @user [minutes] [reason]` — Timeout/mute a member\n"
                "• `/warn @user [reason]` — Warn a member via DM & log\n\n"
                "**Community & Utilities:**\n"
                "• `/nextbump` — Check remaining Disboard bump cooldown & exact time\n"
                "• **AI Chat:** Tag `@Trigo` or reply in `#general` / `#archons-chat`\n"
                "• **Role Picker:** Interactive buttons in `#self-roles`\n"
                "• **Tickets:** One-click ticket creation in `#open-ticket`\n"
                "• **Audit Logs:** Server & chat audit logs in `#logs` & `#chat-logs`"
            ),
            color=discord.Color.from_rgb(180, 20, 30),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
