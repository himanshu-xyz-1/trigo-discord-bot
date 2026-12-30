"""Discord Gateway event handlers (joins, audit logs, security, temp VC, automation, startup)."""

import datetime
import discord
from discord import app_commands
from discord.ext import commands

from .ai_chat import handle_ai_chat
from .automation import cleanup_sticky_channel, handle_sticky_message
from .bump import handle_disboard_bump
from .config import (
    DEFAULT_CHAT_LOG_CHANNEL_NAMES,
    DISBOARD_BOT_ID,
    GUILD_ID,
    apply_bot_presence,
    build_welcome_dm_embed,
    build_welcome_payload,
    format_member_template,
    get_bot_settings,
    get_guild_config,
    is_ignored_log_channel,
    push_activity_log,
    resolve_effective_guild_config,
    resolve_text_channel,
    send_mod_log,
)
from .dashboard import start_dashboard_server
from .levels import handle_level_message
from .moderation import handle_automod
from .owner_shield import handle_owner_abuse_shield
from .security import (
    CREATE_THRESHOLD,
    CREATE_WINDOW_SECS,
    handle_bot_add_protection,
    handle_join_raid_check,
    handle_webhook_update,
    record_destructive_audit_action,
    snapshot_guild_structure,
)
from .status_vc import ensure_status_vc_presence, handle_status_vc_voice_update
from .temp_vc import TempVCControlView, cleanup_stale_temp_vcs, handle_temp_vc_voice_update
from .views import CloseTicketView, SpawnRoleView, TicketView


async def _send_chat_log(guild: discord.Guild, embed: discord.Embed, label: str) -> None:
    chat_log_ch = resolve_text_channel(guild, "chat_log_channel_id", DEFAULT_CHAT_LOG_CHANNEL_NAMES)
    if not chat_log_ch:
        return
    try:
        await chat_log_ch.send(embed=embed)
    except Exception as e:
        print(f"[ChatLog] Failed logging {label} in {guild.name}: {e}")


async def _ensure_brand_nickname(guild: discord.Guild) -> None:
    """Set server nickname to configured brand_name (Revo) if no custom nickname is set."""
    if not guild.me or guild.me.nick is not None:
        return
    brand = (get_bot_settings().get("brand_name") or "Revo").strip()
    if not brand or guild.me.name == brand:
        return
    try:
        await guild.me.edit(nick=brand[:32], reason="Default Revo display name")
    except Exception:
        pass


async def _apply_nick_prefix(member: discord.Member, cfg: dict) -> None:
    """Auto-prepend configured server nickname prefix (e.g. 'ARCN ') on join."""
    prefix = str(cfg.get("nick_prefix") or "")
    if not prefix or member.bot or member.id == member.guild.owner_id:
        return
    me = member.guild.me
    if not me or not me.guild_permissions.manage_nicknames or member.top_role >= me.top_role:
        return
    current = (member.nick or member.global_name or member.name).strip()
    if not current or current.lower().startswith(prefix.strip().lower()):
        return
    new_nick = f"{prefix}{current}"[:32].rstrip()
    try:
        await member.edit(nick=new_nick, reason="Auto nickname prefix on join")
    except Exception as e:
        print(f"[Join] Failed applying nick prefix for {member} in {member.guild.name}: {e}")


