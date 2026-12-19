"""Anti-Nuke guard, Anti-Bot-Add, Webhook shield, Guild Backup/Restore, Anti-Raid, and lockdown commands."""

import asyncio
from collections import defaultdict, deque
import datetime
import json
from pathlib import Path
import time
import discord
from discord import app_commands
from discord.ext import commands

from .config import (
    DEFAULT_LOG_CHANNEL_NAMES,
    get_guild_config,
    is_staff_member,
    resolve_text_channel,
    send_mod_log,
)

# Anti-Nuke tracking: (guild_id, user_id, action_group) -> deque of timestamps
DESTRUCTIVE_ACTIONS: dict[tuple[int, int, str], deque] = defaultdict(lambda: deque(maxlen=15))
ANTINUKE_COOLDOWN: dict[tuple[int, int], float] = {}
WEBHOOK_COOLDOWN: dict[int, float] = {}

# Pre-action snapshot cache for instant recovery on anti-nuke trigger
BACKUP_DIR = Path(__file__).resolve().parent.parent / "data" / "guild_backups"
GUILD_SNAPSHOTS: dict[int, dict] = {}
RESTORED_CHANNELS: set[int] = set()
RESTORED_ROLES: set[int] = set()
# Track IDs created by rogue actors during burst so we can clean them up
RECENT_CREATED_CHANNELS: dict[tuple[int, int], deque] = defaultdict(lambda: deque(maxlen=10))
RECENT_CREATED_ROLES: dict[tuple[int, int], deque] = defaultdict(lambda: deque(maxlen=10))

# Anti-Raid tracking: guild_id -> deque of join timestamps
RECENT_JOINS: dict[int, deque] = defaultdict(lambda: deque(maxlen=30))
RAID_MODE_UNTIL: dict[int, float] = {}
RAID_ALERT_COOLDOWN: dict[int, float] = {}

NUKE_WINDOW_SECS = 30.0
NUKE_THRESHOLD = 2
CREATE_WINDOW_SECS = 15.0
CREATE_THRESHOLD = 3
RAID_WINDOW_SECS = 15.0
RAID_THRESHOLD = 5
RAID_DURATION_SECS = 300.0


def is_raid_mode_active(guild_id: int) -> bool:
    return time.time() < RAID_MODE_UNTIL.get(guild_id, 0.0)


def _backup_path(guild_id: int) -> Path:
    return BACKUP_DIR / f"{guild_id}.json"


def _serialize_overwrites(channel: discord.abc.GuildChannel) -> list[dict]:
    out = []
    for target, ow in channel.overwrites.items():
        allow, deny = ow.pair()
        out.append({
            "id": str(target.id),
            "type": "role" if isinstance(target, discord.Role) else "member",
            "name": getattr(target, "name", ""),
            "allow": str(allow.value),
            "deny": str(deny.value),
        })
    return out


