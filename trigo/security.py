"""Anti-Nuke guard, Join-Flood Anti-Raid shield, and channel lockdown commands."""

import asyncio
from collections import defaultdict, deque
import datetime
import time
import discord
from discord import app_commands
from discord.ext import commands

from .config import is_staff_member

# Anti-Nuke tracking: (guild_id, user_id) -> deque of timestamps
DESTRUCTIVE_ACTIONS: dict[tuple[int, int], deque] = defaultdict(lambda: deque(maxlen=10))
ANTINUKE_COOLDOWN: dict[tuple[int, int], float] = {}

# Anti-Raid tracking: guild_id -> deque of join timestamps
RECENT_JOINS: dict[int, deque] = defaultdict(lambda: deque(maxlen=30))
RAID_MODE_UNTIL: dict[int, float] = {}
RAID_ALERT_COOLDOWN: dict[int, float] = {}

NUKE_WINDOW_SECS = 30.0
NUKE_THRESHOLD = 2
RAID_WINDOW_SECS = 15.0
RAID_THRESHOLD = 5
RAID_DURATION_SECS = 300.0


def is_raid_mode_active(guild_id: int) -> bool:
    return time.time() < RAID_MODE_UNTIL.get(guild_id, 0.0)


async def _send_security_alert(guild: discord.Guild, embed: discord.Embed, ping_owner: bool = True) -> None:
    content = f"🚨 <@{guild.owner_id}>" if ping_owner and guild.owner_id else None
    allowed = discord.AllowedMentions(everyone=False, roles=False, users=True)
    for ch_name in ("logs", "staff-chat"):
        ch = discord.utils.get(guild.text_channels, name=ch_name)
        if ch:
            try:
                await ch.send(content=content, embed=embed, allowed_mentions=allowed)
            except Exception as e:
                print(f"[Security] Failed alert in #{ch_name}: {e}")


