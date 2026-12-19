"""Utility, publishing, server setup, and ticket panel slash commands."""

import time
import discord
from discord import app_commands
from discord.ext import commands

from .automation import get_guild_yt_state
from .bump import load_bump_state
from .config import (
    BRAND_COLOR,
    DASHBOARD_ENABLED,
    DASHBOARD_PORT,
    DASHBOARD_URL,
    DEFAULT_CHAT_LOG_CHANNEL_NAMES,
    DEFAULT_LOG_CHANNEL_NAMES,
    GROQ_API_KEY,
    GROQ_MODELS,
    OWNER_ID,
    get_dashboard_auth_secrets,
    get_guild_config,
    get_whitelist_role_ids,
    is_staff_member,
    reset_guild_config,
    resolve_text_channel,
    update_guild_config,
)
from .health import run_guild_healthcheck
from .security import is_raid_mode_active
from .views import TicketView, UploadEmbedModal, send_upload_post

BOT_START_TIME = time.time()


def register_utility_commands(bot: commands.Bot) -> None:
    @bot.tree.command(name="nextbump", description="Check when this server can be bumped on Disboard")
    @app_commands.guild_only()
    async def slash_nextbump(interaction: discord.Interaction):
        guild = interaction.guild
        state = load_bump_state(guild.id)
        next_ts = int(state.get("next_bump_time", 0) or 0)
        now = int(time.time())

        if next_ts == 0 or now >= next_ts:
            embed = discord.Embed(
                title="✅ Disboard Bump is Ready Now!",
                description=f"The 2-hour cooldown has expired! Type **`/bump`** right now to boost **{guild.name}**!",
                color=discord.Color.green(),
            )
        else:
            diff_mins = max(1, (next_ts - now) // 60)
            ch_id = int(state.get("channel_id") or 0)
            ch_hint = f"<#{ch_id}>" if ch_id else "this channel"
            embed = discord.Embed(
                title="⏳ Disboard Bump on Cooldown",
                description=(
                    "The server is currently on bump cooldown.\n\n"
                    f"• **Next bump ready:** <t:{next_ts}:R> (in ~{diff_mins} minutes)\n"
                    f"• **Exact Time:** <t:{next_ts}:t>\n\n"
                    f"I will automatically ping when it's ready in {ch_hint}."
                ),
                color=discord.Color.gold(),
            )
        embed.set_footer(text=f"{guild.name} • Auto Bump System")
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
    @app_commands.guild_only()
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

    @bot.tree.command(name="ticketpanel", description="Post a Support Ticket button panel in a channel")
    @app_commands.describe(
        channel="Target channel (defaults to current channel)",
        title="Panel embed title",
        description="Panel description text",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def slash_ticketpanel(
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        title: str = "📩 Support & Help Desk",
        description: str = "Need help from staff? Click **Open Ticket** below to create a private support channel.",
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can post a ticket panel.", ephemeral=True)
            return

        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("❌ Please select a text channel.", ephemeral=True)
            return

        embed = discord.Embed(title=title[:256], description=description[:4000], color=BRAND_COLOR)
        embed.set_footer(text=f"{interaction.guild.name} • Ticket System")
        await target.send(embed=embed, view=TicketView())
        await interaction.response.send_message(f"✅ Ticket panel posted in {target.mention}!", ephemeral=True)

    @bot.tree.command(name="status", description="Check Revo bot health, latency, uptime, and server modules")
    @app_commands.guild_only()
    async def slash_status(interaction: discord.Interaction):
        guild = interaction.guild
        uptime_secs = int(time.time() - BOT_START_TIME)
        hrs, rem = divmod(uptime_secs, 3600)
        mins, secs = divmod(rem, 60)
        latency_ms = round(bot.latency * 1000)

        cfg = get_guild_config(guild.id)
        yt_state = get_guild_yt_state(guild.id) or {}
        yt_ok = bool((yt_state.get("yt_channel_id") or "").strip())
        raid_active = is_raid_mode_active(guild.id)

        embed = discord.Embed(
            title="🟢 Revo Core — System Status",
            description=(
                f"• **Gateway Ping:** `{latency_ms} ms`\n"
                f"• **Uptime:** `{hrs}h {mins}m {secs}s`\n"
                f"• **Servers Connected:** `{len(bot.guilds)}`\n"
                f"• **Groq AI Chat:** `{'Enabled (' + str(len(GROQ_MODELS)) + ' models)' if (GROQ_API_KEY and cfg.get('ai_enabled', True)) else 'Disabled'}`\n"
                f"• **Auto-Mod / Owner Shield:** `{'On' if cfg.get('automod_enabled', True) else 'Off'}` / `{'On' if cfg.get('owner_shield_enabled', True) else 'Off'}`\n"
                f"• **Anti-Nuke / Anti-Raid:** `{'On' if cfg.get('antinuke_enabled', True) else 'Off'}` / `{'🚨 ACTIVE' if raid_active else ('Standby' if cfg.get('antiraid_enabled', True) else 'Off')}`\n"
                f"• **YouTube Alerts:** `{'Active' if yt_ok else 'Not Set (/setyoutube)'}`"
            ),
            color=BRAND_COLOR,
        )
        embed.set_footer(text=f"{guild.name} • Revo Core Diagnostics")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    setup_group = app_commands.Group(
        name="setup",
        description="Configure Revo channels, roles, modules, and AI for this server",
        default_permissions=discord.Permissions(manage_guild=True),
        guild_only=True,
    )

    @setup_group.command(name="view", description="Inspect current Revo configuration for this server")
    async def setup_view(interaction: discord.Interaction):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can inspect server setup.", ephemeral=True)
            return

        guild = interaction.guild
        cfg = get_guild_config(guild.id)
        log_ch = resolve_text_channel(guild, "log_channel_id", DEFAULT_LOG_CHANNEL_NAMES)
        chat_log_ch = resolve_text_channel(guild, "chat_log_channel_id", DEFAULT_CHAT_LOG_CHANNEL_NAMES)
        welcome_ch = resolve_text_channel(guild, "welcome_channel_id", ("welcome", "general"))

        staff_mentions = [f"<@&{rid}>" for rid in cfg.get("staff_role_ids", [])] or ["None (Discord permissions used)"]
        ai_chs = [f"<#{cid}>" for cid in cfg.get("ai_channel_ids", [])] or ["Any channel (on @mention / reply)"]
        wl_count = len(get_whitelist_role_ids(guild.id))

        ticket_cat_txt = f"<#{cfg['ticket_category_id']}>" if cfg.get("ticket_category_id") else "Auto-detect"
        welcome_role_txt = f"<@&{cfg['welcome_role_id']}>" if cfg.get("welcome_role_id") else "Disabled"

        embed = discord.Embed(
            title=f"⚙️ Revo Setup — {guild.name}",
            description=(
                f"**Channels:**\n"
                f"• Mod Logs: {log_ch.mention if log_ch else 'Not set (create `#logs` or set via `/setup channels`)'}\n"
                f"• Chat Logs: {chat_log_ch.mention if chat_log_ch else 'Not set (create `#chat-logs` or set via `/setup channels`)'}\n"
                f"• Welcome: {welcome_ch.mention if welcome_ch else 'Not set'}\n"
                f"• Ticket Category: {ticket_cat_txt}\n\n"
                f"**Roles:**\n"
                f"• Staff Roles: {', '.join(staff_mentions)}\n"
                f"• Auto-Role on Join: {welcome_role_txt}\n"
                f"• Spam Whitelist Roles: `{wl_count}` saved (`/whitelist list`)\n\n"
                f"**Modules:**\n"
                f"• Auto-Mod: `{'On' if cfg['automod_enabled'] else 'Off'}` | Owner Shield: `{'On' if cfg['owner_shield_enabled'] else 'Off'}`\n"
                f"• Anti-Nuke: `{'On' if cfg['antinuke_enabled'] else 'Off'}` | Anti-Raid: `{'On' if cfg['antiraid_enabled'] else 'Off'}`\n"
                f"• Welcome Messages: `{'On' if cfg['welcome_enabled'] else 'Off'}`\n"
                f"• AI Chat: `{'On' if cfg['ai_enabled'] else 'Off'}` in {', '.join(ai_chs)}"
            ),
            color=BRAND_COLOR,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @setup_group.command(name="channels", description="Configure mod logs, chat logs, welcome channel, and ticket category")
    @app_commands.describe(
        log_channel="Channel for moderation & security audit logs",
        chat_log_channel="Channel for deleted/edited message logs",
        welcome_channel="Channel for welcome embeds",
        ticket_category="Category where new support tickets are created",
    )
    async def setup_channels(
        interaction: discord.Interaction,
        log_channel: discord.TextChannel | None = None,
        chat_log_channel: discord.TextChannel | None = None,
        welcome_channel: discord.TextChannel | None = None,
        ticket_category: discord.CategoryChannel | None = None,
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can configure channels.", ephemeral=True)
            return

        updates: dict = {}
        if log_channel is not None:
            updates["log_channel_id"] = log_channel.id
        if chat_log_channel is not None:
            updates["chat_log_channel_id"] = chat_log_channel.id
        if welcome_channel is not None:
            updates["welcome_channel_id"] = welcome_channel.id
        if ticket_category is not None:
            updates["ticket_category_id"] = ticket_category.id

        if not updates:
            await interaction.response.send_message("ℹ️ Provide at least one channel or category to update.", ephemeral=True)
            return

        update_guild_config(interaction.guild.id, **updates)
        await interaction.response.send_message("✅ Updated server channel configuration. Run `/setup view` to verify.", ephemeral=True)

    @setup_group.command(name="roles", description="Add/remove staff roles or set the join auto-role")
    @app_commands.describe(
        add_staff_role="Grant Revo staff privileges to a role",
        remove_staff_role="Revoke Revo staff privileges from a role",
        welcome_role="Role automatically given to new members",
        clear_welcome_role="Set True to disable join auto-role",
    )
    async def setup_roles(
        interaction: discord.Interaction,
        add_staff_role: discord.Role | None = None,
        remove_staff_role: discord.Role | None = None,
        welcome_role: discord.Role | None = None,
        clear_welcome_role: bool = False,
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can configure roles.", ephemeral=True)
            return

        cfg = get_guild_config(interaction.guild.id)
        staff_ids = [int(r) for r in cfg.get("staff_role_ids", [])]
        updates: dict = {}

        if add_staff_role and add_staff_role.id not in staff_ids:
            staff_ids.append(add_staff_role.id)
            updates["staff_role_ids"] = staff_ids
        if remove_staff_role and remove_staff_role.id in staff_ids:
            staff_ids = [rid for rid in staff_ids if rid != remove_staff_role.id]
            updates["staff_role_ids"] = staff_ids
        if clear_welcome_role:
            updates["welcome_role_id"] = None
        elif welcome_role is not None:
            updates["welcome_role_id"] = welcome_role.id

        if not updates:
            await interaction.response.send_message("ℹ️ No role changes were needed.", ephemeral=True)
            return

        update_guild_config(interaction.guild.id, **updates)
        await interaction.response.send_message("✅ Updated server role configuration. Run `/setup view` to verify.", ephemeral=True)

    @setup_group.command(name="modules", description="Enable or disable protection and welcome modules for this server")
    async def setup_modules(
        interaction: discord.Interaction,
        automod: bool | None = None,
        owner_shield: bool | None = None,
        antinuke: bool | None = None,
        antiraid: bool | None = None,
        welcome: bool | None = None,
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can toggle modules.", ephemeral=True)
            return

        updates = {}
        for key, val in (
            ("automod_enabled", automod),
            ("owner_shield_enabled", owner_shield),
            ("antinuke_enabled", antinuke),
            ("antiraid_enabled", antiraid),
            ("welcome_enabled", welcome),
        ):
            if val is not None:
                updates[key] = val

        if not updates:
            await interaction.response.send_message("ℹ️ Choose at least one module toggle to change.", ephemeral=True)
            return

        update_guild_config(interaction.guild.id, **updates)
        summary = ", ".join(f"`{k}`=`{'On' if v else 'Off'}`" for k, v in updates.items())
        await interaction.response.send_message(f"✅ Updated modules: {summary}", ephemeral=True)

    @setup_group.command(name="ai", description="Configure AI chat availability, channel restriction, and server prompt")
    @app_commands.describe(
        enabled="Turn AI @mention/reply chat on or off",
        toggle_channel="Add or remove a channel from the AI chat allowlist",
        allow_all_channels="Reset channel allowlist so AI replies in any channel when tagged",
        custom_prompt="Optional server info/context for the AI (pass 'clear' to remove)",
    )
    async def setup_ai(
        interaction: discord.Interaction,
        enabled: bool | None = None,
        toggle_channel: discord.TextChannel | None = None,
        allow_all_channels: bool = False,
        custom_prompt: str | None = None,
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can configure AI settings.", ephemeral=True)
            return

        cfg = get_guild_config(interaction.guild.id)
        updates: dict = {}

        if enabled is not None:
            updates["ai_enabled"] = enabled
        if allow_all_channels:
            updates["ai_channel_ids"] = []
        elif toggle_channel is not None:
            ch_ids = [int(c) for c in cfg.get("ai_channel_ids", [])]
            if toggle_channel.id in ch_ids:
                ch_ids = [c for c in ch_ids if c != toggle_channel.id]
            else:
                ch_ids.append(toggle_channel.id)
            updates["ai_channel_ids"] = ch_ids
        if custom_prompt is not None:
            updates["ai_custom_prompt"] = "" if custom_prompt.strip().lower() == "clear" else custom_prompt.strip()[:1200]

        if not updates:
            await interaction.response.send_message("ℹ️ Provide at least one AI option to update.", ephemeral=True)
            return

        update_guild_config(interaction.guild.id, **updates)
        await interaction.response.send_message("✅ Updated AI configuration for this server. Run `/setup view` to verify.", ephemeral=True)

    @setup_group.command(name="reset", description="Reset all Revo settings for this server back to defaults")
    async def setup_reset(interaction: discord.Interaction):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can reset setup.", ephemeral=True)
            return
        reset_guild_config(interaction.guild.id)
        await interaction.response.send_message("♻️ Reset all Revo settings for this server to defaults.", ephemeral=True)

    bot.tree.add_command(setup_group)

    @bot.tree.command(name="dashboard", description="Get the Owner-only Revo Web Dashboard URL and access key")
    async def slash_dashboard(interaction: discord.Interaction):
        owner_id = OWNER_ID or getattr(bot, "_owner_id", 0) or (interaction.guild.owner_id if interaction.guild else 0)
        if interaction.user.id != owner_id:
            await interaction.response.send_message("❌ Only the bot owner can access the Revo Dashboard.", ephemeral=True)
            return

        if not DASHBOARD_ENABLED:
            await interaction.response.send_message("ℹ️ Web dashboard is disabled (`DASHBOARD_ENABLED=false`).", ephemeral=True)
            return

        _, password = get_dashboard_auth_secrets()
        bound_port = getattr(bot, "_dashboard_port", None)
        url = DASHBOARD_URL or (f"http://127.0.0.1:{bound_port or DASHBOARD_PORT}")
        err = getattr(bot, "_dashboard_error", None)
        status_txt = f"🟢 Listening on port `{bound_port}`" if bound_port else (f"🔴 Failed binding port `{DASHBOARD_PORT}`: `{err}`" if err else "⏳ Starting...")

        embed = discord.Embed(
            title="🎛️ Revo Owner Dashboard",
            description=(
                f"• **Status:** {status_txt}\n"
                f"• **URL:** {url}\n"
                f"• **Access Password:** ||`{password}`||\n\n"
                "Keep this password private. Set `DASHBOARD_URL` / `DASHBOARD_PASSWORD` or Discord OAuth2 vars in `.env` for custom domain hosting."
            ),
            color=BRAND_COLOR,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    health_group = app_commands.Group(
        name="health",
        description="Run live bot health & server setup diagnostics",
        default_permissions=discord.Permissions(manage_guild=True),
        guild_only=True,
    )

    @health_group.command(name="check", description="Verify bot permissions, channels, loops, and API health in this server")
    async def health_check(interaction: discord.Interaction):
        if interaction.guild is None or not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can run `/health check`.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        embed = await run_guild_healthcheck(bot, interaction.guild)
        await interaction.followup.send(embed=embed, ephemeral=True)

    bot.tree.add_command(health_group)

    @bot.tree.command(name="help", description="Show all Revo bot features and commands")
    async def slash_help(interaction: discord.Interaction):
        embed = discord.Embed(
            title="Revo Core — Features & Commands",
            description=(
                "Multi-server security, moderation, automation, and AI suite.\n\n"
                "**Server Setup (Admin/Staff):**\n"
                "• `/setup view|channels|roles|modules|ai|reset` — Configure per-server settings\n"
                "• `/health check` — Verify bot permissions, channels, loops & API health\n"
                "• `/ticketpanel` — Post a Support Ticket button panel in any channel\n\n"
                "**Security & Moderation (Staff):**\n"
                "• `/lock`, `/unlock`, `/slowmode`, `/raidmode` — Channel lockdown & raid controls\n"
                "• `/clear`, `/kick`, `/ban`, `/timeout`, `/warn` — Moderation + audit logs\n"
                "• `/whitelist setup|add|remove|list` — Exempt roles from cross-channel spam timeouts\n"
                "• **Anti-Nuke & Owner Shield:** Strips rogue staff & filters owner-targeted abuse\n\n"
                "**Publishing, Temp VC & Automation:**\n"
                "• `/upload` — Post embed + file + custom link button\n"
                "• `/setyoutube` — Per-server YouTube upload alerts\n"
                "• `/sticky set|off|list` — Auto-moving bottom sticky messages\n"
                "• `/setup-tempvc` — Join-to-Create Temp VC hub (`➕ Create VC`)\n\n"
                "**Community & AI:**\n"
                "• `/status`, `/serverinfo`, `/nextbump` — Live diagnostics, server card & Disboard bump timer\n"
                "• **AI Chat:** Mention the bot or reply to its messages"
            ),
            color=BRAND_COLOR,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
