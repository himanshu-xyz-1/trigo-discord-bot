"""Disboard auto-bump tracking and 2-hour cooldown reminder loop."""

import datetime
import json
import os
import time
import discord
from discord.ext import tasks

from .config import BOT_CMDS_CH_ID, BUMP_NOTIFY_USER_ID, BUMP_STATE_PATH


def load_bump_state() -> dict:
    if os.path.exists(BUMP_STATE_PATH):
        try:
            with open(BUMP_STATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "last_bump_time": 0,
        "next_bump_time": 0,
        "channel_id": BOT_CMDS_CH_ID,
        "bumper_id": None,
        "reminder_sent": True,
    }


def save_bump_state(state: dict) -> None:
    try:
        os.makedirs(os.path.dirname(BUMP_STATE_PATH), exist_ok=True)
        with open(BUMP_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        print(f"Error saving bump state: {e}")


async def handle_disboard_bump(message: discord.Message) -> None:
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
    save_bump_state(state)
    print(f"Disboard bump detected! Next reminder at {next_ts}")

    bumper_mention = user_obj.mention if user_obj else "you"
    confirm_embed = discord.Embed(
        title="⏳ Disboard Bump Tracker",
        description=(
            f"Thank you {bumper_mention} for bumping the server!\n\n"
            f"• **Next Bump Ready:** <t:{next_ts}:R> (<t:{next_ts}:t>)\n"
            f"• **Auto-Reminder:** I will automatically ping here in <#{message.channel.id}> as soon as cooldown ends!"
        ),
        color=discord.Color.from_rgb(180, 20, 30),
    )
    confirm_embed.set_footer(text="Archons~ • Auto Bump System")
    try:
        await message.channel.send(embed=confirm_embed)
    except Exception as e:
        print(f"Error sending bump confirmation: {e}")


def create_bump_reminder_loop(bot: discord.Client):
    @tasks.loop(seconds=15)
    async def bump_reminder_loop():
        state = load_bump_state()
        next_ts = state.get("next_bump_time", 0)
        reminder_sent = state.get("reminder_sent", True)

        if next_ts > 0 and not reminder_sent and time.time() >= next_ts:
            ch_id = state.get("channel_id", BOT_CMDS_CH_ID)
            channel = bot.get_channel(ch_id)
            if channel:
                target_uid = BUMP_NOTIFY_USER_ID or (channel.guild.owner_id if getattr(channel, "guild", None) else 0)
                ping = f"<@{target_uid}> " if target_uid else ""
                embed = discord.Embed(
                    title="⏰ Disboard Bump is Ready!",
                    description=(
                        "Server ko bump karne ka 2 ghante ka cooldown khatam ho gaya hai! 🚀\n\n"
                        "Type **`/bump`** right now to boost **Archons~** on Disboard!"
                    ),
                    color=discord.Color.green(),
                    timestamp=datetime.datetime.now(datetime.timezone.utc),
                )
                embed.set_footer(text="Archons~ • Auto Bump Reminder System")
                try:
                    await channel.send(
                        content=f"🔔 {ping}**Disboard Bump is Ready!**",
                        embed=embed,
                        allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
                    )
                    state["reminder_sent"] = True
                    save_bump_state(state)
                    print(f"Disboard bump reminder dispatched to #{channel.name}!")
                except Exception as e:
                    print(f"Failed to send bump reminder: {e}")

    return bump_reminder_loop