async def record_destructive_audit_action(
    bot: discord.Client,
    guild: discord.Guild,
    action: discord.AuditLogAction,
    target_id: int | None,
    action_label: str,
) -> None:
    """Detect rapid channel/role deletions or mass bans/kicks and strip rogue staff roles."""
    if not guild or not guild.me or not guild.me.guild_permissions.view_audit_log:
        return

    await asyncio.sleep(0.7)
    executor = None
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    try:
        async for entry in guild.audit_logs(limit=6, action=action):
            if (now_dt - entry.created_at).total_seconds() > 12:
                continue
            if target_id is None or (entry.target and getattr(entry.target, "id", None) == target_id):
                executor = entry.user
                break
    except Exception as e:
        print(f"[AntiNuke] Audit log lookup failed: {e}")
        return

    if not executor or executor.id in (guild.owner_id, bot.user.id if bot.user else 0):
        return

    key = (guild.id, executor.id)
    now = time.time()
    q = DESTRUCTIVE_ACTIONS[key]
    q.append(now)
    recent = [ts for ts in q if now - ts <= NUKE_WINDOW_SECS]
    if len(recent) < NUKE_THRESHOLD:
        return

    if now - ANTINUKE_COOLDOWN.get(key, 0.0) < 15.0:
        return
    ANTINUKE_COOLDOWN[key] = now

    member = guild.get_member(executor.id)
    stripped_roles = []
    timed_out = False

    if member:
        removable = [
            r for r in member.roles
            if not r.is_default() and not r.managed and guild.me.top_role > r
        ]
        if removable:
            try:
                await member.remove_roles(*removable, reason=f"Anti-Nuke Triggered ({action_label})")
                stripped_roles = [r.name for r in removable]
            except Exception as e:
                print(f"[AntiNuke] Role strip failed for {executor}: {e}")

        try:
            await member.timeout(
                datetime.timedelta(days=7),
                reason=f"Anti-Nuke Triggered ({action_label})",
            )
            timed_out = True
        except Exception as e:
            print(f"[AntiNuke] Timeout failed for {executor}: {e}")

    embed = discord.Embed(
        title="🚨 ANTI-NUKE GUARD TRIGGERED",
        description=(
            f"**Executor:** {executor.mention} (`{executor}` | `{executor.id}`)\n"
            f"**Trigger:** `{len(recent)}` `{action_label}` actions within `{int(NUKE_WINDOW_SECS)}s`\n"
            f"**Roles Stripped:** `{', '.join(stripped_roles) if stripped_roles else 'None'}`\n"
            f"**7d Timeout Applied:** `{'Yes' if timed_out else 'No'}`"
        ),
        color=discord.Color.dark_red(),
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    await _send_security_alert(guild, embed, ping_owner=True)


async def handle_join_raid_check(member: discord.Member) -> bool:
    """Detect join floods, enable temporary Raid Mode, and quarantine flood joins."""
    guild = member.guild
    now = time.time()
    q = RECENT_JOINS[guild.id]
    q.append(now)
    recent_count = sum(1 for ts in q if now - ts <= RAID_WINDOW_SECS)

    if recent_count >= RAID_THRESHOLD and not is_raid_mode_active(guild.id):
        RAID_MODE_UNTIL[guild.id] = now + RAID_DURATION_SECS
        if now - RAID_ALERT_COOLDOWN.get(guild.id, 0.0) > 60.0:
            RAID_ALERT_COOLDOWN[guild.id] = now
            embed = discord.Embed(
                title="🚨 ANTI-RAID MODE AUTO-ENABLED",
                description=(
                    f"Detected **`{recent_count}` joins in `{int(RAID_WINDOW_SECS)}s`**!\n"
                    f"Raid Mode is active for **5 minutes** (use `/raidmode off` to disable early).\n"
                    "New joiners during Raid Mode are automatically timed out for 15 minutes."
                ),
                color=discord.Color.red(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await _send_security_alert(guild, embed, ping_owner=True)

    if is_raid_mode_active(guild.id):
        try:
            await member.timeout(
                datetime.timedelta(minutes=15),
                reason="Auto-Mod: Joined during active Anti-Raid Mode",
            )
            log_ch = discord.utils.get(guild.text_channels, name="logs")
            if log_ch:
                embed = discord.Embed(
                    title="🛡️ Raid Quarantine Applied",
                    description=f"{member.mention} (`{member.id}`) timed out for 15m (joined during active Raid Mode).",
                    color=discord.Color.orange(),
                    timestamp=datetime.datetime.now(datetime.timezone.utc),
                )
                await log_ch.send(embed=embed)
            return True
        except Exception as e:
            print(f"[AntiRaid] Failed quarantining {member.id}: {e}")
    return False


def register_security_commands(bot: commands.Bot) -> None:
    @bot.tree.command(name="lock", description="Lock a channel so regular members cannot send messages")
    @app_commands.describe(channel="Channel to lock (defaults to current)", reason="Reason for locking")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def slash_lock(
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        reason: str = "Channel locked by staff",
    ):
        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("❌ Please select a text channel.", ephemeral=True)
            return

        overwrite = target.overwrites_for(interaction.guild.default_role)
        overwrite.send_messages = False
        await target.set_permissions(interaction.guild.default_role, overwrite=overwrite, reason=f"{reason} ({interaction.user})")
        await interaction.response.send_message(f"🔒 Locked {target.mention} | Reason: `{reason}`")

        log_ch = discord.utils.get(interaction.guild.text_channels, name="logs")
        if log_ch:
            embed = discord.Embed(
                title="🔒 Channel Locked",
                description=f"**Channel:** {target.mention}\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}",
                color=discord.Color.red(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed)

    @bot.tree.command(name="unlock", description="Unlock a locked channel")
    @app_commands.describe(channel="Channel to unlock (defaults to current)", reason="Reason for unlocking")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def slash_unlock(
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        reason: str = "Channel unlocked by staff",
    ):
        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("❌ Please select a text channel.", ephemeral=True)
            return

        overwrite = target.overwrites_for(interaction.guild.default_role)
        overwrite.send_messages = None
        await target.set_permissions(interaction.guild.default_role, overwrite=overwrite, reason=f"{reason} ({interaction.user})")
        await interaction.response.send_message(f"🔓 Unlocked {target.mention} | Reason: `{reason}`")

        log_ch = discord.utils.get(interaction.guild.text_channels, name="logs")
        if log_ch:
            embed = discord.Embed(
                title="🔓 Channel Unlocked",
                description=f"**Channel:** {target.mention}\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}",
                color=discord.Color.green(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed)

    @bot.tree.command(name="slowmode", description="Set slowmode delay (in seconds) for a channel")
    @app_commands.describe(seconds="Delay in seconds (0 to disable, max 21600)", channel="Target channel")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def slash_slowmode(
        interaction: discord.Interaction,
        seconds: int,
        channel: discord.TextChannel | None = None,
    ):
        if seconds < 0 or seconds > 21600:
            await interaction.response.send_message("❌ Seconds must be between `0` and `21600`.", ephemeral=True)
            return

        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("❌ Please select a text channel.", ephemeral=True)
            return

        await target.edit(slowmode_delay=seconds, reason=f"Slowmode set by {interaction.user}")
        msg = f"🐢 Slowmode disabled in {target.mention}." if seconds == 0 else f"🐢 Slowmode set to **{seconds}s** in {target.mention}."
        await interaction.response.send_message(msg)

    @bot.tree.command(name="raidmode", description="Enable, disable, or inspect Anti-Raid quarantine mode")
    @app_commands.describe(mode="on, off, or status")
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="on", value="on"),
            app_commands.Choice(name="off", value="off"),
            app_commands.Choice(name="status", value="status"),
        ]
    )
    async def slash_raidmode(interaction: discord.Interaction, mode: str):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can manage Raid Mode.", ephemeral=True)
            return

        gid = interaction.guild.id
        if mode == "on":
            RAID_MODE_UNTIL[gid] = time.time() + 1800.0
            await interaction.response.send_message("🚨 **Anti-Raid Mode ENABLED** for 30 minutes (new joins will be quarantined for 15m).")
        elif mode == "off":
            RAID_MODE_UNTIL[gid] = 0.0
            await interaction.response.send_message("✅ **Anti-Raid Mode DISABLED.** Normal joins resumed.")
        else:
            active = is_raid_mode_active(gid)
            rem = max(0, int(RAID_MODE_UNTIL.get(gid, 0.0) - time.time()))
            status_txt = f"🚨 **ACTIVE** (~{rem}s remaining)" if active else "🟢 **OFF** (Auto-triggers on 5+ joins in 15s)"
            await interaction.response.send_message(f"Anti-Raid Status: {status_txt}", ephemeral=True)

        if mode in ("on", "off"):
            log_ch = discord.utils.get(interaction.guild.text_channels, name="logs")
            if log_ch:
                embed = discord.Embed(
                    title=f"🛡️ Raid Mode Manually Set: {mode.upper()}",
                    description=f"**Moderator:** {interaction.user.mention}",
                    color=discord.Color.red() if mode == "on" else discord.Color.green(),
                    timestamp=datetime.datetime.now(datetime.timezone.utc),
                )
                await log_ch.send(embed=embed)
