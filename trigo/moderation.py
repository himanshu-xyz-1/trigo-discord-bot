"""Auto-moderation shields and staff moderation slash commands."""

from collections import defaultdict, deque
import datetime
import re
import time
import unicodedata
import discord
from discord import app_commands
from discord.ext import commands

from .config import INVITE_REGEX, SCAM_SPAM_REGEX, ZERO_WIDTH_REGEX, is_staff_member

RECENT_USER_MESSAGES: dict[int, deque] = defaultdict(lambda: deque(maxlen=15))
RECENT_SCAM_HITS: dict[int, float] = {}


def normalize_spam_text(text: str) -> str:
    """Normalize fancy Unicode fonts (e.g. mathematical bold) and strip zero-width chars."""
    if not text:
        return ""
    cleaned = ZERO_WIDTH_REGEX.sub("", text)
    normalized = unicodedata.normalize("NFKC", cleaned)
    return re.sub(r"\s+", " ", normalized).strip()


async def _purge_cached_messages(entries: list[tuple[float, int, str, discord.Message]]) -> int:
    deleted_count = 0
    seen_ids = set()
    for _, _, _, msg in entries:
        if msg.id in seen_ids:
            continue
        seen_ids.add(msg.id)
        try:
            await msg.delete()
            deleted_count += 1
        except Exception:
            pass
    return deleted_count


