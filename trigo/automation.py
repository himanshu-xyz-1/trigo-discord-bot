"""Auto YouTube upload alerts (#yt-uploads) and Sticky Messages system."""

import asyncio
import datetime
import json
import os
import re
import xml.etree.ElementTree as ET
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from .config import GUILD_ID, STICKY_STATE_PATH, YT_CHANNEL_ID, YT_STATE_PATH, is_staff_member

YT_CHANNEL_ID_REGEX = re.compile(r"^UC[A-Za-z0-9_-]{20,}$")
YT_URL_CHANNEL_REGEX = re.compile(r"youtube\.com/channel/(UC[A-Za-z0-9_-]{20,})", re.IGNORECASE)
YT_HTML_ID_REGEX = re.compile(r'"externalId"\s*:\s*"(UC[A-Za-z0-9_-]{20,})"|<meta itemprop="identifier" content="(UC[A-Za-z0-9_-]{20,})"')
YT_ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}

_STICKY_TASKS: dict[int, asyncio.Task] = {}


def _load_json(path: str, default: dict) -> dict:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return dict(default)


def _save_json(path: str, data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"[Automation] Failed saving {path}: {e}")


# ----------------- YOUTUBE RSS ALERTS -----------------
async def resolve_youtube_channel_id(raw_input: str) -> str | None:
    text = raw_input.strip()
    if YT_CHANNEL_ID_REGEX.match(text):
        return text
    m = YT_URL_CHANNEL_REGEX.search(text)
    if m:
        return m.group(1)

    if text.startswith("@"):
        url = f"https://www.youtube.com/{text}"
    elif text.startswith("http://") or text.startswith("https://"):
        url = text
    else:
        return None

    timeout = aiohttp.ClientTimeout(total=12)
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status != 200:
                    return None
                html_txt = await resp.text()
                match = YT_HTML_ID_REGEX.search(html_txt)
                if match:
                    return match.group(1) or match.group(2)
    except Exception as e:
        print(f"[YouTube] Failed resolving handle {text}: {e}")
    return None


def parse_youtube_feed_xml(xml_text: str) -> dict | None:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    entry = root.find("atom:entry", YT_ATOM_NS)
    if entry is None:
        return None
    vid_el = entry.find("yt:videoId", YT_ATOM_NS)
    title_el = entry.find("atom:title", YT_ATOM_NS)
    link_el = entry.find("atom:link", YT_ATOM_NS)
    author_el = root.find("atom:author/atom:name", YT_ATOM_NS)
    pub_el = entry.find("atom:published", YT_ATOM_NS)
    if vid_el is None or not vid_el.text:
        return None
    vid = vid_el.text.strip()
    return {
        "video_id": vid,
        "title": (title_el.text or "New Video").strip() if title_el is not None else "New Video",
        "url": link_el.attrib.get("href", f"https://www.youtube.com/watch?v={vid}") if link_el is not None else f"https://www.youtube.com/watch?v={vid}",
        "author": (author_el.text or "YouTube").strip() if author_el is not None else "YouTube",
        "published": (pub_el.text or "").strip() if pub_el is not None else "",
    }


async def fetch_latest_youtube_video(channel_id: str) -> dict | None:
    feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    timeout = aiohttp.ClientTimeout(total=12)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(feed_url, headers={"User-Agent": "TrigoBot/1.0"}) as resp:
                if resp.status != 200:
                    return None
                return parse_youtube_feed_xml(await resp.text())
    except Exception as e:
        print(f"[YouTube] RSS fetch error: {e}")
        return None