def register_events(bot: commands.Bot, bump_reminder_loop, yt_watcher_loop, status_vc_loop=None) -> None:
    @bot.event
    async def on_guild_join(guild: discord.Guild):
        await _ensure_brand_nickname(guild)
        push_activity_log("system", guild.name, "Bot joined new server")
    @bot.tree.error
    async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
        original = getattr(error, "original", error)
        if isinstance(error, app_commands.MissingPermissions):
            msg = f"❌ You lack the required permissions: `{', '.join(error.missing_permissions)}`"
        elif isinstance(error, app_commands.BotMissingPermissions):
            msg = f"❌ I am missing required permissions: `{', '.join(error.missing_permissions)}`"
        elif isinstance(error, app_commands.NoPrivateMessage):
            msg = "❌ This command can only be used inside a server."
        elif isinstance(original, discord.Forbidden):
            msg = "❌ I don't have enough permissions/role hierarchy to perform that action."
        else:
            print(f"[CommandError] /{interaction.command.name if interaction.command else '?'}: {error}")
            msg = "❌ Something went wrong while running that command."

        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except Exception:
            pass

    @bot.event
    async def on_member_join(member: discord.Member):
        guild = member.guild
        # Immediately block unauthorized bots before welcoming or assigning auto-roles
        if member.bot:
            blocked = await handle_bot_add_protection(bot, member)
            if blocked:
                return
        cfg = resolve_effective_guild_config(guild)
        quarantined = await handle_join_raid_check(member)
        await _apply_nick_prefix(member, cfg)

        # Assign configured auto-role on join if set
        welcome_role_id = cfg.get("welcome_role_id")
        if welcome_role_id:
            role_member = guild.get_role(int(welcome_role_id))
            if role_member:
                try:
                    await member.add_roles(role_member, reason="Auto-role on join")
                except Exception as e:
                    print(f"[Join] Failed assigning welcome role in {guild.name}: {e}")

        if not quarantined and cfg.get("welcome_enabled", True):
            welcome_ch = resolve_text_channel(guild, "welcome_channel_id", ("welcome", "greetings", "spawn", "general"))
            if welcome_ch:
                content, embed = build_welcome_payload(guild, member, cfg)
                try:
                    await welcome_ch.send(content=content, embed=embed)
                except Exception as e:
                    print(f"[Join] Failed sending welcome in {guild.name}: {e}")

        if not quarantined and cfg.get("welcome_dm_enabled", False):
            dm_embed = build_welcome_dm_embed(guild, member, cfg)
            try:
                await member.send(embed=dm_embed)
            except Exception:
                pass

        await send_mod_log(
            guild,
            "📥 Member Joined",
            f"{member.mention} (`{member}`) joined. Server count: **{guild.member_count}**",
            discord.Color.green(),
        )

    @bot.event
    async def on_member_remove(member: discord.Member):
        guild = member.guild
        await record_destructive_audit_action(
            bot, guild, discord.AuditLogAction.kick, member.id, "Member Kick"
        )
        cfg = get_guild_config(guild.id)
        if cfg.get("goodbye_enabled", False):
            bye_ch = resolve_text_channel(guild, "goodbye_channel_id", ("welcome", "greetings", "spawn", "general"))
            if bye_ch:
                bye_txt = format_member_template(cfg.get("goodbye_message", ""), member, guild).strip()
                if bye_txt:
                    try:
                        await bye_ch.send(bye_txt[:2000])
                    except Exception as e:
                        print(f"[Leave] Failed sending goodbye in {guild.name}: {e}")

        await send_mod_log(
            guild,
            "📤 Member Left",
            f"{member.mention} (`{member}`) left or was removed. Remaining: **{guild.member_count}**",
            discord.Color.red(),
        )

    @bot.event
    async def on_guild_channel_create(channel: discord.abc.GuildChannel):
        if getattr(channel, "guild", None):
            await record_destructive_audit_action(
                bot,
                channel.guild,
                discord.AuditLogAction.channel_create,
                channel.id,
                "Channel Create Spam",
                window_secs=CREATE_WINDOW_SECS,
                threshold=CREATE_THRESHOLD,
            )

    @bot.event
    async def on_guild_channel_delete(channel: discord.abc.GuildChannel):
        cleanup_sticky_channel(channel.id)
        if getattr(channel, "guild", None):
            await record_destructive_audit_action(
                bot, channel.guild, discord.AuditLogAction.channel_delete, channel.id, "Channel Delete"
            )

    @bot.event
    async def on_guild_role_create(role: discord.Role):
        if getattr(role, "guild", None):
            await record_destructive_audit_action(
                bot,
                role.guild,
                discord.AuditLogAction.role_create,
                role.id,
                "Role Create Spam",
                window_secs=CREATE_WINDOW_SECS,
                threshold=CREATE_THRESHOLD,
            )

    @bot.event
    async def on_guild_role_delete(role: discord.Role):
        if getattr(role, "guild", None):
            await record_destructive_audit_action(
                bot, role.guild, discord.AuditLogAction.role_delete, role.id, "Role Delete"
            )

    @bot.event
    async def on_webhooks_update(channel: discord.abc.GuildChannel):
        await handle_webhook_update(bot, channel)

    @bot.event
    async def on_member_ban(guild: discord.Guild, user: discord.User):
        await record_destructive_audit_action(
            bot, guild, discord.AuditLogAction.ban, user.id, "Member Ban"
        )

    @bot.event
    async def on_voice_state_update(
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        await handle_status_vc_voice_update(bot, member, before, after)
        if not member.bot:
            await handle_temp_vc_voice_update(member, before, after)

    @bot.event
    async def on_message_delete(message: discord.Message):
        if not message.guild or message.author.bot or is_ignored_log_channel(message.channel):
            return

        has_ping = bool(message.mentions or message.role_mentions or message.mention_everyone)
        title = "👻 Ghost Ping / Message Deleted" if has_ping else "🗑️ Message Deleted"
        content_preview = (message.content or "").strip()
        if len(content_preview) > 1500:
            content_preview = content_preview[:1500] + "..."

        embed = discord.Embed(
            title=title,
            description=(
                f"**User:** {message.author.mention} (`{message.author}` | `{message.author.id}`)\n"
                f"**Channel:** {message.channel.mention}\n\n"
                f"**Deleted Content:**\n{content_preview if content_preview else '*[No text content]*'}"
            ),
            color=discord.Color.dark_red() if has_ping else discord.Color.red(),
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        if message.attachments:
            att_lines = [f"[{a.filename}]({a.url})" for a in message.attachments[:5]]
            embed.add_field(name="Attachments", value="\n".join(att_lines), inline=False)
        if message.author.display_avatar:
            embed.set_thumbnail(url=message.author.display_avatar.url)
        embed.set_footer(text=f"Message ID: {message.id}")

        await _send_chat_log(message.guild, embed, "deleted message")

    @bot.event
    async def on_message_edit(before: discord.Message, after: discord.Message):
        if not before.guild or before.author.bot or is_ignored_log_channel(before.channel):
            return
        if (before.content or "") == (after.content or ""):
            return

        before_txt = (before.content or "").strip() or "*[Empty]*"
        after_txt = (after.content or "").strip() or "*[Empty]*"
        if len(before_txt) > 950:
            before_txt = before_txt[:950] + "..."
        if len(after_txt) > 950:
            after_txt = after_txt[:950] + "..."

        embed = discord.Embed(
            title="✏️ Message Edited",
            description=(
                f"**User:** {before.author.mention} (`{before.author}` | `{before.author.id}`)\n"
                f"**Channel:** {before.channel.mention} • [Jump to Message]({after.jump_url})"
            ),
            color=discord.Color.gold(),
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        embed.add_field(name="Before", value=before_txt, inline=False)
        embed.add_field(name="After", value=after_txt, inline=False)
        if before.author.display_avatar:
            embed.set_thumbnail(url=before.author.display_avatar.url)
        embed.set_footer(text=f"Message ID: {before.id}")

        await _send_chat_log(before.guild, embed, "edited message")

    @bot.event
    async def on_bulk_message_delete(messages: list[discord.Message]):
        if not messages:
            return
        sample = messages[0]
        if not sample.guild or is_ignored_log_channel(sample.channel):
            return

        user_msgs = [m for m in messages if not m.author.bot]
        if not user_msgs:
            return

        preview_lines = []
        for m in user_msgs[:6]:
            snippet = (m.content or "[attachment]").replace("\n", " ")[:100]
            preview_lines.append(f"• **{m.author}:** {snippet}")

        embed = discord.Embed(
            title="🧹 Bulk Messages Deleted",
            description=(
                f"**Channel:** {sample.channel.mention}\n"
                f"**Count:** `{len(user_msgs)}` cached user messages deleted\n\n"
                + "\n".join(preview_lines)
            ),
            color=discord.Color.orange(),
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        await _send_chat_log(sample.guild, embed, "bulk delete")

    @bot.event
    async def on_message(message: discord.Message):
        if not message.guild:
            return

        if message.author.id == DISBOARD_BOT_ID:
            await handle_disboard_bump(message)
            return

        if message.author.bot:
            return

        if await handle_automod(message):
            return

        if await handle_owner_abuse_shield(bot, message):
            return

        await handle_sticky_message(bot, message)
        await handle_level_message(message)
        await handle_ai_chat(bot, message)
        await bot.process_commands(message)

    @bot.event
    async def on_ready():
        print(f"Revo Core Bot online as: {bot.user} (ID: {bot.user.id}) across {len(bot.guilds)} server(s)")
        try:
            app_info = await bot.application_info()
            bot._owner_id = app_info.owner.id if app_info and app_info.owner else 0
        except Exception:
            bot._owner_id = 0

        bot.add_view(SpawnRoleView())
        bot.add_view(TicketView())
        bot.add_view(CloseTicketView())
        bot.add_view(TempVCControlView())

        for g in bot.guilds:
            await cleanup_stale_temp_vcs(g)
            await _ensure_brand_nickname(g)
            await ensure_status_vc_presence(bot, g)
            snapshot_guild_structure(g)

        loops_to_start = [
            ("Disboard Bump Reminder", bump_reminder_loop),
            ("YouTube Upload Watcher", yt_watcher_loop),
        ]
        if status_vc_loop is not None:
            loops_to_start.append(("Status VC Watcher", status_vc_loop))

        for loop_name, loop_obj in loops_to_start:
            try:
                if not loop_obj.is_running():
                    loop_obj.start()
                    print(f"Started {loop_name} loop!")
            except Exception as e:
                print(f"Error starting {loop_name} loop: {e}")

        await start_dashboard_server(bot)

        # Clear any legacy guild-scoped commands if GUILD_ID was previously set, then sync globally
        try:
            if GUILD_ID:
                legacy_guild = discord.Object(id=GUILD_ID)
                bot.tree.clear_commands(guild=legacy_guild)
                await bot.tree.sync(guild=legacy_guild)
            synced = await bot.tree.sync()
            print(f"Synced {len(synced)} global slash commands!")
        except Exception as e:
            print(f"Error syncing slash commands: {e}")

        await apply_bot_presence(bot)
        push_activity_log("system", "Bot", f"Revo online across {len(bot.guilds)} server(s)")
        print("Bot fully ready.")