async def handle_automod(message: discord.Message) -> bool:
    """Run auto-moderation checks. Returns True if message was blocked/handled."""
    if is_staff_member(message.author, include_manage_guild=True):
        return False

    norm_text = normalize_spam_text(message.content)
    now_ts = time.time()
    user_id = message.author.id
    log_ch = discord.utils.get(message.guild.text_channels, name="logs")

    history = RECENT_USER_MESSAGES[user_id]
    history.append((now_ts, message.channel.id, norm_text.lower(), message))
    recent = [item for item in history if now_ts - item[0] <= 20.0]

    # 1. Anti-Invite Link Protection
    if INVITE_REGEX.search(norm_text):
        try:
            await message.delete()
            await message.channel.send(
                f"⚠️ {message.author.mention}, posting Discord invite links is strictly prohibited!",
                delete_after=6,
            )
            if log_ch:
                embed = discord.Embed(
                    title="🛡️ Auto-Mod: Invite Link Deleted",
                    description=f"**User:** {message.author.mention} (`{user_id}`)\n**Channel:** {message.channel.mention}\n**Content:** `{norm_text[:200]}`",
                    color=discord.Color.orange(),
                    timestamp=datetime.datetime.now(datetime.timezone.utc),
                )
                await log_ch.send(embed=embed)
            return True
        except Exception as e:
            print(f"Error handling anti-invite: {e}")

    # 2. Scam / Fancy-Font Spam Keyword Shield
    if SCAM_SPAM_REGEX.search(norm_text):
        distinct_chs = {ch_id for _, ch_id, _, _ in recent}
        repeat_scam = (now_ts - RECENT_SCAM_HITS.get(user_id, 0.0)) <= 120.0
        RECENT_SCAM_HITS[user_id] = now_ts

        deleted = await _purge_cached_messages(recent)
        RECENT_USER_MESSAGES[user_id].clear()
        action_taken = "Messages Deleted"

        if len(distinct_chs) >= 2 or repeat_scam:
            try:
                await message.guild.ban(
                    message.author,
                    reason="Auto-Mod: Cross-channel scam/mega-link spam",
                    delete_message_seconds=86400,
                )
                action_taken = "Auto-Banned & 24h Messages Purged"
            except Exception as e:
                print(f"Error banning scammer {user_id}: {e}")
        else:
            try:
                if isinstance(message.author, discord.Member):
                    await message.author.timeout(
                        datetime.timedelta(hours=24),
                        reason="Auto-Mod: Scam/Mega-link spam detected",
                    )
                    action_taken = "24h Timeout & Message Deleted"
            except Exception as e:
                print(f"Error timing out scammer {user_id}: {e}")

        if log_ch:
            embed = discord.Embed(
                title="🚨 Auto-Mod: Scam / Fancy-Font Spam Blocked",
                description=(
                    f"**User:** {message.author.mention} (`{user_id}`)\n"
                    f"**Channel:** {message.channel.mention}\n"
                    f"**Action:** {action_taken} (`{deleted}` msg deleted)\n"
                    f"**Normalized Content:** `{norm_text[:250]}`"
                ),
                color=discord.Color.red(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed)
        return True

    # 3. Cross-Channel Duplicate / Rapid Multi-Channel Burst Spam Shield
    norm_lower = norm_text.lower()
    same_msg_channels = {
        ch_id for _, ch_id, txt, _ in recent if len(norm_lower) >= 12 and txt == norm_lower
    }
    burst_15s = [item for item in recent if now_ts - item[0] <= 15.0]
    burst_channels = {ch_id for _, ch_id, _, _ in burst_15s}

    if len(same_msg_channels) >= 2 or (len(burst_15s) >= 5 and len(burst_channels) >= 3):
        to_purge = [item for item in recent if item[2] == norm_lower] if len(same_msg_channels) >= 2 else burst_15s
        deleted = await _purge_cached_messages(to_purge)
        RECENT_USER_MESSAGES[user_id].clear()
        action_taken = "Cross-Channel Messages Purged"

        try:
            if isinstance(message.author, discord.Member):
                await message.author.timeout(
                    datetime.timedelta(hours=1),
                    reason="Auto-Mod: Cross-channel spam burst",
                )
                action_taken = "1h Timeout & Cross-Channel Messages Purged"
        except Exception as e:
            print(f"Error timing out cross-channel spammer {user_id}: {e}")

        try:
            await message.channel.send(
                f"🛡️ {message.author.mention} has been timed out for spamming across multiple channels.",
                delete_after=8,
            )
        except Exception:
            pass

        if log_ch:
            embed = discord.Embed(
                title="🚨 Auto-Mod: Cross-Channel Spam Stopped",
                description=(
                    f"**User:** {message.author.mention} (`{user_id}`)\n"
                    f"**Channels Hit:** `{len(same_msg_channels) if len(same_msg_channels) >= 2 else len(burst_channels)}`\n"
                    f"**Action:** {action_taken} (`{deleted}` deleted)\n"
                    f"**Content:** `{norm_text[:200]}`"
                ),
                color=discord.Color.red(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed)
        return True

    # 4. Anti-Mass Mentions
    if len(message.mentions) > 4:
        try:
            await message.delete()
            await message.channel.send(
                f"⚠️ {message.author.mention}, mass mentions are not allowed!",
                delete_after=6,
            )
            if log_ch:
                embed = discord.Embed(
                    title="🛡️ Auto-Mod: Mass Mentions Deleted",
                    description=f"**User:** {message.author.mention}\n**Channel:** {message.channel.mention}\n**Mention Count:** {len(message.mentions)}",
                    color=discord.Color.orange(),
                    timestamp=datetime.datetime.now(datetime.timezone.utc),
                )
                await log_ch.send(embed=embed)
            return True
        except Exception as e:
            print(f"Error handling mass mentions: {e}")

    return False


def register_mod_commands(bot: commands.Bot) -> None:
    @bot.tree.command(name="clear", description="Bulk delete messages in the channel")
    @app_commands.describe(amount="Number of messages to delete (1-100)")
    @app_commands.checks.has_permissions(manage_messages=True)
    async def slash_clear(interaction: discord.Interaction, amount: int = 10):
        if amount < 1 or amount > 100:
            await interaction.response.send_message("Please provide a number between 1 and 100.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        deleted = await interaction.channel.purge(limit=amount)
        await interaction.followup.send(f"🧹 Successfully purged **{len(deleted)}** messages.", ephemeral=True)

        log_ch = discord.utils.get(interaction.guild.text_channels, name="logs")
        if log_ch:
            embed = discord.Embed(
                title="🧹 Messages Purged",
                description=f"**Moderator:** {interaction.user.mention}\n**Channel:** {interaction.channel.mention}\n**Amount:** {len(deleted)} messages",
                color=discord.Color.blue(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed)

    @bot.tree.command(name="kick", description="Kick a member from the server")
    @app_commands.describe(member="Member to kick", reason="Reason for kicking")
    @app_commands.checks.has_permissions(kick_members=True)
    async def slash_kick(interaction: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
        if member.top_role >= interaction.user.top_role and interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("❌ You cannot kick someone with an equal or higher role!", ephemeral=True)
            return

        await member.kick(reason=f"{reason} (Kicked by {interaction.user})")
        await interaction.response.send_message(f"👢 Kicked **{member}** | Reason: `{reason}`")

        log_ch = discord.utils.get(interaction.guild.text_channels, name="logs")
        if log_ch:
            embed = discord.Embed(
                title="👢 Member Kicked",
                description=f"**User:** {member.mention} (`{member.id}`)\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}",
                color=discord.Color.red(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed)

    @bot.tree.command(name="ban", description="Ban a member from the server")
    @app_commands.describe(member="Member to ban", reason="Reason for banning")
    @app_commands.checks.has_permissions(ban_members=True)
    async def slash_ban(interaction: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
        if member.top_role >= interaction.user.top_role and interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("❌ You cannot ban someone with an equal or higher role!", ephemeral=True)
            return

        await member.ban(reason=f"{reason} (Banned by {interaction.user})")
        await interaction.response.send_message(f"🔨 Banned **{member}** | Reason: `{reason}`")

        log_ch = discord.utils.get(interaction.guild.text_channels, name="logs")
        if log_ch:
            embed = discord.Embed(
                title="🔨 Member Banned",
                description=f"**User:** {member.mention} (`{member.id}`)\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}",
                color=discord.Color.dark_red(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed)

    @bot.tree.command(name="timeout", description="Timeout (mute) a member for a duration in minutes")
    @app_commands.describe(member="Member to timeout", minutes="Duration in minutes", reason="Reason for timeout")
    @app_commands.checks.has_permissions(moderate_members=True)
    async def slash_timeout(interaction: discord.Interaction, member: discord.Member, minutes: int = 10, reason: str = "No reason provided"):
        if member.top_role >= interaction.user.top_role and interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("❌ You cannot timeout someone with an equal or higher role!", ephemeral=True)
            return

        duration = datetime.timedelta(minutes=minutes)
        await member.timeout(duration, reason=f"{reason} (Timed out by {interaction.user})")
        await interaction.response.send_message(f"⏳ Timed out **{member}** for **{minutes}m** | Reason: `{reason}`")

        log_ch = discord.utils.get(interaction.guild.text_channels, name="logs")
        if log_ch:
            embed = discord.Embed(
                title="⏳ Member Timed Out",
                description=f"**User:** {member.mention} (`{member.id}`)\n**Moderator:** {interaction.user.mention}\n**Duration:** {minutes} minutes\n**Reason:** {reason}",
                color=discord.Color.gold(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed)

    @bot.tree.command(name="warn", description="Issue an official warning to a member")
    @app_commands.describe(member="Member to warn", reason="Reason for warning")
    async def slash_warn(interaction: discord.Interaction, member: discord.Member, reason: str = "Violation of server rules"):
        if not is_staff_member(interaction.user):
            await interaction.response.send_message("❌ You do not have permission to warn members.", ephemeral=True)
            return

        try:
            embed_dm = discord.Embed(
                title=f"⚠️ Official Warning from {interaction.guild.name}",
                description=f"You have been officially warned by staff.\n\n**Reason:** {reason}\n\nPlease review `#rules` to avoid further moderation action.",
                color=discord.Color.gold(),
            )
            await member.send(embed=embed_dm)
            dm_status = "DM sent"
        except Exception:
            dm_status = "DMs closed"

        await interaction.response.send_message(f"⚠️ Warned **{member}** ({dm_status}) | Reason: `{reason}`")

        log_ch = discord.utils.get(interaction.guild.text_channels, name="logs")
        if log_ch:
            embed = discord.Embed(
                title="⚠️ Member Warned",
                description=f"**User:** {member.mention} (`{member.id}`)\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}\n**DM Status:** {dm_status}",
                color=discord.Color.gold(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed)