async def _post_youtube_upload(guild: discord.Guild, video: dict) -> None:
    yt_ch = discord.utils.get(guild.text_channels, name="yt-uploads")
    if not yt_ch:
        return
    ping_role = discord.utils.get(guild.roles, name="YT-Ping")
    ping_txt = f"{ping_role.mention} " if ping_role else ""
    embed = discord.Embed(
        title=f"📺 {video['title'][:250]}",
        url=video["url"],
        description=f"**{video['author']}** just dropped a new video!\n\n👉 [Watch on YouTube]({video['url']})",
        color=discord.Color.from_rgb(255, 0, 0),
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    embed.set_image(url=f"https://i.ytimg.com/vi/{video['video_id']}/hqdefault.jpg")
    embed.set_footer(text="Archons~ • YouTube Auto-Alerts")
    await yt_ch.send(
        content=f"🔴 {ping_txt}New upload is live!",
        embed=embed,
        allowed_mentions=discord.AllowedMentions(roles=True, everyone=False),
    )


def create_yt_watcher_loop(bot: discord.Client):
    @tasks.loop(minutes=3)
    async def yt_watcher_loop():
        state = _load_json(YT_STATE_PATH, {"channel_id": YT_CHANNEL_ID, "last_video_id": ""})
        channel_id = (state.get("channel_id") or YT_CHANNEL_ID or "").strip()
        if not channel_id:
            return

        latest = await fetch_latest_youtube_video(channel_id)
        if not latest:
            return

        last_vid = state.get("last_video_id", "")
        if not last_vid:
            state["channel_id"] = channel_id
            state["last_video_id"] = latest["video_id"]
            _save_json(YT_STATE_PATH, state)
            return

        if latest["video_id"] != last_vid:
            state["last_video_id"] = latest["video_id"]
            _save_json(YT_STATE_PATH, state)
            guild = bot.get_guild(GUILD_ID) if GUILD_ID else (bot.guilds[0] if bot.guilds else None)
            if guild:
                try:
                    await _post_youtube_upload(guild, latest)
                except Exception as e:
                    print(f"[YouTube] Failed posting upload alert: {e}")

    return yt_watcher_loop


# ----------------- STICKY MESSAGES -----------------
def _build_sticky_embed(title: str, body: str) -> discord.Embed:
    embed = discord.Embed(
        title=f"📌 {title}"[:256],
        description=body.replace("\\n", "\n")[:4000],
        color=discord.Color.from_rgb(180, 20, 30),
    )
    embed.set_footer(text="Archons~ • Sticky Message")
    return embed


async def _repost_sticky(channel: discord.TextChannel, cfg: dict) -> None:
    old_id = cfg.get("last_msg_id")
    if old_id:
        try:
            old_msg = await channel.fetch_message(int(old_id))
            await old_msg.delete()
        except Exception:
            pass

    try:
        sent = await channel.send(embed=_build_sticky_embed(cfg["title"], cfg["message"]))
        stickies = _load_json(STICKY_STATE_PATH, {})
        key = str(channel.id)
        if key in stickies:
            stickies[key]["last_msg_id"] = sent.id
            _save_json(STICKY_STATE_PATH, stickies)
    except Exception as e:
        print(f"[Sticky] Repost error in #{channel.name}: {e}")


async def handle_sticky_message(bot: discord.Client, message: discord.Message) -> None:
    if not isinstance(message.channel, discord.TextChannel):
        return
    stickies = _load_json(STICKY_STATE_PATH, {})
    key = str(message.channel.id)
    if key not in stickies:
        return

    existing = _STICKY_TASKS.get(message.channel.id)
    if existing and not existing.done():
        existing.cancel()

    async def _delayed():
        try:
            await asyncio.sleep(4.0)
            latest_cfg = _load_json(STICKY_STATE_PATH, {}).get(key)
            if latest_cfg:
                await _repost_sticky(message.channel, latest_cfg)
        except asyncio.CancelledError:
            pass

    _STICKY_TASKS[message.channel.id] = bot.loop.create_task(_delayed())


def register_automation_commands(bot: commands.Bot) -> None:
    @bot.tree.command(name="setyoutube", description="Set or check the YouTube channel for auto alerts in #yt-uploads")
    @app_commands.describe(channel="YouTube @handle, channel URL, or UC... channel ID (leave empty to inspect)")
    async def slash_setyoutube(interaction: discord.Interaction, channel: str | None = None):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can configure YouTube alerts.", ephemeral=True)
            return

        if not channel:
            state = _load_json(YT_STATE_PATH, {"channel_id": YT_CHANNEL_ID, "last_video_id": ""})
            cid = state.get("channel_id") or "Not configured"
            vid = state.get("last_video_id") or "None"
            await interaction.response.send_message(
                f"📺 **YouTube Alert Config**\n• **Channel ID:** `{cid}`\n• **Last Tracked Video:** `{vid}`",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        resolved = await resolve_youtube_channel_id(channel)
        if not resolved:
            await interaction.followup.send(
                "❌ Could not resolve YouTube Channel ID. Paste a valid `UC...` ID, `youtube.com/channel/UC...`, or `@handle`.",
                ephemeral=True,
            )
            return

        latest = await fetch_latest_youtube_video(resolved)
        state = {
            "channel_id": resolved,
            "last_video_id": latest["video_id"] if latest else "",
        }
        _save_json(YT_STATE_PATH, state)
        latest_txt = f"\n• **Latest Video:** [{latest['title']}]({latest['url']})" if latest else ""
        await interaction.followup.send(
            f"✅ Auto YouTube alerts enabled for `{resolved}`! Future uploads will post in `#yt-uploads` with `@YT-Ping`.{latest_txt}",
            ephemeral=True,
        )

    sticky_group = app_commands.Group(name="sticky", description="Manage sticky bottom messages in channels")

    @sticky_group.command(name="set", description="Pin an auto-moving sticky message at the bottom of a channel")
    @app_commands.describe(title="Sticky embed title", message="Sticky message body (supports \\n)", channel="Target channel")
    async def sticky_set(
        interaction: discord.Interaction,
        title: str,
        message: str,
        channel: discord.TextChannel | None = None,
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can manage sticky messages.", ephemeral=True)
            return

        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("❌ Please select a text channel.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        stickies = _load_json(STICKY_STATE_PATH, {})
        key = str(target.id)
        old_cfg = stickies.get(key)
        if old_cfg and old_cfg.get("last_msg_id"):
            try:
                old_msg = await target.fetch_message(int(old_cfg["last_msg_id"]))
                await old_msg.delete()
            except Exception:
                pass

        sent = await target.send(embed=_build_sticky_embed(title, message))
        stickies[key] = {"title": title, "message": message, "last_msg_id": sent.id}
        _save_json(STICKY_STATE_PATH, stickies)
        await interaction.followup.send(f"📌 Sticky message active in {target.mention}!", ephemeral=True)

    @sticky_group.command(name="off", description="Remove the sticky message from a channel")
    @app_commands.describe(channel="Target channel")
    async def sticky_off(interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can manage sticky messages.", ephemeral=True)
            return

        target = channel or interaction.channel
        stickies = _load_json(STICKY_STATE_PATH, {})
        key = str(target.id)
        cfg = stickies.pop(key, None)
        if not cfg:
            await interaction.response.send_message(f"ℹ️ No sticky message active in {target.mention}.", ephemeral=True)
            return

        _save_json(STICKY_STATE_PATH, stickies)
        if cfg.get("last_msg_id"):
            try:
                old_msg = await target.fetch_message(int(cfg["last_msg_id"]))
                await old_msg.delete()
            except Exception:
                pass
        await interaction.response.send_message(f"🗑️ Removed sticky message from {target.mention}.", ephemeral=True)

    @sticky_group.command(name="list", description="List all active sticky channels")
    async def sticky_list(interaction: discord.Interaction):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can view sticky config.", ephemeral=True)
            return
        stickies = _load_json(STICKY_STATE_PATH, {})
        if not stickies:
            await interaction.response.send_message("No active sticky messages configured.", ephemeral=True)
            return
        lines = [f"• <#{cid}> — **{cfg['title']}**" for cid, cfg in stickies.items()]
        await interaction.response.send_message("📌 **Active Sticky Messages:**\n" + "\n".join(lines), ephemeral=True)

    bot.tree.add_command(sticky_group)
