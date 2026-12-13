"""Per-guild Disboard auto-bump tracking and 2-hour cooldown reminder loop."""

import datetime
import time
import discord
from discord.ext import tasks

from .config import (
    BRAND_COLOR,
    BUMP_NOTIFY_USER_ID,
    BUMP_STATE_PATH,
    GUILD_ID,
    get_guild_config,
    load_json_dict,
    save_json_dict,
)


def _empty_bump_state() -> dict:
    return {
        "last_bump_time": 0,
        "next_bump_time": 0,
        "channel_id": 0,
        "bumper_id": None,
        "reminder_sent": True,
    }


def load_all_bump_states() -> dict[str, dict]:
    """Load per-guild Disboard bump states from disk."""
    raw = load_json_dict(BUMP_STATE_PATH)
    # Ignore legacy flat single-guild file format safely
    if "next_bump_time" in raw and isinstance(raw.get("next_bump_time"), (int, float)):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, dict)}


def load_bump_state(guild_id: int) -> dict:
    """Load bump state for a specific guild."""
    all_states = load_all_bump_states()
    state = _empty_bump_state()
    stored = all_states.get(str(guild_id))
    if isinstance(stored, dict):
        state.update(stored)
    return state


def save_bump_state(guild_id: int, state: dict) -> None:
    """Persist bump state for a specific guild."""
    all_states = load_all_bump_states()
    all_states[str(guild_id)] = state
    save_json_dict(BUMP_STATE_PATH, all_states)


async def handle_disboard_bump(message: discord.Message) -> None:
    if not message.guild:
        return

    is_bump = False
    user_obj = None

    if hasattr(message, "interaction_metadata") and message.interaction_metadata:
        if getattr(message.interaction_metadata, "name", "") == "bump":
            is_bump = True
            user_obj = getattr(message.interaction_metadata, "user", None)
    elif hasattr(message, "interaction") and message.interaction:
        if getattr(message.interaction, "name", "") == "bump":
            is_bump = True
            user_obj = getattr(message.interaction, "user", None)

    for emb in message.embeds:
        desc = (emb.description or "").lower()
        if "bump done" in desc:
            is_bump = True
            break

    if not is_bump:
        return

    now = int(time.time())
    next_ts = now + 7200
    state = {
        "last_bump_time": now,
        "next_bump_time": next_ts,
        "channel_id": message.channel.id,
        "bumper_id": user_obj.id if user_obj else None,
        "reminder_sent": False,
    }
    save_bump_state(message.guild.id, state)

    bumper_mention = user_obj.mention if user_obj else "you"
    confirm_embed = discord.Embed(
        title="⏳ Disboard Bump Tracker",
        description=(
            f"Thank you {bumper_mention} for bumping **{message.guild.name}**!\n\n"
            f"• **Next Bump Ready:** <t:{next_ts}:R> (<t:{next_ts}:t>)\n"
            f"• **Auto-Reminder:** I will ping here in <#{message.channel.id}> when the cooldown ends."
        ),
        color=BRAND_COLOR,
    )
    confirm_embed.set_footer(text=f"{message.guild.name} • Auto Bump System")
    try:
        await message.channel.send(embed=confirm_embed)
    except Exception as e:
        print(f"[Bump] Error sending confirmation in {message.guild.name}: {e}")


def create_bump_reminder_loop(bot: discord.Client):
    @tasks.loop(seconds=15)
    async def bump_reminder_loop():
        all_states = load_all_bump_states()
        now = time.time()

        for guild_key, state in list(all_states.items()):
            next_ts = int(state.get("next_bump_time", 0) or 0)
            reminder_sent = state.get("reminder_sent", True)
            if next_ts <= 0 or reminder_sent or now < next_ts:
                continue

            ch_id = int(state.get("channel_id") or 0)
            channel = bot.get_channel(ch_id) if ch_id else None
            if not isinstance(channel, discord.TextChannel):
                continue

            guild = channel.guild
            cfg = get_guild_config(guild.id)
            target_uid = cfg.get("bump_notify_user_id")
            if not target_uid and GUILD_ID and guild.id == GUILD_ID:
                target_uid = BUMP_NOTIFY_USER_ID
            target_uid = target_uid or guild.owner_id

            ping = f"<@{target_uid}> " if target_uid else ""
            embed = discord.Embed(
                title="⏰ Disboard Bump is Ready!",
                description=(
                    "The 2-hour Disboard cooldown has ended!\n\n"
                    f"Type **`/bump`** now to boost **{guild.name}** on Disboard."
                ),
                color=discord.Color.green(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            embed.set_footer(text=f"{guild.name} • Auto Bump Reminder")
            try:
                await channel.send(
                    content=f"🔔 {ping}**Disboard Bump is Ready!**",
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
                )
                state["reminder_sent"] = True
                save_bump_state(guild.id, state)
            except Exception as e:
                print(f"[Bump] Failed sending reminder in {guild.name}: {e}")

    return bump_reminder_loop
