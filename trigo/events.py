"""Discord Gateway event handlers (joins, audit logs, security, temp VC, automation, startup)."""

import datetime
import discord
from discord.ext import commands

from .ai_chat import handle_ai_chat
from .automation import handle_sticky_message
from .bump import handle_disboard_bump
from .config import DISBOARD_BOT_ID, GUILD_ID, IGNORED_LOG_CHANNELS
from .moderation import handle_automod
from .owner_shield import handle_owner_abuse_shield
from .security import handle_join_raid_check, record_destructive_audit_action
from .temp_vc import TempVCControlView, cleanup_stale_temp_vcs, handle_temp_vc_voice_update
from .views import CloseTicketView, SpawnRoleView, TicketView


def register_events(bot: commands.Bot, bump_reminder_loop, yt_watcher_loop) -> None:
    @bot.event
    async def on_member_join(member: discord.Member):
        guild = member.guild
        print(f"Member joined: {member} ({member.id})")

        # Anti-Raid flood check & quarantine
        quarantined = await handle_join_raid_check(member)

        # Auto-assign Citizen role
        role_member = discord.utils.get(guild.roles, name="Citizen")
        if role_member:
            try:
                await member.add_roles(role_member, reason="Auto-role on join")
            except Exception as e:
                print(f"Error giving auto-role: {e}")

        if not quarantined:
            welcome_ch = (
                discord.utils.get(guild.text_channels, name="spawn")
                or discord.utils.get(guild.text_channels, name="welcome")
            )
            if welcome_ch:
                rules_ch = discord.utils.get(guild.text_channels, name="rules")
                roles_ch = (
                    discord.utils.get(guild.text_channels, name="self-roles")
                    or discord.utils.get(guild.text_channels, name="spawns")
                )
                general_ch = discord.utils.get(guild.text_channels, name="general")

                embed = discord.Embed(
                    title=f"👋 Welcome to {guild.name}, {member.display_name}!",
                    description=(
                        f"Hey {member.mention}, welcome to **{guild.name}**!\n"
                        f"You are our **#{guild.member_count}** member! 🎉\n\n"
                        f"**Get Started:**\n"
                        f"• Read server rules in {rules_ch.mention if rules_ch else '#rules'}\n"
                        f"• Select your game, platform & ping roles in {roles_ch.mention if roles_ch else '#self-roles'}\n"
                        f"• Jump into {general_ch.mention if general_ch else '#general'} and say hello!\n\n"
                        f"Enjoy your stay and have fun gaming!"
                    ),
                    color=discord.Color.gold(),
                    timestamp=datetime.datetime.now(datetime.timezone.utc),
                )
                if member.avatar:
                    embed.set_thumbnail(url=member.avatar.url)
                embed.set_footer(text=f"User ID: {member.id}")
                await welcome_ch.send(content=f"Welcome {member.mention}!", embed=embed)

            general_ch = discord.utils.get(guild.text_channels, name="general")
            if general_ch and (not welcome_ch or general_ch.id != welcome_ch.id):
                try:
                    await general_ch.send(f"Ayy {member.mention}, welcome to Archons~ 👀 what games do you usually play?")
                except Exception as e:
                    print(f"Error sending casual welcome in #general: {e}")

        log_ch = discord.utils.get(guild.text_channels, name="logs")
        if log_ch:
            embed_log = discord.Embed(
                title="📥 Member Joined",
                description=f"{member.mention} (`{member}`) joined. Server count: **{guild.member_count}**",
                color=discord.Color.green(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            if member.avatar:
                embed_log.set_thumbnail(url=member.avatar.url)
            await log_ch.send(embed=embed_log)

    @bot.event
    async def on_member_remove(member: discord.Member):
        guild = member.guild
        log_ch = discord.utils.get(guild.text_channels, name="logs")
        if log_ch:
            embed_log = discord.Embed(
                title="📤 Member Left",
                description=f"{member.mention} (`{member}`) left or was removed. Remaining: **{guild.member_count}**",
                color=discord.Color.red(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed_log)

    @bot.event
    async def on_guild_channel_delete(channel: discord.abc.GuildChannel):
        if getattr(channel, "guild", None):
            await record_destructive_audit_action(
                bot, channel.guild, discord.AuditLogAction.channel_delete, channel.id, "Channel Delete"
            )

    @bot.event
    async def on_guild_role_delete(role: discord.Role):
        if getattr(role, "guild", None):
            await record_destructive_audit_action(
                bot, role.guild, discord.AuditLogAction.role_delete, role.id, "Role Delete"
            )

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
        if not member.bot:
            await handle_temp_vc_voice_update(member, before, after)

    @bot.event
    async def on_message_delete(message: discord.Message):
        if not message.guild or message.author.bot:
            return
        if getattr(message.channel, "name", "") in IGNORED_LOG_CHANNELS:
            return

        chat_log_ch = discord.utils.get(message.guild.text_channels, name="chat-logs")
        if not chat_log_ch:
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

        try:
            await chat_log_ch.send(embed=embed)
        except Exception as e:
            print(f"Error logging deleted message to #chat-logs: {e}")

    @bot.event
    async def on_message_edit(before: discord.Message, after: discord.Message):
        if not before.guild or before.author.bot:
            return
        if getattr(before.channel, "name", "") in IGNORED_LOG_CHANNELS:
            return
        if (before.content or "") == (after.content or ""):
            return

        chat_log_ch = discord.utils.get(before.guild.text_channels, name="chat-logs")
        if not chat_log_ch:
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

        try:
            await chat_log_ch.send(embed=embed)
        except Exception as e:
            print(f"Error logging edited message to #chat-logs: {e}")

    @bot.event
    async def on_bulk_message_delete(messages: list[discord.Message]):
        if not messages:
            return
        sample = messages[0]
        if not sample.guild or getattr(sample.channel, "name", "") in IGNORED_LOG_CHANNELS:
            return

        chat_log_ch = discord.utils.get(sample.guild.text_channels, name="chat-logs")
        if not chat_log_ch:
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
        try:
            await chat_log_ch.send(embed=embed)
        except Exception as e:
            print(f"Error logging bulk delete to #chat-logs: {e}")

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
        await handle_ai_chat(bot, message)
        await bot.process_commands(message)

    @bot.event
    async def on_ready():
        print(f"Trigo Core Bot online as: {bot.user} (ID: {bot.user.id})")
        bot.add_view(SpawnRoleView())
        bot.add_view(TicketView())
        bot.add_view(CloseTicketView())
        bot.add_view(TempVCControlView())

        for g in bot.guilds:
            await cleanup_stale_temp_vcs(g)

        for loop_name, loop_obj in (
            ("Disboard Bump Reminder", bump_reminder_loop),
            ("YouTube Upload Watcher", yt_watcher_loop),
        ):
            try:
                if not loop_obj.is_running():
                    loop_obj.start()
                    print(f"Started {loop_name} loop!")
            except Exception as e:
                print(f"Error starting {loop_name} loop: {e}")

        try:
            if GUILD_ID:
                guild = discord.Object(id=GUILD_ID)
                bot.tree.copy_global_to(guild=guild)
                synced = await bot.tree.sync(guild=guild)
                print(f"Synced {len(synced)} slash commands to guild {GUILD_ID}!")
            else:
                synced = await bot.tree.sync()
                print(f"Synced {len(synced)} global slash commands!")
        except Exception as e:
            print(f"Error syncing slash commands: {e}")

        activity = discord.Activity(type=discord.ActivityType.watching, name="Archons~ | /help")
        await bot.change_presence(status=discord.Status.online, activity=activity)
        print("Bot fully ready and listening for interactions & joins.")