def snapshot_guild_structure(guild: discord.Guild) -> dict:
    """Capture a lightweight JSON backup of guild roles, categories, and channels."""
    roles = []
    for r in sorted(guild.roles, key=lambda x: x.position):
        if r.is_default() or r.managed:
            continue
        roles.append({
            "id": str(r.id),
            "name": r.name,
            "color": r.color.value,
            "hoist": r.hoist,
            "mentionable": r.mentionable,
            "permissions": str(r.permissions.value),
            "position": r.position,
        })

    categories = []
    for cat in sorted(guild.categories, key=lambda x: x.position):
        categories.append({
            "id": str(cat.id),
            "name": cat.name,
            "position": cat.position,
            "overwrites": _serialize_overwrites(cat),
        })

    channels = []
    for ch in sorted(guild.channels, key=lambda x: x.position):
        if isinstance(ch, discord.CategoryChannel):
            continue
        item = {
            "id": str(ch.id),
            "name": ch.name,
            "type": int(ch.type.value),
            "position": ch.position,
            "parent_id": str(ch.category_id) if ch.category_id else None,
            "parent_name": ch.category.name if ch.category else None,
            "overwrites": _serialize_overwrites(ch),
        }
        if isinstance(ch, discord.TextChannel):
            item.update({
                "topic": ch.topic,
                "nsfw": ch.nsfw,
                "slowmode_delay": ch.slowmode_delay,
            })
        elif isinstance(ch, discord.VoiceChannel):
            item.update({
                "bitrate": ch.bitrate,
                "user_limit": ch.user_limit,
                "nsfw": ch.nsfw,
            })
        channels.append(item)

    snap = {
        "guild_id": str(guild.id),
        "guild_name": guild.name,
        "saved_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "roles": roles,
        "categories": categories,
        "channels": channels,
    }
    GUILD_SNAPSHOTS[guild.id] = snap
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        _backup_path(guild.id).write_text(json.dumps(snap, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        print(f"[Backup] Failed writing backup for {guild.name}: {e}")
    return snap


def load_guild_snapshot(guild_id: int) -> dict | None:
    if guild_id in GUILD_SNAPSHOTS:
        return GUILD_SNAPSHOTS[guild_id]
    p = _backup_path(guild_id)
    if p.exists():
        try:
            snap = json.loads(p.read_text(encoding="utf-8"))
            GUILD_SNAPSHOTS[guild_id] = snap
            return snap
        except Exception as e:
            print(f"[Backup] Failed reading backup for {guild_id}: {e}")
    return None


def _build_discord_overwrites(guild: discord.Guild, raw_overwrites: list[dict]) -> dict:
    overwrites = {}
    for entry in raw_overwrites:
        tid = int(entry["id"])
        target = guild.get_role(tid) if entry["type"] == "role" else guild.get_member(tid)
        if not target and entry["type"] == "role" and entry.get("name"):
            target = discord.utils.get(guild.roles, name=entry["name"])
        if not target:
            continue
        allow = discord.Permissions(int(entry.get("allow", "0")))
        deny = discord.Permissions(int(entry.get("deny", "0")))
        overwrites[target] = discord.PermissionOverwrite.from_pair(allow, deny)
    return overwrites


async def _restore_channel_from_snapshot(guild: discord.Guild, ch_data: dict, reason: str) -> discord.abc.GuildChannel | None:
    ctype = ch_data.get("type")
    parent = None
    if ch_data.get("parent_id"):
        parent = guild.get_channel(int(ch_data["parent_id"]))
    if not parent and ch_data.get("parent_name"):
        parent = discord.utils.get(guild.categories, name=ch_data["parent_name"])
    overwrites = _build_discord_overwrites(guild, ch_data.get("overwrites", []))
    try:
        if ctype == discord.ChannelType.category.value:
            return await guild.create_category(
                name=ch_data["name"],
                overwrites=overwrites,
                position=ch_data.get("position", 0),
                reason=reason,
            )
        elif ctype == discord.ChannelType.voice.value:
            return await guild.create_voice_channel(
                name=ch_data["name"],
                category=parent,
                overwrites=overwrites,
                bitrate=min(ch_data.get("bitrate", 64000), guild.bitrate_limit),
                user_limit=ch_data.get("user_limit", 0),
                position=ch_data.get("position", 0),
                reason=reason,
            )
        else:
            return await guild.create_text_channel(
                name=ch_data["name"],
                category=parent,
                overwrites=overwrites,
                topic=ch_data.get("topic") or None,
                nsfw=bool(ch_data.get("nsfw", False)),
                slowmode_delay=int(ch_data.get("slowmode_delay", 0)),
                position=ch_data.get("position", 0),
                reason=reason,
            )
    except Exception as e:
        print(f"[Backup] Failed restoring channel {ch_data.get('name')}: {e}")
        return None


async def _restore_role_from_snapshot(guild: discord.Guild, role_data: dict, reason: str) -> discord.Role | None:
    try:
        return await guild.create_role(
            name=role_data["name"],
            color=discord.Color(int(role_data.get("color", 0))),
            hoist=bool(role_data.get("hoist", False)),
            mentionable=bool(role_data.get("mentionable", False)),
            permissions=discord.Permissions(int(role_data.get("permissions", "0"))),
            reason=reason,
        )
    except Exception as e:
        print(f"[Backup] Failed restoring role {role_data.get('name')}: {e}")
        return None


async def _send_security_alert(guild: discord.Guild, embed: discord.Embed, ping_owner: bool = True) -> None:
    content = f"🚨 <@{guild.owner_id}>" if ping_owner and guild.owner_id else None
    allowed = discord.AllowedMentions(everyone=False, roles=False, users=True)
    targets: list[discord.TextChannel] = []
    seen_ids: set[int] = set()

    primary_log = resolve_text_channel(guild, "log_channel_id", DEFAULT_LOG_CHANNEL_NAMES)
    if primary_log:
        targets.append(primary_log)
        seen_ids.add(primary_log.id)

    for fallback_name in ("staff-chat", "mod-chat"):
        ch = discord.utils.find(lambda c: c.name.lower() == fallback_name, guild.text_channels)
        if ch and ch.id not in seen_ids:
            targets.append(ch)
            seen_ids.add(ch.id)

    for ch in targets:
        try:
            await ch.send(content=content, embed=embed, allowed_mentions=allowed)
        except Exception as e:
            print(f"[Security] Failed alert in #{ch.name}: {e}")


async def _find_audit_executor(
    guild: discord.Guild,
    action: discord.AuditLogAction,
    target_id: int | None,
    max_age_secs: float = 15.0,
):
    """Poll audit log quickly (0.15s -> 0.3s -> 0.5s) for faster anti-nuke response."""
    if not guild.me or not guild.me.guild_permissions.view_audit_log:
        return None
    for delay in (0.15, 0.3, 0.5):
        await asyncio.sleep(delay)
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        try:
            async for entry in guild.audit_logs(limit=6, action=action):
                if (now_dt - entry.created_at).total_seconds() > max_age_secs:
                    continue
                if target_id is None or (entry.target and getattr(entry.target, "id", None) == target_id):
                    return entry.user
        except Exception as e:
            print(f"[AntiNuke] Audit log lookup failed in {guild.name}: {e}")
            return None
    return None


async def _punish_rogue_member(guild: discord.Guild, executor: discord.abc.User, reason: str) -> tuple[list[str], bool]:
    """Strip all removable non-managed roles below bot's top role and apply 7d timeout."""
    member = guild.get_member(executor.id)
    stripped_roles: list[str] = []
    timed_out = False
    if not member:
        return stripped_roles, timed_out

    removable = [
        r for r in member.roles
        if not r.is_default() and not r.managed and guild.me and guild.me.top_role > r
    ]
    if removable:
        try:
            await member.remove_roles(*removable, reason=reason)
            stripped_roles = [r.name for r in removable]
        except Exception as e:
            print(f"[AntiNuke] Role strip failed for {executor}: {e}")

    try:
        await member.timeout(datetime.timedelta(days=7), reason=reason)
        timed_out = True
    except Exception as e:
        print(f"[AntiNuke] Timeout failed for {executor}: {e}")

    return stripped_roles, timed_out


async def handle_bot_add_protection(bot: commands.Bot, member: discord.Member) -> bool:
    """Kick any bot added by someone other than the server owner and neutralize the adder."""
    if not member.bot:
        return False
    guild = member.guild
    if not get_guild_config(guild.id).get("antinuke_enabled", True):
        return False

    executor = await _find_audit_executor(guild, discord.AuditLogAction.bot_add, member.id, max_age_secs=30.0)
    bot_uid = bot.user.id if bot.user else 0
    if executor and executor.id in (guild.owner_id, bot_uid):
        await send_mod_log(
            guild,
            "🤖 Authorized Bot Added",
            f"**Bot:** {member.mention} (`{member.id}`)\n**Added by:** {executor.mention} (Server Owner)",
            discord.Color.blue(),
        )
        return False

    # Unauthorized (or unverifiable non-owner) bot addition -> kick immediately!
    kicked = False
    try:
        await member.kick(reason="Anti-Nuke: Unauthorized bot addition blocked (Owner-only)")
        kicked = True
    except Exception as e:
        print(f"[AntiNuke] Failed kicking rogue bot {member}: {e}")

    stripped_roles: list[str] = []
    timed_out = False
    if executor:
        stripped_roles, timed_out = await _punish_rogue_member(
            guild, executor, f"Anti-Nuke: Added unauthorized bot {member} ({member.id})"
        )

    exec_txt = f"{executor.mention} (`{executor}` | `{executor.id}`)" if executor else "`Unknown (Audit log unavailable)`"
    embed = discord.Embed(
        title="🚨 UNAUTHORIZED BOT BLOCKED",
        description=(
            f"**Bot:** {member} (`{member.id}`)\n"
            f"**Added by:** {exec_txt}\n"
            f"**Bot Kicked:** `{'Yes' if kicked else 'FAILED — check permissions!'}`\n"
            f"**Adder Roles Stripped:** `{', '.join(stripped_roles) if stripped_roles else 'None'}`\n"
            f"**Adder 7d Timeout:** `{'Yes' if timed_out else 'No'}`"
        ),
        color=discord.Color.dark_red(),
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    await _send_security_alert(guild, embed, ping_owner=True)
    return True


async def handle_webhook_update(bot: commands.Bot, channel: discord.abc.GuildChannel) -> None:
    """Block unauthorized webhook creation immediately, delete the webhook, and neutralize creator."""
    guild = getattr(channel, "guild", None)
    if not guild or not isinstance(channel, discord.TextChannel):
        return
    if not get_guild_config(guild.id).get("antinuke_enabled", True):
        return
    if not guild.me or not guild.me.guild_permissions.view_audit_log:
        return

    await asyncio.sleep(0.2)
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    bot_uid = bot.user.id if bot.user else 0
    flagged_entries = []
    try:
        async for entry in guild.audit_logs(limit=6, action=discord.AuditLogAction.webhook_create):
            if (now_dt - entry.created_at).total_seconds() > 12:
                continue
            target_ch = getattr(entry.extra, "channel", None) if entry.extra else None
            if target_ch and target_ch.id != channel.id:
                continue
            if entry.user and entry.user.id in (guild.owner_id, bot_uid):
                continue
            flagged_entries.append(entry)
    except Exception as e:
        print(f"[AntiNuke] Webhook audit log check failed: {e}")
        return

    if not flagged_entries:
        return

    for entry in flagged_entries:
        wh_id = getattr(entry.target, "id", None)
        if not wh_id:
            continue
        now = time.time()
        if now - WEBHOOK_COOLDOWN.get(wh_id, 0.0) < 30.0:
            continue
        WEBHOOK_COOLDOWN[wh_id] = now

        deleted = False
        try:
            hooks = await channel.webhooks()
            for wh in hooks:
                if wh.id == wh_id:
                    await wh.delete(reason="Anti-Nuke: Unauthorized webhook blocked")
                    deleted = True
                    break
        except Exception as e:
            print(f"[AntiNuke] Failed deleting webhook {wh_id}: {e}")

        executor = entry.user
        stripped_roles, timed_out = ([], False)
        if executor:
            stripped_roles, timed_out = await _punish_rogue_member(
                guild, executor, f"Anti-Nuke: Unauthorized webhook in #{channel.name}"
            )

        embed = discord.Embed(
            title="🚨 UNAUTHORIZED WEBHOOK BLOCKED",
            description=(
                f"**Channel:** {channel.mention}\n"
                f"**Creator:** {executor.mention if executor else '`Unknown`'}\n"
                f"**Webhook Deleted:** `{'Yes' if deleted else 'No / already removed'}`\n"
                f"**Roles Stripped:** `{', '.join(stripped_roles) if stripped_roles else 'None'}`\n"
                f"**7d Timeout:** `{'Yes' if timed_out else 'No'}`"
            ),
            color=discord.Color.dark_red(),
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        await _send_security_alert(guild, embed, ping_owner=True)


async def record_destructive_audit_action(
    bot: discord.Client,
    guild: discord.Guild,
    action: discord.AuditLogAction,
    target_id: int | None,
    action_label: str,
    window_secs: float = NUKE_WINDOW_SECS,
    threshold: int = NUKE_THRESHOLD,
    group_key: str | None = None,
) -> None:
    """Detect rapid deletes, bans, kicks, or create-spam bursts, neutralize rogue staff, and auto-recover."""
    if not guild or not guild.me or not guild.me.guild_permissions.view_audit_log:
        return
    if not get_guild_config(guild.id).get("antinuke_enabled", True):
        return

    executor = await _find_audit_executor(guild, action, target_id)
    if not executor or executor.id in (guild.owner_id, bot.user.id if bot.user else 0):
        # Refresh snapshot silently on legitimate owner channel/role changes
        if executor and executor.id == guild.owner_id and action in (
            discord.AuditLogAction.channel_create,
            discord.AuditLogAction.channel_delete,
            discord.AuditLogAction.role_create,
            discord.AuditLogAction.role_delete,
        ):
            snapshot_guild_structure(guild)
        return

    now = time.time()
    if target_id and action == discord.AuditLogAction.channel_create:
        RECENT_CREATED_CHANNELS[(guild.id, executor.id)].append((now, target_id))
    elif target_id and action == discord.AuditLogAction.role_create:
        RECENT_CREATED_ROLES[(guild.id, executor.id)].append((now, target_id))

    gkey = group_key or action_label
    key = (guild.id, executor.id, gkey)
    q = DESTRUCTIVE_ACTIONS[key]
    q.append(now)
    recent = [ts for ts in q if now - ts <= window_secs]
    if len(recent) < threshold:
        return

    # Attempt instant auto-recovery for deleted channel/role when anti-nuke triggers
    restored_note = ""
    snap = load_guild_snapshot(guild.id)
    if snap and target_id and action == discord.AuditLogAction.channel_delete and target_id not in RESTORED_CHANNELS:
        ch_data = next((c for c in snap.get("channels", []) + snap.get("categories", []) if int(c["id"]) == target_id), None)
        if ch_data:
            new_ch = await _restore_channel_from_snapshot(guild, ch_data, "Anti-Nuke Auto-Restore")
            if new_ch:
                RESTORED_CHANNELS.add(target_id)
                restored_note = f"\n**Auto-Restored Channel:** `#{new_ch.name}`"
    elif snap and target_id and action == discord.AuditLogAction.role_delete and target_id not in RESTORED_ROLES:
        r_data = next((r for r in snap.get("roles", []) if int(r["id"]) == target_id), None)
        if r_data:
            new_r = await _restore_role_from_snapshot(guild, r_data, "Anti-Nuke Auto-Restore")
            if new_r:
                RESTORED_ROLES.add(target_id)
                restored_note = f"\n**Auto-Restored Role:** `{new_r.name}`"

    # Clean up spam-created channels/roles if create burst triggered
    cleanup_count = 0
    if action == discord.AuditLogAction.channel_create:
        for ts, cid in list(RECENT_CREATED_CHANNELS[(guild.id, executor.id)]):
            if now - ts <= window_secs:
                ch_obj = guild.get_channel(cid)
                if ch_obj:
                    try:
                        await ch_obj.delete(reason="Anti-Nuke: Spam channel cleanup")
                        cleanup_count += 1
                    except Exception:
                        pass
        RECENT_CREATED_CHANNELS[(guild.id, executor.id)].clear()
        if cleanup_count:
            restored_note = f"\n**Spam Channels Deleted:** `{cleanup_count}`"
    elif action == discord.AuditLogAction.role_create:
        for ts, rid in list(RECENT_CREATED_ROLES[(guild.id, executor.id)]):
            if now - ts <= window_secs:
                r_obj = guild.get_role(rid)
                if r_obj and guild.me.top_role > r_obj:
                    try:
                        await r_obj.delete(reason="Anti-Nuke: Spam role cleanup")
                        cleanup_count += 1
                    except Exception:
                        pass
        RECENT_CREATED_ROLES[(guild.id, executor.id)].clear()
        if cleanup_count:
            restored_note = f"\n**Spam Roles Deleted:** `{cleanup_count}`"

    cd_key = (guild.id, executor.id)
    if now - ANTINUKE_COOLDOWN.get(cd_key, 0.0) < 15.0:
        return
    ANTINUKE_COOLDOWN[cd_key] = now

    stripped_roles, timed_out = await _punish_rogue_member(
        guild, executor, f"Anti-Nuke Triggered ({action_label})"
    )

    embed = discord.Embed(
        title="🚨 ANTI-NUKE GUARD TRIGGERED",
        description=(
            f"**Executor:** {executor.mention} (`{executor}` | `{executor.id}`)\n"
            f"**Trigger:** `{len(recent)}` `{action_label}` actions within `{int(window_secs)}s`\n"
            f"**Roles Stripped:** `{', '.join(stripped_roles) if stripped_roles else 'None'}`\n"
            f"**7d Timeout Applied:** `{'Yes' if timed_out else 'No'}`{restored_note}"
        ),
        color=discord.Color.dark_red(),
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    await _send_security_alert(guild, embed, ping_owner=True)


async def handle_join_raid_check(member: discord.Member) -> bool:
    """Detect join floods, enable temporary Raid Mode, and quarantine flood joins."""
    guild = member.guild
    if not get_guild_config(guild.id).get("antiraid_enabled", True):
        return False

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
            await send_mod_log(
                guild,
                "🛡️ Raid Quarantine Applied",
                f"{member.mention} (`{member.id}`) timed out for 15m (joined during active Raid Mode).",
                discord.Color.orange(),
            )
            return True
        except Exception as e:
            print(f"[AntiRaid] Failed quarantining {member.id}: {e}")
    return False


def register_security_commands(bot: commands.Bot) -> None:
    @bot.tree.command(name="lock", description="Lock a channel so regular members cannot send messages")
    @app_commands.describe(channel="Channel to lock (defaults to current)", reason="Reason for locking")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.guild_only()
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
        await send_mod_log(
            interaction.guild,
            "🔒 Channel Locked",
            f"**Channel:** {target.mention}\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}",
            discord.Color.red(),
        )

    @bot.tree.command(name="unlock", description="Unlock a locked channel")
    @app_commands.describe(channel="Channel to unlock (defaults to current)", reason="Reason for unlocking")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.guild_only()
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
        await send_mod_log(
            interaction.guild,
            "🔓 Channel Unlocked",
            f"**Channel:** {target.mention}\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}",
            discord.Color.green(),
        )

    @bot.tree.command(name="slowmode", description="Set slowmode delay (in seconds) for a channel")
    @app_commands.describe(seconds="Delay in seconds (0 to disable, max 21600)", channel="Target channel")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.guild_only()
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
    @app_commands.guild_only()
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
            await send_mod_log(
                interaction.guild,
                f"🛡️ Raid Mode Manually Set: {mode.upper()}",
                f"**Moderator:** {interaction.user.mention}",
                discord.Color.red() if mode == "on" else discord.Color.green(),
            )

    backup_group = app_commands.Group(
        name="backup",
        description="Save, inspect, or restore server structure backups (Owner only)",
        guild_only=True,
    )

    @backup_group.command(name="save", description="Save a fresh backup snapshot of roles, categories, and channels")
    async def backup_save(interaction: discord.Interaction):
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("❌ Only the server owner can manage backups.", ephemeral=True)
            return
        snap = snapshot_guild_structure(interaction.guild)
        await interaction.response.send_message(
            f"✅ Backup saved for **{interaction.guild.name}**!\n"
            f"• Roles: `{len(snap['roles'])}` | Categories: `{len(snap['categories'])}` | Channels: `{len(snap['channels'])}`",
            ephemeral=True,
        )

    @backup_group.command(name="info", description="Show details about the latest saved backup snapshot")
    async def backup_info(interaction: discord.Interaction):
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("❌ Only the server owner can view backups.", ephemeral=True)
            return
        snap = load_guild_snapshot(interaction.guild.id)
        if not snap:
            await interaction.response.send_message("ℹ️ No backup found yet. Run `/backup save` first.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"📦 **Latest Backup — {snap['guild_name']}**\n"
            f"• Saved at: `{snap['saved_at']}`\n"
            f"• Roles: `{len(snap['roles'])}` | Categories: `{len(snap['categories'])}` | Channels: `{len(snap['channels'])}`",
            ephemeral=True,
        )

    @backup_group.command(name="restore", description="Recreate any missing roles, categories, or channels from backup")
    async def backup_restore(interaction: discord.Interaction):
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("❌ Only the server owner can restore backups.", ephemeral=True)
            return
        snap = load_guild_snapshot(interaction.guild.id)
        if not snap:
            await interaction.response.send_message("ℹ️ No backup found yet. Run `/backup save` first.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        restored_roles = 0
        restored_cats = 0
        restored_chs = 0

        existing_role_names = {r.name for r in guild.roles}
        for r_data in snap.get("roles", []):
            if guild.get_role(int(r_data["id"])) or r_data["name"] in existing_role_names:
                continue
            if await _restore_role_from_snapshot(guild, r_data, "Backup restore by owner"):
                restored_roles += 1

        existing_cat_names = {c.name for c in guild.categories}
        for cat_data in snap.get("categories", []):
            if guild.get_channel(int(cat_data["id"])) or cat_data["name"] in existing_cat_names:
                continue
            if await _restore_channel_from_snapshot(guild, {**cat_data, "type": discord.ChannelType.category.value}, "Backup restore by owner"):
                restored_cats += 1

        existing_ch_keys = {(c.name, int(c.type.value)) for c in guild.channels if not isinstance(c, discord.CategoryChannel)}
        for ch_data in snap.get("channels", []):
            if guild.get_channel(int(ch_data["id"])) or (ch_data["name"], ch_data["type"]) in existing_ch_keys:
                continue
            if await _restore_channel_from_snapshot(guild, ch_data, "Backup restore by owner"):
                restored_chs += 1

        await interaction.followup.send(
            f"♻️ **Restore Complete:**\n"
            f"• Roles restored: `{restored_roles}`\n"
            f"• Categories restored: `{restored_cats}`\n"
            f"• Channels restored: `{restored_chs}`",
            ephemeral=True,
        )

    bot.tree.add_command(backup_group)
