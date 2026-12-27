"""Persistent owner-only status Voice Channel where Revo stays deafened 24/7."""

import asyncio
import time
import discord
from discord.ext import commands, tasks

from .config import get_guild_config

STATUS_VC_NAME = "revo core"
_REJOIN_COOLDOWN_SECS = 3.0
_last_rejoin_ts: dict[int, float] = {}


def find_status_vc(guild: discord.Guild) -> discord.VoiceChannel | None:
    """Resolve the guild's locked Revo Core status VC (by config ID or name)."""
    cfg = get_guild_config(guild.id)
    configured_id = cfg.get("status_vc_id")
    if configured_id:
        ch = guild.get_channel(int(configured_id))
        if isinstance(ch, discord.VoiceChannel):
            return ch

    # Prefer top-level (uncategorized) VC named "Revo Core"
    top_match = next(
        (
            vc
            for vc in guild.voice_channels
            if vc.category is None and vc.name.strip().lower() == STATUS_VC_NAME
        ),
        None,
    )
    if top_match:
        return top_match

    return next(
        (vc for vc in guild.voice_channels if vc.name.strip().lower() == STATUS_VC_NAME),
        None,
    )


def _is_allowed_in_status_vc(guild: discord.Guild, member: discord.Member, bot: commands.Bot) -> bool:
    """Allow only the bot itself and the server owner / bot owner inside the status VC."""
    if bot.user and member.id == bot.user.id:
        return True
    if guild.owner_id and member.id == guild.owner_id:
        return True
    app_owner_id = getattr(bot, "_owner_id", 0)
    if app_owner_id and member.id == app_owner_id:
        return True
    return False


async def ensure_status_vc_presence(bot: commands.Bot, guild: discord.Guild) -> bool:
    """Join the Revo Core status VC with self_deaf=True via Gateway OP 4 (no PyNaCl needed)."""
    if not guild.me:
        return False
    vc = find_status_vc(guild)
    if vc is None:
        return False

    vs = guild.me.voice
    if vs and vs.channel and vs.channel.id == vc.id and vs.self_deaf:
        return True

    now = time.monotonic()
    last = _last_rejoin_ts.get(guild.id, 0.0)
    if now - last < _REJOIN_COOLDOWN_SECS:
        return False
    _last_rejoin_ts[guild.id] = now

    try:
        await guild.change_voice_state(channel=vc, self_mute=False, self_deaf=True)
        print(f"[StatusVC] Joined #{vc.name} (deafened) in {guild.name}")
        return True
    except Exception as e:
        print(f"[StatusVC] Failed joining #{vc.name} in {guild.name}: {e}")
        return False


async def handle_status_vc_voice_update(
    bot: commands.Bot,
    member: discord.Member,
    before: discord.VoiceState,
    after: discord.VoiceState,
) -> bool:
    """Enforce owner-only access and keep Revo deafened inside the status VC.

    Returns True if the event involved the status VC (so temp VC ignores it).
    """
    guild = member.guild
    vc = find_status_vc(guild)
    if vc is None:
        return False

    entered_status_vc = bool(after.channel and after.channel.id == vc.id)
    left_status_vc = bool(before.channel and before.channel.id == vc.id and not entered_status_vc)

    # Keep Revo itself locked inside the status VC and deafened
    if bot.user and member.id == bot.user.id:
        if left_status_vc or (entered_status_vc and not after.self_deaf):
            await asyncio.sleep(1.0)
            await ensure_status_vc_presence(bot, guild)
        return entered_status_vc or left_status_vc

    # Disconnect anyone except the owner if they somehow bypass permissions
    if entered_status_vc and not _is_allowed_in_status_vc(guild, member, bot):
        try:
            await member.move_to(None, reason="Revo Core status VC is owner-only")
            print(f"[StatusVC] Removed unauthorized user {member} from #{vc.name} in {guild.name}")
        except Exception as e:
            print(f"[StatusVC] Failed removing {member} from #{vc.name} in {guild.name}: {e}")
        return True

    return entered_status_vc or left_status_vc


def create_status_vc_loop(bot: commands.Bot):
    """Background watchdog ensuring Revo stays deafened inside the status VC."""

    @tasks.loop(seconds=60)
    async def status_vc_loop():
        for guild in bot.guilds:
            await ensure_status_vc_presence(bot, guild)

    @status_vc_loop.before_loop
    async def before_status_vc_loop():
        await bot.wait_until_ready()

    return status_vc_loop
